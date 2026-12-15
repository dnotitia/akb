"""AKB runtime configuration.

Single source: two YAML files merged at import time.

Lookup order (first hit wins):
  1. ./config/app.yaml + ./config/secret.yaml   (CWD-relative; local dev)
  2. /etc/akb/app.yaml + /etc/akb/secret.yaml   (containerised deploys)

The split exists so that `app.yaml` is safe to commit/share (no
secrets) and `secret.yaml` stays out of source control. Both files
are flat YAML mappings using the same keys as the Settings model
below. No environment variable sets a key, with a few deliberate
exceptions: deployment-layer knobs that k8s operators and the
akb-platform control plane set per deployment without re-rendering
config files. Each overrides its key and is read, and validated,
where it is used:

  - AKB_PG_POOL_MIN_SIZE / AKB_PG_POOL_MAX_SIZE: `pg_pool_min_size` /
    `pg_pool_max_size` (app/db/postgres.py)
  - AKB_STATS_PORT: `stats.port` (app/stats/listener.py)
  - AKB_TOKENIZER_PROCESSES: `tokenizer_processes`
    (app/services/lifecycle.py)
  - AKB_EVENT_TAIL_MAX_STREAMS: `event_tail_max_streams`
    (app/services/event_tail_service.py)
  - AKB_EVENT_TAIL_MAX_STREAMS_PER_USER: `event_tail_max_streams_per_user`
    (app/services/event_tail_service.py)
  - AKB_EVENT_TAIL_DB_CONCURRENCY: `event_tail_db_concurrency`
    (app/services/event_tail_service.py)
  - AKB_VAULT_HEALTH_CACHE_TTL_SECS: `vault_health_cache_ttl_secs`
    (app/services/health.py; read once, when the module is imported)
"""

import ipaddress
import re
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Literal, cast
from urllib.parse import quote, urlsplit

import yaml
from pydantic import (
    AnyHttpUrl,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    field_validator,
    model_validator,
)

from app.services.sparse_shapes import SparseShape, SparseShapeDecision, SparseShapeSetting

# Code-owned hard floor for the external-git runner's git version.
# `http.curloptResolve` — the DNS-pin the hermetic runner depends on — is
# documented from git 2.37, so a git below this cannot enforce the pin. Operators
# may raise `external_git_min_git_version` to demand newer, but never lower it
# past this tuple; both config validation and the startup capability check floor
# against it. Kept here (not in the capability module) so `config` stays the
# single source of truth and there is no import cycle.
EXTERNAL_GIT_MIN_GIT_VERSION_FLOOR: tuple[int, int] = (2, 37)


def parse_git_version(text: str) -> tuple[int, int, int] | None:
    """Extract ``(major, minor, patch)`` from a dotted version string, or None if
    no leading ``N.N[.N]`` can be found. Tolerates a ``git version `` prefix and a
    trailing platform suffix (e.g. ``2.39.3 (Apple Git-145)``). Missing patch is 0.
    """
    import re

    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)


NATIVE_REVISION_M1_MEASUREMENT_DATABASE_NAME = "akb_revision_m1_measurement"

# Upper bound of `vault_health_cache_ttl_secs`. Shared with the
# AKB_VAULT_HEALTH_CACHE_TTL_SECS override in app/services/health.py so the
# YAML key and the environment variable enforce one range.
VAULT_HEALTH_CACHE_TTL_MAX_SECS = 3600.0

_DNS1123_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
_NATIVE_RUNTIME_IMAGE_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
# One DNS label of an authoritative email domain: lowercase ASCII
# alphanumerics with interior hyphens only. Checked after IDNA encoding,
# so this never sees non-ASCII input.
_AUTHORITY_DOMAIN_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")

AuthMode = Literal["local", "sso"]


class AuthModeConfigurationError(RuntimeError):
    """Safe-to-log failure at the canonical human-auth mode boundary."""


def _auth_config_bool(
    values: Mapping[str, object],
    name: str,
    *,
    default: bool,
) -> bool:
    if name not in values:
        return default
    value = values[name]
    if type(value) is not bool:
        raise AuthModeConfigurationError(f"{name} must be a YAML boolean (true or false)")
    return cast(bool, value)


def _resolve_auth_mode_config(
    values: Mapping[str, object],
    *,
    require_mode: bool,
) -> dict[str, object]:
    """Validate the canonical mode and the authority settings it depends on."""
    resolved = dict(values)
    if "auth_mode" not in values or values["auth_mode"] in (None, ""):
        if not require_mode:
            return resolved
        raise AuthModeConfigurationError(
            "auth_mode is required in runtime YAML and must be explicitly set to "
            "'local' or 'sso'; startup does not infer a mode."
        )

    raw_mode = values["auth_mode"]
    if raw_mode not in ("local", "sso"):
        raise AuthModeConfigurationError("auth_mode must be 'local' or 'sso'; no other or hybrid mode is supported")
    mode = cast(AuthMode, raw_mode)

    keycloak_enabled = _auth_config_bool(values, "keycloak_enabled", default=False)
    mcp_oauth_enabled = _auth_config_bool(values, "mcp_oauth_enabled", default=False)
    if mode == "sso" and not keycloak_enabled:
        raise AuthModeConfigurationError(
            "auth_mode=sso contradicts keycloak_enabled=false; auth_mode=sso "
            "requires keycloak_enabled=true and a configured OIDC authority"
        )
    if mode == "local" and keycloak_enabled and not mcp_oauth_enabled:
        raise AuthModeConfigurationError(
            "auth_mode=local contradicts keycloak_enabled=true without an explicit "
            "non-human use; local mode with a Keycloak authority requires "
            "mcp_oauth_enabled=true"
        )
    if mcp_oauth_enabled and not keycloak_enabled:
        raise AuthModeConfigurationError(
            "mcp_oauth_enabled=true contradicts keycloak_enabled=false; the MCP OAuth "
            "resource server requires a configured Keycloak authority"
        )
    resolved["auth_mode"] = mode
    return resolved


def _reject_renamed_hmac_input(values: Mapping[str, object]) -> None:
    """Refuse the retired HMAC key with the one safe migration step.

    Since 0.15.0 the non-session HMAC material is `system_hmac_secret`;
    `jwt_secret` was only its fallback, used when `system_hmac_secret` was
    empty, and is no longer read. Unknown keys fail anyway, but this one gets
    its own message because the obvious repairs can silently change the key
    that signed existing public links and event cursors: generating a fresh
    secret, or copying `jwt_secret` over a `system_hmac_secret` that was
    already in effect. The step therefore depends on which value was in
    effect. No value enters the message.
    """
    if "jwt_secret" not in values:
        return
    canonical = values.get("system_hmac_secret")
    if isinstance(canonical, str) and canonical:
        raise RuntimeError(
            "jwt_secret is no longer read: remove it and keep system_hmac_secret "
            "as it is. system_hmac_secret was already the secret in effect; "
            "replacing it invalidates public links and event cursors."
        )
    raise RuntimeError(
        "jwt_secret is no longer read: move its value unchanged to "
        "system_hmac_secret and remove jwt_secret. A new value invalidates "
        "public links and event cursors signed with the old one."
    )


def _normalize_authority_domain(value: object) -> str:
    """Normalize one authoritative email domain, or raise.

    Lowercase, one trailing dot stripped, exact-match only: no wildcards, no
    subdomain inheritance (``example.com`` never covers ``sub.example.com``).
    A rejecting caller reports the alias; the raw value never reaches an
    error message (it is operator config, but value-less codes are the
    house rule for identity-adjacent inputs).

    Length is enforced AFTER IDNA encoding: punycode expansion can push an
    ASCII-short name past the 253-octet DNS limit, and only the wire form
    is what the limit constrains.
    """
    if not isinstance(value, str):
        raise AuthModeConfigurationError(
            "keycloak_authoritative_email_domains_by_provider domains must be strings"
        )
    cleaned = value.strip().lower()
    if cleaned.endswith("."):
        cleaned = cleaned[:-1]
    if not cleaned or ".." in cleaned:
        raise AuthModeConfigurationError(
            "keycloak_authoritative_email_domains_by_provider holds an invalid email domain"
        )
    try:
        ascii_domain = cleaned.encode("idna").decode("ascii")
    except (UnicodeError, ValueError):
        raise AuthModeConfigurationError(
            "keycloak_authoritative_email_domains_by_provider holds an invalid email domain"
        ) from None
    labels = ascii_domain.split(".")
    if (
        len(ascii_domain) > 253
        or len(labels) < 2
        or any(
            not 1 <= len(label) <= 63 or _AUTHORITY_DOMAIN_LABEL_RE.fullmatch(label) is None
            for label in labels
        )
    ):
        raise AuthModeConfigurationError(
            "keycloak_authoritative_email_domains_by_provider holds an invalid email domain"
        )
    return ascii_domain


def _normalize_authoritative_email_domains(value: object) -> dict[str, list[str]]:
    """Validate the alias-keyed authoritative-domain map into canonical form.

    The map is validated here — in the canonical loader — so the same value
    fails identically whether it arrives from YAML or a directly constructed
    ``Settings``. Alias validation reuses the provider contract
    (``validate_alias`` + the reserved ``local`` alias); a bad alias, a
    non-list domain set, or a bad domain fails the load fail-closed.
    """
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise AuthModeConfigurationError(
            "keycloak_authoritative_email_domains_by_provider must be a mapping of provider alias to domain list"
        )
    # Local imports keep the module graph acyclic: providers must not import
    # config, and config needs only the alias contract, not Keycloak I/O.
    from app.sso import local_realm
    from app.sso.providers.keycloak_oidc import ProviderDefinitionError, validate_alias

    normalized: dict[str, list[str]] = {}
    for raw_alias, raw_domains in value.items():
        if not isinstance(raw_alias, str):
            raise AuthModeConfigurationError(
                "keycloak_authoritative_email_domains_by_provider keys must be provider aliases"
            )
        # Alias keys are case-sensitive and lowercase-only, exactly like the
        # provider contract: Keycloak aliases are exact strings and the
        # browser flow compares them with equality. An uppercase key would
        # silently never match a login, so reject rather than fold.
        try:
            alias = validate_alias(raw_alias)
        except ProviderDefinitionError:
            raise AuthModeConfigurationError(
                "keycloak_authoritative_email_domains_by_provider holds an invalid provider alias"
            ) from None
        if local_realm.is_local_alias(alias):
            raise AuthModeConfigurationError(
                "keycloak_authoritative_email_domains_by_provider must not name the local realm; "
                "it brokers nowhere and its logins never adopt"
            )
        if not isinstance(raw_domains, list) or not raw_domains:
            raise AuthModeConfigurationError(
                f"keycloak_authoritative_email_domains_by_provider[{alias}] must be a non-empty domain list"
            )
        seen: set[str] = set()
        domains: list[str] = []
        for entry in raw_domains:
            domain = _normalize_authority_domain(entry)
            if domain not in seen:
                seen.add(domain)
                domains.append(domain)
        normalized[alias] = domains
    return normalized


def is_dns1123_namespace(value: str) -> bool:
    """Return whether ``value`` is a DNS-1123 subdomain."""
    if not value or len(value) > 253:
        return False
    labels = value.split(".")
    return all(1 <= len(label) <= 63 and _DNS1123_LABEL_RE.fullmatch(label) is not None for label in labels)


class AuditSettings(BaseModel):
    """Compliance-grade audit log — **producer-only**. AKB emits an
    append-only, hash-chained JSON-lines audit stream and (optionally)
    hands the daily rolled file off to a WORM bucket; the operator's SIEM
    owns storage / query / retention under its own regime. Full rationale
    and the rejected alternatives are in `backend/CHANGELOG.md` 0.8.1.

    Its own nested section (`audit:` in app.yaml) so the surface can grow —
    redaction rules, per-action levels, signing keys, syslog/webhook sinks —
    without scattering `audit_*` keys across the flat top level.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    # Local append target. In k8s mount a PVC here — a pod-local emptyDir
    # loses un-uploaded lines on restart.
    log_dir: str = "/data/audit"
    # Log read/query tool calls too (K8s "Metadata" level — no bodies).
    # State-changing calls are ALWAYS logged regardless of this flag. Set
    # false to cut volume on read-heavy deployments.
    log_reads: bool = True
    # S3 bucket for the daily handoff. Blank → file-only (the SIEM tails
    # the file; nothing is uploaded or pruned). Provision the bucket with
    # Object Lock for true WORM — AKB never creates it (lock mode can only
    # be set at bucket creation).
    bucket: str = ""
    # Dedicated audit-storage credentials. Blank fields fall back to the
    # system S3 connection (`s3_endpoint_url` / `s3_access_key` / …) —
    # convenient for small deploys, but for real segregation of duties
    # point these at a SEPARATE audit account. Give the app a *write-only*
    # credential (PutObject, no Delete) on an Object-Lock bucket: AKB never
    # deletes bucket objects (only the local handoff buffer is pruned), so
    # a compromise of the app's primary S3 key cannot rewrite or erase the
    # audit trail.
    endpoint_url: str = ""
    access_key: str = ""
    secret_key: str = ""
    region: str = ""
    # Uploader tick cadence (seconds). A completed file (older than today)
    # uploads on the next tick; the local copy is pruned
    # `local_retention_days` after its date, but only once a bucket upload
    # is confirmed — a bucket outage accumulates files locally instead of
    # losing audit.
    upload_interval_secs: int = 3600
    local_retention_days: int = 2


class TempoRetentionPeriod(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ended_at: AwareDatetime
    hours: float = Field(gt=0, allow_inf_nan=False)


class McpMonitoringSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    export_traces: bool = False
    tempo_query_url: str = ""
    tempo_retention_hours: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    tempo_retention_history: list[TempoRetentionPeriod] = Field(default_factory=list)
    retention_days: int = Field(default=30, ge=1, le=365)

    @model_validator(mode="after")
    def ordered_retention_history(self):
        ends = [period.ended_at for period in self.tempo_retention_history]
        if ends != sorted(set(ends)):
            raise ValueError("Tempo retention periods must have strictly increasing end times")
        return self


class ToolUsageSettings(BaseModel):
    """MCP tool-usage tracking — **analytics**, deliberately not the audit
    stream and not the `events` outbox.

    The three sinks sit at different altitudes and must not be unified:
    `events` carries domain verbs on successful writes for Redis fanout and
    is *deleted once delivered*; `audit` is a tamper-evident append-only
    ledger for a SIEM and cannot be grouped; this one answers "which tool is
    actually used, by whom, in what order, and how often does it fail".

    Coupling it to `audit` would be a repeat of the `akb_grep(replace=)`
    defect fixed in 0.9.x: `audit.log_reads=false` silently dropped a
    read-classified tool, and read calls are most of the usage signal.

    Full rationale, schema and rejected alternatives:
    `docs/design/proposal/2026-07-28-mcp-tool-usage-tracking/README.md`.
    """

    model_config = ConfigDict(extra="forbid")

    # Every numeric below is bounded: an unvalidated 0 or negative turns into a
    # hot maintenance loop, a flusher that never drains, or a purge cutoff in
    # the future that deletes live data.
    enabled: bool = False
    # Raw per-call rows are pruned this many days after they are folded into
    # `tool_usage_daily` (which is kept indefinitely — ~86 rows/day). Purge
    # additionally requires the row to carry its fold stamp
    # (`rolled_at IS NOT NULL`), so an un-aggregated row survives however old
    # it is.
    raw_retention_days: int = Field(default=30, ge=1, le=3650)
    # Bounded in-memory hand-off. `record()` runs on the single event loop,
    # so it may only append; a flusher task does the batched INSERT. On
    # overflow the OLDEST entries are evicted and counted — never silently.
    queue_max: int = Field(default=10_000, ge=1, le=1_000_000)
    flush_interval_secs: int = Field(default=5, ge=1, le=3600)
    flush_batch: int = Field(default=500, ge=1, le=10_000)
    # Rollup/purge cadence. Runs independently of `enabled` so that turning
    # tracking off still drains and prunes what was already collected (the
    # `events` outbox couples publish and purge and grows forever when its
    # transport is unconfigured — do not repeat that).
    rollup_interval_secs: int = Field(default=3600, ge=60, le=86_400)
    # Rows claimed/deleted per maintenance statement. Bounded so catching up
    # after an outage happens in steady chunks instead of one transaction big
    # enough to hit the statement timeout and spike WAL/bloat; a non-zero
    # result keeps the runner looping, so a backlog still drains promptly.
    maintenance_batch: int = Field(default=5_000, ge=1, le=100_000)
    # Hard ceiling on the shutdown drain + worker stop, so this fits inside the
    # container's termination grace (30s on k8s, 15s under the all-in-one
    # supervisor) instead of the 120s a `BackfillRunner` stop may otherwise
    # wait. Whatever is still queued when it expires is reported, not silent.
    shutdown_deadline_secs: float = Field(default=8.0, ge=0.5, le=60.0)


class StatsSettings(BaseModel):
    """Tenant `/stats` snapshot — a **separate listener**, not part of the API.

    The control plane needs coarse per-tenant inventory (storage, corpus,
    yesterday's call volume) without being able to reach any tenant data. That
    separation is enforced at L3/L4 by a NetworkPolicy, which selects on port —
    so this surface cannot share the API port, and it carries no authentication
    of its own: reachability *is* the authorization, and the port stays closed
    unless an operator opens it.

    Off by default. Leave ``port`` unset and no socket is ever bound, no
    sampler runs, and nothing about the process changes.

    Deliberately NOT a metrics endpoint: no ``prometheus_client``, no
    exposition format, no registry. Plain JSON, computed on a timer and served
    from cache, so a scrape storm on this port cannot turn into DB load.
    """

    model_config = ConfigDict(extra="forbid")

    # None = the listener is not composed at all (default). The
    # AKB_STATS_PORT environment variable overrides this; see
    # `app/stats/listener.py` for why that exception exists.
    port: int | None = Field(default=None, ge=1, le=65535)
    # Bind address for the stats socket. The default binds all interfaces
    # because the only intended caller is another pod, and the pod's own
    # NetworkPolicy — not a bind address — is what makes that safe.
    host: str = "0.0.0.0"
    # Sampler cadence. Requests are served from the last completed sample and
    # never trigger a recomputation, so this is the only thing that decides how
    # much DB work the surface costs. A consumer should poll at half this or
    # faster; polling at the same period drops a snapshot whenever the two
    # phases drift apart, and reading the cache costs nothing.
    sampler_interval_secs: int = Field(default=300, ge=30, le=3600)
    # How long after a UTC day closes before its activity window is finalized.
    # Writes that were in flight across midnight still need to land in
    # `tool_calls`; folding the day the instant it closes would undercount them.
    activity_grace_minutes: int = Field(default=5, ge=0, le=720)


class VaultSkillSettings(BaseModel):
    """Auto-injection of the vault-skill into MCP tool responses."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    # Injected body ceiling. The seed template is ~2KB; anything past this is
    # clipped with truncated=true and a pointer to akb_help — response size,
    # not a search index, so a hard clip is honest.
    body_max_bytes: int = Field(default=16384, ge=1024, le=1_048_576)
    # Per-vault version/body cache TTL. Post-commit write-through invalidation
    # (document update + vault delete) covers the single-replica API
    # completely; this TTL is purely the safety net for future replicas, which
    # would not see each other's invalidations.
    cache_ttl_secs: int = Field(default=60, ge=1, le=3600)
    # Bound on the (session, vault) tracking map. Eviction's only cost is one
    # harmless re-injection.
    session_map_max: int = Field(default=10_000, ge=1, le=1_000_000)
    # Bound on the per-vault version/body cache. The TTL governs freshness and
    # evicts nothing, so without this the map grows with the number of distinct
    # vault names ever touched. Eviction's only cost is one re-fetch.
    vault_cache_max: int = Field(default=4096, ge=1, le=1_000_000)
    # Ceiling on ONE cache-miss fetch (several DB round trips plus a git read)
    # before injection gives up for this call. A stalled lookup must not hold
    # a tool response hostage; the caller's own result is already computed.
    fetch_timeout_secs: float = Field(default=3.0, gt=0, le=60)


class ExternalGitHostRule(BaseModel):
    """One internal-exception entry for the external-git host allowlist.

    The default host policy for a mirror remote is fail-closed: every resolved
    A/AAAA address must be globally-routable unicast. A rule here is the ONLY
    way to reach a non-global address, and it is a *full pin*, never a host-only
    bypass:

    - ``host``  — the canonical (IDNA/ASCII, lowercased) hostname this rule
      applies to, matched exactly against the parsed URL host. Use ASCII hosts
      (internal names always are).
    - ``cidrs`` — every resolved IP for ``host`` MUST fall inside one of these
      networks. A host-only match never exempts the global-unicast check; the
      CIDR set *is* the constraint. Required (an empty set would allow nothing
      and is a foot-gun).
    - ``ports`` — EVERY port this host may be reached on, enumerated explicitly.
      Unlike a public host (which is implicitly reachable on the scheme's
      standard port), an internal-exception host has NO implicit port — the
      scheme's standard port is NOT auto-allowed. List ``443`` (or
      ``80``) explicitly if the internal host is reached there. At least one port
      is required (an empty set would allow no connection and is a foot-gun).
    """

    model_config = ConfigDict(extra="forbid")

    host: str
    cidrs: list[str] = Field(default_factory=list)
    ports: list[int] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_rule(self) -> "ExternalGitHostRule":
        host = self.host.strip().lower()
        if not host:
            raise ValueError("external_git host allowlist rule: host must not be empty")
        self.host = host

        if not self.cidrs:
            raise ValueError(
                f"external_git host allowlist rule '{host}': at least one CIDR is "
                "required (a host-only allow is never permitted)"
            )
        for cidr in self.cidrs:
            try:
                ipaddress.ip_network(cidr, strict=False)
            except ValueError as e:
                raise ValueError(f"external_git host allowlist rule '{host}': invalid CIDR '{cidr}': {e}") from e
        if not self.ports:
            raise ValueError(
                f"external_git host allowlist rule '{host}': at least one port is "
                "required (the scheme's standard port is not auto-allowed for an "
                "internal-exception host)"
            )
        for port in self.ports:
            if isinstance(port, bool) or not (1 <= port <= 65535):
                raise ValueError(f"external_git host allowlist rule '{host}': port {port!r} is out of range 1..65535")
        return self


class Settings(BaseModel):
    # Protected installation-owned JSON; never registered through HTTP.
    sso_management_targets_file: str = ""
    sso_prepared_target_id: str = ""

    notifications_enabled: bool = True
    notification_retention_days: int = Field(default=90, ge=1, le=3650)
    # Forbid unknown keys so a typo in app.yaml / secret.yaml fails loudly
    # instead of being silently dropped (pydantic default is 'ignore').
    # Never include the merged config input in validation errors: it can contain
    # secrets loaded from secret.yaml.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    @model_validator(mode="before")
    @classmethod
    def resolve_explicit_auth_mode(cls, values: object) -> object:
        # Direct Settings() construction remains available to isolated unit
        # tests. Whenever a canonical mode is supplied, it is validated here.
        if isinstance(values, Mapping) and "auth_mode" in values:
            return _resolve_auth_mode_config(values, require_mode=False)
        return values

    # Database
    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "akb"
    db_user: str = "akb"
    db_password: str = ""

    # Main asyncpg pool sizing (app/db/postgres.py). max_size was hardcoded
    # at 20 until 0.9.x; 30 keeps a conservative default — a vanilla PG's
    # max_connections is 100 and the pgvector driver holds its own pool of
    # up to 8 — while giving concurrent write bursts more headroom. The
    # AKB_PG_POOL_MIN_SIZE / AKB_PG_POOL_MAX_SIZE env vars take precedence
    # over these keys (deliberate env exceptions, all listed in the module
    # docstring).
    pg_pool_min_size: int = 2
    pg_pool_max_size: int = 30
    # /readyz fails on a saturated main pool (every connection it may open is
    # open and lent out) only once every probe has found it saturated for this
    # many seconds AND no acquire has completed within them: the pool is
    # wedged, a leak or a stall. A saturated pool whose connections keep
    # changing hands is busy and stays ready. A client burst saturates every
    # replica's pool at the same moment, so failing on saturation alone would
    # take every replica out of the Service at once while the database is fine.
    # Also the window in which recent acquires vouch for the database when the
    # server refuses the probe's own connection at max_connections. 0 fails
    # readiness at the first saturated probe; it is not recommended.
    readyz_pool_saturation_grace_secs: float = Field(default=30.0, ge=0.0)

    # Runtime safety budgets. Kiwi keeps a large model resident in every child,
    # so an implicit CPU-count-sized pool can exhaust a 4 GiB pod as workers
    # warm up. Keep the production-safe default explicit and bounded.
    tokenizer_processes: int = Field(default=2, ge=1, le=4)
    # All background workers share this one absolute shutdown budget. Kubernetes
    # grants 45 seconds in the base manifest, leaving ten seconds for storage
    # clients, audit draining, and interpreter teardown after workers quiesce.
    worker_shutdown_timeout_secs: float = Field(default=35.0, gt=0.0, le=300.0)

    # `akb_sql` / REST SQL: rows are coerced to JSON dicts on the single event
    # loop. A huge SELECT (`SELECT * FROM generate_series(1, 2e6)`) coerced in
    # one pass blocks the loop for seconds → /livez probe timeout → 503. We
    # coerce in batches of this size, yielding to the loop between batches, so
    # the result is NOT truncated (akb_sql is arbitrary SQL — callers bound
    # their own results with LIMIT) but the loop stays responsive.
    akb_sql_coerce_batch: int = 2000

    # Git storage root (bare repos live here)
    git_storage_path: str = "/data/vaults"

    # Stable document revision selector. New installations default to Native.
    # Existing omitted-selector configs must be pinned with preserve-revision-config
    # before upgrade; never infer authority from a database. The two
    # legacy values remain accepted for receipt compatibility; they are not
    # rendered by new deployment surfaces.
    document_revision_backend: Literal["bare_git", "postgres_native", "bare_git_current", "native_ledger_m1"] = (
        "postgres_native"
    )
    # Positive new-database Native authority bootstrap identity. These values
    # are deliberately YAML-only and are required only by postgres_native.
    document_revision_tenant_id: str = ""
    document_revision_namespace: str = ""
    document_revision_database_id: uuid.UUID | None = None
    document_revision_runtime_image_digest: str = ""
    native_revision_m1_measurement_only: bool = False
    # W4's public File measurement is an opt-in, dedicated-database-only
    # comparison.  ``s3_current`` leaves the normal File service completely
    # unchanged; the two CAS choices have no fallback and never dual-write.
    native_revision_m1_file_driver: Literal["s3_current", "fscas", "s3cas"] = "s3_current"
    native_revision_m1_file_fscas_root: str = ""
    native_revision_m1_file_transfer_max_bytes: int = Field(default=16 * 1024 * 1024, ge=1, le=128 * 1024 * 1024)

    # Ceiling on one capability upload. The bytes stream straight through to
    # the object store, so this bounds the transfer rather than any buffer —
    # the default clears the largest File AKB is known to hold. The reverse
    # proxy in front of this service has its own body limit and will reject an
    # oversized upload earlier and more cheaply; this is the backstop for when
    # it does not.
    file_upload_max_bytes: int = Field(default=5 * 1024 * 1024 * 1024, ge=1)

    # Shared secret between this service and the byte gateway that fronts file
    # downloads. Blank disables the internal authorization route entirely —
    # it answers 404, exactly as if it did not exist — so a deployment without
    # a gateway never exposes it. The route is already unreachable from
    # outside because no ingress maps its prefix; this is the second lock, and
    # a mismatch fails every download loudly rather than leaking quietly.
    file_gateway_key: str = ""
    # How long the gateway has to start fetching. The object store checks the
    # signature once, when the request begins, so this bounds the hop between
    # this service and the gateway — not the transfer, which may run for
    # minutes afterwards.
    file_gateway_presign_ttl: int = Field(default=60, ge=5, le=3600)

    # External-git mirror — network timeouts (seconds) for the poller's
    # three remote-aware git ops. A hanging TCP session otherwise stalls
    # the entire poller task forever since asyncio.to_thread can't cancel
    # running threads.
    external_git_lsremote_timeout: int = 30
    external_git_fetch_timeout: int = 300
    external_git_clone_timeout: int = 900
    # How long a claimed vault stays "in flight" before peer workers can
    # re-claim. Has to exceed the longest realistic initial bootstrap.
    external_git_claim_lookahead_secs: int = 3600

    # ── External-git transport hardening ──────────────────────────────
    # Master kill-switch for the mirror feature. When False the poller must not
    # start, no mirror clone/fetch/ls-remote runs, and create-time validation
    # rejects an external_git block. OSS defaults on; a managed deployment that
    # doesn't expose mirroring sets this False.
    external_git_enabled: bool = True
    # Scheme policy — the SINGLE source of truth. https is always allowed; http
    # is permitted only when this is True (plaintext transport is a downgrade,
    # so it is opt-in). There is deliberately no second "allowed
    # schemes" list that could drift out of sync with this flag.
    external_git_allow_http: bool = False
    # Internal-exception allowlist. Empty (default) = fail-closed: every
    # resolved mirror IP must be globally-routable unicast. Each entry is a full
    # (host, CIDR set, ports) pin — see ExternalGitHostRule above.
    external_git_host_allowlist: list[ExternalGitHostRule] = Field(default_factory=list)
    # Names that are always cluster-internal and denied regardless of the IP
    # they resolve to (a public-looking CIDR behind one of these suffixes is
    # still refused). `localhost` is always denied in addition to these.
    external_git_cluster_dns_suffixes: list[str] = Field(
        default_factory=lambda: [".svc", ".svc.cluster.local", ".cluster.local"]
    )
    # Operator-supplied pod/service CIDRs (e.g. the cluster pod network and the
    # service ClusterIP range). Any resolved address inside one of these is
    # refused BEFORE the host allowlist is consulted, so a pod/service network
    # can never be admitted by an allowlist rule by accident. Empty by
    # default; a managed deployment sets its cluster's ranges here.
    external_git_deny_cidrs: list[str] = Field(default_factory=list)
    # Hard lifetime (seconds) for a single host resolution. getaddrinfo has no
    # per-call timeout and is not cancellable, so the resolver runs in a
    # throwaway worker that is ABANDONED on timeout — the caller never blocks
    # past this deadline.
    external_git_resolver_timeout: float = 5.0
    # Upper bound on concurrent host resolutions (a disposable-resolver pool /
    # back-pressure knob consumed by the poller-side caller in a later stage).
    external_git_max_concurrent_resolutions: int = 4
    # Per-file byte ceiling for a mirrored blob. `git cat-file -s` is checked
    # before materializing; oversize files are skipped deterministically.
    external_git_blob_max_bytes: int = 10 * 1024 * 1024
    # Poll-interval bounds (seconds). The minimum is a code-owned security floor
    # — an operator may RAISE it but validation never allows a value below 60 (a
    # tight loop against an upstream is abuse). The maximum bounds absurd values.
    external_git_poll_interval_min: int = 60
    external_git_poll_interval_max: int = 86400
    # Minimum git version the hermetic mirror runner requires. This is a
    # CODE-OWNED security floor, not a normal tunable: the DNS-pin relies on
    # git's `http.curloptResolve` (documented since git 2.37), so a
    # deployment whose git predates that would silently lose the pin. An operator
    # may RAISE this to demand a newer git, but validation refuses any value BELOW
    # the hard floor 2.37 — the value is floored again at the check site, so it can
    # never be lowered past 2.37. The `external_git_capability` startup check
    # parses the real `git --version` and fast-fails the boot below this.
    external_git_min_git_version: str = "2.37"

    # Embedding — optional since 0.6.2. Unset (empty string) disables the
    # dense leg: `embed_worker` skips the upstream call, every chunk lands
    # in vector_index with `dense IS NULL`, and `hybrid_search` serves
    # results from the BM25 leg alone. Set to an OpenAI-compatible
    # `/v1/embeddings` endpoint to enable hybrid retrieval.
    embed_base_url: str = "http://localhost:8080/v1"
    embed_model: str = "text-embedding-3-small"
    embed_api_key: str = ""
    # Default matches OpenAI text-embedding-3-small. Production deployments
    # using larger models (Qwen3-embed-8b = 4096) override in app.yaml.
    embed_dimensions: int = 1536

    # Model API governance. Standalone deployments retain direct-provider
    # behavior by default. Managed platform deployments opt into the hard
    # profile and declare the exact gateway base URL that every active model
    # route must use; startup rejects a direct-provider escape.
    model_api_governance_mode: Literal["external_metering", "platform_hard"] = "external_metering"
    platform_gateway_base_url: str = ""
    platform_gateway_token_file: str = ""

    # LLM — optional. Only consumed by metadata_worker (auto-tagging
    # external_git imports). When unset, metadata_worker stays disabled
    # and core CRUD/search keeps working.
    llm_base_url: str = ""
    llm_model: str = ""
    llm_api_key: str = ""

    # Reranker — cross-encoder re-scoring of hybrid top-N candidates.
    rerank_enabled: bool = False
    rerank_provider: str = "cohere"
    rerank_model: str = "cohere/rerank-v3.5"
    rerank_base_url: str = ""  # blank → falls back to llm_base_url
    rerank_api_key: str = ""  # blank → falls back to llm_api_key
    rerank_prefetch: int = 30
    # RRF k used when fusing the first-stage hybrid rank with cross-encoder
    # rerank rank. 60 is the common RRF default; lower values make top ranks
    # sharper, higher values flatten the contribution curve.
    rerank_fusion_k: int = Field(default=60, ge=1)
    rerank_timeout_seconds: float = 3.0
    # First-stage unique source pool before final `limit` is applied. 0 keeps
    # the legacy behavior (prefetch only when rerank is enabled). Raising this
    # lets rerank-off searches dedup over a wider dense+BM25 candidate set.
    search_prefetch: int = Field(default=0, ge=0)
    # Shared pgvector retrieval budget (pool wait, both legs and payload read).
    # Query embedding, schema initialization and canonical hydration are outside
    # this driver-level budget. Other vector drivers retain their own timeouts.
    search_retrieval_timeout_secs: float = Field(default=30.0, gt=0, le=30)

    @model_validator(mode="after")
    def validate_model_api_governance(self) -> "Settings":
        if self.publication_view_grant_session_secs < self.publication_view_grant_ttl_secs:
            raise ValueError("publication_view_grant_session_secs must be >= publication_view_grant_ttl_secs")
        if self.document_revision_backend == "postgres_native":
            # Since Native became the new-install default, these four messages
            # are what an installation that predates the change sees on its
            # first start — the fail-closed refusal is correct, but the missing
            # field alone does not say which of the two remedies applies. An
            # unset selector means the default landed on a config written before
            # it; an explicit one means the identity was never prepared.
            if "document_revision_backend" not in self.model_fields_set:
                remedy = (
                    "document_revision_backend is unset, so it took the "
                    "postgres_native default; run `python -m app.cli "
                    "preserve-revision-config` to pin an existing installation "
                    "to the backend it already uses"
                )
            else:
                remedy = (
                    "these fields are generated by `python -m app.cli "
                    "prepare-native-config`; copying app.yaml.example is not an "
                    "installation"
                )
            native_hint = f" — {remedy}. See docs/operations/native-installation.md."
            if not self.document_revision_tenant_id.strip():
                raise ValueError("postgres_native requires document_revision_tenant_id" + native_hint)
            self.document_revision_tenant_id = self.document_revision_tenant_id.strip()
            if not is_dns1123_namespace(self.document_revision_namespace):
                raise ValueError(
                    "postgres_native requires document_revision_namespace in DNS-1123 form" + native_hint
                )
            if self.document_revision_database_id is None:
                raise ValueError("postgres_native requires document_revision_database_id" + native_hint)
            if not _NATIVE_RUNTIME_IMAGE_DIGEST_RE.fullmatch(self.document_revision_runtime_image_digest):
                raise ValueError(
                    "postgres_native requires document_revision_runtime_image_digest in sha256:<64 lowercase hex> form"
                    + native_hint
                )
            if self.db_name == NATIVE_REVISION_M1_MEASUREMENT_DATABASE_NAME:
                raise ValueError("postgres_native rejects the reserved native measurement database")
            if self.native_revision_m1_measurement_only:
                raise ValueError("postgres_native rejects native_revision_m1_measurement_only")
            if self.native_revision_m1_file_driver != "s3_current":
                raise ValueError("postgres_native rejects non-s3_current native_revision_m1_file_driver")

        if self.document_revision_backend == "native_ledger_m1":
            if not self.native_revision_m1_measurement_only:
                raise ValueError("native_ledger_m1 requires native_revision_m1_measurement_only=true")
            if self.db_name != NATIVE_REVISION_M1_MEASUREMENT_DATABASE_NAME:
                raise ValueError(
                    "native_ledger_m1 requires dedicated measurement database "
                    f"{NATIVE_REVISION_M1_MEASUREMENT_DATABASE_NAME!r}"
                )

        if self.native_revision_m1_file_driver != "s3_current":
            if not self.native_revision_m1_measurement_only:
                raise ValueError("native_revision_m1_file_driver requires native_revision_m1_measurement_only=true")
            if self.db_name != NATIVE_REVISION_M1_MEASUREMENT_DATABASE_NAME:
                raise ValueError(
                    "native_revision_m1_file_driver requires dedicated measurement database "
                    f"{NATIVE_REVISION_M1_MEASUREMENT_DATABASE_NAME!r}"
                )
            if self.native_revision_m1_file_driver == "fscas" and not self.native_revision_m1_file_fscas_root:
                raise ValueError("fscas requires native_revision_m1_file_fscas_root")

        if self.model_api_governance_mode != "platform_hard":
            return self

        gateway = self.platform_gateway_base_url.strip().rstrip("/")
        if not gateway:
            raise ValueError("platform_gateway_base_url is required in platform_hard mode")
        if not Path(self.platform_gateway_token_file).is_absolute():
            raise ValueError("platform_gateway_token_file must be an absolute token path in platform_hard mode")
        for name in ("embed_api_key", "llm_api_key", "rerank_api_key"):
            if getattr(self, name):
                raise ValueError(f"{name} is forbidden in platform_hard mode")

        routes = []
        if self.embed_base_url:
            routes.append(("embed_base_url", self.embed_base_url))
        if self.llm_base_url:
            routes.append(("llm_base_url", self.llm_base_url))
        if self.rerank_enabled:
            routes.append(
                (
                    "rerank_base_url",
                    self.rerank_base_url or self.llm_base_url,
                )
            )

        for url_name, url in routes:
            if not url or url.strip().rstrip("/") != gateway:
                raise ValueError(f"{url_name} must exactly match platform_gateway_base_url in platform_hard mode")
        return self

    @model_validator(mode="after")
    def validate_external_git(self) -> "Settings":
        if self.external_git_poll_interval_min < 60:
            raise ValueError("external_git_poll_interval_min must be >= 60 (code-owned security floor)")
        if self.external_git_poll_interval_max < self.external_git_poll_interval_min:
            raise ValueError("external_git_poll_interval_max must be >= external_git_poll_interval_min")
        if self.external_git_resolver_timeout <= 0:
            raise ValueError("external_git_resolver_timeout must be > 0")
        if self.external_git_max_concurrent_resolutions < 1:
            raise ValueError("external_git_max_concurrent_resolutions must be >= 1")
        if self.external_git_blob_max_bytes < 1:
            raise ValueError("external_git_blob_max_bytes must be >= 1")
        # min-git-version is a code-owned security FLOOR: parse it and refuse a
        # value below the hard floor (an operator may raise it, never lower it).
        parsed_min = parse_git_version(self.external_git_min_git_version)
        if parsed_min is None:
            raise ValueError("external_git_min_git_version must be a dotted version like '2.37'")
        if parsed_min[:2] < EXTERNAL_GIT_MIN_GIT_VERSION_FLOOR:
            floor = ".".join(str(n) for n in EXTERNAL_GIT_MIN_GIT_VERSION_FLOOR)
            raise ValueError(
                f"external_git_min_git_version must be >= {floor} "
                "(code-owned security floor: the DNS pin needs "
                "http.curloptResolve, documented since git 2.37)"
            )
        for cidr in self.external_git_deny_cidrs:
            try:
                ipaddress.ip_network(cidr, strict=False)
            except ValueError as e:
                raise ValueError(f"external_git_deny_cidrs: invalid CIDR '{cidr}': {e}") from e
        # Coherence: with http disabled, no allowlist rule may open port 80 — an
        # http-only exception is dead config under an https-only policy.
        if not self.external_git_allow_http:
            for rule in self.external_git_host_allowlist:
                if 80 in rule.ports:
                    raise ValueError(
                        f"external_git_allow_http is False but host allowlist rule '{rule.host}' lists port 80"
                    )
        # Normalize cluster suffixes once for case-insensitive suffix matching.
        self.external_git_cluster_dns_suffixes = [
            s.strip().lower() for s in self.external_git_cluster_dns_suffixes if s.strip()
        ]
        return self

    # Hard server-side ceiling on a search/grep `limit`. The MCP tool schema
    # advertises max 50 but that is client-side only — a direct REST call or a
    # non-validating client can pass an arbitrary limit that propagates into the
    # vector-store prefetch (issue #189). Clamped at the service entry so every
    # caller (MCP, REST, internal) is bounded uniformly.
    search_limit_max: int = Field(default=50, ge=1)

    # Cap on the number of caller-supplied `source_uris` in one search
    # request. Each URI expands into SQL OR-clauses (candidate scope) and a
    # vector-store IN-list entry, so an unbounded list lets one request grow
    # the query text and the downstream filter payload without bound (the
    # seahorse drivers have overflowed on giant IN lists before). 200 is a
    # provisional value — large enough for the "previously found resources"
    # agent loop, small enough to keep both expansions trivial. Revisit with
    # a measured per-driver IN-list limit if callers ever need more; until
    # then the error message tells them to split the request or use a vault
    # scope instead.
    search_max_source_uris: int = Field(default=200, ge=1)

    # Push the ACL filter down to VAULT granularity in the vector store (issue
    # #189 Phase 2). When True AND the driver is pgvector AND a search has no
    # doc-level filter (collection/doc_type/tags/source_uris), search filters by
    # the user's accessible vault ids (a small set) instead of materializing
    # every accessible source id (O(corpus)). Correctness-equivalent to the
    # source-id path (AKB's ACL is purely per-vault).
    #
    # Safe to leave ON: search self-gates on `vault_backfill.is_ready()`, so the
    # vault path only activates once every pre-upgrade point has its `vault_id`
    # (the auto-backfill worker fills them on startup). Until then search
    # transparently uses the source-id path — no under-fetch. Set False to opt
    # out of the optimization entirely (byte-identical legacy behavior).
    vault_filter_enabled: bool = True

    # S3-compatible object storage (for vault files)
    s3_endpoint_url: str = ""  # Internal endpoint (server → S3)
    # Retained and ignored. It named the endpoint a browser would have been
    # sent to with a signature; nothing signs for a browser any more, because
    # bytes reach a client through the API or the byte gateway and never
    # straight from the store. Removing the field would make every existing
    # deployment's config fail to load — `Settings` forbids unknown keys —
    # so it stays until a release that can take that break.
    s3_public_url: str = ""
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_bucket: str = "akb-files"
    s3_region: str = ""
    # Static retains the existing standalone/MinIO configuration. The native
    # chain supports cloud roles without requiring a custom S3 endpoint.
    # platform_hard narrows default_chain to this explicit WebIdentity tuple;
    # no environment or shared-profile credential can override that identity.
    s3_auth_mode: Literal["static", "default_chain"] = "static"
    s3_web_identity_token_file: str = ""
    s3_role_arn: str = ""
    s3_sts_endpoint_url: str = ""

    @property
    def object_storage_enabled(self) -> bool:
        return bool(self.s3_endpoint_url) or self.s3_auth_mode == "default_chain"

    @model_validator(mode="after")
    def validate_storage_identity(self) -> "Settings":
        managed = self.model_api_governance_mode == "platform_hard"
        if managed and self.s3_auth_mode != "default_chain":
            raise ValueError("s3_auth_mode must be default_chain in platform_hard mode")
        if self.s3_auth_mode == "default_chain":
            for name in ("s3_access_key", "s3_secret_key"):
                if getattr(self, name):
                    raise ValueError(f"{name} is forbidden with s3_auth_mode=default_chain")
        if managed:
            for name in ("access_key", "secret_key"):
                if getattr(self.audit, name):
                    raise ValueError(f"audit.{name} is forbidden in platform_hard mode")
            if not self.s3_endpoint_url.strip():
                raise ValueError("s3_endpoint_url is required in platform_hard mode")

        fields = ("s3_web_identity_token_file", "s3_role_arn", "s3_sts_endpoint_url")
        if managed or any(getattr(self, name) for name in fields):
            if self.s3_auth_mode != "default_chain":
                raise ValueError("s3_auth_mode must be default_chain for WebIdentity")
            for name in fields:
                if not getattr(self, name).strip():
                    raise ValueError(f"{name} is required for explicit S3 WebIdentity")
            if not Path(self.s3_web_identity_token_file).is_absolute():
                raise ValueError("s3_web_identity_token_file must be an absolute token path")
            endpoint = urlsplit(self.s3_sts_endpoint_url)
            if (endpoint.scheme not in ("https", "http") or not endpoint.hostname
                    or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment):
                raise ValueError("s3_sts_endpoint_url must be an HTTP(S) endpoint without credentials or query")
        return self
    # boto3/botocore default to a 60 s connect AND 60 s read timeout with NO
    # retries. A stalled MinIO/S3 (network blip, cold bucket, dead endpoint)
    # then blocks the caller for up to 60 s — and several S3 primitives run on
    # the single event loop (public raw-file read, snapshot put/read, HEAD
    # confirm, bucket cold-start), so one stall starves /livez → probe timeout
    # → 503. Bound every S3 call instead: connect ≤ 3 s, read ≤ 10 s, with a
    # short retry for transient blips.
    # NOTE: botocore's `max_attempts` is the RETRY count — total attempts =
    # s3_max_attempts + 1. So the default 2 = 3 total attempts, i.e. a
    # worst-case read hang of 3 × 10 s = 30 s (down from an unbounded 60 s,
    # and now recoverable), and a connect failure bounded to 3 × 3 s = 9 s.
    s3_connect_timeout_secs: float = 3.0
    s3_read_timeout_secs: float = 10.0
    s3_max_attempts: int = 2

    # Document images use live document refs for authorization and a bounded
    # manifest for recent Git revisions. Uncommitted uploads are collected
    # separately so abandoned uploads remain eligible for bounded cleanup.
    document_asset_revision_retention_days: int = Field(default=30, ge=1, le=3650)
    document_asset_unclaimed_ttl_hours: int = Field(default=24, ge=1, le=8760)
    # Direct File uploads use a one-hour presigned PUT. Give clients a much
    # larger completion window before stale, still-private metadata is reaped.
    file_pending_upload_ttl_hours: int = Field(default=24, ge=2, le=8760)
    document_asset_gc_interval_secs: int = Field(default=300, ge=10, le=86400)
    document_asset_upload_body_timeout_secs: float = Field(default=60.0, ge=1.0, le=900.0)

    jwt_algorithm: str = "RS256"
    jwt_expire_hours: int = 24

    # Internal non-session HMAC material. This must be independent of the
    # local-session private key and of app-token signing material.
    system_hmac_secret: str = ""

    # Local human-session v2. The keyset is generated explicitly by the
    # operator, persisted outside the image, and loaded read-only at runtime.
    # A public JWKS may retain old v2 verification keys for bounded rotation;
    # the private PEM always identifies the single active signer.
    local_session_private_key_path: str = ""
    local_session_jwks_path: str = ""
    local_session_issuer: str = ""
    local_session_audience: str = ""

    # Canonical install-time discriminator for human authentication. None is
    # allowed only so unrelated tests can construct Settings directly; the real
    # YAML loader rejects a missing mode before the runtime can start.
    auth_mode: AuthMode | None = None
    # Monotonic installation-owned generation for auth runtime transitions.
    # Keep it stable for an exact restart and increase it for every mode or SSO
    # epoch change. PostgreSQL rejects stale or conflicting generations.
    auth_runtime_generation: int = Field(default=1, ge=1)
    # One-release acknowledgement for the pre-epoch schema bridge. Existing
    # installations must stop every old backend before setting this value and
    # running the executable preflight. Fresh databases do not require it.
    sso_session_epoch_upgrade: Literal["stop-the-world-v1"] | None = None

    # App principals use a separate exchange-only carrier. Keeping a distinct
    # signing secret makes an app token cryptographically unusable as a user
    # session even if an operator accidentally routes it to a user endpoint.
    # Blank leaves the new app exchange surface unavailable while preserving
    # existing standalone/user-auth behavior.
    app_token_secret: str = ""
    app_token_ttl_seconds: int = Field(default=300, ge=30, le=3600)
    app_credential_overlap_seconds: int = Field(default=300, ge=0, le=86400)

    # Auth — Keycloak OIDC authority configuration. Disabled by default.
    #
    # Human login is selected only by auth_mode. `keycloak_enabled` says an
    # authority is configured: sso mode requires it, while local mode may use
    # it only for the explicitly enabled MCP OAuth resource-server capability.
    # Keycloak never drives AKB authorization.
    #
    # Flat `keycloak_*` keys (matching jwt_* / s3_* / embed_*) so the
    # secret can live in secret.yaml without the shallow app.yaml+secret.yaml
    # merge clobbering a nested block. Derived OIDC endpoints are computed
    # properties off `keycloak_issuer` — no .well-known fetch needed.
    #
    # See docs/designs/keycloak-oidc/00-overview.md.
    keycloak_enabled: bool = False
    keycloak_server_url: str = ""  # e.g. https://auth.example.com (no /realms suffix)
    # Optional backchannel base URL for server→Keycloak calls (token
    # exchange + JWKS). Defaults to keycloak_server_url. Set this only
    # when the backend reaches Keycloak at a different address than the
    # browser does — split-horizon ingress in prod, or the
    # localhost-vs-container-DNS gap in local docker. The issuer and the
    # browser-facing authorization/logout endpoints always use
    # keycloak_server_url, so the `iss` claim stays the public URL.
    keycloak_internal_url: str = ""
    # Exact AKB endpoint Keycloak calls for OIDC back-channel logout. This is
    # an AKB callback, not a Keycloak endpoint: split-horizon deployments may
    # need an in-cluster Service URL even though browser redirects use
    # public_base_url. Blank preserves the public-origin default.
    keycloak_backchannel_logout_uri: str = ""
    keycloak_realm: str = "akb"
    keycloak_client_id: str = "akb-web"
    keycloak_client_secret: str = ""  # secret.yaml — blank for public (PKCE) clients
    keycloak_public_client: bool = False  # true → PKCE (no client_secret); false → confidential
    # Dedicated confidential browser client for the product-admin surface.
    # It is intentionally excluded from keycloak_human_client_ids and cannot
    # authorize ordinary AKB API bearer traffic. The callback URI is derived
    # from public_base_url so the deployment and Keycloak registration cannot
    # silently disagree about path ownership.
    keycloak_admin_client_id: str = "akb-admin"
    keycloak_admin_client_secret: str = ""
    # Permanent least-privilege service account used by the standalone
    # product-admin control plane after Keycloak's one-time bootstrap service
    # account has been removed. Managed deployments may leave this blank when
    # the platform owns IdP changes out of band.
    keycloak_management_client_id: str = "akb-sso-manager"
    keycloak_management_client_secret: str = ""
    # Exact OIDC client whose client-credentials service account is admitted as
    # a non-human AKB administrator. This is a separate grant from managing the
    # identity provider: naming a client here is what turns possession of its
    # client secret into administrative authority over this AKB, so it must be
    # stated deliberately rather than inherited from
    # `keycloak_management_client_id`.
    #
    # Blank (the default) keeps the capability inert — no service-account token
    # authorizes any route. A named client is verified by the separate
    # `keycloak-service-authority-v1` profile and may never authorize a human
    # route, so it is rejected outright when it collides with a browser,
    # companion, or product-admin client.
    keycloak_service_admin_client_id: str = ""
    admin_browser_session_ttl_secs: int = Field(default=900, ge=60, le=3600)
    # Installation-owned SSO authority epoch. Every ordinary and admin
    # browser session, plus each back-channel logout fence, is bound to this
    # UUID. It remains stable across normal SSO restarts and must change when
    # an operator deliberately starts a new SSO authority epoch. AKB also
    # binds it to auth_runtime_generation in PostgreSQL, so sso -> local -> sso
    # cannot revive old handles even if an operator reuses the same UUID.
    sso_session_epoch: uuid.UUID | None = None
    # Ordinary SSO browsers receive only an opaque AKB handle. The Keycloak
    # refresh/ID token set is encrypted at rest with this independent,
    # installation-owned AES-256-GCM key. Blank keeps the capability
    # fail-closed during an expand/contract rollout; a malformed configured
    # key fails startup.
    sso_browser_session_encryption_key: str = ""
    sso_browser_session_idle_ttl_secs: int = Field(
        default=8 * 60 * 60,
        ge=5 * 60,
        le=7 * 24 * 60 * 60,
    )
    sso_browser_session_absolute_ttl_secs: int = Field(
        default=24 * 60 * 60,
        ge=5 * 60,
        le=30 * 24 * 60 * 60,
    )
    sso_browser_session_refresh_skew_secs: int = Field(default=30, ge=0, le=300)
    keycloak_verify_ssl: bool = True  # set false only for local self-signed Keycloak
    # Optional read-only Keycloak account reconciliation. Each tick checks at most
    # 25 existing identities; suspension preserves accounts, bindings, and Vaults.
    sso_account_sync_enabled: bool = False
    sso_account_sync_interval_secs: int = Field(default=30, ge=10, le=3600)
    # Exact identity is issuer/subject and does not require email. Open-mode
    # JIT requires a verified email only when creating a brand-new AKB user;
    # otherwise email is never an account lookup or adoption key — the one
    # exception is a browser login through a provider declared in
    # keycloak_authoritative_email_domains_by_provider for the address's
    # domain, where the directory owns the mailbox. Set false ONLY for a
    # trusted realm where every account's email is controlled out-of-band;
    # on a declared domain that choice additionally admits unverified
    # adoption, so keep it true wherever authority domains are configured.
    keycloak_require_verified_email: bool = True
    # OIDC account admission policy. `open` permits atomic creation of a fresh
    # user plus exact binding. `invite_only` accepts only an exact prebound
    # (issuer, subject) identity. `disabled` rejects external login entirely.
    keycloak_enrollment_mode: Literal["open", "invite_only", "disabled"] = "open"
    # Offer the installation's OWN realm as a login option, for a deployment
    # that has no external identity provider to broker to. Off by default: an
    # installation that registers no provider keeps today's behaviour rather than
    # silently gaining a login.
    #
    # This does not put two planes into one realm. A realm-local native identity
    # is already what this realm is for: the product administrator is one, and
    # this realm is the only human issuer the installation accepts. What the
    # setting decides is whether ordinary people also hold an account here rather
    # than at an upstream -- an installation-owner's choice, which is why it is a
    # setting and not a default. Bounded either way: whoever signs in this way
    # arrives as a pending admission and still needs approval, exactly like
    # anyone else, so arrival is not entry.
    sso_local_realm_login_enabled: bool = False
    sso_local_realm_display_name: str = "This workspace"
    # Let the installation's OWN realm offer Keycloak's self-registration
    # form, for a deployment whose people authenticate at this realm directly
    # (no upstream broker). Off by default: the bootstrap keeps converging the
    # realm to `registrationAllowed: False`, so an installation that never
    # opts in keeps today's behaviour and its restarts never flap.
    #
    # This only opens the Keycloak registration form. Whether a newly
    # registered identity can enter AKB is still decided by
    # `keycloak_enrollment_mode` (open/invite_only/disabled) exactly like any
    # other identity, and sign-in through this realm still arrives as a
    # pending admission, so arrival is not entry.
    sso_local_realm_self_registration: bool = False
    # `invite_only` records the arrival it refuses so an administrator can
    # approve that exact identity. Both bounds are on the RECORD, never on the
    # refusal: eviction changes what an administrator can still see, and never
    # what a token is allowed to do.
    #
    # An arrival costs an authenticated session at the upstream identity
    # provider, so this table is not reachable by anyone who merely reaches the
    # login page. The bounds exist because "unbounded, but hard to fill" is
    # still unbounded.
    keycloak_pending_admission_retention_hours: int = Field(default=336, ge=1, le=8760)
    keycloak_pending_admission_cap: int = Field(default=500, ge=1, le=100000)
    # Per-provider email-domain authority for the browser login path
    # (dnotitia/akb#529). ``alias -> [domains]``; empty (the default) keeps
    # every installation on today's behaviour. A declared domain lets a
    # verified brokered login adopt the one active human account carrying
    # that address, or provision a fresh one — evaluated only when no exact
    # (issuer, subject) binding exists, only for the alias the flow
    # selected, and never for the local realm. Flat key so the shallow
    # app.yaml+secret.yaml merge cannot clobber a nested block.
    #
    # This is deliberately NOT the removed keycloak_link_by_email under another
    # name: that flag was install-wide,
    # unverified, unguarded, and unaudited. This one is per-provider,
    # domain-scoped, browser-only, verified-email-gated, guard-checked
    # (active human, no issuer binding, never the recovery admin), and
    # emits a distinct auth.user_adopted event.
    # None normalizes to {} (explicit null in YAML is "not configured",
    # not a type error); anything else non-mapping fails the load.
    keycloak_authoritative_email_domains_by_provider: dict[str, list[str]] | None = Field(default_factory=dict)
    # Companion client IDs remain active as accepted `azp` values for the
    # human API profile. They never select AKB's own browser callback.
    keycloak_companion_client_ids_by_origin: dict[str, str] = Field(default_factory=dict)

    # Audience required on Keycloak access tokens presented to human REST or
    # delegated-human routes in SSO mode. Its effective default follows the
    # existing public-resource convention used by MCP, but stays distinct.
    api_oauth_audience: str = ""

    pat_enabled: bool = True

    # OAuth for MCP and file/image controls, independent of browser auth.
    mcp_oauth_enabled: bool = False
    # Manually provisioned direct MCP clients. DCR clients prove admission
    # through an authorization-server-issued claim instead.
    mcp_oauth_client_ids: list[str] = Field(default_factory=list)

    # Server
    host: str = "0.0.0.0"
    port: int = 8000

    # Ingress origin (e.g. https://akb.example.com). REQUIRED at startup —
    # publication responses always carry an absolute ``share_url`` built
    # from this, so MCP clients and agents never have to guess the host.
    # ``lifecycle._validate_required_settings`` fails the app launch if
    # this is empty.
    public_base_url: str = ""
    # A counted publication page may lazy-load subordinate images after first
    # paint. Keep this capability short-lived: it is carried by subordinate
    # URLs and suppresses repeat view counting for the same page open.
    publication_view_grant_ttl_secs: int = Field(default=600, ge=60, le=3600)
    # Expand/contract rollout gate. Keep legacy emission enabled while any
    # running server accepts only the original two-field grant. New servers
    # read both forms; after the fleet is fully upgraded this can be disabled
    # to emit bounded, rotatable three-field grants.
    publication_view_grant_emit_legacy: bool = True
    # A bounded proof may request another view-counted fetch window only inside
    # this page-session interval. The publication max_views check still runs on
    # every renewal; this interval limits how long renewal remains available.
    publication_view_grant_session_secs: int = Field(default=3600, ge=600, le=3600)

    # Vector store (hybrid dense + BM25). Driver-pluggable.
    #
    # The two `seahorse-*` drivers are intentionally separate:
    #   - `seahorse-cloud` talks to the managed Seahorse Cloud management API +
    #     per-table data-plane host (zero infrastructure to run).
    #   - `seahorse-db`    talks to a self-hosted SeahorseDB Coral
    #     coordinator (single HTTP URL; you run Coral + Writer +
    #     Reader(s) + Redis + Kafka + sparse-embedding yourself).
    # Pre-0.7.0 there was only one `seahorse` enum value that meant
    # cloud — config migration is `seahorse` → `seahorse-cloud`.
    #
    # BM25-only resilience: only `pgvector` (and the
    # similarly-permissive `qdrant`) tolerate ``embed_base_url``
    # being unset or unreachable — the embed_worker's BM25 fallback
    # writes ``dense=NULL`` rows and ``hybrid_search`` serves them
    # from the sparse leg alone. Both `seahorse-cloud` and
    # `seahorse-db` reject the catalog migration that would allow a
    # NULL embedding column, so on those drivers an embed-API
    # outage stalls the indexing queue. Pick a driver that matches
    # your embedding-availability assumptions.
    vector_store_driver: Literal["qdrant", "pgvector", "seahorse-cloud", "seahorse-db", "seahorse-db-grpc"] = "qdrant"

    # Pgvector driver settings.
    vector_store_dsn: str = ""  # blank = reuse main PG pool
    vector_store_schema: str = "vector_index"
    # `auto` (the default) is decided once per database at startup and recorded
    # there (`vector_store/sparse_shape_state.py`): a database that already
    # serves a shape keeps it, and a new one gets `vchord` where the server can
    # give AKB's role the `vchord_bm25` extension, `posting` otherwise. Name a
    # shape to override. `arrays` is retained for the bench harness only.
    # The members live in `app/services/sparse_shapes.py` so this setting and
    # the driver argument cannot drift apart (akb#623).
    vector_store_sparse_shape: SparseShapeSetting = "auto"

    # Qdrant driver settings.
    vector_url: str = ""  # e.g. http://qdrant:6333
    vector_api_key: str = ""
    vector_collection: str = "chunks"

    # Seahorse Cloud driver settings. Two-plane API: management
    # for table lifecycle + per-table data-plane host. The driver
    # discovers the data-plane host from the management lookup; only
    # set the management URL + token + tenant + table identifier.
    # The management prefix is `/api`: the legacy `/bff` prefix no
    # longer routes (every path under it answers an unconditional 401,
    # #524), so a default pointing there fails in `ensure_collection`
    # with a message about a missing authorization header.
    seahorse_cloud_management_url: str = "https://console.seahorse.dnotitia.ai/api"
    seahorse_cloud_token: str = ""  # secret.yaml — Bearer (shsk_...)
    seahorse_cloud_tenant_uuid: str = ""
    seahorse_cloud_table_name: str = ""  # one of (table_name, table_uuid) required
    seahorse_cloud_table_uuid: str = ""
    seahorse_cloud_auto_create: bool = False  # auto-provision the AKB-shaped table

    # SeahorseDB (self-hosted) driver settings. Single-URL entry: the
    # Coral coordinator's HTTP API. Coral handles routing to the
    # underlying Writer/Reader cluster, so the driver does not need
    # to know about individual nodes. `seahorsedb_table_name` is the
    # logical table the AKB chunks go into; the driver auto-creates
    # it with the AKB sparse+dense shape when `seahorsedb_auto_create`
    # is true and the table is absent on startup.
    seahorsedb_coordinator_url: str = "http://localhost:3003"
    seahorsedb_table_name: str = "akb_chunks"
    # SeahorseDB's HNSW supports `l2` and `ip` only (cosine produces
    # "cosinespace" which the HNSW backend rejects at segment build
    # time with `Hnsw index does not support cosinespace`). For
    # cosine-equivalent retrieval, normalize embeddings to unit norm
    # at the caller and use `ip`.
    seahorsedb_distance: Literal["l2", "ip"] = "ip"
    seahorsedb_auto_create: bool = True
    # HTTP timeout for Coral calls. Inserts go through Kafka (async)
    # so the request itself is fast; raise this if upstream Kafka
    # broker latency spikes on your deployment.
    seahorsedb_request_timeout_secs: float = 30.0

    # Indexing worker — claim size per batch. Larger = fewer round-trips
    # to the embedding API but longer per-batch wall clock and bigger
    # transaction footprint. 16 is a safe default at OpenAI-compatible
    # endpoint latencies; tune up to ~64 for fast self-hosted endpoints.
    indexing_batch_size: int = 16
    # Parallel embed_worker tasks draining the same chunks queue. Workers
    # coordinate via FOR UPDATE SKIP LOCKED, so N can be raised until the
    # embedding API's rate limit or PG pool budget caps it. 1 keeps the
    # legacy single-task behavior; 4-8 is the typical production knob.
    indexing_concurrency: int = 1
    # Per-vault indexing health (`GET /health/vault/{name}`) is a set of
    # aggregates over the vault's whole chunk and queue population, so its
    # cost grows with the vault, and the web console polls it for each of the
    # user's vaults on a timer, from every open tab. Each API process reuses
    # one result per vault for this many seconds; concurrent misses share one
    # computation, and neither a failure nor a result missing a part that
    # failed is reused. The reader-role check still
    # runs on every request. 0 disables the cache. The
    # AKB_VAULT_HEALTH_CACHE_TTL_SECS env var takes precedence (a
    # deployment-layer knob, the same class as AKB_PG_POOL_MIN_SIZE/MAX_SIZE);
    # see app/services/health.py.
    vault_health_cache_ttl_secs: float = Field(default=30.0, ge=0.0, le=VAULT_HEALTH_CACHE_TTL_MAX_SECS)

    @field_validator("vault_health_cache_ttl_secs", mode="before")
    @classmethod
    def refuse_boolean_vault_health_cache_ttl(cls, value: object) -> object:
        # YAML reads true/false (and on/off, yes/no) as booleans, which a float
        # field takes as 1 and 0, so `false` would quietly turn the cache off.
        # The AKB_VAULT_HEALTH_CACHE_TTL_SECS override refuses the same words.
        if isinstance(value, bool):
            raise ValueError("vault_health_cache_ttl_secs must be a number of seconds, not a boolean")
        return value

    # ── Write-lane admission (design/proposal/command-lane-write-path,
    # round-05). Git-committing writes pass a two-stage gate BEFORE
    # acquiring any scarce resource (pool connection, executor thread):
    # per-vault gate (hardwired to 1 — git serializes per vault anyway)
    # then a global lane semaphore. Waiting happens as suspended
    # coroutines, so a hot vault's backlog costs memory only and cannot
    # starve reads or other vaults.
    #
    # Global concurrency for git-committing writes. Also sizes the
    # dedicated commit ThreadPoolExecutor. Bounds the pool connections
    # writes can hold at once — keep well under pg_pool_max_size (30) so
    # reads always have headroom.
    write_lane_concurrency: int = 8
    # Total admission deadline (both gate stages). Exceeded → 429 with
    # Retry-After; the request performed no work. Sized so a normal
    # multi-file ingest burst (commits are ~50-200ms) rides it out,
    # while nothing ever reaches the ingress 120s proxy timeout.
    write_lane_queue_timeout_secs: float = 10.0
    # Global cap on concurrently-waiting writers — a memory/socket
    # backstop, not a policy knob. Normal operation never reaches it;
    # arrivals beyond it fail fast instead of accumulating state.
    write_lane_max_waiters: int = 512
    # kill_after_timeout for git commands on the write path (reset/add/
    # rm/mv/write-tree/commit-tree/update-ref). A wedged git process
    # otherwise pins a lane slot + commit thread + pool connection until
    # the 60s idle-in-transaction reaper fires.
    git_write_timeout_secs: float = 30.0

    # ── Vault write admission (services/vault_write_admission.py). Every
    # transaction that writes a Vault's events is admitted for that Vault
    # before it takes a pool connection. Such transactions of one Vault run
    # one at a time on the Vault's event lock (migration 132), and a waiter
    # would hold its connection, so a busy Vault could take the whole pool.
    #
    # Transactions of one Vault that may hold a pool connection at once, per
    # process. The others wait without one. Keep well under pg_pool_max_size.
    vault_write_concurrency: int = 4
    # How long a transaction waits for admission before it fails with a
    # retryable write_busy (HTTP 429, Retry-After), having done no work.
    vault_write_queue_timeout_secs: float = 10.0
    # Transactions that may wait for admission at once, per process, over all
    # Vaults: a backstop that keeps the queue, and each pass over it,
    # bounded. One more fails at once with write_busy.
    vault_write_max_waiters: int = 1000
    # A raw SQL write reads its plan (EXPLAIN) on a pool connection before its
    # admission, to admit the Vaults it writes. At most this many plans are
    # read at once per process, and at most one for each Vault a statement
    # declares; the others wait without a connection.
    akb_sql_plan_concurrency: int = 2
    # How long reading a plan waits for a table lock before the write fails
    # with a retryable write_busy instead of holding its connection.
    akb_sql_plan_lock_timeout_ms: int = 500
    # How long reading a plan may take in all once it has its slot, from the
    # wait for a connection to the end of EXPLAIN, before the write fails
    # with a retryable write_busy and gives the slot back: a plan waiting for
    # one table lock after another cannot keep the slots from other Vaults.
    akb_sql_plan_timeout_ms: int = 2000
    # Raw SQL writes that may wait for a plan slot at once, per process: a
    # backstop like vault_write_max_waiters. One more fails at once.
    akb_sql_plan_max_waiters: int = 1000
    # How long the app rollout worker waits for a target's Vault admission.
    # A busy Vault's targets are then deferred, all of them, and the worker
    # takes other Vaults' targets, so keep it short.
    app_rollout_admission_wait_secs: float = 1.0

    # BM25 corpus tuning (driver-neutral; lives in main PG vocab).
    bm25_k1: float = 1.5
    bm25_b: float = 0.75
    # How often to recompute `bm25_stats(total_docs, avgdl)` + per-term
    # df from the live chunks corpus. Startup and steady-state ticks share a
    # tokenizer/corpus-revision gate, so a stable process restart does not
    # retokenize the corpus. `recompute_stats` is expensive on large corpora;
    # source INSERT/DELETE/content changes advance a DB sequence and the
    # refresher batches that drift. 6 h matches the slow drift of avgdl/df on
    # a steady-state corpus.
    bm25_recompute_interval_secs: int = 21600
    # External N/avgdl/df serve `posting`, `arrays`, pre-baked drivers,
    # SeahorseDB, and a `posting` table kept as the way back from `vchord`.
    # `auto` (the default) keeps them wherever one of those exists; a `vchord`
    # database without a `posting` table has no reader, so nothing recomputes
    # them. `required` keeps them regardless. `vchord_only_verified` is the
    # operator's statement that a `posting` table may go stale, and needs an
    # explicit `vchord`.
    bm25_external_stats_mode: Literal["auto", "required", "vchord_only_verified"] = "auto"

    # Periodic PG-RBAC reconcile cadence. Lifecycle hooks emit role
    # DDL online; this timer is the belt-and-suspenders that catches
    # any silent hook failure (logged + counted in metrics_snapshot
    # but otherwise not auto-recovered). Set to 0 to disable.
    # Retained and ignored. It gated account self-service during the 0.15.0
    # session-generation rollout; Settings → Security is now always available
    # per auth_mode. Removing the field would make every existing deployment's
    # config that still sets it fail to load — `Settings` forbids unknown keys —
    # so it stays until a release that can take that break.
    account_self_service_enabled: bool = False
    # Explicit machine authority for admin token provisioning only. PAT callers
    # are never eligible; listed IDs must resolve to unscoped admin service keys.
    admin_token_issuer_ids: list[uuid.UUID] = Field(default_factory=list)

    role_sync_reconcile_interval_secs: int = 3600

    # Event stream — optional Redis Streams fanout. PG outbox (`events`
    # table) is always the source of truth; when redis_url is set the
    # events_publisher worker drains the outbox to a Redis Stream so
    # external consumers can subscribe. Empty redis_url disables the
    # publisher entirely (no worker started; events are still written to
    # PG, and the sweeper still deletes them after event_retention_days).
    redis_url: str = ""  # e.g. redis://redis:6379/0
    redis_password: str = ""
    redis_event_stream: str = "akb:events"
    redis_stream_maxlen: int = 100_000  # XADD MAXLEN ~ ceiling
    # Days the `events` outbox keeps an event before the sweeper, which runs
    # with or without Redis, deletes it. With redis_url set the period starts
    # when the publisher records the event as published (redis_published_at:
    # written to the stream, or marked published without it, as the
    # gardener's bookkeeping events are), and an event not recorded as
    # published is kept: the window lets an operator debug delivery against
    # the outbox after the fact. Without redis_url the period starts when the
    # event occurred. The event tail refuses a cursor that missed a deleted
    # event with 410 `event_gap`, so a tail client away for longer than this
    # may get one and should then reconcile.
    event_retention_days: int = Field(default=7, ge=1, le=3650)

    # Vault Change Event Tail (`GET /api/v1/events/{vault}`). A waiting stream
    # holds no database connection. To read its next batch, and to check its
    # reader's access on that same connection, it borrows one from the pool
    # within the tail's own budget below. Each of these keys has an
    # environment override, listed in the module docstring.
    #
    # The most SSE streams one serving process keeps open at once. Past it a
    # new stream gets 503 `event_tail_capacity` with Retry-After.
    event_tail_max_streams: int = Field(default=256, ge=1)
    # The most of those streams one account may hold open in one process, so
    # that one client cannot take most of the cap. Past it the account's next
    # stream gets 429 `event_tail_user_quota` with Retry-After. The status is
    # a 4xx on purpose: the SDK's change channel retries a 5xx but stops on a
    # 4xx, so a client over its quota stops opening streams.
    event_tail_max_streams_per_user: int = Field(default=48, ge=1)
    # The most pooled connections event tail work holds at once in one
    # process, however many streams are open and however many events arrive:
    # the open preflight, batch reads and access checks wait for a slot as
    # coroutines, holding nothing. Keep it well under pg_pool_max_size (30)
    # less write_lane_concurrency (8), so other requests and the readiness
    # probe always find a connection.
    event_tail_db_concurrency: int = Field(default=6, ge=1)

    # Audit log — its own nested section so the surface can grow without
    # littering the flat top level. See AuditSettings above.
    audit: AuditSettings = Field(default_factory=AuditSettings)

    # MCP tool-usage analytics — separate sink, separate flag. See
    # ToolUsageSettings above for why it is not folded into `audit`.
    tool_usage: ToolUsageSettings = Field(default_factory=ToolUsageSettings)
    mcp_monitoring: McpMonitoringSettings = Field(default_factory=McpMonitoringSettings)

    # Vault-skill auto-injection into MCP tool responses. See
    # VaultSkillSettings above; the state lives in `services/vault_skill_service`.
    vault_skill: VaultSkillSettings = Field(default_factory=VaultSkillSettings)

    # Tenant `/stats` snapshot listener. Off unless `stats.port` (or
    # AKB_STATS_PORT) is set. See StatsSettings above.
    stats: StatsSettings = Field(default_factory=StatsSettings)

    # What startup decided for `auto` (and learned about the `posting` table);
    # None until `apply_sparse_shape_decision`. Private: it is a fact about the
    # database, not a setting, and `extra="forbid"` keeps it out of app.yaml.
    _sparse_shape_decision: SparseShapeDecision | None = PrivateAttr(default=None)

    def apply_sparse_shape_decision(self, decision: SparseShapeDecision) -> None:
        """Hold what startup decided. The configured value stays as written."""
        configured = self.vector_store_sparse_shape
        if configured != "auto" and decision.shape != configured:
            raise ValueError(
                f"sparse shape decision {decision.shape!r} contradicts the configured {configured!r}"
            )
        self._sparse_shape_decision = decision

    @property
    def decided_sparse_shape(self) -> SparseShape | None:
        """The shape in effect, or None while `auto` is undecided."""
        if self.vector_store_sparse_shape != "auto":
            return cast(SparseShape, self.vector_store_sparse_shape)
        decision = self._sparse_shape_decision
        return decision.shape if decision is not None else None

    @property
    def effective_sparse_shape(self) -> SparseShape:
        """The shape in effect. An undecided `auto` is refused, never guessed:
        a guess here would pick a weight convention and a set of tables
        silently, which is the akb#623 failure."""
        shape = self.decided_sparse_shape
        if shape is None:
            raise RuntimeError(
                "vector_store_sparse_shape is 'auto' and has not been decided for this "
                "database yet; startup decides it before building the vector store "
                "(vector_store.factory.decide_sparse_shape_for_settings)"
            )
        return shape

    def sparse_shape_snapshot(self) -> dict:
        """For /health: what was written, what is in effect, and why."""
        decision = self._sparse_shape_decision
        snapshot: dict = {"configured": self.vector_store_sparse_shape, "effective": self.decided_sparse_shape}
        if decision is not None:
            snapshot.update({
                "decided_by": decision.decided_by,
                "posting_table_present": decision.posting_table_present,
                "note": decision.note,
            })
        return snapshot

    @property
    def bm25_external_stats_consumers(self) -> list[str]:
        """Active consumers plus the conservatively retained rollback contract."""
        if self.vector_store_driver == "pgvector":
            shape = self.decided_sparse_shape
            if shape is None:
                # Keeping them is the reversible side until startup knows.
                return ["undecided_sparse_shape"]
            if shape != "vchord":
                return [f"pgvector/{shape}"]
            if self.bm25_external_stats_mode == "vchord_only_verified":
                return []
            decision = self._sparse_shape_decision
            if (
                self.bm25_external_stats_mode == "auto"
                and decision is not None
                and not decision.posting_table_present
            ):
                return []
            return ["posting_rollback_or_mixed_deployment"]
        # SeahorseDB consumes external stats at search time even though it
        # receives raw TF; Qdrant/Cloud bake stats into document/query weights.
        return [self.vector_store_driver]

    @model_validator(mode="after")
    def validate_bm25_external_stats_mode(self) -> "Settings":
        if self.bm25_external_stats_mode == "vchord_only_verified" and (
            self.vector_store_driver != "pgvector"
            or self.vector_store_sparse_shape != "vchord"
        ):
            raise ValueError("vchord_only_verified requires pgvector/vchord")
        return self

    @model_validator(mode="after")
    def validate_authoritative_email_domains(self) -> "Settings":
        """Normalize the provider authority map so direct construction fails closed too."""
        self.keycloak_authoritative_email_domains_by_provider = _normalize_authoritative_email_domains(
            self.keycloak_authoritative_email_domains_by_provider
        )
        return self

    @model_validator(mode="after")
    def validate_service_admin_client(self) -> "Settings":
        """Refuse a service-authority client that is not exactly one non-human client."""
        client_id = self.keycloak_service_admin_client_id.strip()
        if not client_id:
            return self
        if not self.keycloak_enabled:
            raise AuthModeConfigurationError(
                "keycloak_service_admin_client_id requires keycloak_enabled=true; a "
                "service-authority client is verified against the configured OIDC authority"
            )
        if client_id in self.keycloak_human_client_ids:
            raise AuthModeConfigurationError(
                "keycloak_service_admin_client_id must not name a human browser or "
                "companion client; a machine principal is never reachable through a human route"
            )
        if client_id == self.keycloak_admin_client_id.strip():
            raise AuthModeConfigurationError(
                "keycloak_service_admin_client_id must not name the product-admin browser "
                "client; that client is an authentication proof for a person"
            )
        return self

    @model_validator(mode="after")
    def validate_mcp_oauth(self) -> "Settings":
        if not self.mcp_oauth_enabled:
            return self
        excluded_clients = self.keycloak_human_client_ids | {
            self.keycloak_admin_client_id.strip(), self.keycloak_service_admin_client_id.strip(),
        }
        if any(
            not client_id or client_id != client_id.strip() or client_id in excluded_clients
            for client_id in self.mcp_oauth_client_ids
        ):
            raise ValueError("mcp_oauth_client_ids must name distinct MCP clients without surrounding whitespace")
        if self.public_base_url:
            base = self.public_base_url.rstrip("/")
            try:
                url = AnyHttpUrl(base)
            except ValueError as error:
                raise ValueError("MCP OAuth requires a canonical public_base_url") from error
            if (
                url.username is not None or url.password is not None
                or url.query is not None or url.fragment is not None
                or str(url).rstrip("/") != base
                or (url.scheme != "https" and url.host not in {"localhost", "127.0.0.1", "[::1]"})
            ):
                raise ValueError("MCP OAuth requires a canonical HTTPS public_base_url or loopback HTTP")
        return self

    @model_validator(mode="after")
    def validate_sso_browser_session_lifetimes(self) -> "Settings":
        if self.sso_browser_session_idle_ttl_secs > self.sso_browser_session_absolute_ttl_secs:
            raise ValueError("sso_browser_session_idle_ttl_secs must be <= sso_browser_session_absolute_ttl_secs")
        return self

    def require_auth_mode(self) -> AuthMode:
        """Return the canonical runtime mode or fail without legacy inference."""
        if self.auth_mode is None:
            raise AuthModeConfigurationError("auth_mode is required at runtime; set it explicitly to 'local' or 'sso'")
        return self.auth_mode

    @property
    def local_human_auth_enabled(self) -> bool:
        """Derived local-human capability for later route/verifier slices."""
        return self.require_auth_mode() == "local"

    @property
    def sso_human_auth_enabled(self) -> bool:
        """Derived SSO-human capability for later route/verifier slices."""
        return self.require_auth_mode() == "sso"

    @property
    def local_session_issuer_effective(self) -> str:
        """Deployment-bound issuer for local application sessions."""
        return (self.local_session_issuer or self.public_base_url).rstrip("/")

    @property
    def local_session_audience_effective(self) -> str:
        """REST resource audience for local application sessions."""
        if self.local_session_audience:
            return self.local_session_audience
        return f"{self.public_base_url.rstrip('/')}/api"

    # ── Keycloak OIDC derived endpoints ───────────────────────────
    # All computed off the realm issuer so only server_url + realm are
    # configured. Standard Keycloak OIDC paths under /realms/<realm>.

    @property
    def keycloak_issuer(self) -> str:
        # Public issuer — must equal the `iss` claim Keycloak stamps on
        # tokens (driven by the browser-facing hostname).
        return f"{self.keycloak_server_url.rstrip('/')}/realms/{self.keycloak_realm}"

    @property
    def _keycloak_backchannel_issuer(self) -> str:
        # Internal realm base for server→Keycloak calls; falls back to the
        # public URL when no separate backchannel address is configured.
        base = (self.keycloak_internal_url or self.keycloak_server_url).rstrip("/")
        return f"{base}/realms/{self.keycloak_realm}"

    @property
    def keycloak_authorization_endpoint(self) -> str:
        # Browser-facing → public issuer.
        return f"{self.keycloak_issuer}/protocol/openid-connect/auth"

    @property
    def keycloak_token_endpoint(self) -> str:
        # Server→Keycloak → backchannel issuer.
        return f"{self._keycloak_backchannel_issuer}/protocol/openid-connect/token"

    @property
    def keycloak_jwks_uri(self) -> str:
        # Server→Keycloak → backchannel issuer.
        return f"{self._keycloak_backchannel_issuer}/protocol/openid-connect/certs"

    @property
    def keycloak_discovery_url(self) -> str:
        # Server→Keycloak → backchannel issuer. AKB does not need this to
        # route OIDC (every endpoint above is derived from the issuer, not
        # discovered); it is read only to observe what the realm advertises
        # — see app/services/mcp_oauth_preconditions.py.
        return f"{self._keycloak_backchannel_issuer}/.well-known/openid-configuration"
    @property
    def keycloak_human_client_ids(self) -> frozenset[str]:
        """OIDC clients allowed to authorize human API access tokens.
        MCP DCR clients are intentionally excluded: MCP has its own route
        profile, audience, and scope contract rather than this static list.
        """
        return frozenset(
            client_id.strip()
            for client_id in (
                self.keycloak_client_id,
                *self.keycloak_companion_client_ids_by_origin.values(),
            )
            if client_id.strip()
        )

    def authoritative_email_domains_for(self, provider_alias: str | None) -> tuple[str, ...]:
        """Declared authority domains for one provider alias, or empty.

        The lookup key is the alias the browser flow selected and verified —
        never a claim read out of the token at this layer. ``None`` (the
        non-browser projection paths, which pass no alias) is inert, as is
        ``""``: unknown and local aliases resolve through the same empty
        answer, so a second upstream can never inherit the first one's trust.
        """
        if not provider_alias:
            return ()
        mapping = self.keycloak_authoritative_email_domains_by_provider or {}
        return tuple(mapping.get(provider_alias, ()))

    @property
    def keycloak_service_admin_client_id_effective(self) -> str:
        """The one non-human client admitted as an AKB administrator, or ''.

        Blank means the capability is inert. The disjointness from every human
        client is re-derived here rather than trusted from load time, so a
        Settings object assembled outside the canonical loader still fails
        closed instead of admitting a machine through a human client id.
        """
        client_id = self.keycloak_service_admin_client_id.strip()
        if not client_id or not self.keycloak_enabled:
            return ""
        if client_id in self.keycloak_human_client_ids or client_id == self.keycloak_admin_client_id.strip():
            return ""
        return client_id

    @property
    def keycloak_end_session_endpoint(self) -> str:
        # Browser-facing → public issuer.
        return f"{self.keycloak_issuer}/protocol/openid-connect/logout"

    @property
    def keycloak_backchannel_logout_endpoint(self) -> str:
        """Server-to-Keycloak refresh-token revocation endpoint."""
        return f"{self._keycloak_backchannel_issuer}/protocol/openid-connect/logout"

    @property
    def keycloak_backchannel_logout_uri_effective(self) -> str:
        """Exact AKB callback registered on the Keycloak browser client."""
        if self.keycloak_backchannel_logout_uri:
            return self.keycloak_backchannel_logout_uri
        return f"{self.public_base_url.rstrip('/')}/api/v1/auth/keycloak/backchannel-logout"

    @property
    def keycloak_browser_redirect_uri(self) -> str:
        """Deployment-bound callback for the ordinary browser client."""
        return f"{self.public_base_url.rstrip('/')}/api/v1/auth/keycloak/callback"

    @property
    def keycloak_admin_redirect_uri(self) -> str:
        """Exact callback owned by the dedicated product-admin client."""
        return f"{self.public_base_url.rstrip('/')}/api/v1/admin/auth/keycloak/callback"

    @property
    def keycloak_admin_post_logout_redirect_uri(self) -> str:
        return f"{self.public_base_url.rstrip('/')}/admin"

    @property
    def api_oauth_audience_effective(self) -> str:
        """Audience required on SSO human access tokens at API routes."""
        if self.api_oauth_audience:
            return self.api_oauth_audience
        return f"{self.public_base_url.rstrip('/')}/api"

    @property
    def mcp_endpoint_url(self) -> str:
        return f"{self.public_base_url.rstrip('/')}/mcp/"

    @property
    def mcp_oauth_audience_effective(self) -> str:
        if not self.mcp_oauth_enabled:
            return ""
        return self.mcp_endpoint_url.removesuffix("/")

    @property
    def mcp_oauth_metadata_url(self) -> str:
        resource = urlsplit(self.mcp_oauth_audience_effective)
        return f"{resource.scheme}://{resource.netloc}/.well-known/oauth-protected-resource{resource.path}"

    @property
    def database_url(self) -> str:
        return self.asyncpg_dsn

    @property
    def asyncpg_dsn(self) -> str:
        # The credentials sit in the URL, where "/", "@", ":", "?" and "#" are
        # delimiters: a password holding one was read as host, port or query.
        # Percent-encode them; asyncpg decodes each part, so PostgreSQL
        # receives the values unchanged.
        user = quote(self.db_user, safe="")
        password = quote(self.db_password, safe="")
        database = quote(self.db_name, safe="")
        return f"postgresql://{user}:{password}@{self.db_host}:{self.db_port}/{database}"


_CONFIG_CANDIDATES = [Path("./config"), Path("/etc/akb")]


def _find_config_dir() -> Path:
    for candidate in _CONFIG_CANDIDATES:
        if (candidate / "app.yaml").exists():
            return candidate
    searched = ", ".join(str(c.resolve()) for c in _CONFIG_CANDIDATES)
    raise RuntimeError(
        "AKB config not found. Looked for app.yaml in: " + searched + ". "
        "For a new installation, use prepare-native-config and explicit "
        "initialize-postgres-native bootstrap as documented in "
        "docs/operations/native-installation.md. For an existing installation, "
        "run preserve-revision-config before upgrading; copying the template "
        "alone does not provision Native identity."
    )


def _load_settings() -> Settings:
    cfg_dir = _find_config_dir()
    merged: dict[str, object] = {}
    for name in ("app.yaml", "secret.yaml"):
        path = cfg_dir / name
        if not path.exists():
            continue
        with path.open() as f:
            try:
                data = yaml.safe_load(f) or {}
            except yaml.YAMLError as e:
                raise RuntimeError(f"Failed to parse {path}: {e}") from e
        if not isinstance(data, dict):
            raise RuntimeError(f"{path} must be a YAML mapping at the top level")
        merged.update(data)
    _reject_renamed_hmac_input(merged)
    resolved = _resolve_auth_mode_config(merged, require_mode=True)
    return Settings.model_validate(resolved)


settings = _load_settings()
