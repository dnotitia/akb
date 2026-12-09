"""Authentication service — users, JWT, PAT.

Handles:
- User registration and login (bcrypt + JWT)
- PAT creation, validation, and revocation
- Token-based identity resolution for requests
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
import uuid
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass
from collections.abc import Mapping
from typing import Any

import asyncpg
import bcrypt
import jwt

from app.services.role_authority import role_authority_transaction
from app.config import settings
from app.db.postgres import get_pool
from app.exceptions import (
    AKBError,
    AccountSuspendedError,
    AuthenticationError,
    ConflictError,
    CredentialChangeRequiredError,
    ExternalAuthDisabledError,
    ExternalIdentityConflictError,
    ExternalProfileReadOnlyError,
    ForbiddenError,
    MembershipRequiredError,
    NotFoundError,
    PasswordLifecycleUnavailableError,
    ValidationError,
)
from app.models.vault_scope import VaultScope
from app.repositories.events_repo import emit_event
from app.services.admission_service import record_arrival
from app.services.auth_policy import require_local_auth_enabled, require_pat_enabled
from app.services.auth_verifier_profiles import (
    KEYCLOAK_ACCESS_V1,
    KEYCLOAK_SERVICE_AUTHORITY_V1,
    LOCAL_SESSION_RS256_V2,
    KeycloakRouteProfile,
    VerifiedPrincipal,
    verify_keycloak_access_v1,
    verify_keycloak_service_authority_v1,
    verify_local_session_rs256_v2,
)
from app.services.role_sync import get_role_sync
from app.services.service_authority_service import resolve_service_authority
from app.sso.operation_request_scope import SSO_OPERATION_REQUEST_SCOPE
from app.services.user_identity import (
    display_name_from_external,
    normalize_display_name,
    normalize_email,
    prepare_username,
    stable_username_candidate,
    username_base_from_external,
)

TOKEN_KEY_CLASSES = frozenset({"pat", "service", "publishable"})
ISSUABLE_TOKEN_KEY_CLASSES = frozenset({"pat", "service"})
TOKEN_SCOPES = frozenset({"read", "write", "admin", SSO_OPERATION_REQUEST_SCOPE})
DEFAULT_TOKEN_SCOPES = ("read", "write")


@dataclass
class AuthenticatedUser:
    user_id: str
    username: str
    email: str
    display_name: str | None
    is_admin: bool
    auth_method: str  # "jwt" | "pat" | "oauth" | "browser_session"
    # Human is the only account kind reachable through local/OIDC sessions.
    # Token-store credentials override this from the authoritative users row
    # so service callers remain distinguishable at the request boundary.
    account_kind: str = "human"
    # Per-PAT vault scope (Option B). None = unscoped: JWT logins, and PATs
    # minted without a scope. A concrete scope gates mutating vault access.
    vault_scope: VaultScope | None = None
    # The authenticating PAT's id (None for JWT logins). The PG-native akb_sql
    # executor switches to akb_token_<tid> when this PAT is ALSO scoped.
    token_id: str | None = None
    # OAuth 2.1 scopes carried by a Keycloak access token at REST or /mcp.
    # None for any non-OAuth path (PAT, service, local session) — those are
    # unscoped at the OAuth layer, and the MCP dispatcher skips its scope
    # check when this is None. A list is meaningful even when empty: an OAuth
    # caller that presented a valid token with zero scopes is rejected by the
    # dispatcher's `vault:read|write` requirement.
    oauth_scopes: list[str] | None = None
    oauth_audience: str | None = None
    # Token-table class for PAT/service-key paths. None for JWT/OAuth.
    key_class: str | None = None
    # Coarse read/write/admin scopes carried by tokens.scopes. None means
    # "not a tokens-table credential" (JWT/OAuth), so PAT scope enforcement
    # is skipped. A concrete empty set is deny-all.
    token_scopes: frozenset[str] | None = None
    # Verified request-carrier receipts, not API profile fields. Slow account
    # asset transfers recheck these under the authoritative user/session locks
    # before publishing; no unverified token parsing occurs downstream.
    local_session_generation: int | None = None
    local_session_expires_at: float | None = None
    browser_session_id: uuid.UUID | None = None
    browser_session_epoch: uuid.UUID | None = None
    browser_session_runtime_generation: int | None = None


# ── Password hashing ────────────────────────────────────────


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, password_hash: str) -> bool:
    # Defensive: an SSO-provisioned account stores a non-bcrypt sentinel
    # hash (see provision_keycloak_user). bcrypt.checkpw raises ValueError
    # on a malformed hash; treat that as "no match" so a stray local-login
    # attempt against an SSO account returns 401, not 500.
    try:
        return bcrypt.checkpw(password.encode(), password_hash.encode())
    except ValueError:
        return False


# bcrypt (cost 12) costs ~hundreds of ms per call and — unlike Kiwi's
# tokenizer — RELEASES the GIL while hashing, so a worker thread genuinely
# runs it off the single event loop (and lets concurrent hashes overlap).
# Calling it inline starved the loop under concurrent auth → /livez probe
# timeouts → 503 / kubelet SIGKILL (2026-07-20 incident). Always await these
# async wrappers from request paths; the sync forms remain the thread target.


async def hash_password_async(password: str) -> str:
    return await asyncio.to_thread(hash_password, password)


async def verify_password_async(password: str, password_hash: str) -> bool:
    return await asyncio.to_thread(verify_password, password, password_hash)


# ── JWT ──────────────────────────────────────────────────────


def create_jwt(
    user_id: str,
    username: str,
    *,
    not_before: datetime | None = None,
    session_generation: int = 0,
) -> str:
    """Encode a JWT for ``user_id``.

    Production callers must supply the current generation while holding
    the user's row lock; the default is for a newly created account only.
    ``not_before`` remains a compatibility option for explicit time bounds.
    Generation-based issuance needs no future-dated ``iat`` or ``nbf``.
    """
    if type(session_generation) is not int or session_generation < 0:
        raise ValueError("session_generation must be a non-negative integer")
    now = datetime.now(timezone.utc)
    iat = now if not_before is None or not_before <= now else not_before
    from app.services.local_session_keys import (
        LOCAL_SESSION_JOSE_TYPE,
        get_local_session_keyset,
    )

    keyset = get_local_session_keyset()
    payload = {
        "iss": settings.local_session_issuer_effective,
        "aud": settings.local_session_audience_effective,
        "sub": user_id,
        "username": username,
        "exp": iat + timedelta(hours=settings.jwt_expire_hours),
        "iat": iat,
        "nbf": iat,
        "jti": str(uuid.uuid4()),
        "profile": LOCAL_SESSION_RS256_V2,
        "token_use": "session",
        "session_generation": session_generation,
    }
    return jwt.encode(
        payload,
        keyset.private_key,
        algorithm="RS256",
        headers={"typ": LOCAL_SESSION_JOSE_TYPE, "kid": keyset.active_kid},
    )


def decode_jwt(token: str) -> dict | None:
    """Compatibility helper backed only by local-session-rs256-v2."""
    principal = verify_local_session_rs256_v2(token)
    return dict(principal.claims) if principal is not None else None


# ── PAT ──────────────────────────────────────────────────────


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def generate_pat(key_class: str = "pat") -> tuple[str, str, str]:
    """Generate a PAT/service token. Returns (raw_token, token_hash, token_prefix)."""
    key_class = _normalize_key_class(key_class)
    prefix = "akb_secret_" if key_class == "service" else "akb_"
    raw = prefix + secrets.token_urlsafe(32)
    return raw, _hash_token(raw), raw[:12]


def _normalize_key_class(key_class: str | None) -> str:
    value = key_class or "pat"
    if value not in TOKEN_KEY_CLASSES:
        raise ValidationError(f"Invalid key_class {value!r}. Must be one of: {sorted(TOKEN_KEY_CLASSES)}")
    return value


def _normalize_issuable_key_class(key_class: str | None) -> str:
    value = _normalize_key_class(key_class)
    if value not in ISSUABLE_TOKEN_KEY_CLASSES:
        raise ValidationError(
            "key_class='publishable' is reserved for the future browser-direct flow and cannot be issued yet."
        )
    return value


def normalize_token_scopes(scopes: list[str] | None) -> list[str]:
    """Validate caller-provided token scopes for storage.

    ``None`` keeps the historical full PAT behavior: read + write. A concrete
    list may narrow authority. ``admin`` is accepted as a future-compatible
    super-scope and satisfies both read and write checks.
    """
    if scopes is None:
        return list(DEFAULT_TOKEN_SCOPES)
    if not isinstance(scopes, list):
        raise ValidationError("scopes must be a list of strings")
    normalized: list[str] = []
    seen: set[str] = set()
    for scope in scopes:
        if not isinstance(scope, str) or not scope:
            raise ValidationError("scopes must contain non-empty strings")
        if scope not in TOKEN_SCOPES:
            raise ValidationError(f"Invalid token scope {scope!r}. Must be one of: {sorted(TOKEN_SCOPES)}")
        if scope not in seen:
            normalized.append(scope)
            seen.add(scope)
    if not normalized:
        raise ValidationError("scopes must include at least one scope")
    return normalized


def scopes_from_db(scopes: object) -> frozenset[str]:
    """Normalize the tokens.scopes column for runtime checks."""
    if scopes is None:
        return frozenset(DEFAULT_TOKEN_SCOPES)
    if not isinstance(scopes, (list, tuple, set, frozenset)):
        raise ValueError(f"tokens.scopes must be an array, got {type(scopes).__name__}")
    return frozenset(str(scope) for scope in scopes)


def token_has_scope(granted: frozenset[str] | None, required: str) -> bool:
    """Return True if this credential may perform the coarse operation."""
    if required == SSO_OPERATION_REQUEST_SCOPE:
        # Even an administrator or an unscoped human is not this capability.
        return granted == frozenset({SSO_OPERATION_REQUEST_SCOPE})
    if granted is None:
        return True
    return "admin" in granted or required in granted


# ── User operations ─────────────────────────────────────────


# Shared by self-service registration and password change, so a new account
# can never be created with a password it could not later change to.
MIN_PASSWORD_LENGTH = 8
# bcrypt refuses longer input; checked first so it is a 4xx, not a 500.
MAX_PASSWORD_BYTES = 72


def _password_rule_violation(password: str) -> str | None:
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters"
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        return f"Password must be at most {MAX_PASSWORD_BYTES} UTF-8 bytes"
    return None


async def register(username: str, email: str, password: str, display_name: str | None = None) -> dict:
    require_local_auth_enabled()
    if violation := _password_rule_violation(password):
        raise ValidationError(violation)
    prepared_username = prepare_username(username)
    email = normalize_email(email)
    display_name = normalize_display_name(display_name)
    pool = await get_pool()
    pw_hash = await hash_password_async(password)
    user_id = uuid.uuid4()

    async with pool.acquire() as conn:
        # Check duplicates. Email compares case-insensitively (#551): the
        # adopt lookup matches on lower(email), so a case variant registered
        # here would later make that lookup find two rows and refuse with
        # identity_conflict — a pre-registration that blocks the victim's
        # sign-in until an admin approves them. The UNIQUE index on
        # lower(email) (migration 109) is the race-proof backstop; this
        # check is the friendly 409 before it.
        async with role_authority_transaction(conn):
            # PostgreSQL owns both the comparison and stored lowercase form.
            # Python lower()/casefold() differ for valid Unicode handles such
            # as contextual Greek sigma, so computing this outside the DB can
            # admit a duplicate of an existing legacy mixed-case username.
            username = await conn.fetchval("SELECT lower($1::text)", prepared_username)
            # The database's historical TEXT UNIQUE constraint is exact-case.
            # New handles are canonical lowercase, and this lock makes the
            # friendly case-insensitive check race-safe without rewriting any
            # pre-existing mixed-case usernames during a rolling upgrade.
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                f"user-handle:{username}",
            )
            existing = await conn.fetchrow(
                "SELECT id FROM users WHERE lower(username) = $1 OR lower(email) = $2",
                username,
                email,
            )
            if existing:
                raise ConflictError("Username or email already exists")

            # Self-service signup deliberately leaves credential_change_required
            # at its false default: this password was chosen by the person who
            # will use it, never delivered to them, so there is nothing to
            # replace. Arming it here would force a change on an account that
            # was never issued a credential.
            is_admin = await conn.fetchval(
                """
                INSERT INTO users (id, username, email, password_hash, display_name, is_admin)
                VALUES ($1, $2, $3, $4, $5, false)
                RETURNING is_admin
                """,
                user_id,
                username,
                email,
                pw_hash,
                display_name,
            )

    # PG-native RBAC: emit the per-user PG role so akb_sql works.
    # Best-effort — reconciler at next startup catches any failure here.
    await get_role_sync().on_user_create(user_id)

    return {
        "user_id": str(user_id),
        "username": username,
        "email": email,
        "display_name": display_name,
        "is_admin": is_admin,
    }


async def verify_local_login(conn, username: str, password: str, *, monitoring: bool | None = None):
    username = username.strip()
    row = await conn.fetchrow(
        """
        SELECT id, username, email, password_hash, display_name, is_admin,
               session_generation, auth_provider, account_status, credential_change_required,
               account_kind, monitoring_access
          FROM users
         WHERE username = $1 OR username = lower($1) OR lower(email) = lower($1)
         ORDER BY CASE WHEN username = $1 THEN 0 WHEN username = lower($1) THEN 1 ELSE 2 END
         LIMIT 1
           FOR SHARE
        """,
        username,
    )
    if row is None or row["monitoring_access"] is not monitoring:
        raise AuthenticationError("Invalid credentials")
    if row["account_status"] != "active" and row["account_kind"] == "human":
        if monitoring:
            raise AuthenticationError("Invalid credentials")
        raise AccountSuspendedError()
    if row["auth_provider"] != "local" or row["account_kind"] != "human":
        raise AuthenticationError("Invalid credentials")
    if not await verify_password_async(password, row["password_hash"]):
        raise AuthenticationError("Invalid credentials")
    return row


async def login(username: str, password: str) -> dict:
    require_local_auth_enabled()
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        row = await verify_local_login(conn, username, password)
        token = create_jwt(
            str(row["id"]), row["username"], session_generation=row["session_generation"],
        )
        return {
            "token": token,
            "user": {
                "id": str(row["id"]),
                "username": row["username"],
                "email": row["email"],
                "display_name": row["display_name"],
                "is_admin": row["is_admin"],
            },
        }


# ── Keycloak SSO (optional external IdP) ─────────────────────────────
#
# bcrypt hashes start with "$2"; this sentinel is deliberately NOT a
# valid bcrypt hash, so an SSO account can never be authenticated through
# /auth/login (verify_password returns False on the malformed hash, and
# login() refuses non-'local' providers up front anyway).
_SSO_SENTINEL_HASH = "!keycloak-sso:no-local-login!"


async def _unique_username(
    conn,
    base: str | None,
    *,
    stable_key: str | None = None,
) -> str:
    """Allocate a portable handle without treating it as account identity.

    ``issuer + subject`` remains the only identity key for SSO.  A claimed
    handle collision therefore gets a distinct handle; it never links to the
    existing account and no longer prevents the new identity from signing in.
    """
    prepared_base = username_base_from_external(base)
    # See register(): collision checks and the stored handle must share the
    # database's own Unicode lowercase implementation.
    base = await conn.fetchval("SELECT lower($1::text)", prepared_base)
    await conn.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
        f"user-handle:{base}",
    )
    for attempt in range(16):
        if attempt == 0:
            candidate = base
        elif stable_key is not None:
            candidate = stable_username_candidate(base, stable_key, attempt - 1)
        else:
            suffix = secrets.token_hex(2)
            candidate = f"{base[:27].rstrip('._-')}-{suffix}"
        taken = await conn.fetchval(
            "SELECT 1 FROM users WHERE lower(username) = lower($1)", candidate
        )
        if not taken:
            return candidate
    raise ConflictError("Unable to allocate a unique username")


def _external_identity_key(claims: dict) -> tuple[str, str]:
    raw_issuer = claims.get("iss")
    raw_subject = claims.get("sub")
    issuer = raw_issuer.strip() if isinstance(raw_issuer, str) else ""
    subject = raw_subject.strip() if isinstance(raw_subject, str) else ""
    if not issuer or not subject:
        raise AuthenticationError("Identity provider token has no issuer or subject")
    return issuer, subject


def _optional_external_string(claims: dict, name: str) -> str | None:
    value = claims.get(name)
    if value is None:
        return None
    if not isinstance(value, str):
        raise AuthenticationError(f"Identity provider {name} claim is malformed")
    return value


def _assert_active_human(row) -> None:
    if row["account_status"] != "active":
        raise AccountSuspendedError()
    if row["account_kind"] != "human" or row["monitoring_access"] is not None:
        raise ExternalIdentityConflictError()


def _resolved_external_user(row, *, newly_provisioned: bool) -> dict:
    return {
        "user_id": row["id"],
        "username": row["username"],
        "email": row["email"],
        "display_name": row["display_name"],
        "is_admin": row["is_admin"],
        "not_before": (None if newly_provisioned else row["tokens_revoked_before"] + timedelta(seconds=1)),
        "newly_provisioned": newly_provisioned,
    }


async def _bound_external_user(conn, issuer: str, subject: str, *, lock_user: bool = False):
    query = """
        SELECT u.id, u.username, u.email, u.display_name, u.is_admin,
               u.tokens_revoked_before, u.auth_provider,
               u.account_status, u.account_kind, u.monitoring_access,
               e.id AS external_identity_id
          FROM external_identities e
          JOIN users u ON u.id = e.user_id
         WHERE e.issuer = $1 AND e.subject = $2
        """
    if lock_user:
        query += " FOR SHARE OF u"
    return await conn.fetchrow(query, issuer, subject)


async def _read_bound_external_user(conn, issuer: str, subject: str):
    async with conn.transaction(isolation="read_committed"):
        bound = await _bound_external_user(conn, issuer, subject, lock_user=True)
        if bound is None:
            return None
        # The user row lock waits for account changes. The joined identity
        # may still come from before that wait. Binding changes for an existing
        # user lock its row, so check the exact binding in a fresh snapshot
        # while the user row is held, without taking an identity row lock.
        binding_exists = await conn.fetchval(
            """
            SELECT EXISTS (
                SELECT 1 FROM external_identities
                 WHERE issuer = $1 AND subject = $2 AND id = $3 AND user_id = $4
            )
            """,
            issuer, subject, bound["external_identity_id"], bound["id"],
        )
        return bound if binding_exists else None


async def _refresh_bound_external_user(conn, row, claims: dict):
    _assert_active_human(row)
    claimed_email = (_optional_external_string(claims, "email") or "").strip().lower() or None
    email_is_trusted = claimed_email is not None and (
        claims.get("email_verified") is True or not settings.keycloak_require_verified_email
    )
    email_snapshot = claimed_email if email_is_trusted else None
    display_name = display_name_from_external(
        _optional_external_string(claims, "name")
        or _optional_external_string(claims, "preferred_username")
    )
    try:
        async with conn.transaction():
            await conn.execute(
                """
                UPDATE external_identities
                   SET email_snapshot = COALESCE($2, email_snapshot),
                       last_seen_at = NOW()
                 WHERE id = $1
                """,
                row["external_identity_id"],
                email_snapshot,
            )
            refreshed = await conn.fetchrow(
                """
                UPDATE users
                   SET email = COALESCE($2, email),
                       display_name = COALESCE($3, display_name),
                       updated_at = NOW()
                 WHERE id = $1
                   AND account_status = 'active'
                   AND account_kind = 'human'
                   AND monitoring_access IS NULL
             RETURNING id, username, email, display_name, is_admin,
                       tokens_revoked_before, auth_provider,
                       account_status, account_kind, monitoring_access
                """,
                row["id"],
                email_snapshot,
                display_name,
            )
            if refreshed is None:
                raise AccountSuspendedError()
    except asyncpg.UniqueViolationError:
        raise ExternalIdentityConflictError() from None
    return refreshed


def _authority_domain_of(email: str, domains: tuple[str, ...]) -> str | None:
    """Return the declared authority domain covering ``email``, or None.

    Exact equality on the lowercased domain half only — no subdomain
    inheritance. The half is IDNA-encoded before comparison so a declared
    punycode domain matches the Unicode address a directory asserts
    (``münchen.de`` ↔ ``xn--mnchen-3ya.de``); a half that cannot encode
    matches nothing. A malformed address (not exactly one ``@``, empty halves)
    cannot grant domain authority.
    """
    if email.count("@") != 1:
        return None
    local, _, raw_domain = email.rpartition("@")
    if not local or not raw_domain:
        return None
    try:
        domain = raw_domain.lower().encode("idna").decode("ascii")
    except (UnicodeError, ValueError):
        return None
    return domain if domain in domains else None


async def _adopt_authoritative_user(conn, issuer: str, subject: str, claims: dict, email: str, domain: str):
    """Bind one verified brokered identity to the account holding its address.

    This is the single deliberate exception to "never adopt from mutable
    profile claims": the operator declared this provider the authority for
    this domain, so the address is directory-owned rather than user-chosen.
    Every guard below is load-bearing:

    - verified email per the existing setting, checked before looking up
      an adoption target;
    - active human target (a suspended account must not be revived by
      signing in);
    - no existing binding for this issuer on the target (the schema is
      unique on (issuer, subject), not on (issuer, user_id));
    - never the recovery admin (break-glass is not claimable by assertion).

    Runs inside the caller's transaction (subject + address advisory locks
    plus ``SELECT ... FOR UPDATE`` on the target), so concurrent adopts of
    one address converge instead of double-binding. Uses SAVEPOINTs, never
    a nested transaction: the binding INSERT is the only statement allowed
    to fail, and its savepoint rolls back just that statement so the race
    fallback below can still read. The ``UPDATE users`` runs only after the
    INSERT succeeds, so a lost race never leaves a provider flip without
    its binding.

    Returns the resolved user, or None when no account holds the address
    (the caller falls through to the mode's provision path). Emits
    ``auth.user_adopted`` with the upstream-stable ``subject`` so the
    "claimed" audit trail joins to the binding row without a lookup; the
    payload otherwise mirrors ``auth.user_provisioned`` plus the authority
    facts (``domain``, ``prior_auth_provider``, ``is_admin`` legibility).
    """
    if settings.keycloak_require_verified_email and claims.get("email_verified") is not True:
        raise AuthenticationError("Identity provider has not verified this email address")
    display_name = display_name_from_external(
        _optional_external_string(claims, "name")
        or _optional_external_string(claims, "preferred_username")
    )
    async with role_authority_transaction(conn):
        targets = await conn.fetch(
            """
            SELECT id, username, email, display_name, is_admin,
                   tokens_revoked_before, auth_provider,
                   account_status, account_kind, is_recovery_admin, monitoring_access
              FROM users WHERE lower(email) = $1
             ORDER BY id
               FOR UPDATE
            """,
            email,
        )
        if not targets:
            return None
        # Legacy local registration preserved email casing; TEXT UNIQUE can
        # contain multiple case variants. Never choose one implicitly.
        if len(targets) != 1:
            raise ExternalIdentityConflictError()
        target = targets[0]
        _assert_active_human(target)
        if target["is_recovery_admin"]:
            raise ExternalIdentityConflictError()
        has_issuer_binding = await conn.fetchval(
            """
            SELECT EXISTS (
                SELECT 1 FROM external_identities
                 WHERE user_id = $1 AND issuer = $2
            )
            """,
            target["id"],
            issuer,
        )
        if has_issuer_binding:
            raise ExternalIdentityConflictError()
        prior_provider = target["auth_provider"]
        try:
            async with conn.transaction():
                await conn.execute(
                    """
                    INSERT INTO external_identities (
                        user_id, issuer, subject, email_snapshot
                    ) VALUES ($1, $2, $3, $4)
                    """,
                    target["id"],
                    issuer,
                    subject,
                    email,
                )
        except asyncpg.UniqueViolationError:
            # Lost the race: a concurrent login bound this subject, or bound
            # this target to this issuer, first. The savepoint rolled back
            # only the INSERT, so re-read under the same lock and take the
            # winner's answer.
            bound = await _bound_external_user(conn, issuer, subject)
            if bound is None:
                raise ExternalIdentityConflictError() from None
            refreshed = await _refresh_bound_external_user(conn, bound, claims)
            return _resolved_external_user(refreshed, newly_provisioned=False)
        # The binding is written: only now flip the provider. A lost race
        # above returns before reaching here, so a provider flip without
        # its binding cannot commit.
        await conn.execute(
            """
            UPDATE users
               SET auth_provider = 'keycloak',
                   display_name = COALESCE($2, display_name),
                   updated_at = NOW()
             WHERE id = $1
            """,
            target["id"],
            display_name,
        )
        await emit_event(
            conn,
            "auth.user_adopted",
            actor_id=str(target["id"]),
            payload={
                "auth_provider": "keycloak",
                "prior_auth_provider": prior_provider,
                "email": email,
                "domain": domain,
                "issuer": issuer,
                "subject": subject,
                "is_admin": bool(target["is_admin"]),
            },
        )
    row = await conn.fetchrow(
        """
        SELECT id, username, email, display_name, is_admin,
               tokens_revoked_before, auth_provider,
               account_status, account_kind, monitoring_access
          FROM users WHERE id = $1
        """,
        target["id"],
    )
    _assert_active_human(row)
    return _resolved_external_user(row, newly_provisioned=False)


async def _resolve_or_provision_keycloak_user(
    claims: dict, *, provider_alias: str | None = None, sync_profile: bool = False,
) -> dict:
    """Resolve exact issuer/subject, adopt or create on authority, or refuse.

    Email and username are collision checks only — except on the one path
    the operator explicitly opened: a browser login through a provider
    declared authoritative for the address's domain (``provider_alias``
    names the provider the flow selected and verified). The callback opts
    into profile synchronization; bound bearer requests use the stored profile.
    ``invite_only`` therefore accepts an exact prebound identity, an
    authority adopt, or an authority provision; ``open`` additionally keeps
    its fresh-account JIT, whose collision branch adopts on authority
    instead of refusing when the domain is declared.
    """
    issuer, subject = _external_identity_key(claims)
    if settings.keycloak_enrollment_mode == "disabled":
        raise ExternalAuthDisabledError()

    pool = await get_pool()
    async with pool.acquire() as conn:
        if not sync_profile:
            bound = await _read_bound_external_user(conn, issuer, subject)
            if bound is not None:
                _assert_active_human(bound)
                return _resolved_external_user(bound, newly_provisioned=False)

        # Share the exact-identity lock with administrative/periodic approval.
        # Authority logins additionally serialize on the claimed address so
        # different subjects cannot adopt the same account concurrently.
        # All browser paths acquire subject, then address, then user-row locks.
        async with role_authority_transaction(conn):
            pre_email = (_optional_external_string(claims, "email") or "").strip().lower()
            if provider_alias is not None:
                pre_domain = _authority_domain_of(
                    pre_email, settings.authoritative_email_domains_for(provider_alias)
                )
            else:
                pre_domain = None
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                f"external-identity:{len(issuer)}:{issuer}{subject}",
            )
            if pre_email and pre_domain is not None:
                await conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                    f"external-identity-authority:{len(pre_email)}:{pre_email}",
                )
            bound = await _bound_external_user(conn, issuer, subject)
            if bound is not None:
                if sync_profile:
                    bound = await _refresh_bound_external_user(conn, bound, claims)
                else:
                    _assert_active_human(bound)
                return _resolved_external_user(bound, newly_provisioned=False)

            try:
                # Roll back any partial account mutation on refusal, but keep
                # the admission note in the outer transaction with the lock.
                async with conn.transaction():
                    return await _resolve_unbound_keycloak_user(
                        conn, issuer, subject, claims, pre_email, pre_domain, sync_profile=sync_profile,
                    )
            except (
                MembershipRequiredError,
                AccountSuspendedError,
                ExternalIdentityConflictError,
                AuthenticationError,
            ) as exc:
                if pre_domain is None and not isinstance(exc, MembershipRequiredError):
                    raise
                await record_arrival(conn, issuer=issuer, subject=subject, claims=claims)
                refusal = exc
        # Refuse only after the arrival has committed. Raising inside the
        # transaction would discard the administrator's pending record.
        raise refusal


async def _resolve_unbound_keycloak_user(
    conn, issuer: str, subject: str, claims: dict, email: str, domain: str | None,
    *, sync_profile: bool,
) -> dict:
    """Resolve an unbound identity while the caller holds its transaction lock."""
    if email and domain is not None:
        # Declared authority for this provider+domain: the directory owns
        # the mailbox, so the address selects the account. Adopt when one
        # holds it, else fall through to the mode's provision path.
        # `disabled` never reaches here (refused above).
        adopted = await _adopt_authoritative_user(conn, issuer, subject, claims, email, domain)
        if adopted is not None:
            await conn.execute(
                "DELETE FROM pending_admissions WHERE issuer = $1 AND subject = $2",
                issuer,
                subject,
            )
            return adopted

    if settings.keycloak_enrollment_mode == "invite_only" and domain is None:
        # The caller records this exact identity before returning the refusal.
        # Only a declared authority domain permits automatic provisioning.
        raise MembershipRequiredError()

    if not email:
        raise AuthenticationError("Identity provider account has no email claim")
    if settings.keycloak_require_verified_email and claims.get("email_verified") is not True:
        raise AuthenticationError("Identity provider has not verified this email address")

    raw_preferred_username = _optional_external_string(claims, "preferred_username")
    preferred_username = await _unique_username(
        conn,
        raw_preferred_username or email.split("@", 1)[0],
        stable_key=f"{issuer}\0{subject}",
    )
    display_name = display_name_from_external(
        _optional_external_string(claims, "name") or raw_preferred_username
    )
    user_id = uuid.uuid4()
    try:
        async with role_authority_transaction(conn):
            # Deliberately do not SELECT by email or username first. Their
            # unique constraints are atomic collision guards, never
            # identity resolution or account-linking inputs.
            await conn.execute(
                """
                INSERT INTO users (
                    id, username, email, password_hash, display_name,
                    auth_provider, is_admin, account_status, account_kind
                )
                VALUES ($1, $2, $3, $4, $5, 'keycloak',
                        false, 'active', 'human')
                """,
                user_id,
                preferred_username,
                email,
                _SSO_SENTINEL_HASH,
                display_name,
            )
            await emit_event(
                conn,
                "auth.user_provisioned",
                actor_id=str(user_id),
                payload={
                    "auth_provider": "keycloak",
                    "email": email,
                    "issuer": issuer,
                },
            )
            await conn.execute(
                """
                INSERT INTO external_identities (
                    user_id, issuer, subject, email_snapshot
                ) VALUES ($1, $2, $3, $4)
                """,
                user_id,
                issuer,
                subject,
                email,
            )
            await conn.execute(
                "DELETE FROM pending_admissions WHERE issuer = $1 AND subject = $2",
                issuer,
                subject,
            )
    except asyncpg.UniqueViolationError:
        # Same-subject concurrent provision is idempotent: the winner's
        # binding now exists, so return it. An email collision on a
        # declared authority domain is an adopt the pre-check missed
        # (a concurrent signup raced us, or the address was claimed
        # between the check and the insert): bind the winner's account
        # instead of refusing. Any other uniqueness collision needs
        # explicit administrative resolution.
        #
        # The loser's arrival is recorded when it refuses: like every
        # other refusal, the note below is raised whether or not the
        # record lands.
        bound = await _bound_external_user(conn, issuer, subject)
        if bound is not None:
            if sync_profile:
                bound = await _refresh_bound_external_user(conn, bound, claims)
            else:
                _assert_active_human(bound)
            await conn.execute(
                "DELETE FROM pending_admissions WHERE issuer = $1 AND subject = $2",
                issuer,
                subject,
            )
            return _resolved_external_user(bound, newly_provisioned=False)
        if domain is not None:
            adopted = await _adopt_authoritative_user(conn, issuer, subject, claims, email, domain or "")
            if adopted is not None:
                await conn.execute(
                    "DELETE FROM pending_admissions WHERE issuer = $1 AND subject = $2",
                    issuer,
                    subject,
                )
                return adopted
        raise ExternalIdentityConflictError() from None

    row = await conn.fetchrow(
        """
        SELECT id, username, email, display_name, is_admin,
               tokens_revoked_before, auth_provider,
               account_status, account_kind, monitoring_access
          FROM users WHERE id = $1
        """,
        user_id,
    )
    _assert_active_human(row)
    return _resolved_external_user(row, newly_provisioned=True)


@dataclass(frozen=True)
class ProjectionOutcome:
    """What the projection boundary decided, and why when it refused.

    The boundary used to answer ``None`` for every rejection there is — no
    membership, suspended account, provider disabled, conflicting binding — so
    nothing above it could tell them apart. Callers that only need "in or not"
    still get exactly that from ``project_verified_principal``; a caller that
    has to explain itself to a person can ask for the reason.

    ``refusal_code`` is the AKBError code the service layer already raised. It
    is not a licence to show it: naming a refusal discloses that this runtime
    verified the token, so each caller decides which reasons it may repeat.
    """

    user: AuthenticatedUser | None
    refusal_code: str | None = None


async def _project_keycloak_principal(
    principal: VerifiedPrincipal,
    *,
    provider_alias: str | None,
    sync_profile: bool,
) -> ProjectionOutcome:
    """Project a completely verified OIDC identity onto the AKB account path.

    ``provider_alias`` is the provider the browser flow selected and
    verified. It is the only key the authority-domain decision reads.
    """
    claims = dict(principal.claims)
    try:
        issuer, subject = _external_identity_key(claims)
        if (issuer, subject) != (principal.issuer, principal.subject):
            return ProjectionOutcome(None, "identity_claims_inconsistent")
        resolved = await _resolve_or_provision_keycloak_user(
            claims, provider_alias=provider_alias, sync_profile=sync_profile,
        )
    except AKBError as e:
        logging.getLogger("akb.auth").info("Keycloak access token: account projection rejected (%s)", e)
        return ProjectionOutcome(None, getattr(e, "code", None))

    if resolved["newly_provisioned"]:
        await get_role_sync().on_user_create(resolved["user_id"])

    scope_str = claims["scope"]
    scopes = [scope for scope in scope_str.split(" ") if scope]
    return ProjectionOutcome(
        AuthenticatedUser(
            user_id=str(resolved["user_id"]),
            username=resolved["username"],
            email=resolved["email"] or "",
            display_name=resolved["display_name"],
            is_admin=resolved["is_admin"],
            auth_method="oauth",
            oauth_scopes=scopes,
            oauth_audience=principal.audience,
        )
    )


async def _project_service_authority_principal(
    principal: VerifiedPrincipal,
) -> AuthenticatedUser | None:
    """Project the verified non-human authority onto its own AKB account.

    Deliberately not routed through the human account path: no enrollment
    decision, no external identity, and no profile claim is read here. The
    verified ``azp`` is re-checked against configuration so a principal minted
    while one client was named cannot be projected after the operator named a
    different one.
    """
    claims = dict(principal.claims)
    client_id = settings.keycloak_service_admin_client_id_effective
    if not client_id or claims.get("azp") != client_id:
        return None
    try:
        resolved = await resolve_service_authority(
            issuer=principal.issuer,
            client_id=client_id,
            subject=principal.subject,
        )
    except AKBError as e:
        logging.getLogger("akb.auth").info("Keycloak service authority: account projection rejected (%s)", e)
        return None

    scope_claim = claims.get("scope")
    scopes = [scope for scope in scope_claim.split(" ") if scope] if isinstance(scope_claim, str) else []
    return AuthenticatedUser(
        user_id=str(resolved["user_id"]),
        username=resolved["username"],
        email=resolved["email"] or "",
        display_name=resolved["display_name"],
        is_admin=resolved["is_admin"],
        auth_method="oauth",
        account_kind="service",
        oauth_scopes=scopes,
    )


async def project_verified_principal(
    principal: VerifiedPrincipal,
    *,
    for_credential_change: bool = False,
) -> AuthenticatedUser | None:
    """Common verified-human boundary before existing AKB authorization.

    ``for_credential_change`` is the single exemption from the local
    forced-credential-change refusal, and belongs to the change-password
    route alone. Defaulting it to False is what keeps the refusal
    fail-closed: a future caller of this boundary is gated unless it
    deliberately asks not to be.

    """
    outcome = await project_verified_principal_with_reason(
        principal,
        for_credential_change=for_credential_change,
    )
    return outcome.user


async def project_verified_principal_with_reason(
    principal: VerifiedPrincipal,
    *,
    for_credential_change: bool = False,
    provider_alias: str | None = None,
    sync_profile: bool = False,
) -> ProjectionOutcome:
    """The same boundary, carrying the reason when it refuses.

    Only the OIDC path reports a reason today, because it is the only one whose
    refusal a person is waiting on. The others answer with no code, which reads
    the same as before and keeps a caller from repeating something the service
    layer never said.
    """
    if principal.profile_id == LOCAL_SESSION_RS256_V2:
        return ProjectionOutcome(
            await _project_local_session_principal(
                principal,
                for_credential_change=for_credential_change,
            )
        )
    if principal.profile_id == KEYCLOAK_ACCESS_V1:
        return await _project_keycloak_principal(
            principal, provider_alias=provider_alias, sync_profile=sync_profile,
        )
    if principal.profile_id == KEYCLOAK_SERVICE_AUTHORITY_V1:
        return ProjectionOutcome(
            await _project_service_authority_principal(principal)
        )
    return ProjectionOutcome(None)


async def resolve_keycloak_access_token(
    token: str,
    *,
    route_profile: KeycloakRouteProfile = "mcp",
) -> AuthenticatedUser | None:
    """Compatibility wrapper around the selected keycloak-access-v1 profile."""
    principal = await verify_keycloak_access_v1(token, route_profile)
    if principal is None:
        return None
    return await project_verified_principal(principal)


class BadPasswordChange(Exception):
    """Raised when change_password is called with input the user can correct.

    Distinct from app.exceptions.ValidationError (which the global handler
    maps to 422 — a pydantic-shaped validation failure). These cases are
    HTTP 400: the request reached the service, the user just chose a bad
    new password. The route maps this to HTTPException(400) so the
    frontend can render an inline form error.
    """


async def change_password(user_id: str, current: str, new: str) -> None:
    """Change own password. Verifies current; rejects too-short or unchanged."""
    require_local_auth_enabled()
    if violation := _password_rule_violation(new):
        raise BadPasswordChange(f"New {violation[0].lower()}{violation[1:]}")
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                """
                SELECT password_hash, auth_provider, account_status, account_kind
                  FROM users WHERE id = $1
                   FOR UPDATE
                """,
                uuid.UUID(user_id),
            )
            if row is None:
                raise NotFoundError("User", user_id)
            if row["account_status"] != "active":
                raise AccountSuspendedError()
            if row["auth_provider"] != "local" or row["account_kind"] != "human":
                raise PasswordLifecycleUnavailableError()
            if not await verify_password_async(current, row["password_hash"]):
                # The authenticated session is valid; this is a form error,
                # not a credential-carrier failure that should end the session.
                raise AKBError(
                    "Current password is incorrect", status_code=400,
                    code="current_password_incorrect",
                )
            if await verify_password_async(new, row["password_hash"]):
                raise BadPasswordChange("New password must differ from current")

            # Clearing the marker belongs in the same statement as the new
            # hash: the marker describes the credential in that column, so
            # the two can never be observed disagreeing.
            await conn.execute(
                """
                UPDATE users
                   SET password_hash = $1,
                       credential_change_required = false,
                       updated_at = NOW()
                 WHERE id = $2
                """,
                await hash_password_async(new),
                uuid.UUID(user_id),
            )
            # Otherwise a thief holding an old JWT would keep access
            # for up to jwt_expire_hours after the password change.
            await _revoke_sessions_in_conn(
                conn,
                uuid.UUID(user_id),
                actor_id=user_id,
                reason=REVOKE_REASON_PASSWORD_CHANGE,
            )
            # Users are not URI-addressable resources (the URI scheme
            # covers in-vault resources only). Subscribers identify the
            # user via `actor_id` + payload.user_id.
            await emit_event(
                conn,
                "auth.password_changed",
                resource_uri=None,
                actor_id=user_id,
                payload={"user_id": user_id},
            )


async def update_profile(
    user_id: str,
    *,
    display_name: str | None = None,
    email: str | None = None,
) -> dict:
    """Update own display_name and/or email. At least one field required.

    Returns the post-update row (username + display_name + email) for the
    caller to refresh local state. Username is immutable here — change
    it requires a separate admin flow.
    """
    sets: list[str] = []
    params: list = []  # mixed: str display_name/email + UUID at the end
    idx = 1
    if display_name is not None:
        sets.append(f"display_name = ${idx}")
        params.append(normalize_display_name(display_name))
        idx += 1
    if email is not None:
        sets.append(f"email = ${idx}")
        params.append(normalize_email(email))
        idx += 1
    if not sets:
        raise ValidationError("Nothing to update — pass display_name or email")

    sets.append("updated_at = NOW()")
    params.append(uuid.UUID(user_id))

    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            policy = await conn.fetchrow(
                """
                SELECT auth_provider, account_status, account_kind
                  FROM users WHERE id = $1
                   FOR UPDATE
                """,
                uuid.UUID(user_id),
            )
            if policy is None:
                raise NotFoundError("User", user_id)
            if policy["account_status"] != "active":
                raise AccountSuspendedError()
            if policy["auth_provider"] != "local" or policy["account_kind"] != "human":
                raise ExternalProfileReadOnlyError()
            try:
                row = await conn.fetchrow(
                    f"UPDATE users SET {', '.join(sets)} WHERE id = ${idx} RETURNING username, display_name, email",
                    *params,
                )
            except asyncpg.UniqueViolationError:
                raise ConflictError("Email already in use") from None
            return {
                "updated": True,
                "username": row["username"],
                "display_name": row["display_name"],
                "email": row["email"],
            }


# ── PAT operations ──────────────────────────────────────────


async def create_pat(
    user_id: str,
    name: str,
    *,
    token_id: str | None = None,
    expires_days: int | None = None,
    vault_scope: VaultScope | None = None,
    scopes: list[str] | None = None,
    key_class: str = "pat",
    expires_at: datetime | None = None,
    issuer: AuthenticatedUser | None = None,
    admin_issuance: bool = False,
) -> dict:
    """Issue a token backed by the existing tokens table.

    ``key_class='pat'`` preserves the historical user-proving PAT path.
    ``key_class='service'`` issues a BFF/server credential that AKB-038 can
    trust for claim injection. ``publishable`` is a reserved DB value only.
    ``scopes`` is now enforced as a coarse read/write gate; omitting it keeps
    the historical read+write behavior.
    """
    import json

    key_class = _normalize_issuable_key_class(key_class)
    if key_class == "pat":
        require_pat_enabled()
    pool = await get_pool()
    token_scopes = normalize_token_scopes(scopes)
    dedicated_operation_request_scope = SSO_OPERATION_REQUEST_SCOPE in token_scopes
    if dedicated_operation_request_scope:
        raise AKBError(
            "The SSO operation-request scope requires Native bootstrap.",
            403,
            code="sso_operation_request_scope_issuance_required",
        )
    raw_token, token_hash, token_prefix = generate_pat(key_class)
    if token_id is None:
        resolved_token_id = uuid.uuid4()
    else:
        try:
            resolved_token_id = uuid.UUID(token_id)
        except AttributeError, TypeError, ValueError:
            raise ValidationError("token_id must be a UUID") from None

    from app.models.pat_issuance import field_error
    from app.services.token_issuer_policy import require_issuer_carrier, validate_locked_issuer
    if issuer is not None:
        require_issuer_carrier(issuer, admin_route=admin_issuance)
        if not admin_issuance and uuid.UUID(issuer.user_id) != uuid.UUID(user_id):
            raise ConflictError("The signed-in account changed.", code="token_issuer_identity_changed")
    if expires_days is not None and (type(expires_days) is not int or expires_days < 0):
        raise field_error("expires_days", "invalid_expiration_days", "Expiration days must be a nonnegative integer.")
    if expires_days is not None and expires_at is not None:
        raise field_error("expires_at", "expiration_conflict", "Choose either a duration or an absolute expiration.")
    if expires_at is not None and (expires_at.tzinfo is None or expires_at.utcoffset() is None):
        raise field_error("expires_at", "invalid_expiration", "Expiration must include a timezone.")

    vault_scope_json = json.dumps(vault_scope.to_db_json()) if vault_scope else None

    async with pool.acquire() as conn:
        async with role_authority_transaction(conn):
            if issuer is None:
                user_row = await conn.fetchrow("SELECT account_status, monitoring_access FROM users WHERE id=$1 FOR UPDATE", uuid.UUID(user_id))
            else:
                await conn.execute("SET LOCAL lock_timeout='5s'")
                user_rows = await conn.fetch("SELECT * FROM users WHERE id=ANY($1::uuid[]) ORDER BY id FOR UPDATE",
                                            sorted({uuid.UUID(user_id), uuid.UUID(issuer.user_id)}))
                by_id = {row["id"]: row for row in user_rows}
                await validate_locked_issuer(conn, issuer, by_id.get(uuid.UUID(issuer.user_id)),
                                             admin_route=admin_issuance, key_class=key_class)
                user_row = by_id.get(uuid.UUID(user_id))
            if user_row is None:
                raise NotFoundError("User", user_id)
            if user_row["account_status"] != "active":
                raise AccountSuspendedError()
            if user_row["monitoring_access"] is not None:
                raise ForbiddenError("Monitoring accounts cannot hold API credentials")
            issued_at = datetime.now(timezone.utc)
            if expires_days:
                try:
                    expires_at = issued_at + timedelta(days=expires_days)
                except OverflowError:
                    raise field_error("expires_days", "expiration_overflow", "Expiration is beyond the supported date range.") from None
            if expires_at is not None:
                try:
                    expires_at = expires_at.astimezone(timezone.utc)
                except OverflowError:
                    raise field_error("expires_at", "expiration_overflow", "Expiration is beyond the supported date range.") from None
                if expires_at <= issued_at:
                    raise field_error("expires_at", "expiration_in_past", "Expiration must be in the future.")
            await conn.execute(
                """
                INSERT INTO tokens (
                    id, user_id, name, token_hash, token_prefix,
                    scopes, vault_scope, key_class, expires_at
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
                """,
                resolved_token_id,
                uuid.UUID(user_id),
                name,
                token_hash,
                token_prefix,
                token_scopes,
                vault_scope_json,
                key_class,
                expires_at,
            )
            if issuer is not None:
                await emit_event(conn, "auth.token_issued", actor_id=issuer.user_id, payload={
                    "issuer_token_id": issuer.token_id, "user_id": user_id,
                    "token_id": str(resolved_token_id), "key_class": key_class,
                    "scopes": token_scopes, "vault_scope": vault_scope.to_db_json() if vault_scope else None,
                    "expires_at": expires_at.isoformat() if expires_at else None,
                })

    # PG-native RBAC (surface 2): provision the narrow akb_token_<tid> role for
    # a SCOPED PAT so akb_sql run under it is PG-confined to the scope. Best-
    # effort, mirroring on_user_create at register() — the reconciler rebuilds
    # on failure, and the executor fails CLOSED if the role is missing (it
    # never falls back to the full akb_user_<uid>). Unscoped PATs need none.
    if vault_scope is not None:
        await get_role_sync().on_token_create(
            resolved_token_id,
            uuid.UUID(user_id),
            vault_scope,
        )

    return {
        "token": raw_token,
        "token_id": str(resolved_token_id),
        "user_id": user_id,
        "issued_at": issued_at.isoformat(),
        "name": name,
        "prefix": token_prefix,
        "scopes": token_scopes,
        "key_class": key_class,
        "vault_scope": vault_scope.to_db_json() if vault_scope else None,
        "expires_at": expires_at.isoformat() if expires_at else None,
        "note": "Save this token — it won't be shown again.",
    }


async def list_pats(user_id: str) -> list[dict]:
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, name, token_prefix, scopes, vault_scope, key_class, expires_at, last_used_at, created_at
            FROM tokens WHERE user_id = $1 ORDER BY created_at DESC
            """,
            uuid.UUID(user_id),
        )
        return [
            {
                "token_id": str(r["id"]),
                "name": r["name"],
                "prefix": r["token_prefix"],
                "scopes": list(r["scopes"]) if r["scopes"] else [],
                "vault_scope": (scope.to_db_json() if (scope := VaultScope.from_db_json(r["vault_scope"])) is not None else None),
                "key_class": r["key_class"] or "pat",
                "expires_at": r["expires_at"].isoformat() if r["expires_at"] else None,
                "last_used_at": r["last_used_at"].isoformat() if r["last_used_at"] else None,
                "created_at": r["created_at"].isoformat(),
            }
            for r in rows
        ]


async def revoke_pat(user_id: str, token_id: str) -> bool:
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with role_authority_transaction(conn):
            result = await conn.execute(
                "DELETE FROM tokens WHERE id = $1 AND user_id = $2",
                uuid.UUID(token_id),
                uuid.UUID(user_id),
            )
    deleted = "DELETE 1" in result
    if deleted:
        # PG-native RBAC: drop the narrow akb_token_<tid> role (a no-op for an
        # unscoped token, which never had one). Best-effort; the reconciler
        # also drops orphan token roles for expired/cascaded tokens.
        await get_role_sync().on_token_revoke(uuid.UUID(token_id))
    return deleted


# ── JWT revocation ──────────────────────────────────────────

# Canonical reasons recorded on the auth.sessions_revoked event. Keep
# stable — SIEM/audit subscribers filter on these.
REVOKE_REASON_SELF = "self"
REVOKE_REASON_ADMIN = "admin"
REVOKE_REASON_PASSWORD_CHANGE = "password_change"  # pragma: allowlist secret
REVOKE_REASON_PASSWORD_RESET = "password_reset"  # pragma: allowlist secret


async def _revoke_sessions_in_conn(
    conn,
    user_id: uuid.UUID,
    *,
    actor_id: str,
    reason: str,
) -> datetime:
    """Advance the local session generation and emit auth.sessions_revoked.

    Caller MUST be inside ``async with conn.transaction()`` so the cutoff
    and the audit event commit atomically with whatever wrapping write
    triggered the revoke (password change, reset, explicit revoke).
    """
    row = await conn.fetchrow(
        """
        UPDATE users
           SET session_generation = session_generation + 1,
               tokens_revoked_before = GREATEST(tokens_revoked_before, clock_timestamp()),
               updated_at = NOW()
         WHERE id = $1
     RETURNING tokens_revoked_before
        """,
        user_id,
    )
    if row is None:
        raise NotFoundError("User", str(user_id))
    await emit_event(
        conn,
        "auth.sessions_revoked",
        resource_uri=None,
        actor_id=actor_id,
        payload={
            "user_id": str(user_id),
            "reason": reason,
        },
    )
    return row["tokens_revoked_before"]


async def revoke_all_sessions(
    user_id: str,
    *,
    actor_id: str | None = None,
    reason: str = REVOKE_REASON_SELF,
) -> datetime:
    """Invalidate every JWT issued to ``user_id`` before the call.

    Returns the monotonic audit cutoff timestamp for compatibility. Tokens
    from any earlier generation (including claimless legacy sessions) are
    rejected. The caller's current JWT is invalidated too.

    PATs are intentionally NOT touched. Mixing them would surprise
    pipelines that store a PAT and never expect "I changed my password"
    to break the integration.
    """
    require_local_auth_enabled()
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            return await _revoke_sessions_in_conn(
                conn,
                uuid.UUID(user_id),
                actor_id=actor_id or user_id,
                reason=reason,
            )


# ── Route-selected credential resolution ────────────────────


def _reset_request_credential_context() -> None:
    """Clear token-store authority before a top-level route resolution."""
    from app.models.vault_scope import (
        current_key_class,
        current_request_jwt_claims,
        current_token_id,
        current_token_scopes,
        current_vault_scope,
    )

    current_vault_scope.set(None)
    current_token_id.set(None)
    current_key_class.set(None)
    current_token_scopes.set(None)
    current_request_jwt_claims.set(None)


def _bearer_token(authorization: str) -> str | None:
    if not authorization or not authorization.startswith("Bearer "):
        return None
    token = authorization[7:]
    return token if token else None


async def _resolve_pat_or_service(token: str) -> AuthenticatedUser | None:
    """Resolve only currently issued token-store credential classes."""
    user = await _resolve_pat(token)
    if user is not None and user.key_class in ISSUABLE_TOKEN_KEY_CLASSES:
        return user
    if user is not None:
        _reset_request_credential_context()
    return None


async def resolve_rest_user_authorization(
    authorization: str,
) -> AuthenticatedUser | None:
    """Resolve the REST capability without token-directed verifier dispatch."""
    return await _resolve_rest_authorization(authorization)


async def resolve_rest_credential_change_authorization(
    authorization: str,
) -> AuthenticatedUser | None:
    """Resolve the REST capability for the forced credential change alone.

    Identical to ``resolve_rest_user_authorization`` except that this is the
    one entry point exempt from the forced-credential-change refusal. A
    separate name rather than a flag is what makes the exemption narrow:
    the resolver every other route reaches cannot be asked to skip the
    refusal at all.
    """
    return await _resolve_rest_authorization(
        authorization,
        for_credential_change=True,
    )


async def _resolve_rest_authorization(
    authorization: str,
    *,
    for_credential_change: bool = False,
) -> AuthenticatedUser | None:
    _reset_request_credential_context()
    token = _bearer_token(authorization)
    if token is None:
        return None
    if token.startswith("akb_"):
        return await _resolve_pat_or_service(token)

    if settings.require_auth_mode() == "local":
        principal = verify_local_session_rs256_v2(token)
    else:
        principal = await _verify_sso_rest_bearer(token)
    if principal is None:
        return None
    return await project_verified_principal(
        principal,
        for_credential_change=for_credential_change,
    )


def _unverified_authorized_party(token: str) -> str | None:
    value = _unverified_claim(token, "azp")
    return value if isinstance(value, str) else None


def _unverified_claim(token: str, name: str):
    # Read the payload segment only. This peek selects which verifier runs, so
    # it must not depend on the signature segment: PyJWT >= 2.15 rejects a
    # malformed signature even with verify_signature=False, which would send a
    # tampered tool token to the REST verifier instead of the one it names.
    try:
        _header, payload, _signature = token.split(".")
        claims = json.loads(jwt.utils.base64url_decode(payload))
    except (TypeError, ValueError):
        return None
    return claims.get(name) if isinstance(claims, dict) else None


async def _verify_sso_rest_bearer(token: str) -> VerifiedPrincipal | None:
    """Select exactly one SSO profile for a REST bearer — never a fallback.

    The two profiles are disjoint by authorized party: the human profile pins
    ``azp`` to a human client, the service-authority profile to the single
    configured non-human client. The peek that selects between them is
    unverified and is never an authorization input — whichever profile it
    selects proves signature, issuer, and its own exact ``azp`` before
    returning a principal, so a lying ``azp`` only picks the profile that will
    refuse it. Exactly one profile is tried, and a refusal is final.
    """
    service_admin_client_id = settings.keycloak_service_admin_client_id_effective
    if service_admin_client_id and _unverified_authorized_party(token) == service_admin_client_id:
        return await verify_keycloak_service_authority_v1(token)
    return await verify_keycloak_access_v1(token, "api")


async def resolve_tool_control_authorization(authorization: str) -> AuthenticatedUser | None:
    """Choose a verifier by audience. A verifier refusal ends the request."""
    token = _bearer_token(authorization)
    if token is None:
        return None
    resource = settings.mcp_oauth_audience_effective
    if resource and not token.startswith("akb_"):
        audience = _unverified_claim(token, "aud")
        if audience == resource or (isinstance(audience, list) and resource in audience):
            return await resolve_mcp_authorization(authorization)
    return await resolve_rest_user_authorization(authorization)


async def resolve_mcp_authorization(authorization: str) -> AuthenticatedUser | None:
    """Resolve only token-store credentials or the MCP access-token profile."""
    _reset_request_credential_context()
    token = _bearer_token(authorization)
    if token is None:
        return None
    if token.startswith("akb_"):
        return await _resolve_pat_or_service(token)

    principal = await verify_keycloak_access_v1(token, "mcp")
    if principal is None:
        return None
    return await project_verified_principal(principal)


async def resolve_delegated_human_authorization(
    authorization: str,
) -> AuthenticatedUser | None:
    """Resolve a mode-selected human without clearing the primary service key."""
    token = _bearer_token(authorization)
    if token is None or token.startswith("akb_"):
        return None
    if settings.require_auth_mode() == "local":
        principal = verify_local_session_rs256_v2(token)
    else:
        principal = await verify_keycloak_access_v1(token, "api")
    if principal is None:
        return None
    return await project_verified_principal(principal)


async def resolve_akb_session_authorization(
    authorization: str,
) -> AuthenticatedUser | None:
    """Deprecated compatibility name for delegated human authorization."""
    return await resolve_delegated_human_authorization(authorization)


async def resolve_token(authorization: str) -> AuthenticatedUser | None:
    """Deprecated compatibility name for the REST authorization capability."""
    return await resolve_rest_user_authorization(authorization)


def local_session_generation_matches(
    claims: Mapping[str, Any], *, generation: int, revoked_epoch_ceil: int,
) -> bool:
    """Accept pre-migration sessions only until this account first revokes.

    A present generation is an exact integer, never bool/string/float. Its
    equality with the stored counter is authoritative even across clock skew.
    Migration 101's cutoff trigger also advances it for legacy revokers that
    only update tokens_revoked_before; deploy that fence before new issuers.
    """
    if "session_generation" not in claims:
        return generation == 0 and int(claims["iat"]) >= revoked_epoch_ceil
    claimed = claims["session_generation"]
    return type(claimed) is int and claimed >= 0 and claimed == generation


async def _project_local_session_principal(
    principal: VerifiedPrincipal,
    *,
    for_credential_change: bool = False,
) -> AuthenticatedUser | None:
    """Project a verified local session onto its active AKB account."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                """
                SELECT id, username, email, display_name, is_admin,
                       credential_change_required, session_generation,
                       CEIL(EXTRACT(EPOCH FROM tokens_revoked_before))::bigint
                           AS revoked_epoch_ceil
                  FROM users
                 WHERE id = $1 AND account_status = 'active' AND monitoring_access IS NULL
                   FOR SHARE
                """,
                uuid.UUID(principal.subject),
            )
            if not row:
                return None

            if not local_session_generation_matches(
                principal.claims,
                generation=row["session_generation"],
                revoked_epoch_ceil=row["revoked_epoch_ceil"],
            ):
                return None

            # A credential this account was handed, and has not replaced,
            # buys exactly one capability: replacing it. The refusal is
            # here rather than at each route because this is the only
            # place a local password becomes request authority, so a route
            # added later is covered without being told about it. It is a
            # raise, not a None, so the caller can be told what to do
            # instead of being told its credential is invalid.
            if row["credential_change_required"] and not for_credential_change:
                raise CredentialChangeRequiredError()

            return AuthenticatedUser(
                user_id=str(row["id"]),
                username=row["username"],
                email=row["email"],
                display_name=row["display_name"],
                is_admin=row["is_admin"],
                auth_method="jwt",
                local_session_generation=row["session_generation"],
                local_session_expires_at=float(principal.claims["exp"]),
            )


async def _resolve_akb_session_jwt(token: str) -> AuthenticatedUser | None:
    """Compatibility helper for callers that already extracted a local token."""
    principal = verify_local_session_rs256_v2(token)
    if principal is None:
        return None
    return await project_verified_principal(principal)


async def _resolve_pat(raw_token: str) -> AuthenticatedUser | None:
    token_hash = _hash_token(raw_token)
    pool = await get_pool()

    async with pool.acquire() as conn:
        # Atomic fetch+update: a concurrent revoke (DELETE) between
        # SELECT and UPDATE would have allowed the in-flight request
        # to authenticate successfully against a row that no longer
        # exists. Collapse to one UPDATE...RETURNING so the row is
        # either still valid (RETURNING produces a row) or already
        # gone/expired (0 rows → auth fails).
        row = await conn.fetchrow(
            """
            UPDATE tokens t
               SET last_used_at = NOW()
              FROM users u
             WHERE t.user_id = u.id
               AND t.token_hash = $1
               AND ($2::boolean OR t.key_class = 'service')
               AND (t.expires_at IS NULL OR t.expires_at > NOW())
               AND u.account_status = 'active' AND u.monitoring_access IS NULL
            RETURNING t.id AS token_id, t.user_id, t.scopes, t.vault_scope, t.key_class,
                      t.expires_at, u.username, u.email, u.display_name, u.is_admin,
                      u.account_kind
            """,
            token_hash,
            settings.pat_enabled,
        )
        if not row:
            return None

        # Option B: carry the PAT's vault scope (NULL column ⇒ None = unscoped)
        # AND its token id on the request-scoped ContextVars — check_vault_access
        # (surface 1) reads the scope, and the PG-native akb_sql executor
        # (surface 2) reads both to SET LOCAL ROLE akb_token_<tid> for a scoped
        # PAT. REST and MCP alike resolve through here.
        from app.models.vault_scope import (
            current_key_class,
            current_token_id,
            current_token_scopes,
            current_vault_scope,
        )

        scope = VaultScope.from_db_json(row["vault_scope"])
        token_id = str(row["token_id"])
        key_class = row["key_class"] or "pat"
        token_scopes = scopes_from_db(row["scopes"])
        current_vault_scope.set(scope)
        current_token_id.set(token_id)
        current_key_class.set(key_class)
        current_token_scopes.set(token_scopes)

        return AuthenticatedUser(
            user_id=str(row["user_id"]),
            username=row["username"],
            email=row["email"],
            display_name=row["display_name"],
            is_admin=row["is_admin"],
            auth_method="pat",
            account_kind=row["account_kind"],
            vault_scope=scope,
            token_id=token_id,
            key_class=key_class,
            token_scopes=token_scopes,
        )
