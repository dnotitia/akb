"""Document compatibility facade over the native ledger.

The public Document models intentionally keep their historical commit-shaped
field names. New Native revisions use opaque Revision tokens. Existing-database
cutovers may retain frozen historical Git selectors; their Git reader is
constructed lazily only for an immutable completed bridge mapping. Current
heads and all new writes remain Native-only, and this service never writes the
legacy document projection.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, NoReturn
from app.services.role_authority import role_authority_transaction
from app.services.search_filters import ArchiveScope

import asyncpg

from app.db.postgres import get_pool
from app.models.document_preconditions import validate_token, validate_update_preconditions
from app.exceptions import (
    AKBError,
    ConflictError,
    DocumentTitleConflictError,
    NotFoundError,
    ValidationError,
    VaultNameUnavailableError,
)
from app.models.document import (
    DOC_STATUSES,
    BrowseContext,
    BrowseItem,
    BrowseResponse,
    DocumentPutRequest,
    DocumentPutResponse,
    DocumentResponse,
    TitleConflictPolicy,
    DocumentUpdateRequest,
)
from app.repositories import table_data_repo, table_registry_repo, vault_files_repo
from app.repositories.document_repo import CollectionRepository
from app.repositories.native_revision_migration_repo import (
    BridgeBodyIntegrityError,
    LegacyRevisionMapping,
    NativeRevisionMigrationRepository,
)
from app.repositories.native_revision_repo import (
    NativeRevisionRepository,
    NativeRevisionSelectorAmbiguousError,
)
from app.repositories.vault_repo import VaultRepository, share_vault_lifecycle
from app.services import document_counters, skill_policy
from app.services.access_service import checked_vault_id
from app.services.document_idempotency import DocumentIdempotency
from app.services.document_service import (
    EditError,
    DocumentService,
    _body_content_hash,
    _build_frontmatter,
    build_vault_skill_seed_request,
    _certified_content_hash,
    _compose_markdown,
    _parse_markdown,
    newest_public_slug,
    validate_vault_name,
)
from app.services.git_service import GitService
from app.services.m1_pg_body_store import M1PgBodyStore
from app.services.kg_service import (
    sync_native_document_edge_uris,
    validate_new_structured_relation_refs,
)
from app.services.native_revision_service import (
    Failpoint,
    NativeRevisionService,
    NativeRevisionSnapshot,
    NativeMutationResult,
)
from app.services.resource_hash import HASH_ALGORITHM
from app.services.role_sync import get_role_sync
from app.services.uri_service import coll_uri, doc_uri, file_uri, table_uri, vault_uri
from app.services.vault_write_admission import admitted_connection
from app.util.errors import NATIVE_REVISION_SURFACE_UNSUPPORTED
from app.util.text import (
    doc_path,
    like_escape,
    normalize_collection_path,
    slugify,
    split_doc_path,
    strip_own_suffix,
    to_nfc,
)
from app.utils import ensure_list

logger = logging.getLogger("akb.native_documents")


def _display_title(frontmatter: dict, path: str) -> str:
    return frontmatter.get("title") or path.rsplit("/", 1)[-1]


def _canonical_user_id(value: object) -> uuid.UUID | None:
    """The user id `value` names, if it is a UUID in PostgreSQL's text form.

    Only that form can equal `users.id::text`, so it is the only form the id
    lookup may accept and still match exactly what the cast comparison did.
    """
    if not isinstance(value, str):
        return None
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        return None
    return parsed if str(parsed) == value else None


class NativeRevisionUnsupportedSurfaceError(AKBError):
    """A surface is not supported by the PostgreSQL Native backend."""

    def __init__(self, surface: str):
        super().__init__(
            f"{surface} is not supported by the PostgreSQL Native revision backend",
            status_code=501,
            code=NATIVE_REVISION_SURFACE_UNSUPPORTED,
        )


class NativeDocumentService(DocumentService):
    """Document lifecycle adapter preserving existing request/response models."""

    def __init__(
        self,
        *,
        pool: asyncpg.Pool | None = None,
        failpoint: Failpoint | None = None,
        legacy_git: GitService | None = None,
    ):
        # Deliberately do not call DocumentService.__init__: that would create
        # the legacy Git adapter before a request is even served.
        # No `super().__init__()` on purpose: the base builds a GitService
        # and binds it to `self.git`, and this arm must not carry one. Bodies
        # are read from PostgreSQL, with Git a fallback for bridged revisions
        # that have not moved yet — `read_bridge_body` holds that decision.
        # The absent attribute is the contract, not an oversight; see the note
        # on `DocumentService.__init__`.
        self._injected_pool = pool
        # ``failpoint`` carries the native service's deterministic test-only
        # hook down to the substrate this facade composes; production
        # composition must leave it unset.  Left unset, ``_native`` builds
        # exactly the service it built before this seam existed.
        self._failpoint = failpoint
        # Do not construct the retained-history bridge on current reads or
        # writes. It exists only for a completed legacy selector mapping.
        self._legacy_git = legacy_git

    async def _pool(self) -> asyncpg.Pool:
        return self._injected_pool or await get_pool()

    async def _vault_id(self, vault: str) -> uuid.UUID:
        pool = await self._pool()
        async with pool.acquire() as conn:
            vault_id = await conn.fetchval("SELECT id FROM vaults WHERE name = $1", vault)
        return checked_vault_id(vault, vault_id)

    async def _register_collection(self, vault_id: uuid.UUID, path: str) -> None:
        """Keep the `collections` catalog in step with a native write.

        Browse renders folders from `collections` rows, which only the legacy
        write path maintained (`document_service` calls the same
        `get_or_create` for put and move). Without this a native document is
        served at its path and counted in its collection's totals, while the
        folder itself is missing from the parent listing — `akb_browse` on the
        parent shows nothing, and deleting the "collection" reports it absent.

        Mirrors the legacy arm exactly: the document's own collection, never
        its ancestors, and nothing for a vault-root document.

        Best-effort on purpose. The Revision is already committed and is the
        authority; a catalog row that could not be written is a browse defect,
        not a lost write, and the next document into the same collection
        retries it. Failing the call here would report a successful write as
        an error.
        """
        collection = path.rsplit("/", 1)[0] if "/" in path else ""
        if not collection:
            return
        try:
            await CollectionRepository(await self._pool()).get_or_create(vault_id, collection)
        except Exception:
            logger.warning(
                "native write: collection catalog row not written for %s (vault %s)",
                collection, vault_id, exc_info=True,
            )

    async def _relink_moved_edges(
        self, vault_id: uuid.UUID, vault: str, *, old_path: str, new_path: str,
        resource_id: uuid.UUID | None = None,
    ) -> None:
        """Point the moved document's graph edges at its CURRENT path.

        Explicit `akb_link` edges name a URI, and a move changes it — without
        this an agent's links point at a path nothing writes to, and
        `akb_relations` on the moved document comes back empty even though the
        old URI still resolves through the move alias. Implicit body-link edges
        are carried here too rather than left for the derived worker, which
        would leave the old URI's rows behind until its intent is applied.

        This runs AFTER the authoritative commit and outside its transaction,
        so two moves can commit A→B→C while their hooks finish in the opposite
        order. Replaying the old→new step is what then left the edge on the
        intermediate path: the delayed A→B hook rewrote an endpoint the B→C
        hook had already carried to C (akb#655). So the transition is not
        replayed at all. The resource's head path is read under its row lock
        and every edge that resource owns is set to it — a late or repeated run
        writes the same value the timely one did.

        ``resource_id`` is the moved resource; the caller has it. When it is
        absent the resource is resolved from the paths, newest first. That
        fallback is safe by construction: a path that no live resource holds
        resolves to nothing, and a path a DIFFERENT resource has taken over
        resolves to that resource — whose head path is the path we just looked
        it up by, making the sync a no-op either way.
        """
        if old_path == new_path:
            return
        pool = await self._pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                # Before the Resource: a Vault delete deletes the Vault's
                # edges and then waits for its Resources (share_vault_lifecycle).
                await share_vault_lifecycle(conn, vault_id)
                if resource_id is None:
                    resource_id = await self._resource_that_held(
                        conn, vault_id, new_path, old_path,
                    )
                    if resource_id is None:
                        return
                current_path = await conn.fetchval(
                    """
                    SELECT current_path FROM native_resources
                     WHERE namespace_id = $1 AND resource_id = $2
                       AND surface = 'document' AND lifecycle = 'live'
                     FOR UPDATE
                    """,
                    vault_id, resource_id,
                )
                if current_path is None:
                    # Already deleted — the delete path owns that cleanup, and
                    # repointing a dead resource's edges would only recreate
                    # rows it is about to drop.
                    return
                await sync_native_document_edge_uris(
                    conn, vault_id, vault, resource_id, current_path,
                    adopt_path=old_path,
                )

    @staticmethod
    async def _resource_that_held(
        conn, vault_id: uuid.UUID, new_path: str, old_path: str,
    ) -> uuid.UUID | None:
        """Best-effort identity for a caller that only knows the two paths.

        Live resource at the new path, then at the old one, then the native
        path-alias ledger — which is the only arm that still answers once the
        resource has moved on again, and is exactly the reordered-hook case.
        Each arm is safe: a path a DIFFERENT resource has taken over resolves
        to that resource, whose head path is the path we looked it up by, so
        the sync is a no-op.
        """
        for candidate in (new_path, old_path):
            found = await conn.fetchval(
                """
                SELECT resource_id FROM native_resources
                 WHERE namespace_id = $1 AND surface = 'document'
                   AND lifecycle = 'live' AND current_path = $2
                """,
                vault_id, candidate,
            )
            if found is not None:
                return found
        return await conn.fetchval(
            """
            SELECT a.resource_id
              FROM native_resource_path_aliases a
              JOIN native_resources r
                ON r.namespace_id = a.namespace_id AND r.resource_id = a.resource_id
             WHERE a.namespace_id = $1 AND a.surface = 'document'
               AND a.old_path = $2 AND a.retired_revision_id IS NULL
               AND r.lifecycle = 'live'
             ORDER BY a.created_at DESC
             LIMIT 1
            """,
            vault_id, old_path,
        )

    @staticmethod
    def _has_complete_native_frontmatter(frontmatter: dict) -> bool:
        """Return whether a native payload carries the public metadata core.

        Normal Native writes always produce these fields.  Existing-database
        migration may instead preserve an external Git payload byte-for-byte;
        those payloads can omit metadata that Legacy served from PostgreSQL.
        """

        return (
            all(frontmatter.get(key) for key in ("title", "type", "status", "created_at", "updated_at"))
            and "tags" in frontmatter
        )

    async def _document_frontmatter(
        self,
        vault_id: uuid.UUID,
        snapshot: NativeRevisionSnapshot,
    ) -> tuple[dict, str]:
        """Parse one payload and restore missing frozen Legacy projection data.

        Cutover deliberately retains the old ``documents`` rows while Native
        owns revision authority.  For a migrated external-Git document, the
        immutable body may not contain fields such as ``status`` even though
        Legacy served them from that retained row.  Fill only absent fields;
        explicit Native frontmatter always wins.  Complete Native payloads do
        not pay a legacy projection read.
        """

        frontmatter, body = _parse_markdown(snapshot.text)
        if self._has_complete_native_frontmatter(frontmatter):
            return frontmatter, body

        pool = await self._pool()
        async with pool.acquire() as conn:
            legacy = await conn.fetchrow(
                """
                SELECT title, doc_type, status, summary, domain, created_by,
                       created_at, updated_at, tags
                  FROM documents
                 WHERE vault_id = $1 AND id = $2
                """,
                vault_id,
                snapshot.resource_id,
            )
        if legacy is not None:
            _fill_from_legacy(frontmatter, dict(legacy))
        return frontmatter, body

    async def _legacy_projection_rows(
        self, vault_id: uuid.UUID, resource_ids: list[uuid.UUID],
        *, conn: asyncpg.Connection | None = None,
    ) -> dict[uuid.UUID, dict]:
        """Batch form of the ``_document_frontmatter`` legacy read."""
        if not resource_ids:
            return {}
        if conn is not None:
            rows = await conn.fetch(
                "SELECT id, title, doc_type, status, summary, domain, created_by, created_at, updated_at, tags "
                "FROM documents WHERE vault_id = $1 AND id = ANY($2::uuid[])", vault_id, resource_ids,
            )
            return {row["id"]: dict(row) for row in rows}
        pool = await self._pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT id, title, doc_type, status, summary, domain, created_by,
                       created_at, updated_at, tags
                  FROM documents
                 WHERE vault_id = $1 AND id = ANY($2::uuid[])
                """,
                vault_id,
                resource_ids,
            )
        return {row["id"]: dict(row) for row in rows}

    async def _native(self) -> NativeRevisionService:
        """Compose the substrate on the frozen P1 searchable-body placement.

        This method is the composition root for every Document written through
        the public facade, so it is where P1 selects ``pg-bodystore-v1`` — the
        same placement ``m1_native_text_file_bridge`` already injects for
        native text Files. Documents and Files therefore land on one body
        store instead of two.

        The injection deliberately does **not** move into
        ``NativeRevisionService``'s own default. The M1 measurement adapters
        (``backend/scripts/native_revision_m1_adapter.py`` and its siblings)
        construct ``NativeRevisionService(pool)`` directly and must keep
        reproducing the historical ``m1-reference-payload-v1`` behaviour their
        recorded runs were measured against; changing the default would
        silently re-label every replay of an already-published measurement.

        Historical Revisions keep the placement recorded in their immutable
        manifest, so a namespace is mixed by design during the transition.
        Readers dispatch on ``selected_placement`` rather than assuming one.
        """
        pool = await self._pool()
        return NativeRevisionService(
            pool, payload_store=M1PgBodyStore(pool), failpoint=self._failpoint
        )

    @staticmethod
    async def _yield_after_head_race(race_count: int) -> None:
        """Cooperate under sustained writers without inventing a 409 limit.

        ``asyncio.sleep`` is cancellation-safe: request cancellation interrupts
        the retry instead of leaving a detached publication loop behind.
        """
        delay = min(0.001 * (2 ** min(race_count, 5)), 0.032)
        await asyncio.sleep(delay)

    async def _current(
        self,
        vault: str,
        reference: str,
    ) -> tuple[uuid.UUID, NativeRevisionSnapshot]:
        vault_id = await self._vault_id(vault)
        snapshot = await (await self._native()).get_current_reference(
            namespace_id=vault_id,
            surface="document",
            reference=to_nfc(reference),
        )
        return vault_id, snapshot

    async def _expected_commit_matches_current(
        self,
        *,
        namespace_id: uuid.UUID,
        resource_id: uuid.UUID,
        expected_commit: str,
        current_revision_id: str,
    ) -> bool:
        """Accept a migrated Legacy head token only while it names this Head.

        Existing clients retain the public ``current_commit`` returned before
        an in-place Native cutover. The completed migration mapping is the
        authority that binds that Legacy Git OID to the replacement Native
        Revision. Once a Native write advances Head, the mapping no longer
        points at current and the old token becomes stale again.
        """
        if expected_commit == current_revision_id:
            return True
        try:
            mapping = await NativeRevisionMigrationRepository(
                await self._pool()
            ).mapping_for_native_revision(
                namespace_id=namespace_id,
                resource_id=resource_id,
                native_revision_id=current_revision_id,
            )
        except asyncpg.UndefinedTableError:
            # Native-only test/install schemas can intentionally omit the
            # optional migration bridge. Preserve their historical mismatch
            # behavior instead of turning a stale token into a server error.
            return False
        return mapping is not None and mapping.legacy_git_oid == expected_commit

    async def _path_is_owned(self, vault_id: uuid.UUID, path: str) -> bool:
        repository = NativeRevisionRepository(await self._pool())
        return (
            await repository.resolve_live_reference(
                namespace_id=vault_id,
                surface="document",
                reference=path,
            )
            is not None
        )

    async def _current_path_is_owned(self, vault_id: uuid.UUID, path: str) -> bool:
        repository = NativeRevisionRepository(await self._pool())
        pool = await self._pool()
        async with pool.acquire() as conn:
            return (
                await repository.find_live_path(
                    conn,
                    vault_id,
                    "document",
                    path,
                )
                is not None
            )

    async def _resolve_native_free_path(
        self,
        vault_id: uuid.UUID,
        base_path: str,
        path_identity: uuid.UUID,
        *,
        aliases_own_path: bool = True,
    ) -> str:
        path_is_owned = self._path_is_owned if aliases_own_path else self._current_path_is_owned
        if not await path_is_owned(vault_id, base_path):
            return base_path
        stem = base_path[:-3] if base_path.endswith(".md") else base_path
        for width in (8, 12, 16, len(path_identity.hex)):
            candidate = f"{stem}-{path_identity.hex[:width]}.md"
            if not await path_is_owned(vault_id, candidate):
                return candidate
        ordinal = 2
        while True:
            candidate = f"{stem}-{path_identity.hex}-{ordinal}.md"
            if not await path_is_owned(vault_id, candidate):
                return candidate
            ordinal += 1

    async def _find_native_title_conflict(
        self,
        vault_id: uuid.UUID,
        collection: str,
        title: str,
        *,
        exclude_resource_id: uuid.UUID | None = None,
    ) -> tuple[str, str] | None:
        """Return ``(path, title)`` for an exact title twin in one Collection.

        Native M1 deliberately has no mutable title projection; title lives in
        immutable revision frontmatter. This compatibility check therefore
        reads the current revision only when an interactive caller opts into
        soft uniqueness. The default lossless write path pays no extra cost.
        """
        pool = await self._pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT resource_id, current_path, head_revision_id
                  FROM native_resources
                 WHERE namespace_id = $1
                   AND surface = 'document'
                   AND lifecycle = 'live'
                 ORDER BY updated_at DESC, resource_id DESC
                """,
                vault_id,
            )
        native = await self._native()
        expected_title = to_nfc(title).strip()
        for row in rows:
            if exclude_resource_id is not None and row["resource_id"] == exclude_resource_id:
                continue
            candidate_collection, _ = split_doc_path(row["current_path"])
            if candidate_collection != collection:
                continue
            snapshot = await native.get_resource_revision(
                namespace_id=vault_id,
                surface="document",
                resource_id=row["resource_id"],
                revision_id=row["head_revision_id"],
            )
            frontmatter, _ = await self._document_frontmatter(vault_id, snapshot)
            candidate_title = to_nfc(str(_display_title(frontmatter, row["current_path"]))).strip()
            if candidate_title == expected_title:
                return snapshot.path, candidate_title
        return None

    async def _created_by_name(self, created_by: str | None) -> str | None:
        """Display name for `created_by`, which holds a user id or a username.

        One predicate, `id::text = $1 OR username = $1`, could use neither the
        primary key nor the username index, so every document read scanned
        `users`. Each form now gets its own indexed equality. A username may
        itself look like a UUID, so a UUID that names no user still falls back
        to the username lookup.
        """
        if not created_by:
            return None
        pool = await self._pool()
        async with pool.acquire() as conn:
            # Precedence: the id, then the username. When a UUID-shaped
            # username equals another user's id, the old predicate's LIMIT 1
            # had no ORDER BY, so either user could come back; there is no
            # established answer to keep. The id wins because the server
            # assigns it and nobody chooses it, so a username cannot change
            # the author shown for documents recorded under an existing
            # account's id.
            user_id = _canonical_user_id(created_by)
            if user_id is not None:
                name = await conn.fetchval(
                    "SELECT COALESCE(display_name, username) FROM users WHERE id = $1",
                    user_id,
                )
                if name is not None:
                    return name
            return await conn.fetchval(
                "SELECT COALESCE(display_name, username) FROM users WHERE username = $1",
                created_by,
            )

    async def _public_slug(
        self, vault_id: uuid.UUID, vault: str, path: str,
        native_document_id: uuid.UUID | None = None,
    ) -> str | None:
        """Find the current Resource's publication across moves and path reuse."""
        pool = await self._pool()
        async with pool.acquire() as conn:
            return await newest_public_slug(
                conn,
                vault_id=vault_id,
                document_id=None,
                resource_uri=doc_uri(vault, path),
                native_document_id=native_document_id,
            )

    async def read_bridge_body(
        self,
        vault: str,
        vault_id: uuid.UUID,
        mapping: LegacyRevisionMapping,
        *,
        git: GitService | None = None,
    ) -> str | None:
        """Read one bridged revision's body, from wherever it lives.

        A mapping that names a digest has had its body copied into the
        payload store and no longer needs the git working volume — which is
        the point, because that volume is ReadWriteOnce and pins the serving
        tier to a single node.

        git stays the fallback in two cases, and both matter: a mapping that
        has not been migrated yet, and one whose payload cannot be found. The
        second should not happen — the digest and the payload are written in
        one transaction — but a read that git could still answer must not
        fail because a newer path came up empty.  Bytes that are present and
        do not hash to their digest are the same decision for the same
        reason, and both say so in the log rather than passing silently.
        """
        digest = mapping.body_digest
        if digest:
            pool = await self._pool()
            reason = None
            try:
                async with pool.acquire() as conn:
                    text = await NativeRevisionMigrationRepository.read_bridge_body(
                        conn, namespace_id=vault_id, digest=digest,
                    )
                if text is not None:
                    return text
                reason = "names a payload that is missing"
            except BridgeBodyIntegrityError:
                reason = "names a payload that does not match its digest"
            logger.warning(
                "bridged body %s %s; reading git",
                mapping.legacy_git_oid,
                reason,
            )
        legacy_git = git or self._legacy_git or GitService()
        return await asyncio.to_thread(
            legacy_git.read_file,
            vault,
            mapping.path_at_revision,
            mapping.legacy_git_oid,
        )

    async def _response(
        self,
        *,
        vault: str,
        vault_id: uuid.UUID,
        current: NativeRevisionSnapshot,
        selected: NativeRevisionSnapshot | None = None,
        public_selector: str | None = None,
    ) -> DocumentResponse:
        selected = selected or current
        current_fm, _ = await self._document_frontmatter(vault_id, current)
        _, selected_body = _parse_markdown(selected.text)
        created_by = current_fm.get("created_by")
        # Sequential on purpose. These two reads are independent and a
        # `gather` would save one round trip, but each takes its own pool
        # connection, so overlapping them doubles this path's peak checkouts
        # per document read to buy a saving that is worth nothing here — this
        # arm is measurement-only and is not the default backend. It also
        # changes failure behaviour: under `gather` a raise in one no longer
        # stops the other, which runs on to completion with its result (or its
        # own exception) discarded. Not worth either, for zero live gain.
        public_slug = await self._public_slug(
            vault_id, vault, current.path, native_document_id=current.resource_id,
        )
        created_by_name = await self._created_by_name(created_by)
        return DocumentResponse(
            uri=doc_uri(vault, current.path),
            vault=vault,
            path=current.path,
            title=_display_title(current_fm, current.path),
            type=current_fm.get("type") or "note",
            status=current_fm.get("status") or "draft",
            summary=current_fm.get("summary"),
            domain=current_fm.get("domain"),
            created_by=created_by,
            created_by_name=created_by_name,
            created_at=current_fm.get("created_at") or current.resource_created_at,
            updated_at=current.resource_updated_at,
            current_commit=(
                public_selector if public_selector is not None else selected.revision_id
            ),
            content_hash=_body_content_hash(selected_body),
            hash_algorithm=HASH_ALGORITHM,
            tags=list(current_fm.get("tags") or []),
            content=selected_body,
            is_public=public_slug is not None,
            public_slug=public_slug,
            metadata_is_current=selected.revision_id != current.revision_id,
        )


    async def _request_receipt(
        self, vault: str, vault_id: uuid.UUID, result: NativeMutationResult,
    ) -> DocumentPutResponse:
        """Return immutable write facts, never the current document body."""
        native = await self._native()
        snapshot = await native.get_resource_revision(
            namespace_id=vault_id, surface="document", resource_id=result.resource_id,
            revision_id=result.revision_id,
        )
        previous_hash = None
        if result.parent_revision_id is not None:
            parent = await native.get_resource_revision(
                namespace_id=vault_id, surface="document", resource_id=result.resource_id,
                revision_id=result.parent_revision_id,
            )
            previous_hash = _body_content_hash(_parse_markdown(parent.text)[1])
        return DocumentPutResponse(
            uri=doc_uri(vault, result.path), vault=vault, path=result.path,
            commit_hash=result.revision_id, current_commit=result.revision_id,
            previous_commit=result.parent_revision_id, previous_content_hash=previous_hash,
            content_hash=_certified_content_hash(snapshot.text), hash_algorithm=HASH_ALGORITHM,
            action="created" if result.action == "create" else "updated",
            chunks_indexed=0, entities_found=0,
        )

    async def _replay_request(
        self, vault: str, vault_id: uuid.UUID, identity: DocumentIdempotency,
    ) -> DocumentPutResponse | None:
        result = await (await self._native()).find_request_result(
            namespace_id=vault_id, mutation_id=identity.mutation_id,
            fingerprint=identity.fingerprint,
        )
        return await self._request_receipt(vault, vault_id, result) if result else None

    async def put(
        self, req: DocumentPutRequest, agent_id: str | None = None, *,
        allow_unavailable_asset_refs: bool = False, skill_internal: bool = False,
        idempotency_actor: uuid.UUID | None = None,
    ) -> DocumentPutResponse:
        identity = None
        if req.idempotency_key is not None:
            vault_id = await self._vault_id(req.vault)
            request = req.model_dump(mode="json", exclude={"idempotency_key"})
            request["collection"] = normalize_collection_path(req.collection)
            request["allow_unavailable_asset_refs"] = allow_unavailable_asset_refs
            request["skill_internal"] = skill_internal
            identity = DocumentIdempotency.bind(
                namespace_id=vault_id, actor_id=idempotency_actor, key=req.idempotency_key,
                operation="document.put", request=request,
            )
            if receipt := await self._replay_request(req.vault, vault_id, identity):
                return receipt
        try:
            return await self._put(
                req, agent_id, allow_unavailable_asset_refs=allow_unavailable_asset_refs,
                skill_internal=skill_internal, identity=identity,
            )
        except ConflictError:
            # A concurrent identical request may commit between the lookup
            # and title/slug checks. Recheck its receipt before rejecting it.
            if identity is not None:
                if receipt := await self._replay_request(req.vault, vault_id, identity):
                    return receipt
            raise

    async def _put(
        self,
        req: DocumentPutRequest,
        agent_id: str | None = None,
        *,
        allow_unavailable_asset_refs: bool = False,
        skill_internal: bool = False,
        identity: DocumentIdempotency | None = None,
    ) -> DocumentPutResponse:
        if req.status not in DOC_STATUSES:
            raise ValidationError(f"status must be one of {list(DOC_STATUSES)}, got {req.status!r}")
        validate_new_structured_relation_refs(req.vault, req.depends_on)
        validate_new_structured_relation_refs(req.vault, req.related_to)
        skill_policy.check_put(
            normalize_collection_path(req.collection), req.type,
            internal=skill_internal,
        )
        vault_id = await self._vault_id(req.vault)
        if identity is not None and identity.namespace_id != vault_id:
            raise ConflictError("Vault identity changed while the document request was in progress")
        now = datetime.now(UTC)
        base_slug = slugify(req.slug) if req.slug else slugify(req.title)
        collection = normalize_collection_path(req.collection)
        base_path = doc_path(collection, base_slug)
        path_identity = uuid.uuid4()
        if req.title_conflict_policy == "reject":
            existing = await self._find_native_title_conflict(
                vault_id,
                collection,
                req.title,
            )
            if existing:
                raise DocumentTitleConflictError(
                    title=req.title,
                    collection=collection,
                    existing_path=existing[0],
                    existing_title=existing[1],
                )
        if req.slug and await self._current_path_is_owned(vault_id, base_path):
            raise ConflictError(f"Document already exists at path: {base_path}")
        final_path = (
            base_path
            if req.slug
            else await self._resolve_native_free_path(
                vault_id,
                base_path,
                path_identity,
                aliases_own_path=False,
            )
        )

        frontmatter = _build_frontmatter(req, now)
        if agent_id:
            frontmatter["created_by"] = agent_id
        raw = _compose_markdown(frontmatter, req.content)
        actor = agent_id or "unknown"
        mutation_id = identity.mutation_id if identity else uuid.uuid4()
        race_count = 0
        while True:
            message = f"[put] {final_path}\n\nagent: {actor}\naction: create\nsummary: {req.title}"
            try:
                result = await (await self._native()).create_text(
                    namespace_id=vault_id,
                    surface="document",
                    path=final_path,
                    payload=raw,
                    actor=actor,
                    mutation_id=mutation_id,
                    resource_id=path_identity,
                    message=message,
                    subject=f"[put] {final_path}",
                    summary=req.title,
                    allow_unavailable_asset_refs=allow_unavailable_asset_refs,
                    request_fingerprint=identity.fingerprint if identity else None,
                )
                break
            except ConflictError as exc:
                if req.slug or not str(exc).startswith("Native Resource already exists at path:"):
                    raise
                await self._yield_after_head_race(race_count)
                race_count += 1
                final_path = await self._resolve_native_free_path(
                    vault_id,
                    base_path,
                    path_identity,
                    aliases_own_path=False,
                )
        if identity is not None and result.idempotent_replay:
            return await self._request_receipt(req.vault, vault_id, result)
        content_hash = _certified_content_hash(raw)
        await self._register_collection(vault_id, final_path)
        return DocumentPutResponse(
            uri=doc_uri(req.vault, final_path),
            vault=req.vault,
            path=final_path,
            commit_hash=result.revision_id,
            current_commit=result.revision_id,
            content_hash=content_hash,
            hash_algorithm=HASH_ALGORITHM,
            action="created",
            chunks_indexed=0,
            entities_found=0,
        )

    async def read_current_body(self, vault: str, doc_ref: str) -> str:
        _, current = await self._current(vault, doc_ref)
        _, body = _parse_markdown(current.text)
        return body

    async def get(self, vault: str, doc_ref: str) -> DocumentResponse:
        vault_id, current = await self._current(vault, doc_ref)
        return await self._response(vault=vault, vault_id=vault_id, current=current)

    async def get_by_resource_id(self, vault: str, resource_id: uuid.UUID) -> DocumentResponse:
        """Read a publication's exact live Resource without resolving a path."""
        vault_id = await self._vault_id(vault)
        native = await self._native()
        current = await native.get_current_resource(
            namespace_id=vault_id, surface="document", resource_id=resource_id,
        )
        return await self._response(vault=vault, vault_id=vault_id, current=current)

    async def get_at_commit(
        self,
        vault: str,
        doc_ref: str,
        version: str,
    ) -> DocumentResponse:
        vault_id, current = await self._current(vault, doc_ref)
        # Public historical reads accept a full native Revision ID or a
        # resource-scoped unique prefix. Write OCC pins remain exact-40 via
        # NativeRevisionService._validate_expected_revision().
        if not 7 <= len(version) <= 40 or any(ch not in "0123456789abcdef" for ch in version):
            raise NotFoundError("Document version", f"{current.path}@{version[:8]}")
        native = await self._native()
        try:
            selected = await native.get_revision(
                namespace_id=vault_id,
                surface="document",
                reference=current.path,
                revision_id=version,
            )
        except NotFoundError as native_miss:
            # Existing-database cutovers preserve public Git selectors even
            # though each migrated Revision has a new opaque Native ID. Keep
            # ordinary Native selection first, then use only completed
            # immutable mappings on a miss. No Git adapter is constructed.
            mappings = NativeRevisionMigrationRepository(await self._pool())
            try:
                if len(version) == 40:
                    exact = await mappings.exact_mapping(
                        resource_id=current.resource_id,
                        legacy_git_oid=version,
                    )
                    matches = [] if exact is None else [exact]
                else:
                    matches = await mappings.prefix_mappings(
                        resource_id=current.resource_id,
                        legacy_git_prefix=version,
                    )
            except asyncpg.UndefinedTableError:
                # Narrow core-schema fixtures have no cutover surface.
                raise native_miss from None
            if len(matches) > 1:
                raise NativeRevisionSelectorAmbiguousError(version)
            if not matches:
                raise NotFoundError("Legacy revision selector", version)
            mapping = matches[0]
            if mapping.resolution == "native" and mapping.native_revision_id is not None:
                selected = await native.get_resource_revision(
                    namespace_id=vault_id,
                    surface="document",
                    resource_id=current.resource_id,
                    revision_id=mapping.native_revision_id,
                )
            elif mapping.resolution == "bridge" and mapping.legacy_git_oid is not None:
                raw = await self.read_bridge_body(vault, vault_id, mapping)
                if raw is None:
                    raise NotFoundError(
                        "Legacy bridge body",
                        f"{mapping.path_at_revision}@{mapping.legacy_git_oid}",
                    )
                selected = replace(
                    current,
                    revision_id=mapping.legacy_git_oid,
                    path=mapping.path_at_revision,
                    text=raw,
                )
            else:
                raise NotFoundError("Legacy revision selector", version)
        return await self._response(
            vault=vault,
            vault_id=vault_id,
            current=current,
            selected=selected,
            public_selector=version,
        )

    async def update(
        self, vault: str, doc_ref: str, req: DocumentUpdateRequest,
        agent_id: str | None = None, *, skill_internal: bool = False,
        idempotency_actor: uuid.UUID | None = None,
    ) -> DocumentPutResponse:
        identity = None
        if req.idempotency_key is not None:
            vault_id = await self._vault_id(vault)
            request = req.model_dump(mode="json", exclude={"idempotency_key"})
            request.update(doc_ref=to_nfc(doc_ref), skill_internal=skill_internal)
            identity = DocumentIdempotency.bind(
                namespace_id=vault_id, actor_id=idempotency_actor, key=req.idempotency_key,
                operation="document.update", request=request,
            )
            if receipt := await self._replay_request(vault, vault_id, identity):
                return receipt
        try:
            return await self._update(
                vault, doc_ref, req, agent_id, skill_internal=skill_internal, identity=identity,
            )
        except ConflictError:
            if identity is not None:
                if receipt := await self._replay_request(vault, vault_id, identity):
                    return receipt
            raise

    async def _update(
        self,
        vault: str,
        doc_ref: str,
        req: DocumentUpdateRequest,
        agent_id: str | None = None,
        *,
        skill_internal: bool = False,
        identity: DocumentIdempotency | None = None,
    ) -> DocumentPutResponse:
        validate_update_preconditions(
            content=req.content, expected_commit=req.expected_commit,
            expected_content_hash=req.expected_content_hash,
        )
        if req.status is not None and req.status not in DOC_STATUSES:
            raise ValidationError(f"status must be one of {list(DOC_STATUSES)}, got {req.status!r}")
        vault_id, current = await self._current(vault, doc_ref)
        if identity is not None and identity.namespace_id != vault_id:
            raise ConflictError("Vault identity changed while the document request was in progress")
        skill_policy.check_update(current.path, req.type, internal=skill_internal)
        if req.title is not None and req.title_conflict_policy == "reject":
            collection, _ = split_doc_path(current.path)
            existing = await self._find_native_title_conflict(
                vault_id,
                collection,
                req.title,
                exclude_resource_id=current.resource_id,
            )
            if existing:
                raise DocumentTitleConflictError(
                    title=req.title,
                    collection=collection,
                    existing_path=existing[0],
                    existing_title=existing[1],
                )
        return await self._update_from_snapshot(
            vault=vault,
            vault_id=vault_id,
            current=current,
            req=req,
            agent_id=agent_id,
            identity=identity,
        )

    async def _update_from_snapshot(
        self,
        *,
        vault: str,
        vault_id: uuid.UUID,
        current: NativeRevisionSnapshot,
        req: DocumentUpdateRequest,
        agent_id: str | None,
        identity: DocumentIdempotency | None = None,
    ) -> DocumentPutResponse:
        exact_head_pinned = req.expected_commit is not None
        resource_id = current.resource_id
        native = await self._native()
        race_count = 0
        while True:
            if req.expected_commit is not None and not await self._expected_commit_matches_current(
                namespace_id=vault_id,
                resource_id=resource_id,
                expected_commit=req.expected_commit,
                current_revision_id=current.revision_id,
            ):
                raise ConflictError(
                    f"current_commit moved: expected {req.expected_commit}, actual {current.revision_id}"
                )
            frontmatter, current_body = await self._document_frontmatter(vault_id, current)
            previous_status = frontmatter.get("status") or "draft"
            previous_hash = _body_content_hash(current_body)
            if req.expected_content_hash is not None and req.expected_content_hash != previous_hash:
                raise ConflictError(f"content_hash moved: expected {req.expected_content_hash}, actual {previous_hash}")
            if req.depends_on is not None:
                validate_new_structured_relation_refs(
                    vault,
                    req.depends_on,
                    existing_refs=ensure_list(frontmatter.get("depends_on", [])),
                )
            if req.related_to is not None:
                validate_new_structured_relation_refs(
                    vault,
                    req.related_to,
                    existing_refs=ensure_list(frontmatter.get("related_to", [])),
                )
            if req.title:
                frontmatter["title"] = req.title
            if req.type:
                frontmatter["type"] = req.type
            if req.status:
                frontmatter["status"] = req.status
            if req.tags is not None:
                frontmatter["tags"] = req.tags
            # Match Git: legacy null/omission are no-ops, empty strings clear.
            if req.domain is not None:
                frontmatter["domain"] = req.domain
            if req.summary is not None:
                frontmatter["summary"] = req.summary
            if req.depends_on is not None:
                frontmatter["depends_on"] = req.depends_on
            if req.related_to is not None:
                frontmatter["related_to"] = req.related_to
            frontmatter["updated_at"] = datetime.now(UTC).isoformat()
            new_body = req.content if req.content is not None else current_body
            raw = _compose_markdown(frontmatter, new_body)
            actor = agent_id or "unknown"
            summary = req.message or f"Update {current.path}"
            message = f"[update] {current.path}\n\nagent: {actor}\naction: update\nsummary: {summary}"
            try:
                result = await native.replace_text(
                    namespace_id=vault_id,
                    surface="document",
                    path=current.path,
                    payload=raw,
                    actor=actor,
                    mutation_id=identity.mutation_id if identity else uuid.uuid4(),
                    request_fingerprint=identity.fingerprint if identity else None,
                    # This internal compare protects the read/merge/write
                    # attempt. Unpinned callers are transparently recomputed
                    # against the new Head; explicit predicates fail closed.
                    expected_revision_id=current.revision_id,
                    expected_resource_id=resource_id,
                    message=message,
                    subject=f"[update] {current.path}",
                    summary=summary,
                    notification_previous_status=previous_status,
                    notification_status=frontmatter.get("status") or "draft",
                )
            except ConflictError as exc:
                if exact_head_pinned or not str(exc).startswith(
                    ("Native Revision conflict:", "Native Resource conflict:")
                ):
                    raise
                await self._yield_after_head_race(race_count)
                race_count += 1
                current = await native.get_current_resource(
                    namespace_id=vault_id,
                    surface="document",
                    resource_id=resource_id,
                )
                continue
            if identity is not None and result.idempotent_replay:
                return await self._request_receipt(vault, vault_id, result)
            if current.path == skill_policy.VAULT_SKILL_PATH:
                from app.services import vault_skill_service
                vault_skill_service.invalidate(vault)
            return DocumentPutResponse(
                uri=doc_uri(vault, result.path),
                vault=vault,
                path=result.path,
                commit_hash=result.revision_id,
                current_commit=result.revision_id,
                previous_commit=result.parent_revision_id,
                previous_content_hash=previous_hash,
                content_hash=_certified_content_hash(raw),
                hash_algorithm=HASH_ALGORITHM,
                action="updated",
                chunks_indexed=0,
                entities_found=0,
            )

    async def move(
        self,
        vault: str,
        doc_ref: str,
        *,
        collection: str | None = None,
        slug: str | None = None,
        message: str | None = None,
        agent_id: str | None = None,
        title_conflict_policy: TitleConflictPolicy = "allow",
        skill_internal: bool = False,
    ) -> DocumentPutResponse:
        if collection is None and slug is None:
            raise ValidationError("move requires at least one of collection or slug")
        requested_collection = normalize_collection_path(collection) if collection is not None else None
        requested_slug = slugify(slug) if slug else None
        actor = agent_id or "unknown"
        vault_id, current = await self._current(vault, doc_ref)
        resource_id = current.resource_id
        native = await self._native()
        race_count = 0
        while True:
            current_collection, current_slug = split_doc_path(current.path)
            next_collection = requested_collection if requested_collection is not None else current_collection
            next_slug = (
                requested_slug
                if requested_slug is not None
                else strip_own_suffix(
                    current_slug,
                    current.resource_id,
                )
            )
            base_path = doc_path(next_collection, next_slug)
            # Inside the loop: a retry re-reads Head, so both the source path
            # and the recomputed target are re-guarded on every attempt.
            skill_policy.check_move(current.path, base_path, internal=skill_internal)
            if base_path == current.path:
                raise ValidationError("move is a no-op: the target path equals the current path")
            next_path = await self._resolve_native_free_path(vault_id, base_path, current.resource_id)
            if title_conflict_policy == "reject":
                frontmatter, _ = await self._document_frontmatter(vault_id, current)
                title_path = base_path if requested_slug is not None else next_path
                target_title = str(_display_title(frontmatter, title_path))
                existing = await self._find_native_title_conflict(
                    vault_id,
                    next_collection,
                    target_title,
                    exclude_resource_id=current.resource_id,
                )
                if existing:
                    raise DocumentTitleConflictError(
                        title=target_title,
                        collection=next_collection,
                        existing_path=existing[0],
                        existing_title=existing[1],
                    )
            if requested_slug is not None and next_path != base_path:
                raise ConflictError(f"Document already exists at path: {base_path}")
            summary = message or f"{current.path} -> {next_path}"
            history_message = (
                f"[move] {current.path} -> {next_path}\n\n"
                f"agent: {actor}\naction: move\nsummary: {summary}"
            )
            try:
                result = await native.move_text(
                    namespace_id=vault_id,
                    surface="document",
                    path=current.path,
                    path_to=next_path,
                    actor=actor,
                    mutation_id=uuid.uuid4(),
                    expected_revision_id=current.revision_id,
                    expected_resource_id=resource_id,
                    message=history_message,
                    subject=f"[move] {current.path} -> {next_path}",
                    summary=summary,
                )
            except ConflictError as exc:
                retryable_authority_race = str(exc).startswith(
                    ("Native Revision conflict:", "Native Resource conflict:")
                )
                retryable_allocation_race = requested_slug is None and str(exc).startswith(
                    ("Native Resource already exists at path:", "Native Resource alias already owns path:")
                )
                if not (retryable_authority_race or retryable_allocation_race):
                    raise
                await self._yield_after_head_race(race_count)
                race_count += 1
                current = await native.get_current_resource(
                    namespace_id=vault_id,
                    surface="document",
                    resource_id=resource_id,
                )
                continue
            committed = await native.get_resource_revision(
                namespace_id=vault_id,
                surface="document",
                resource_id=result.resource_id,
                revision_id=result.revision_id,
            )
            _, body = _parse_markdown(committed.text)
            break
        await self._relink_moved_edges(
            vault_id, vault, old_path=current.path, new_path=result.path,
            resource_id=result.resource_id,
        )
        await self._register_collection(vault_id, result.path)
        return DocumentPutResponse(
            uri=doc_uri(vault, result.path),
            vault=vault,
            path=result.path,
            commit_hash=result.revision_id,
            current_commit=result.revision_id,
            previous_commit=result.parent_revision_id,
            content_hash=_body_content_hash(body),
            hash_algorithm=HASH_ALGORITHM,
            action="moved",
            chunks_indexed=0,
            entities_found=0,
        )

    async def edit(
        self,
        vault: str,
        doc_ref: str,
        old_string: str,
        new_string: str,
        replace_all: bool = False,
        message: str | None = None,
        agent_id: str | None = None,
        base_commit: str | None = None,
        *,
        skill_internal: bool = False,
    ) -> DocumentPutResponse:
        validate_token(base_commit, name="base_commit")
        if not old_string:
            raise EditError("old_string cannot be empty")
        vault_id, current = await self._current(vault, doc_ref)
        skill_policy.check_update(current.path, None, internal=skill_internal)
        resource_id = current.resource_id
        native = await self._native()
        race_count = 0
        while True:
            if base_commit is not None and not await self._expected_commit_matches_current(
                namespace_id=vault_id,
                resource_id=resource_id,
                expected_commit=base_commit,
                current_revision_id=current.revision_id,
            ):
                raise ConflictError(f"current_commit moved: expected {base_commit}, actual {current.revision_id}")
            _, body = _parse_markdown(current.text)
            occurrences = body.count(old_string)
            if occurrences == 0:
                raise EditError("old_string not found in document body. Use akb_get to verify current content.")
            if occurrences > 1 and not replace_all:
                raise EditError(
                    f"old_string appears {occurrences} times in document. "
                    "Add more surrounding context to make it unique, or set replace_all=true."
                )
            new_body = (
                body.replace(old_string, new_string)
                if replace_all
                else body.replace(
                    old_string,
                    new_string,
                    1,
                )
            )
            if new_body == body:
                content_hash = _body_content_hash(body)
                return DocumentPutResponse(
                    uri=doc_uri(vault, current.path),
                    vault=vault,
                    path=current.path,
                    commit_hash=current.revision_id,
                    current_commit=current.revision_id,
                    content_hash=content_hash,
                    hash_algorithm=HASH_ALGORITHM,
                    action="unchanged",
                    chunks_indexed=0,
                    entities_found=0,
                )
            try:
                return await self._update_from_snapshot(
                    vault=vault,
                    vault_id=vault_id,
                    current=current,
                    req=DocumentUpdateRequest(
                        content=new_body,
                        message=message,
                        # Pin each derived body to the snapshot it edited.
                        # An unpinned edit recomputes on a moved Head below.
                        expected_commit=current.revision_id,
                    ),
                    agent_id=agent_id,
                )
            except ConflictError as exc:
                if base_commit is not None:
                    raise
                if not (
                    str(exc).startswith(("Native Revision conflict:", "Native Resource conflict:"))
                    or str(exc).startswith("current_commit moved:")
                ):
                    raise
                await self._yield_after_head_race(race_count)
                race_count += 1
                current = await native.get_current_resource(
                    namespace_id=vault_id,
                    surface="document",
                    resource_id=resource_id,
                )

    async def delete(self, vault: str, doc_ref: str, agent_id: str | None = None) -> bool:
        vault_id, current = await self._current(vault, doc_ref)
        skill_policy.check_delete(current.path)
        resource_id = current.resource_id
        native = await self._native()
        actor = agent_id or "unknown"
        race_count = 0
        while True:
            try:
                await native.delete_resource(
                    namespace_id=vault_id,
                    surface="document",
                    path=current.path,
                    actor=actor,
                    mutation_id=uuid.uuid4(),
                    expected_revision_id=current.revision_id,
                    expected_resource_id=resource_id,
                    message=f"[delete] {current.path}\n\nagent: {actor}\naction: delete",
                    subject=f"[delete] {current.path}",
                )
                return True
            except ConflictError as exc:
                if not str(exc).startswith(("Native Revision conflict:", "Native Resource conflict:")):
                    raise
                await self._yield_after_head_race(race_count)
                race_count += 1
                current = await native.get_current_resource(
                    namespace_id=vault_id,
                    surface="document",
                    resource_id=resource_id,
                )

    async def history(self, vault: str, doc_ref: str, limit: int = 20) -> dict:
        vault_id = await self._vault_id(vault)
        resource, rows = await (await self._native()).list_history(
            namespace_id=vault_id,
            surface="document",
            reference=to_nfc(doc_ref),
            limit=limit,
        )
        history = [
            {
                "hash": row["revision_id"],
                "message": row["message"] or row["subject"] or row["action"],
                "author": row["actor"],
                "date": row["occurred_at"].isoformat(),
            }
            for row in rows
        ]
        return {"uri": doc_uri(vault, resource["current_path"]), "history": history}

    async def _seed_native_vault_skill(
        self,
        conn: asyncpg.Connection,
        *,
        vault_id: uuid.UUID,
        vault_name: str,
        owner_id: uuid.UUID | None,
    ) -> None:
        """Publish the canonical vault skill inside the vault-create TX."""
        request = build_vault_skill_seed_request(vault_name)
        now = datetime.now(UTC)
        frontmatter = _build_frontmatter(request, now)
        if owner_id is not None:
            frontmatter["created_by"] = str(owner_id)
        raw = _compose_markdown(frontmatter, request.content)
        path = doc_path(
            normalize_collection_path(request.collection),
            slugify(request.slug or request.title),
        )
        actor = str(owner_id) if owner_id is not None else "unknown"
        await (await self._native()).create_text_in_conn(
            conn,
            namespace_id=vault_id,
            surface="document",
            path=path,
            payload=raw,
            actor=actor,
            mutation_id=uuid.uuid4(),
            resource_id=uuid.uuid4(),
            message=(
                f"[put] {path}\n\nagent: {actor}\naction: create\n"
                f"summary: {request.title}"
            ),
            subject=f"[put] {path}",
            summary=request.title,
        )

    @staticmethod
    def _unsupported(surface: str) -> NoReturn:
        raise NativeRevisionUnsupportedSurfaceError(surface)

    async def _browse_native_documents(
        self,
        vault: str,
        vault_id: uuid.UUID,
        *,
        prefix: str,
        max_depth: int,
        include_hashes: bool,
        include_archived: bool,
        resource_ids: list[uuid.UUID] | None = None,
        conn: asyncpg.Connection | None = None,
    ) -> list[BrowseItem]:
        """Read current Native document Heads for the public browse view.

        The Native ledger owns document identity and body bytes.  Collections,
        tables, and binary files intentionally remain catalog-backed legacy
        surfaces during the selector rollout, but this query must never hydrate
        the legacy ``documents`` projection or Git.
        """
        depth_offset = prefix.count("/") + 1 if prefix else 0
        native = await self._native()
        bounded: dict[str, Any] = {}
        if resource_ids is not None:
            bounded["resource_ids"] = resource_ids
        if conn is not None:
            bounded["conn"] = conn
        snapshots = await native.list_live_head_snapshots(
            namespace_id=vault_id,
            surface="document",
            path_like=like_escape(prefix) + "/%" if prefix else None,
            max_slashes=max_depth + depth_offset if max_depth >= 0 else None,
            **bounded,
        )
        # Parsing every body is CPU-bound; keep it off the event loop. The
        # body's UTF-8 size is taken there too: it is what a reader pays for
        # the whole document, known here without another read.
        def _parse_all() -> tuple[list[tuple[dict, str]], list[int]]:
            parsed = [_parse_markdown(s.text) for s in snapshots]
            return parsed, [len(body.encode("utf-8")) for _, body in parsed]

        parsed, body_sizes = await asyncio.to_thread(_parse_all)
        legacy = await self._legacy_projection_rows(vault_id, [
            snapshot.resource_id
            for snapshot, (frontmatter, _) in zip(snapshots, parsed, strict=True)
            if not self._has_complete_native_frontmatter(frontmatter)
        ], **({"conn": conn} if conn is not None else {}))
        items: list[BrowseItem] = []
        for snapshot, (frontmatter, body), body_size in zip(
            snapshots, parsed, body_sizes, strict=True
        ):
            if snapshot.resource_id in legacy:
                _fill_from_legacy(frontmatter, legacy[snapshot.resource_id])
            status = frontmatter.get("status") or "draft"
            if not include_archived and status == "archived":
                continue
            tags = frontmatter.get("tags") or []
            if isinstance(tags, str):
                tags = [tags]
            path = snapshot.path
            items.append(
                BrowseItem(
                    name=_display_title(frontmatter, path),
                    path=path,
                    type="document",
                    uri=doc_uri(vault, path),
                    summary=frontmatter.get("summary"),
                    doc_type=frontmatter.get("type") or "note",
                    status=status,
                    tags=list(tags),
                    size_bytes=body_size,
                    last_updated=snapshot.resource_updated_at,
                    current_commit=snapshot.revision_id if include_hashes else None,
                    content_hash=_body_content_hash(body) if include_hashes else None,
                    hash_algorithm=HASH_ALGORITHM if include_hashes else None,
                )
            )
        return items

    async def _browse_legacy_tables(
        self,
        vault: str,
        vault_id: uuid.UUID,
        *,
        prefix: str,
        max_depth: int,
    ) -> list[BrowseItem]:
        pool = await self._pool()
        items: list[BrowseItem] = []
        async with pool.acquire() as conn:
            vault_name = await conn.fetchval("SELECT name FROM vaults WHERE id = $1", vault_id)
            rows = await table_registry_repo.list_for_vault(
                conn, vault_id, max_depth=max_depth, prefix=prefix,
            )
            counts = await table_data_repo.row_counts(conn, [
                table_data_repo.pg_table_name(vault_name, row["name"]) for row in rows
            ])
            for row in rows:
                row_count = counts.get(table_data_repo.pg_table_name(vault_name, row["name"]), 0)
                columns = ensure_list(row["columns"]) if isinstance(row["columns"], str) else row["columns"]
                items.append(
                    BrowseItem(
                        name=row["name"],
                        path=row["name"],
                        type="table",
                        uri=table_uri(vault, row["name"], collection=row.get("collection")),
                        summary=row["description"],
                        row_count=row_count,
                        columns=columns,
                        sql_name=table_data_repo.pg_short_name(row["name"]),
                        collection=row.get("collection"),
                        last_updated=row["created_at"],
                    )
                )
        return items

    async def _browse_legacy_files(
        self,
        vault: str,
        vault_id: uuid.UUID,
        *,
        prefix: str,
        max_depth: int,
        include_hashes: bool,
    ) -> list[BrowseItem]:
        pool = await self._pool()
        async with pool.acquire() as conn:
            rows = await vault_files_repo.list_for_vault(
                conn,
                vault_id,
                max_depth=max_depth,
                prefix=prefix,
                limit=10_000,
            )
        return [
            BrowseItem(
                name=row["name"],
                path=(
                    f"{row['collection']}/{row['name']}"
                    if row.get("collection")
                    else row["name"]
                ),
                type="file",
                uri=file_uri(vault, str(row["id"]), collection=row.get("collection")),
                mime_type=row["mime_type"],
                size_bytes=row["size_bytes"],
                summary=row["description"],
                collection=row.get("collection"),
                last_updated=row["created_at"],
                content_hash=row.get("content_hash") if include_hashes else None,
                hash_algorithm=row.get("hash_algorithm") if include_hashes else None,
                etag=row.get("etag") if include_hashes else None,
                storage_version=row.get("storage_version") if include_hashes else None,
                version=(row.get("storage_version") or row.get("etag"))
                if include_hashes
                else None,
            )
            for row in rows
        ]

    async def browse(
        self,
        vault: str,
        collection: str | None = None,
        depth: int = 1,
        content_type: str = "all",
        include_hashes: bool = False,
        include_archived: bool = False,
        archive_scope: ArchiveScope | None = None,
        page_size: int | None = None,
        cursor: str | None = None,
        name_query: str | None = None,
    ) -> BrowseResponse:
        """Return the legacy browse envelope with Native document Heads."""
        from app.services.search_filters import resolve_archive_scope, status_matches

        if page_size is not None or cursor is not None or name_query is not None or content_type in ("collections", "resources"):
            from app.services.browse_pages import browse_page

            return await browse_page(
                self, await self._pool(), vault, native=True, collection=collection, depth=depth,
                content_type=content_type, include_hashes=include_hashes,
                include_archived=include_archived, archive_scope=archive_scope,
                page_size=page_size if page_size is not None else 100, cursor=cursor, name_query=name_query,
            )

        scope = resolve_archive_scope(archive_scope, include_archived)
        include_archived = scope != "unarchived"
        prefix = normalize_collection_path(collection) if collection is not None else ""
        pool = await self._pool()
        vault_row = await VaultRepository(pool).get_by_name(vault)
        if vault_row is None:
            raise NotFoundError("Vault", vault)
        vault_id = vault_row["id"]
        collection_repo = CollectionRepository(pool)
        if prefix:
            collection_row = await collection_repo.get_by_path(vault_id, prefix)
            context = BrowseContext(
                type="collection",
                uri=coll_uri(vault, prefix),
                name=(collection_row or {}).get("name") or prefix.rsplit("/", 1)[-1],
                path=prefix,
                summary=(collection_row or {}).get("summary"),
            )
        else:
            context = BrowseContext(
                type="vault",
                uri=vault_uri(vault),
                name=vault,
                path="",
                description=vault_row.get("description"),
            )
        show_docs = content_type in ("all", "documents")
        show_tables = scope != "archived" and content_type in ("all", "tables")
        show_files = scope != "archived" and content_type in ("all", "files")

        items: list[BrowseItem] = []
        if show_docs:
            # akb#525: `collections.doc_count` / `.last_updated` are
            # denormalised counters bumped by the LEGACY write path only
            # (`DocumentRepository.increment_count`). Reading them here put a
            # frozen count beside the very documents it was contradicting —
            # both in one browse payload. Recount from the authority that
            # actually holds the documents; a collection missing from the map
            # holds none directly, which is a true zero, so it must not fall
            # back to the stored column.
            native_totals = await document_counters.collection_document_totals(
                pool, vault_id, prefix=prefix,
            )
            for row in await collection_repo.list_by_vault(vault_id):
                if prefix and not row["path"].startswith(prefix + "/"):
                    continue
                doc_count, last_updated = row["doc_count"], row["last_updated"]
                if native_totals is not None:
                    doc_count, last_updated = native_totals.get(row["path"], (0, None))
                items.append(
                    BrowseItem(
                        name=row["name"],
                        path=row["path"],
                        type="collection",
                        uri=coll_uri(vault, row["path"]),
                        summary=row["summary"],
                        doc_count=doc_count,
                        last_updated=last_updated,
                    )
                )
            items.extend(
                await self._browse_native_documents(
                    vault,
                    vault_id,
                    prefix=prefix,
                    max_depth=depth,
                    include_hashes=include_hashes,
                    include_archived=include_archived,
                )
            )
        if show_tables:
            items.extend(
                await self._browse_legacy_tables(
                    vault, vault_id, prefix=prefix, max_depth=depth,
                )
            )
        if show_files:
            items.extend(
                await self._browse_legacy_files(
                    vault,
                    vault_id,
                    prefix=prefix,
                    max_depth=depth,
                    include_hashes=include_hashes,
                )
            )

        browse_path = prefix
        items = [item for item in items if item.type != "document" or status_matches(item.status, scope)]
        hint = self._browse_hint(vault, prefix or None, items)
        return BrowseResponse(
            vault=vault,
            archive_scope=scope,
            path=browse_path,
            context=context,
            items=items,
            hint=hint,
        )

    async def create_vault(
        self,
        name: str,
        description: str = "",
        owner_id: str | None = None,
        template: str | None = None,
        public_access: str = "none",
        external_git: dict | None = None,
    ) -> str:
        """Create a PG-native vault without materialising legacy Git state.

        ``vaults.git_path`` remains a required legacy catalog field, so the
        native arm records an explicitly non-filesystem sentinel.  The native
        ledger takes the vault UUID as its namespace authority; it neither
        initializes a bare repository nor creates a linked worktree.
        """
        validate_vault_name(name)
        if template is not None:
            self._unsupported("vault templates")
        if external_git is not None:
            self._unsupported("external git vaults")

        from app.services.access_service import validate_public_access

        public_access = validate_public_access(public_access)
        pool = await self._pool()
        vault_repo = VaultRepository(pool)
        if await vault_repo.get_by_name(name):
            raise VaultNameUnavailableError()
        uid = uuid.UUID(owner_id) if owner_id else None
        vault_id: uuid.UUID | None = None
        # These strict same-connection hooks observe the uncommitted catalog
        # row while scoped PAT memberships are computed, and PostgreSQL rolls
        # back both the row and role DDL if either hook fails or is cancelled.
        new_vault_id = uuid.uuid4()
        try:
            # Admitted before its connection like every event write; nothing
            # else can reach the Vault before this transaction commits.
            async with admitted_connection(pool, new_vault_id, vault=name) as conn:
                async with role_authority_transaction(conn):
                    vault_id = await vault_repo.create(
                        name=name,
                        description=description,
                        git_path=f"native-ledger://{name}",
                        owner_id=uid,
                        public_access=public_access,
                        conn=conn,
                        vault_id=new_vault_id,
                    )
                    role_sync = get_role_sync()
                    await role_sync.on_vault_create_in_conn(conn, vault_id, uid)
                    await role_sync.on_public_access_change_in_conn(
                        conn, vault_id, public_access,
                    )
                    await self._seed_native_vault_skill(
                        conn,
                        vault_id=vault_id,
                        vault_name=name,
                        owner_id=uid,
                    )
        except asyncpg.UniqueViolationError as exc:
            if exc.constraint_name == "vaults_name_key":
                raise VaultNameUnavailableError() from exc
            raise
        assert vault_id is not None
        # POST-COMMIT (the transaction above has exited). Drops any negative
        # cache entry left by a probe of this name before the vault existed —
        # otherwise first-touch injection stays suppressed for up to a TTL on
        # a vault that was just seeded with a skill.
        try:
            from app.services import vault_skill_service
            vault_skill_service.invalidate(name)
        except Exception as e:  # noqa: BLE001 — cache hygiene, never a failure
            logging.getLogger("akb.native_documents").warning(
                "vault_skill invalidate skipped for %s: %s", name, e,
            )
        return str(vault_id)

    async def list_vaults(self) -> list[dict]:
        self._unsupported("vault listing")


def _fill_from_legacy(frontmatter: dict, row: dict) -> None:
    """Fill only absent frontmatter fields from a retained Legacy row."""
    fallback = {
        "title": row.get("title"),
        "type": row.get("doc_type") or "note",
        "status": row.get("status") or "draft",
        "summary": row.get("summary"),
        "domain": row.get("domain"),
        "created_by": row.get("created_by"),
        "created_at": (
            row["created_at"].isoformat()
            if isinstance(row.get("created_at"), datetime)
            else row.get("created_at")
        ),
        "updated_at": (
            row["updated_at"].isoformat()
            if isinstance(row.get("updated_at"), datetime)
            else row.get("updated_at")
        ),
        "tags": list(row.get("tags") or []),
    }
    for key, value in fallback.items():
        if frontmatter.get(key) is None and value is not None:
            frontmatter[key] = value
