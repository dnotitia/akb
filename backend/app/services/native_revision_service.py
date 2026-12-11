"""Internal M1 native-ledger transaction substrate.

This module intentionally has no public route or compatibility composition.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import inspect
import json
import secrets
import uuid
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Protocol, runtime_checkable

import asyncpg

from app.exceptions import ConflictError, NotFoundError, ValidationError
from app.repositories.events_repo import EventBuffer, emit_event
from app.repositories.native_revision_repo import NativeRevisionRepository
from app.repositories.vault_repo import share_vault_lifecycle
from app.services import native_document_assets
from app.services.m1_reference_payload_store import (
    M1ReferencePayloadStore,
    PreparedReferencePayload,
    ReferencePayloadIntegrityError,
)
from app.services.native_payload_verification import payload_store_for_placement
from app.services.uri_service import doc_uri
from app.services.vault_write_admission import (
    acquire_given_back,
    admitted_connection,
    vault_write_admission,
)


Failpoint = Callable[[str], Awaitable[None] | None]

FAILPOINT_BOUNDARIES: Final[tuple[str, ...]] = (
    "payload.before_prepare",
    "payload.after_verified",
    "payload.after_prepare_before_tx",
    "authority.after_resource",
    "authority.after_manifest",
    "authority.after_revision",
    "authority.after_head",
    "authority.after_path",
    "authority.after_alias",
    "authority.after_activity",
    "authority.after_invalidation",
    "authority.before_commit",
    "authority.after_commit_before_response",
)
"""Every boundary name ``_hit`` dispatches, in publication order.

A failpoint is a callable that receives *every* boundary and decides for
itself which one to act on, so a misspelled name simply never fires and the
injection silently measures nothing.  Injection sites assert membership in
this tuple instead; ``_hit`` rejects a name that is missing from it so the
registry cannot drift behind the service.
"""


class TextPayloadStore(Protocol):
    async def prepare_text(
        self,
        *,
        namespace_id: uuid.UUID,
        payload: str | bytes,
        expected_digest: str | None = None,
        expected_size: int | None = None,
    ) -> PreparedReferencePayload: ...

    async def open_verified(self, payload_id: uuid.UUID) -> bytes: ...


@runtime_checkable
class TransactionAwareTextPayloadStore(TextPayloadStore, Protocol):
    """Payload-store capability for publication in a caller-owned PG TX."""

    async def prepare_text_in_conn(
        self,
        conn: asyncpg.Connection,
        *,
        namespace_id: uuid.UUID,
        payload: str | bytes,
        expected_digest: str | None = None,
        expected_size: int | None = None,
    ) -> PreparedReferencePayload: ...


@dataclass(frozen=True, slots=True)
class NativeMutationResult:
    resource_id: uuid.UUID
    revision_id: str
    parent_revision_id: str | None
    action: str
    path: str
    payload_manifest_id: uuid.UUID | None
    occurred_at: datetime
    idempotent_replay: bool = False


@dataclass(frozen=True, slots=True)
class NativeRevisionSnapshot:
    resource_id: uuid.UUID
    revision_id: str
    parent_revision_id: str | None
    surface: str
    content_profile: str
    path: str
    action: str
    occurred_at: datetime
    resource_created_at: datetime
    resource_updated_at: datetime
    payload_manifest_id: uuid.UUID
    digest: str
    byte_size: int
    encoding: str
    selected_placement: str
    verification_profile: str
    payload_bytes: bytes
    text: str


def _verify_snapshot_payload(payload_bytes: bytes, row: dict) -> str:
    """Bind verified payload bytes to manifest facts without blocking asyncio."""
    if len(payload_bytes) != row["byte_size"]:
        raise ReferencePayloadIntegrityError("Head manifest byte size mismatch")
    if hashlib.sha256(payload_bytes).hexdigest() != row["digest"]:
        raise ReferencePayloadIntegrityError("Head manifest digest mismatch")
    return payload_bytes.decode(row["encoding"], errors="strict")


def _admitted_before_preparing(method):
    """Admit a payload mutation for its Vault before it prepares the payload.

    Preparing writes the payload's row on a connection of its own, so the
    Vault's admission comes first: a refused mutation leaves no payload
    behind. The publication inside is then admitted already.
    """
    @functools.wraps(method)
    async def admitted(self, **kwargs):
        async with self._vault_write_admission(kwargs["namespace_id"], kwargs["surface"]):
            return await method(self, **kwargs)

    return admitted


@asynccontextmanager
async def _lifecycle_transaction(conn: asyncpg.Connection, namespace_id: uuid.UUID):
    """A transaction of this service, whose first lock is the Vault's lifecycle lock.

    A mutation locks its Resource first. A Vault delete locks the Vault row and
    deletes the Vault's rows, payloads and Resources among them. A mutation
    whose commit checked the deferred foreign key to a payload the delete had
    already deleted waited for the delete, while the delete waited for the
    Resource, until PostgreSQL failed one of them. The delete now waits for the
    mutation first (``share_vault_lifecycle``).

    A writer that waited for a delete finds the Vault gone here, and while the
    lock is held nothing deletes it.

    Inside a caller's transaction, a savepoint as the M1 File bridge opens, the
    lock is not taken: that caller took the Vault row, or this lock, before any
    other row, and a delete locks the Vault row after this lock, so taking it
    after the Vault row would take the two in the other order.
    """
    outermost = not conn.is_in_transaction()
    async with conn.transaction():
        if outermost:
            await share_vault_lifecycle(conn, namespace_id)
            if await conn.fetchval("SELECT 1 FROM vaults WHERE id = $1", namespace_id) is None:
                raise NotFoundError("Vault", str(namespace_id))
        yield


class NativeRevisionService:
    """Publish one Resource mutation as one PostgreSQL authority transaction."""

    def __init__(
        self,
        pool: asyncpg.Pool,
        *,
        repository: NativeRevisionRepository | None = None,
        payload_store: TextPayloadStore | None = None,
        failpoint: Failpoint | None = None,
    ):
        """Build the internal substrate.

        ``failpoint`` is a deterministic test-only hook; production
        composition must leave it unset.
        """
        self.pool = pool
        self.repository = repository or NativeRevisionRepository(pool)
        self.payload_store = payload_store or M1ReferencePayloadStore(pool)
        self.failpoint = failpoint

    async def _hit(self, name: str) -> None:
        if self.failpoint is None:
            return
        if name not in FAILPOINT_BOUNDARIES:
            raise ValueError(f"Native failpoint boundary is not registered: {name}")
        value = self.failpoint(name)
        if inspect.isawaitable(value):
            await value

    @staticmethod
    def _validate_common(
        *,
        surface: str,
        path: str,
        actor: str,
        mutation_id: uuid.UUID,
    ) -> None:
        if surface not in {"document", "file"}:
            raise ValidationError("Native Resource surface must be document or file")
        if not isinstance(path, str) or not path.strip():
            raise ValidationError("Native Resource path must be non-empty")
        if not isinstance(actor, str) or not actor.strip():
            raise ValidationError("Native mutation actor must be non-empty")
        if not isinstance(mutation_id, uuid.UUID):
            raise ValidationError("Native mutation idempotency key must be a UUID")

    @staticmethod
    def _fingerprint(
        *,
        action: str,
        namespace_id: uuid.UUID,
        surface: str,
        path: str,
        payload: PreparedReferencePayload,
        expected_revision_id: str | None,
        actor: str,
        message: str | None,
        subject: str | None,
        summary: str | None,
        requested_resource_id: uuid.UUID | None = None,
        expected_resource_id: uuid.UUID | None = None,
        allow_unavailable_asset_refs: bool = False,
    ) -> str:
        canonical = json.dumps(
            {
                "action": action,
                "namespace_id": str(namespace_id),
                "surface": surface,
                "path": path,
                "payload_digest": payload.digest,
                "payload_size": payload.byte_size,
                "expected_revision_id": expected_revision_id,
                "actor": actor,
                "message": message,
                "subject": subject,
                "summary": summary,
                "requested_resource_id": (
                    str(requested_resource_id) if requested_resource_id is not None else None
                ),
                "expected_resource_id": str(expected_resource_id) if expected_resource_id is not None else None,
                **({"allow_unavailable_asset_refs": True} if allow_unavailable_asset_refs else {}),
            },
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()

    @staticmethod
    def _lifecycle_fingerprint(
        *,
        action: str,
        namespace_id: uuid.UUID,
        surface: str,
        path: str,
        path_to: str | None,
        expected_revision_id: str | None,
        actor: str,
        message: str | None,
        subject: str | None,
        summary: str | None,
        expected_resource_id: uuid.UUID | None = None,
        retain_document_assets: bool = True,
    ) -> str:
        canonical = json.dumps(
            {
                "action": action,
                "namespace_id": str(namespace_id),
                "surface": surface,
                "path": path,
                "path_to": path_to,
                "expected_revision_id": expected_revision_id,
                "actor": actor,
                "message": message,
                "subject": subject,
                "summary": summary,
                "expected_resource_id": str(expected_resource_id) if expected_resource_id is not None else None,
                **({"retain_document_assets": False} if not retain_document_assets else {}),
            },
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()

    @staticmethod
    def _validate_expected_revision(expected_revision_id: str | None) -> None:
        if expected_revision_id is not None and (
            len(expected_revision_id) != 40 or any(ch not in "0123456789abcdef" for ch in expected_revision_id)
        ):
            raise ValidationError("Expected native Revision ID must be exactly 40 lowercase hex")

    @staticmethod
    def _validate_revision_selector(revision_id: str) -> None:
        if not 7 <= len(revision_id) <= 40 or any(ch not in "0123456789abcdef" for ch in revision_id):
            raise ValidationError("Native Revision selector must be 7..40 lowercase hex")

    @staticmethod
    def _from_row(row: dict, *, replay: bool) -> NativeMutationResult:
        return NativeMutationResult(
            resource_id=row["resource_id"],
            revision_id=row["revision_id"],
            parent_revision_id=row["parent_revision_id"],
            action=row["action"],
            path=row["path"],
            payload_manifest_id=row["payload_manifest_id"],
            occurred_at=row["occurred_at"],
            idempotent_replay=replay,
        )

    async def find_request_result(
        self, *, namespace_id: uuid.UUID, mutation_id: uuid.UUID, fingerprint: str,
    ) -> NativeMutationResult | None:
        """Read a committed receipt before the facade generates dynamic fields.

        This is internal; callers must authorize the current request first.
        Publication still checks the same identity under the mutation lock,
        so this optimistic lookup does not arbitrate concurrent requests.
        """
        async with self.pool.acquire() as conn:
            prior = await self.repository.find_mutation(conn, namespace_id, mutation_id)
        if prior is None:
            return None
        if prior["request_fingerprint"] != fingerprint:
            raise ConflictError("Native idempotency key was reused with different input")
        return self._from_row(prior, replay=True)

    @staticmethod
    def _request_fingerprint(value: str | None, fallback: str) -> str:
        # Only the trusted facade supplies this server-computed request hash.
        # Generated timestamps, paths and merged metadata are deliberately not
        # the public retry identity. Internal callers keep their payload hash.
        if value is None:
            return fallback
        if len(value) != 64 or any(ch not in "0123456789abcdef" for ch in value):
            raise ValidationError("Request fingerprint must be a SHA-256 digest")
        return value

    @staticmethod
    def _opaque_revision_id() -> str:
        # P0 froze this at random 20 bytes rendered as 40 lowercase hex.
        return secrets.token_hex(20)

    async def _allocate_revision_id(self, conn: asyncpg.Connection | None = None) -> str:
        """Reject observed collisions and retry with a fresh server token."""
        for _ in range(3):
            candidate = self._opaque_revision_id()
            if conn is None:
                async with acquire_given_back(self.pool) as acquired:
                    exists = await acquired.fetchval(
                        "SELECT EXISTS(SELECT 1 FROM native_revisions WHERE revision_id = $1)",
                        candidate,
                    )
            else:
                exists = await conn.fetchval(
                    "SELECT EXISTS(SELECT 1 FROM native_revisions WHERE revision_id = $1)",
                    candidate,
                )
            if not exists:
                return candidate
        raise ConflictError("Unable to allocate a unique native Revision ID after collisions")

    @asynccontextmanager
    async def _authority_transaction(
        self, conn: asyncpg.Connection | None, *, namespace_id: uuid.UUID, surface: str,
    ):
        """Use a caller-owned connection, or open a transaction of its own.

        A transaction of its own is admitted for the Vault first (see
        ``_vault_write_admission``), and its first lock is the Vault's
        lifecycle lock (``_lifecycle_transaction``). A caller-owned transaction
        was admitted, and holds the Vault row, through its caller.
        """
        if conn is not None:
            yield conn
            return
        async with self._admitted_connection(namespace_id, surface) as acquired:
            async with _lifecycle_transaction(acquired, namespace_id):
                yield acquired

    @staticmethod
    def _vault_write_admission(namespace_id: uuid.UUID, surface: str):
        """Admit a mutation for its Vault before it takes a pool connection.

        A Document mutation writes the Vault's event, which waits for the
        Vault's event lock; a File projection writes none.
        """
        return vault_write_admission(namespace_id if surface == "document" else None)

    def _admitted_connection(self, namespace_id: uuid.UUID, surface: str):
        """``_vault_write_admission`` and then a pool connection, given back
        before the admission (``admitted_connection``)."""
        return admitted_connection(self.pool, namespace_id if surface == "document" else None)

    async def _emit_document_change(
        self, conn: asyncpg.Connection, kind: str, *, surface: str,
        namespace_id: uuid.UUID, resource_id: uuid.UUID, path: str,
        revision_id: str, parent_revision_id: str | None, actor: str,
        old_path: str | None = None, previous_status: str | None = None,
        status: str | None = None, events: EventBuffer | None = None,
    ) -> None:
        """Publish at the authority boundary, including caller-owned TXs.

        File resources here can be searchable projections of catalog Files.
        Their public events belong to FileService, not projection rebuilds.
        A mutation replay returns before this hook; a rollback drops its event.
        With ``events``, a caller-owned transaction that still has other work
        to do collects the event and inserts it at its end.
        """
        if surface != "document":
            return
        vault = await conn.fetchval("SELECT name FROM vaults WHERE id = $1", namespace_id)
        payload = {
            "vault": vault, "path": path,
            "collection": path.rpartition("/")[0],
            "resource_id": str(resource_id), "revision_id": revision_id,
            "commit_hash": revision_id, "previous_commit": parent_revision_id,
        }
        if old_path is not None:
            payload.update(
                old_path=old_path, old_uri=doc_uri(vault, old_path),
                old_collection=old_path.rpartition("/")[0],
            )
        if kind == "document.update":
            payload.update(previous_status=previous_status, status=status)
        if events is not None:
            events.add(
                kind, vault_id=namespace_id, resource_uri=doc_uri(vault, path),
                actor_id=actor, payload=payload,
            )
            return
        await emit_event(
            conn, kind, vault_id=namespace_id, resource_uri=doc_uri(vault, path),
            actor_id=actor, payload=payload,
        )

    async def _lock_live_reference(
        self,
        conn: asyncpg.Connection,
        *,
        namespace_id: uuid.UUID,
        surface: str,
        reference: str,
        additional_paths: tuple[str, ...] = (),
        expected_resource_id: uuid.UUID | None = None,
    ) -> dict:
        """Lock one live Resource before locking every path the mutation uses.

        Alias and current-path callers therefore share one global acquisition
        order: resolve, Resource row, sorted path advisory locks, re-resolve.
        The final resolution rejects a path that was reused while the caller
        waited instead of mutating the Resource found by a stale pre-read.
        """
        resolved = await self.repository.resolve_live_reference(
            namespace_id=namespace_id,
            surface=surface,
            reference=reference,
            conn=conn,
        )
        if resolved is None:
            raise NotFoundError("Native Resource", reference)
        if expected_resource_id is not None and resolved["resource_id"] != expected_resource_id:
            raise ConflictError(
                "Native Resource conflict: expected "
                f"{expected_resource_id}, reference now resolves to {resolved['resource_id']}"
            )
        resource = await self.repository.lock_resource(conn, resolved["resource_id"])
        if resource is None or resource["lifecycle"] != "live":
            raise NotFoundError("Native Resource", reference)
        await self.repository.lock_paths(
            conn,
            namespace_id,
            surface,
            reference,
            resource["current_path"],
            *additional_paths,
        )
        confirmed = await self.repository.resolve_live_reference(
            namespace_id=namespace_id,
            surface=surface,
            reference=reference,
            conn=conn,
        )
        if confirmed is None:
            raise NotFoundError("Native Resource", reference)
        if confirmed["resource_id"] != resource["resource_id"]:
            raise ConflictError(f"Native Resource conflict: reference changed while mutation waited: {reference}")
        return resource

    @_admitted_before_preparing
    async def create_text(
        self,
        *,
        namespace_id: uuid.UUID,
        surface: str,
        path: str,
        payload: str | bytes,
        actor: str,
        mutation_id: uuid.UUID,
        resource_id: uuid.UUID | None = None,
        message: str | None = None,
        subject: str | None = None,
        summary: str | None = None,
        expected_digest: str | None = None,
        expected_size: int | None = None,
        allow_unavailable_asset_refs: bool = False,
        request_fingerprint: str | None = None,
    ) -> NativeMutationResult:
        self._validate_common(surface=surface, path=path, actor=actor, mutation_id=mutation_id)
        if resource_id is not None and not isinstance(resource_id, uuid.UUID):
            raise ValidationError("Native Resource ID must be a UUID")
        await self._hit("payload.before_prepare")
        prepared = await self.payload_store.prepare_text(
            namespace_id=namespace_id,
            payload=payload,
            expected_digest=expected_digest,
            expected_size=expected_size,
        )
        result = await self._create_prepared_text(
            namespace_id=namespace_id,
            surface=surface,
            path=path,
            actor=actor,
            mutation_id=mutation_id,
            resource_id=resource_id,
            message=message,
            subject=subject,
            summary=summary,
            prepared=prepared,
            asset_ids=await native_document_assets.image_ids(payload) if surface == "document" else set(),
            allow_unavailable_asset_refs=allow_unavailable_asset_refs,
            request_fingerprint=request_fingerprint,
        )
        await self._hit("authority.after_commit_before_response")
        return result

    async def create_text_in_conn(
        self,
        conn: asyncpg.Connection,
        *,
        namespace_id: uuid.UUID,
        surface: str,
        path: str,
        payload: str | bytes,
        actor: str,
        mutation_id: uuid.UUID,
        resource_id: uuid.UUID | None = None,
        message: str | None = None,
        subject: str | None = None,
        summary: str | None = None,
        expected_digest: str | None = None,
        expected_size: int | None = None,
        allow_unavailable_asset_refs: bool = False,
    ) -> NativeMutationResult:
        """Create text within an existing caller-owned PostgreSQL transaction."""
        if not conn.is_in_transaction():
            raise ValidationError("Transaction-aware native publication requires an active transaction")
        if not isinstance(self.payload_store, TransactionAwareTextPayloadStore):
            raise TypeError("Native publication requires a transaction-aware payload store")
        self._validate_common(surface=surface, path=path, actor=actor, mutation_id=mutation_id)
        if resource_id is not None and not isinstance(resource_id, uuid.UUID):
            raise ValidationError("Native Resource ID must be a UUID")
        await self._hit("payload.before_prepare")
        prepared = await self.payload_store.prepare_text_in_conn(
            conn,
            namespace_id=namespace_id,
            payload=payload,
            expected_digest=expected_digest,
            expected_size=expected_size,
        )
        return await self._create_prepared_text(
            namespace_id=namespace_id,
            surface=surface,
            path=path,
            actor=actor,
            mutation_id=mutation_id,
            resource_id=resource_id,
            message=message,
            subject=subject,
            summary=summary,
            prepared=prepared,
            conn=conn,
            asset_ids=await native_document_assets.image_ids(payload) if surface == "document" else set(),
            allow_unavailable_asset_refs=allow_unavailable_asset_refs,
        )

    async def _create_prepared_text(
        self,
        *,
        namespace_id: uuid.UUID,
        surface: str,
        path: str,
        actor: str,
        mutation_id: uuid.UUID,
        resource_id: uuid.UUID | None,
        message: str | None,
        subject: str | None,
        summary: str | None,
        prepared: PreparedReferencePayload,
        asset_ids: set[uuid.UUID],
        allow_unavailable_asset_refs: bool,
        conn: asyncpg.Connection | None = None,
        request_fingerprint: str | None = None,
    ) -> NativeMutationResult:
        await self._hit("payload.after_verified")
        fingerprint = self._request_fingerprint(request_fingerprint, self._fingerprint(
            action="create",
            namespace_id=namespace_id,
            surface=surface,
            path=path,
            payload=prepared,
            expected_revision_id=None,
            actor=actor,
            message=message,
            subject=subject,
            summary=summary,
            requested_resource_id=resource_id,
            allow_unavailable_asset_refs=allow_unavailable_asset_refs,
        ))
        await self._hit("payload.after_prepare_before_tx")
        result = await self._publish_create(
            namespace_id=namespace_id,
            surface=surface,
            path=path,
            actor=actor,
            mutation_id=mutation_id,
            message=message,
            subject=subject,
            summary=summary,
            prepared=prepared,
            fingerprint=fingerprint,
            resource_id=resource_id,
            conn=conn,
            asset_ids=asset_ids,
            allow_unavailable_asset_refs=allow_unavailable_asset_refs,
        )
        return result

    async def _publish_create(
        self,
        *,
        namespace_id: uuid.UUID,
        surface: str,
        path: str,
        actor: str,
        mutation_id: uuid.UUID,
        message: str | None,
        subject: str | None,
        summary: str | None,
        prepared: PreparedReferencePayload,
        fingerprint: str,
        resource_id: uuid.UUID | None,
        asset_ids: set[uuid.UUID],
        allow_unavailable_asset_refs: bool,
        conn: asyncpg.Connection | None = None,
    ) -> NativeMutationResult:
        resource_id = resource_id or uuid.uuid4()
        revision_id = await self._allocate_revision_id(conn=conn)
        manifest_id = uuid.uuid4()
        activity_id = uuid.uuid4()
        intent_id = uuid.uuid4()
        try:
            async with self._authority_transaction(
                conn, namespace_id=namespace_id, surface=surface,
            ) as conn:
                await self.repository.lock_mutation(conn, namespace_id, mutation_id)
                prior = await self.repository.find_mutation(conn, namespace_id, mutation_id)
                if prior is not None:
                    if prior["request_fingerprint"] != fingerprint:
                        raise ConflictError("Native idempotency key was reused with different input")
                    return self._from_row(prior, replay=True)

                await self.repository.lock_paths(conn, namespace_id, surface, path)
                if await self.repository.find_live_path(conn, namespace_id, surface, path) is not None:
                    raise ConflictError(f"Native Resource already exists at path: {path}")
                reused_alias = await self.repository.find_live_alias(
                    conn,
                    namespace_id=namespace_id,
                    surface=surface,
                    old_path=path,
                )

                occurred_at = datetime.now(UTC)
                await self.repository.insert_resource(
                    conn,
                    resource_id=resource_id,
                    namespace_id=namespace_id,
                    surface=surface,
                    content_profile="text",
                    path=path,
                    occurred_at=occurred_at,
                )
                await self._hit("authority.after_resource")
                await self.repository.insert_manifest(
                    conn,
                    payload_manifest_id=manifest_id,
                    namespace_id=namespace_id,
                    resource_id=resource_id,
                    payload=prepared,
                    occurred_at=occurred_at,
                )
                await self._hit("authority.after_manifest")
                await self.repository.insert_revision(
                    conn,
                    revision_id=revision_id,
                    namespace_id=namespace_id,
                    resource_id=resource_id,
                    parent_revision_id=None,
                    action="create",
                    path=path,
                    path_from=None,
                    path_to=path,
                    payload_manifest_id=manifest_id,
                    mutation_id=mutation_id,
                    request_fingerprint=fingerprint,
                    message=message,
                    subject=subject,
                    summary=summary,
                    actor=actor,
                    occurred_at=occurred_at,
                    activity_event_id=activity_id,
                    invalidation_intent_id=intent_id,
                )
                await self._hit("authority.after_revision")
                await self.repository.set_head(
                    conn,
                    resource_id=resource_id,
                    revision_id=revision_id,
                    path=path,
                    lifecycle="live",
                    occurred_at=occurred_at,
                )
                await self._hit("authority.after_head")
                if surface == "document":
                    await native_document_assets.publish(
                        conn, namespace_id=namespace_id, resource_id=resource_id,
                        path=path, revision_id=revision_id, asset_ids=asset_ids,
                        allow_unavailable=allow_unavailable_asset_refs,
                    )
                await self._hit("authority.after_path")
                if reused_alias is not None:
                    await self.repository.retire_live_alias(
                        conn,
                        namespace_id=namespace_id,
                        surface=surface,
                        old_path=path,
                        retired_revision_id=revision_id,
                        occurred_at=occurred_at,
                    )
                await self._hit("authority.after_alias")
                await self.repository.insert_activity(
                    conn,
                    activity_event_id=activity_id,
                    namespace_id=namespace_id,
                    resource_id=resource_id,
                    revision_id=revision_id,
                    action="create",
                    actor=actor,
                    subject=subject,
                    summary=summary,
                    path_from=None,
                    path_to=path,
                    occurred_at=occurred_at,
                )
                await self._emit_document_change(
                    conn, "document.put", surface=surface, namespace_id=namespace_id,
                    resource_id=resource_id, path=path, revision_id=revision_id,
                    parent_revision_id=None, actor=actor,
                )
                await self._hit("authority.after_activity")
                await self.repository.insert_invalidation_intent(
                    conn,
                    intent_id=intent_id,
                    namespace_id=namespace_id,
                    resource_id=resource_id,
                    revision_id=revision_id,
                    reason="create",
                    occurred_at=occurred_at,
                )
                await self._hit("authority.after_invalidation")
                await self._hit("authority.before_commit")
        except asyncpg.UniqueViolationError as exc:
            if exc.constraint_name == "uq_native_resources_live_path":
                raise ConflictError(f"Native Resource already exists at path: {path}") from exc
            raise
        return NativeMutationResult(
            resource_id=resource_id,
            revision_id=revision_id,
            parent_revision_id=None,
            action="create",
            path=path,
            payload_manifest_id=manifest_id,
            occurred_at=occurred_at,
        )

    @_admitted_before_preparing
    async def replace_text(
        self,
        *,
        namespace_id: uuid.UUID,
        surface: str,
        path: str,
        payload: str | bytes,
        actor: str,
        mutation_id: uuid.UUID,
        expected_revision_id: str | None = None,
        expected_resource_id: uuid.UUID | None = None,
        message: str | None = None,
        subject: str | None = None,
        summary: str | None = None,
        expected_digest: str | None = None,
        expected_size: int | None = None,
        notification_previous_status: str | None = None,
        notification_status: str | None = None,
        request_fingerprint: str | None = None,
    ) -> NativeMutationResult:
        self._validate_common(surface=surface, path=path, actor=actor, mutation_id=mutation_id)
        self._validate_expected_revision(expected_revision_id)
        await self._hit("payload.before_prepare")
        prepared = await self.payload_store.prepare_text(
            namespace_id=namespace_id,
            payload=payload,
            expected_digest=expected_digest,
            expected_size=expected_size,
        )
        await self._hit("payload.after_verified")
        fingerprint = self._request_fingerprint(request_fingerprint, self._fingerprint(
            action="replace",
            namespace_id=namespace_id,
            surface=surface,
            path=path,
            payload=prepared,
            expected_revision_id=expected_revision_id,
            actor=actor,
            message=message,
            subject=subject,
            summary=summary,
            expected_resource_id=expected_resource_id,
        ))
        await self._hit("payload.after_prepare_before_tx")
        result = await self._publish_replace(
            namespace_id=namespace_id,
            surface=surface,
            path=path,
            actor=actor,
            mutation_id=mutation_id,
            expected_revision_id=expected_revision_id,
            expected_resource_id=expected_resource_id,
            message=message,
            subject=subject,
            summary=summary,
            prepared=prepared,
            fingerprint=fingerprint,
            asset_ids=await native_document_assets.image_ids(payload) if surface == "document" else set(),
            notification_previous_status=notification_previous_status,
            notification_status=notification_status,
        )
        await self._hit("authority.after_commit_before_response")
        return result

    async def _publish_replace(
        self,
        *,
        namespace_id: uuid.UUID,
        surface: str,
        path: str,
        actor: str,
        mutation_id: uuid.UUID,
        expected_revision_id: str | None,
        expected_resource_id: uuid.UUID | None,
        message: str | None,
        subject: str | None,
        summary: str | None,
        prepared: PreparedReferencePayload,
        fingerprint: str,
        asset_ids: set[uuid.UUID],
        notification_previous_status: str | None = None,
        notification_status: str | None = None,
    ) -> NativeMutationResult:
        revision_id = await self._allocate_revision_id()
        manifest_id = uuid.uuid4()
        activity_id = uuid.uuid4()
        intent_id = uuid.uuid4()
        async with self._admitted_connection(namespace_id, surface) as conn:
            async with _lifecycle_transaction(conn, namespace_id):
                await self.repository.lock_mutation(conn, namespace_id, mutation_id)
                prior = await self.repository.find_mutation(conn, namespace_id, mutation_id)
                if prior is not None:
                    if prior["request_fingerprint"] != fingerprint:
                        raise ConflictError("Native idempotency key was reused with different input")
                    return self._from_row(prior, replay=True)

                resource = await self._lock_live_reference(
                    conn,
                    namespace_id=namespace_id,
                    surface=surface,
                    reference=path,
                    expected_resource_id=expected_resource_id,
                )
                current_path = resource["current_path"]
                parent_revision_id = resource["head_revision_id"]
                if expected_revision_id is not None and expected_revision_id != parent_revision_id:
                    raise ConflictError(
                        "Native Revision conflict: expected "
                        f"{expected_revision_id}, current Head is {parent_revision_id}"
                    )
                resource_id = resource["resource_id"]

                previous_ids = (
                    await native_document_assets.locked_head_image_ids(conn, self.repository, resource_id)
                    if surface == "document" else set()
                )

                occurred_at = datetime.now(UTC)
                await self.repository.insert_manifest(
                    conn,
                    payload_manifest_id=manifest_id,
                    namespace_id=namespace_id,
                    resource_id=resource_id,
                    payload=prepared,
                    occurred_at=occurred_at,
                )
                await self._hit("authority.after_manifest")
                await self.repository.insert_revision(
                    conn,
                    revision_id=revision_id,
                    namespace_id=namespace_id,
                    resource_id=resource_id,
                    parent_revision_id=parent_revision_id,
                    action="replace",
                    path=current_path,
                    path_from=None,
                    path_to=None,
                    payload_manifest_id=manifest_id,
                    mutation_id=mutation_id,
                    request_fingerprint=fingerprint,
                    message=message,
                    subject=subject,
                    summary=summary,
                    actor=actor,
                    occurred_at=occurred_at,
                    activity_event_id=activity_id,
                    invalidation_intent_id=intent_id,
                )
                await self._hit("authority.after_revision")
                await self.repository.set_head(
                    conn,
                    resource_id=resource_id,
                    revision_id=revision_id,
                    path=current_path,
                    lifecycle="live",
                    occurred_at=occurred_at,
                )
                await self._hit("authority.after_head")
                if surface == "document":
                    await native_document_assets.publish(
                        conn, namespace_id=namespace_id, resource_id=resource_id,
                        path=current_path, revision_id=revision_id, asset_ids=asset_ids,
                        previous_ids=previous_ids, previous_revision_id=parent_revision_id,
                    )
                await self._hit("authority.after_path")
                await self.repository.insert_activity(
                    conn,
                    activity_event_id=activity_id,
                    namespace_id=namespace_id,
                    resource_id=resource_id,
                    revision_id=revision_id,
                    action="replace",
                    actor=actor,
                    subject=subject,
                    summary=summary,
                    path_from=None,
                    path_to=None,
                    occurred_at=occurred_at,
                )
                await self._emit_document_change(
                    conn, "document.update", surface=surface, namespace_id=namespace_id,
                    resource_id=resource_id, path=current_path, revision_id=revision_id,
                    parent_revision_id=parent_revision_id, actor=actor,
                    previous_status=notification_previous_status, status=notification_status,
                )
                await self._hit("authority.after_activity")
                await self.repository.insert_invalidation_intent(
                    conn,
                    intent_id=intent_id,
                    namespace_id=namespace_id,
                    resource_id=resource_id,
                    revision_id=revision_id,
                    reason="replace",
                    occurred_at=occurred_at,
                )
                await self._hit("authority.after_invalidation")
                await self._hit("authority.before_commit")
        return NativeMutationResult(
            resource_id=resource_id,
            revision_id=revision_id,
            parent_revision_id=parent_revision_id,
            action="replace",
            path=current_path,
            payload_manifest_id=manifest_id,
            occurred_at=occurred_at,
        )

    @_admitted_before_preparing
    async def restore_text(
        self,
        *,
        namespace_id: uuid.UUID,
        surface: str,
        path: str,
        payload: str | bytes,
        actor: str,
        mutation_id: uuid.UUID,
        expected_revision_id: str,
        expected_resource_id: uuid.UUID,
        message: str | None = None,
        subject: str | None = None,
        summary: str | None = None,
        expected_digest: str | None = None,
        expected_size: int | None = None,
    ) -> NativeMutationResult:
        """Restore a deleted Resource without discarding its immutable history.

        Restoration is intentionally a ``replace`` Revision: the Resource has
        a parent and receives a new verified payload, while its stable identity
        remains unchanged.  The current path must still be the tombstoned path;
        callers may issue an ordinary move after restoration when needed.
        """
        self._validate_common(surface=surface, path=path, actor=actor, mutation_id=mutation_id)
        self._validate_expected_revision(expected_revision_id)
        if not isinstance(expected_resource_id, uuid.UUID):
            raise ValidationError("Native Resource ID must be a UUID")
        await self._hit("payload.before_prepare")
        prepared = await self.payload_store.prepare_text(
            namespace_id=namespace_id,
            payload=payload,
            expected_digest=expected_digest,
            expected_size=expected_size,
        )
        await self._hit("payload.after_verified")
        fingerprint = self._fingerprint(
            action="replace",
            namespace_id=namespace_id,
            surface=surface,
            path=path,
            payload=prepared,
            expected_revision_id=expected_revision_id,
            actor=actor,
            message=message,
            subject=subject,
            summary=summary,
            expected_resource_id=expected_resource_id,
        )
        await self._hit("payload.after_prepare_before_tx")
        result = await self._publish_restore(
            namespace_id=namespace_id,
            surface=surface,
            path=path,
            actor=actor,
            mutation_id=mutation_id,
            expected_revision_id=expected_revision_id,
            expected_resource_id=expected_resource_id,
            message=message,
            subject=subject,
            summary=summary,
            prepared=prepared,
            fingerprint=fingerprint,
            asset_ids=await native_document_assets.image_ids(payload) if surface == "document" else set(),
        )
        await self._hit("authority.after_commit_before_response")
        return result

    async def _publish_restore(
        self,
        *,
        namespace_id: uuid.UUID,
        surface: str,
        path: str,
        actor: str,
        mutation_id: uuid.UUID,
        expected_revision_id: str,
        expected_resource_id: uuid.UUID,
        message: str | None,
        subject: str | None,
        summary: str | None,
        prepared: PreparedReferencePayload,
        fingerprint: str,
        asset_ids: set[uuid.UUID],
    ) -> NativeMutationResult:
        revision_id = await self._allocate_revision_id()
        manifest_id = uuid.uuid4()
        activity_id = uuid.uuid4()
        intent_id = uuid.uuid4()
        try:
            async with self._admitted_connection(namespace_id, surface) as conn:
                async with _lifecycle_transaction(conn, namespace_id):
                    await self.repository.lock_mutation(conn, namespace_id, mutation_id)
                    prior = await self.repository.find_mutation(conn, namespace_id, mutation_id)
                    if prior is not None:
                        if prior["request_fingerprint"] != fingerprint:
                            raise ConflictError(
                                "Native idempotency key was reused with different input"
                            )
                        return self._from_row(prior, replay=True)

                    resource = await self.repository.lock_resource(conn, expected_resource_id)
                    if resource is None:
                        raise NotFoundError("Native Resource", str(expected_resource_id))
                    if (
                        resource["namespace_id"] != namespace_id
                        or resource["surface"] != surface
                    ):
                        raise NotFoundError("Native Resource", str(expected_resource_id))
                    if resource["lifecycle"] != "deleted":
                        raise ConflictError("Native Resource is not deleted")
                    if resource["current_path"] != path:
                        raise ConflictError(
                            "Native restore path must match the tombstoned Resource path"
                        )
                    parent_revision_id = resource["head_revision_id"]
                    if parent_revision_id != expected_revision_id:
                        raise ConflictError(
                            "Native Revision conflict: expected "
                            f"{expected_revision_id}, current Head is {parent_revision_id}"
                        )

                    await self.repository.lock_paths(conn, namespace_id, surface, path)
                    live_owner = await self.repository.find_live_path(
                        conn, namespace_id, surface, path,
                    )
                    if live_owner is not None:
                        raise ConflictError(f"Native Resource already exists at path: {path}")
                    reused_alias = await self.repository.find_live_alias(
                        conn,
                        namespace_id=namespace_id,
                        surface=surface,
                        old_path=path,
                    )

                    occurred_at = datetime.now(UTC)
                    await self.repository.insert_manifest(
                        conn,
                        payload_manifest_id=manifest_id,
                        namespace_id=namespace_id,
                        resource_id=expected_resource_id,
                        payload=prepared,
                        occurred_at=occurred_at,
                    )
                    await self._hit("authority.after_manifest")
                    await self.repository.insert_revision(
                        conn,
                        revision_id=revision_id,
                        namespace_id=namespace_id,
                        resource_id=expected_resource_id,
                        parent_revision_id=parent_revision_id,
                        action="replace",
                        path=path,
                        path_from=None,
                        path_to=None,
                        payload_manifest_id=manifest_id,
                        mutation_id=mutation_id,
                        request_fingerprint=fingerprint,
                        message=message,
                        subject=subject,
                        summary=summary,
                        actor=actor,
                        occurred_at=occurred_at,
                        activity_event_id=activity_id,
                        invalidation_intent_id=intent_id,
                    )
                    await self._hit("authority.after_revision")
                    await self.repository.set_head(
                        conn,
                        resource_id=expected_resource_id,
                        revision_id=revision_id,
                        path=path,
                        lifecycle="live",
                        occurred_at=occurred_at,
                    )
                    await self._hit("authority.after_head")
                    if surface == "document":
                        await native_document_assets.publish(
                            conn, namespace_id=namespace_id, resource_id=expected_resource_id,
                            path=path, revision_id=revision_id, asset_ids=asset_ids,
                        )
                    await self._hit("authority.after_path")
                    if reused_alias is not None:
                        await self.repository.retire_live_alias(
                            conn,
                            namespace_id=namespace_id,
                            surface=surface,
                            old_path=path,
                            retired_revision_id=revision_id,
                            occurred_at=occurred_at,
                        )
                    await self._hit("authority.after_alias")
                    await self.repository.insert_activity(
                        conn,
                        activity_event_id=activity_id,
                        namespace_id=namespace_id,
                        resource_id=expected_resource_id,
                        revision_id=revision_id,
                        action="replace",
                        actor=actor,
                        subject=subject,
                        summary=summary,
                        path_from=None,
                        path_to=None,
                        occurred_at=occurred_at,
                    )
                    await self._emit_document_change(
                        conn, "document.restore", surface=surface, namespace_id=namespace_id,
                        resource_id=expected_resource_id, path=path, revision_id=revision_id,
                        parent_revision_id=parent_revision_id, actor=actor,
                    )
                    await self._hit("authority.after_activity")
                    await self.repository.insert_invalidation_intent(
                        conn,
                        intent_id=intent_id,
                        namespace_id=namespace_id,
                        resource_id=expected_resource_id,
                        revision_id=revision_id,
                        reason="replace",
                        occurred_at=occurred_at,
                    )
                    await self._hit("authority.after_invalidation")
                    await self._hit("authority.before_commit")
        except asyncpg.UniqueViolationError as exc:
            if exc.constraint_name == "uq_native_resources_live_path":
                raise ConflictError(f"Native Resource already exists at path: {path}") from exc
            raise
        return NativeMutationResult(
            resource_id=expected_resource_id,
            revision_id=revision_id,
            parent_revision_id=parent_revision_id,
            action="replace",
            path=path,
            payload_manifest_id=manifest_id,
            occurred_at=occurred_at,
        )

    async def move_text(
        self,
        *,
        namespace_id: uuid.UUID,
        surface: str,
        path: str,
        path_to: str,
        actor: str,
        mutation_id: uuid.UUID,
        expected_revision_id: str | None = None,
        expected_resource_id: uuid.UUID | None = None,
        message: str | None = None,
        subject: str | None = None,
        summary: str | None = None,
    ) -> NativeMutationResult:
        self._validate_common(
            surface=surface,
            path=path,
            actor=actor,
            mutation_id=mutation_id,
        )
        if not isinstance(path_to, str) or not path_to.strip():
            raise ValidationError("Native Resource destination path must be non-empty")
        if path_to == path:
            raise ValidationError("Native Resource move is a no-op")
        self._validate_expected_revision(expected_revision_id)
        fingerprint = self._lifecycle_fingerprint(
            action="move",
            namespace_id=namespace_id,
            surface=surface,
            path=path,
            path_to=path_to,
            expected_revision_id=expected_revision_id,
            actor=actor,
            message=message,
            subject=subject,
            summary=summary,
            expected_resource_id=expected_resource_id,
        )
        result = await self._publish_move(
            namespace_id=namespace_id,
            surface=surface,
            path=path,
            path_to=path_to,
            actor=actor,
            mutation_id=mutation_id,
            expected_revision_id=expected_revision_id,
            expected_resource_id=expected_resource_id,
            message=message,
            subject=subject,
            summary=summary,
            fingerprint=fingerprint,
        )
        await self._hit("authority.after_commit_before_response")
        return result

    async def _publish_move(
        self,
        *,
        namespace_id: uuid.UUID,
        surface: str,
        path: str,
        path_to: str,
        actor: str,
        mutation_id: uuid.UUID,
        expected_revision_id: str | None,
        expected_resource_id: uuid.UUID | None,
        message: str | None,
        subject: str | None,
        summary: str | None,
        fingerprint: str,
    ) -> NativeMutationResult:
        revision_id = await self._allocate_revision_id()
        manifest_id = uuid.uuid4()
        activity_id = uuid.uuid4()
        intent_id = uuid.uuid4()
        try:
            async with self._admitted_connection(namespace_id, surface) as conn:
                async with _lifecycle_transaction(conn, namespace_id):
                    await self.repository.lock_mutation(conn, namespace_id, mutation_id)
                    prior = await self.repository.find_mutation(conn, namespace_id, mutation_id)
                    if prior is not None:
                        if prior["request_fingerprint"] != fingerprint:
                            raise ConflictError("Native idempotency key was reused with different input")
                        return self._from_row(prior, replay=True)

                    resource = await self._lock_live_reference(
                        conn,
                        namespace_id=namespace_id,
                        surface=surface,
                        reference=path,
                        additional_paths=(path_to,),
                        expected_resource_id=expected_resource_id,
                    )
                    resource_id = resource["resource_id"]
                    old_path = resource["current_path"]
                    parent_revision_id = resource["head_revision_id"]
                    if expected_revision_id is not None and expected_revision_id != parent_revision_id:
                        raise ConflictError(
                            "Native Revision conflict: expected "
                            f"{expected_revision_id}, current Head is {parent_revision_id}"
                        )
                    if path_to == old_path:
                        raise ValidationError("Native Resource move is a no-op")
                    destination = await self.repository.find_live_path(
                        conn,
                        namespace_id,
                        surface,
                        path_to,
                    )
                    if destination is not None and destination["resource_id"] != resource_id:
                        raise ConflictError(f"Native Resource already exists at path: {path_to}")
                    destination_alias = await self.repository.find_live_alias(
                        conn,
                        namespace_id=namespace_id,
                        surface=surface,
                        old_path=path_to,
                    )
                    if destination_alias is not None and destination_alias["resource_id"] != resource_id:
                        raise ConflictError(f"Native Resource alias already owns path: {path_to}")

                    head = await self.repository.get_resource_head(
                        resource_id=resource_id,
                        conn=conn,
                    )
                    if head is None or head["payload_manifest_id"] is None:
                        raise ReferencePayloadIntegrityError("Live native Head does not pin a payload manifest")
                    asset_ids = (
                        await native_document_assets.locked_head_image_ids(conn, self.repository, resource_id)
                        if surface == "document" else set()
                    )
                    occurred_at = datetime.now(UTC)
                    await self.repository.copy_manifest(
                        conn,
                        source_manifest_id=head["payload_manifest_id"],
                        payload_manifest_id=manifest_id,
                        resource_id=resource_id,
                        occurred_at=occurred_at,
                    )
                    await self._hit("authority.after_manifest")
                    await self.repository.insert_revision(
                        conn,
                        revision_id=revision_id,
                        namespace_id=namespace_id,
                        resource_id=resource_id,
                        parent_revision_id=parent_revision_id,
                        action="move",
                        path=path_to,
                        path_from=old_path,
                        path_to=path_to,
                        payload_manifest_id=manifest_id,
                        mutation_id=mutation_id,
                        request_fingerprint=fingerprint,
                        message=message,
                        subject=subject,
                        summary=summary,
                        actor=actor,
                        occurred_at=occurred_at,
                        activity_event_id=activity_id,
                        invalidation_intent_id=intent_id,
                    )
                    await self._hit("authority.after_revision")
                    await self.repository.set_head(
                        conn,
                        resource_id=resource_id,
                        revision_id=revision_id,
                        path=path_to,
                        lifecycle="live",
                        occurred_at=occurred_at,
                    )
                    await self._hit("authority.after_head")
                    await self._hit("authority.after_path")
                    if destination_alias is not None:
                        await self.repository.retire_live_alias(
                            conn,
                            namespace_id=namespace_id,
                            surface=surface,
                            old_path=path_to,
                            retired_revision_id=revision_id,
                            occurred_at=occurred_at,
                        )
                    await self.repository.insert_path_alias(
                        conn,
                        namespace_id=namespace_id,
                        surface=surface,
                        old_path=old_path,
                        resource_id=resource_id,
                        created_revision_id=revision_id,
                        occurred_at=occurred_at,
                    )
                    await self._hit("authority.after_alias")
                    if surface == "document":
                        await native_document_assets.publish(
                            conn, namespace_id=namespace_id, resource_id=resource_id,
                            path=path_to, revision_id=revision_id, asset_ids=asset_ids,
                            previous_ids=asset_ids, previous_revision_id=parent_revision_id,
                            previous_path=old_path,
                        )
                    await self.repository.insert_activity(
                        conn,
                        activity_event_id=activity_id,
                        namespace_id=namespace_id,
                        resource_id=resource_id,
                        revision_id=revision_id,
                        action="move",
                        actor=actor,
                        subject=subject,
                        summary=summary,
                        path_from=old_path,
                        path_to=path_to,
                        occurred_at=occurred_at,
                    )
                    await self._emit_document_change(
                        conn, "document.move", surface=surface, namespace_id=namespace_id,
                        resource_id=resource_id, path=path_to, revision_id=revision_id,
                        parent_revision_id=parent_revision_id, actor=actor, old_path=old_path,
                    )
                    await self._hit("authority.after_activity")
                    await self.repository.insert_invalidation_intent(
                        conn,
                        intent_id=intent_id,
                        namespace_id=namespace_id,
                        resource_id=resource_id,
                        revision_id=revision_id,
                        reason="move",
                        occurred_at=occurred_at,
                    )
                    await self._hit("authority.after_invalidation")
                    await self._hit("authority.before_commit")
        except asyncpg.UniqueViolationError as exc:
            if exc.constraint_name in {
                "uq_native_resources_live_path",
                "uq_native_resource_path_aliases_live",
            }:
                raise ConflictError(f"Native Resource already exists at path: {path_to}") from exc
            raise
        return NativeMutationResult(
            resource_id=resource_id,
            revision_id=revision_id,
            parent_revision_id=parent_revision_id,
            action="move",
            path=path_to,
            payload_manifest_id=manifest_id,
            occurred_at=occurred_at,
        )

    async def delete_resource(
        self,
        *,
        namespace_id: uuid.UUID,
        surface: str,
        path: str,
        actor: str,
        mutation_id: uuid.UUID,
        expected_revision_id: str | None = None,
        expected_resource_id: uuid.UUID | None = None,
        message: str | None = None,
        subject: str | None = None,
        summary: str | None = None,
        retain_document_assets: bool = True,
        conn: asyncpg.Connection | None = None,
        events: EventBuffer | None = None,
    ) -> NativeMutationResult:
        """Delete one live Resource.

        With ``conn`` the delete runs in that caller-owned transaction, which
        commits it, and ``events`` then collects its event for the caller to
        insert at the end (see ``_emit_document_change``). ``events`` needs
        ``conn``: without it the delete would commit in a transaction of its
        own while its event waited in the caller's buffer.
        """
        if conn is not None and not conn.is_in_transaction():
            raise ValidationError("Transaction-aware native deletion requires an active transaction")
        if events is not None and conn is None:
            raise ValidationError("Collecting a native delete's event requires the caller's transaction")
        self._validate_common(
            surface=surface,
            path=path,
            actor=actor,
            mutation_id=mutation_id,
        )
        self._validate_expected_revision(expected_revision_id)
        fingerprint = self._lifecycle_fingerprint(
            action="delete",
            namespace_id=namespace_id,
            surface=surface,
            path=path,
            path_to=None,
            expected_revision_id=expected_revision_id,
            actor=actor,
            message=message,
            subject=subject,
            summary=summary,
            expected_resource_id=expected_resource_id,
            retain_document_assets=retain_document_assets,
        )
        result = await self._publish_delete(
            namespace_id=namespace_id,
            surface=surface,
            path=path,
            actor=actor,
            mutation_id=mutation_id,
            expected_revision_id=expected_revision_id,
            expected_resource_id=expected_resource_id,
            message=message,
            subject=subject,
            summary=summary,
            fingerprint=fingerprint,
            retain_document_assets=retain_document_assets,
            conn=conn,
            events=events,
        )
        await self._hit("authority.after_commit_before_response")
        return result

    async def _publish_delete(
        self,
        *,
        namespace_id: uuid.UUID,
        surface: str,
        path: str,
        actor: str,
        mutation_id: uuid.UUID,
        expected_revision_id: str | None,
        expected_resource_id: uuid.UUID | None,
        message: str | None,
        subject: str | None,
        summary: str | None,
        fingerprint: str,
        retain_document_assets: bool,
        conn: asyncpg.Connection | None = None,
        events: EventBuffer | None = None,
    ) -> NativeMutationResult:
        revision_id = await self._allocate_revision_id(conn=conn)
        activity_id = uuid.uuid4()
        intent_id = uuid.uuid4()
        async with self._authority_transaction(
            conn, namespace_id=namespace_id, surface=surface,
        ) as conn:
            await self.repository.lock_mutation(conn, namespace_id, mutation_id)
            prior = await self.repository.find_mutation(conn, namespace_id, mutation_id)
            if prior is not None:
                if prior["request_fingerprint"] != fingerprint:
                    raise ConflictError("Native idempotency key was reused with different input")
                return self._from_row(prior, replay=True)

            resource = await self._lock_live_reference(
                conn,
                namespace_id=namespace_id,
                surface=surface,
                reference=path,
                expected_resource_id=expected_resource_id,
            )
            resource_id = resource["resource_id"]
            current_path = resource["current_path"]
            parent_revision_id = resource["head_revision_id"]
            if expected_revision_id is not None and expected_revision_id != parent_revision_id:
                raise ConflictError(
                    "Native Revision conflict: expected "
                    f"{expected_revision_id}, current Head is {parent_revision_id}"
                )
            occurred_at = datetime.now(UTC)
            await self.repository.insert_revision(
                conn,
                revision_id=revision_id,
                namespace_id=namespace_id,
                resource_id=resource_id,
                parent_revision_id=parent_revision_id,
                action="delete",
                path=current_path,
                path_from=None,
                path_to=None,
                payload_manifest_id=None,
                mutation_id=mutation_id,
                request_fingerprint=fingerprint,
                message=message,
                subject=subject,
                summary=summary,
                actor=actor,
                occurred_at=occurred_at,
                activity_event_id=activity_id,
                invalidation_intent_id=intent_id,
            )
            await self._hit("authority.after_revision")
            if surface == "document" and retain_document_assets:
                asset_ids = await native_document_assets.locked_head_image_ids(conn, self.repository, resource_id)
                await native_document_assets.retain_for_delete(
                    conn, namespace_id=namespace_id, resource_id=resource_id,
                    path=current_path, revision_id=parent_revision_id, asset_ids=asset_ids,
                )
            await self.repository.set_head(
                conn,
                resource_id=resource_id,
                revision_id=revision_id,
                path=current_path,
                lifecycle="deleted",
                occurred_at=occurred_at,
            )
            await self._hit("authority.after_head")
            await self._hit("authority.after_path")
            await self.repository.retire_resource_aliases(
                conn,
                namespace_id=namespace_id,
                surface=surface,
                resource_id=resource_id,
                retired_revision_id=revision_id,
                occurred_at=occurred_at,
            )
            await self._hit("authority.after_alias")
            await self.repository.insert_activity(
                conn,
                activity_event_id=activity_id,
                namespace_id=namespace_id,
                resource_id=resource_id,
                revision_id=revision_id,
                action="delete",
                actor=actor,
                subject=subject,
                summary=summary,
                path_from=None,
                path_to=None,
                occurred_at=occurred_at,
            )
            await self._emit_document_change(
                conn, "document.delete", surface=surface, namespace_id=namespace_id,
                resource_id=resource_id, path=current_path, revision_id=revision_id,
                parent_revision_id=parent_revision_id, actor=actor, events=events,
            )
            await self._hit("authority.after_activity")
            await self.repository.insert_invalidation_intent(
                conn,
                intent_id=intent_id,
                namespace_id=namespace_id,
                resource_id=resource_id,
                revision_id=revision_id,
                reason="delete",
                occurred_at=occurred_at,
            )
            await self._hit("authority.after_invalidation")
            await self._hit("authority.before_commit")
        return NativeMutationResult(
            resource_id=resource_id,
            revision_id=revision_id,
            parent_revision_id=parent_revision_id,
            action="delete",
            path=current_path,
            payload_manifest_id=None,
            occurred_at=occurred_at,
        )

    async def get_current(
        self,
        *,
        namespace_id: uuid.UUID,
        surface: str,
        path: str,
    ) -> NativeRevisionSnapshot:
        row = await self.repository.get_current(
            namespace_id=namespace_id,
            surface=surface,
            path=path,
        )
        if row is None:
            raise NotFoundError("Native Resource", path)
        return await self._snapshot_from_row(row)

    async def get_current_reference(
        self,
        *,
        namespace_id: uuid.UUID,
        surface: str,
        reference: str,
    ) -> NativeRevisionSnapshot:
        resource = await self.repository.resolve_live_reference(
            namespace_id=namespace_id,
            surface=surface,
            reference=reference,
        )
        if resource is None:
            raise NotFoundError("Native Resource", reference)
        row = await self.repository.get_resource_head(resource_id=resource["resource_id"])
        if row is None or row["lifecycle"] != "live":
            raise NotFoundError("Native Resource", reference)
        return await self._snapshot_from_row(row)

    async def get_current_resource(
        self,
        *,
        namespace_id: uuid.UUID,
        surface: str,
        resource_id: uuid.UUID,
    ) -> NativeRevisionSnapshot:
        """Read the current Head while preserving Resource identity."""
        row = await self.repository.get_resource_head(resource_id=resource_id)
        if (
            row is None
            or row["namespace_id"] != namespace_id
            or row["surface"] != surface
            or row["lifecycle"] != "live"
        ):
            raise NotFoundError("Native Resource", str(resource_id))
        return await self._snapshot_from_row(row)

    async def get_revision(
        self,
        *,
        namespace_id: uuid.UUID,
        surface: str,
        reference: str,
        revision_id: str,
    ) -> NativeRevisionSnapshot:
        self._validate_revision_selector(revision_id)
        resource = await self.repository.resolve_live_reference(
            namespace_id=namespace_id,
            surface=surface,
            reference=reference,
        )
        if resource is None:
            raise NotFoundError("Native Resource", reference)
        row = await self.repository.get_revision(
            resource_id=resource["resource_id"],
            revision_id=revision_id,
        )
        if row is None or row["namespace_id"] != namespace_id or row["surface"] != surface:
            raise NotFoundError("Native Revision", revision_id)
        if row["payload_manifest_id"] is None:
            raise NotFoundError("Native Revision payload", revision_id)
        row["path"] = row["path_at_revision"]
        return await self._snapshot_from_row(row)

    async def get_resource_revision(
        self,
        *,
        namespace_id: uuid.UUID,
        surface: str,
        resource_id: uuid.UUID,
        revision_id: str,
    ) -> NativeRevisionSnapshot:
        """Read an exact committed Revision without relying on a mutable path."""
        self._validate_expected_revision(revision_id)
        row = await self.repository.get_revision(
            resource_id=resource_id,
            revision_id=revision_id,
        )
        if row is None or row["namespace_id"] != namespace_id or row["surface"] != surface:
            raise NotFoundError("Native Revision", revision_id)
        if row["payload_manifest_id"] is None:
            raise NotFoundError("Native Revision payload", revision_id)
        row["path"] = row["path_at_revision"]
        return await self._snapshot_from_row(row)

    async def list_history(
        self,
        *,
        namespace_id: uuid.UUID,
        surface: str,
        reference: str,
        limit: int,
    ) -> tuple[dict, list[dict]]:
        resource = await self.repository.resolve_live_reference(
            namespace_id=namespace_id,
            surface=surface,
            reference=reference,
        )
        if resource is None:
            raise NotFoundError("Native Resource", reference)
        rows = await self.repository.list_history(
            resource_id=resource["resource_id"],
            limit=limit,
        )
        return resource, rows

    def _read_store(self, selected_placement: str) -> TextPayloadStore:
        """Select the verified adapter this Revision's manifest actually names.

        Writes keep using the configured ``payload_store``; reads must follow
        the immutable placement recorded at publication time. Since P1 put
        facade Documents on the PostgreSQL BodyStore, one namespace can hold
        both historical ``m1-reference-payload-v1`` bodies and new
        ``pg-bodystore-v1`` bodies, and each adapter's ``_verify_row`` refuses
        the other's placement — so a single hardcoded reader would fail closed
        on half of a mixed corpus.

        A store that declares no placement is an injected test double; it is
        used as-is instead of being replaced by a real adapter.
        """
        configured = getattr(self.payload_store, "selected_placement", None)
        if configured is None or configured == selected_placement:
            return self.payload_store
        return payload_store_for_placement(self.pool, selected_placement)

    async def list_live_head_snapshots(
        self,
        *,
        namespace_id: uuid.UUID,
        surface: str,
        path_like: str | None = None,
        max_slashes: int | None = None,
        resource_ids: list[uuid.UUID] | None = None,
        paths: list[str] | None = None,
        excluded_paths: list[str] | None = None,
        before: tuple[datetime, uuid.UUID] | None = None,
        limit: int | None = None,
        conn: asyncpg.Connection | None = None,
    ) -> list[NativeRevisionSnapshot]:
        """Read and verify every live Head under a namespace in one query.

        Equivalent to ``get_resource_revision`` per live Head, newest first,
        with the same fail-closed checks: store-row verification by the
        placement's own adapter, then the manifest binding.  Bulk readers such
        as browse would otherwise pay several sequential round-trips per
        Resource.
        """
        bounded: dict[str, Any] = {}
        for key, value in (("resource_ids", resource_ids), ("paths", paths), ("excluded_paths", excluded_paths),
                           ("before", before), ("limit", limit), ("conn", conn)):
            if value is not None:
                bounded[key] = value
        rows = await self.repository.list_live_heads_with_payloads(
            namespace_id=namespace_id,
            surface=surface,
            path_like=path_like,
            max_slashes=max_slashes,
            **bounded,
        )
        for row in rows:
            if row["revision_id"] is None:
                raise NotFoundError("Native Revision", row["head_revision_id"])
            if row["payload_manifest_id"] is None:
                raise NotFoundError("Native Revision payload", row["revision_id"])
            row["path"] = row["path_at_revision"]
        stores = [self._read_store(row["selected_placement"]) for row in rows]
        if not all(hasattr(type(store), "_verify_row") for store in stores):
            # An injected test double only offers ``open_verified``.
            return [await self._snapshot_from_row(row) for row in rows]
        return await asyncio.to_thread(self._verify_head_rows, rows, stores)

    @staticmethod
    def _verify_head_rows(rows: list[dict], stores: list) -> list[NativeRevisionSnapshot]:
        snapshots = []
        for row, store in zip(rows, stores, strict=True):
            if row["private_locator"] is None:
                raise ReferencePayloadIntegrityError("Live native Head does not pin a payload manifest")
            if row["payload_payload_id"] is None:
                raise ReferencePayloadIntegrityError(
                    f"Native payload is missing: {row['private_locator']}"
                )
            stored = {
                key: row[f"payload_{key}"]
                for key in (
                    "payload_id", "namespace_id", "content_profile", "digest",
                    "byte_size", "encoding", "selected_placement",
                    "verification_profile", "canonical_bytes",
                )
            }
            payload_bytes = type(store)._verify_row(stored)
            text = _verify_snapshot_payload(payload_bytes, row)
            snapshots.append(_snapshot(row, payload_bytes, text))
        return snapshots

    async def _snapshot_from_row(self, row: dict) -> NativeRevisionSnapshot:
        if row["payload_manifest_id"] is None or row["private_locator"] is None:
            raise ReferencePayloadIntegrityError("Live native Head does not pin a payload manifest")
        store = self._read_store(row["selected_placement"])
        payload_bytes = await store.open_verified(row["private_locator"])
        text = await asyncio.to_thread(_verify_snapshot_payload, payload_bytes, row)
        return _snapshot(row, payload_bytes, text)


def _snapshot(row: dict, payload_bytes: bytes, text: str) -> NativeRevisionSnapshot:
    return NativeRevisionSnapshot(
        resource_id=row["resource_id"],
        revision_id=row["revision_id"],
        parent_revision_id=row["parent_revision_id"],
        surface=row["surface"],
        content_profile=row["content_profile"],
        path=row["path"],
        action=row["action"],
        occurred_at=row["occurred_at"],
        resource_created_at=row["resource_created_at"],
        resource_updated_at=row["resource_updated_at"],
        payload_manifest_id=row["payload_manifest_id"],
        digest=row["digest"],
        byte_size=row["byte_size"],
        encoding=row["encoding"],
        selected_placement=row["selected_placement"],
        verification_profile=row["verification_profile"],
        payload_bytes=payload_bytes,
        text=text,
    )
