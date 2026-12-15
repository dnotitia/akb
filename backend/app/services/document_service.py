"""Document service — orchestrates Put/Get/Update/Delete.

Coordinates Git, DB repositories, and indexing pipeline.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import TYPE_CHECKING
from urllib.parse import urlsplit
from app.services.role_authority import role_authority_transaction
from app.services.search_filters import ArchiveScope

if TYPE_CHECKING:
    from app.services.external_git_validation import ValidatedRemote


VAULT_SKILL_SEED_TEMPLATE = """# {vault} Guide

> Edit this document to describe how agents should write into this vault.
> Until you do, it acts as the AKB-default template — agents fall back to
> general AKB conventions (browse before write, no inline secrets, etc.).

## Purpose

(Describe what this vault is for and what it is not for. One paragraph.)

## Document types

Use these types when writing documents. Skip the rest unless the body explicitly calls for them.

- note — lightweight record
- report — synthesized analysis
- decision — durable decision with rationale
- spec — technical or product specification
- plan — future work
- session — agent session record
- task — assignment
- reference — stable reference material
- skill — vault-level conventions (owner-maintained; one per vault, this very doc)

## Tag conventions

- topic:<slug> — concept grouping
- source:<system> — imported source family
- area:<slug> — organizational area

## Collections

(Optional — list collections and their write policy here. Vault owner can
free-form this section. Agents read it as context, not a hard schema.)

## Relation rules

- Structured relations stay inside this vault. For a cross-vault citation,
  use an ordinary Markdown link; it remains content and is not a graph edge.
- depends_on — one resource cannot be understood without another
- implements — code/spec realizes a designed behavior
- references — background citation
- related_to — soft association, no directional dependency
- attached_to — file or table belongs to its document
- derived_from — generated/curated work depends on source material

## Document Template

When creating a new document, use this as a starting structure:

```markdown
---
title: <Document Title>
type: note|report|decision|spec|plan|session|reference
tags: [topic:<slug>, source:<system>]
---

# <Document Title>

## Purpose
<Why this exists. 1-2 sentences.>

## Background
<Context, constraints.>

## Decision / Result
<Core content.>

## Verification
<How it was checked.>

## Related
<Links to other docs via akb_link or inline markdown.>
```

## Do not

- Inline secrets in bodies; use ${{secrets.X}} placeholders
- Edit auto-generated docs without checking provenance
"""


def _safe_remote_host(url: str) -> str:
    """Redact userinfo (potential PAT) before logging. Only the hostname
    is retained since the rest of the URL can leak credentials when the
    caller passes a `https://token@host/path` form."""
    try:
        return urlsplit(url).hostname or "unknown"
    except Exception:  # noqa: BLE001
        return "unknown"

import frontmatter

from app.db.postgres import get_pool
from app.models.document_preconditions import validate_token, validate_update_preconditions
from app.exceptions import (
    AKBError,
    ConflictError,
    DocumentTitleConflictError,
    NotFoundError,
    ValidationError,
    VaultNameUnavailableError,
    WriteBusyError,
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
from app.repositories.document_repo import (
    CollectionRepository,
    CollectionVanishedError,
    DocumentRepository,
    acquire_path_lock,
    lock_collection_rows,
)
from app.repositories.events_repo import emit_event, lock_vault_events
from app.repositories.vault_files_repo import DocumentAssetOwner
from app.repositories.vault_external_git_repo import VaultExternalGitRepository
from app.repositories.vault_repo import VaultRepository, lock_vault_for_child_write
from app.services.git_service import GitService
from app.services.access_service import checked_vault_id
from app.services import asset_service
from app.services import skill_policy
from app.services.index_service import (
    build_doc_metadata_header,
    chunk_markdown,
    write_source_chunks,
    delete_document_chunks,
    delete_vault_chunks,
)
from app.services.kg_service import (
    delete_document_relations,
    lock_resource_edges,
    relink_resource_edges,
    store_document_relations,
    validate_new_structured_relation_refs,
)
from app.services.resource_hash import HASH_ALGORITHM, compute_text_content_hash
from app.services.role_sync import get_role_sync
from app.services.uri_service import coll_uri, doc_uri, file_uri, table_uri, vault_uri
from app.services.user_directory import resolve_display_names
from app.services.vault_write_admission import (
    acquire_given_back,
    admitted_connection,
    vault_write_admission,
)
from app.services.write_lane import run_compensation, run_git_write, vault_gate, write_lane
from app.repositories import table_data_repo
from app.utils import ensure_list

logger = logging.getLogger("akb.documents")

# Serializes create_vault attempts per vault name — including their rollback
# — so the rollback's "did THIS request create the on-disk repo?" ownership
# probe can't misfire on a concurrent same-name create (which would delete
# the winner's repo). Deliberately separate from write_lane's vault gates:
# the seed put() inside create_vault takes the lane gate, and this lock
# nests outside it. Entries are never reaped (same precedent as
# git_service._VAULT_LOCKS — a few idle bytes per name ever created here).
_CREATE_LOCKS: dict[str, asyncio.Lock] = {}


def _create_lock(name: str) -> asyncio.Lock:
    lock = _CREATE_LOCKS.get(name)
    if lock is None:
        lock = asyncio.Lock()
        _CREATE_LOCKS[name] = lock
    return lock


def build_vault_skill_seed_request(vault: str) -> DocumentPutRequest:
    """Build the canonical seed request shared by every document backend."""
    return DocumentPutRequest(
        vault=vault,
        collection="overview",
        title=f"{vault} Guide",
        slug="vault-skill",
        content=VAULT_SKILL_SEED_TEMPLATE.replace("{vault}", vault),
        type="skill",
        tags=["akb:skill"],
        # Seeding retains the historical lossless write behavior. Interactive
        # duplicate guidance is an explicit frontend policy.
        title_conflict_policy="allow",
    )


class EditError(AKBError):
    """Raised when an edit operation cannot be performed."""

    def __init__(self, message: str):
        super().__init__(message, status_code=400)


from app.util.text import normalize_collection_path as _normalize_collection
from app.util.text import slugify
from app.util.text import to_nfc
from app.util.text import doc_path as _doc_path
from app.util.text import split_doc_path as _split_doc_path
from app.util.text import strip_own_suffix as _strip_own_suffix


def derive_summary(markdown: str) -> str | None:
    """The document's first non-heading paragraph, capped at 200 characters.

    Extracted so the publication resolver can ask the same question of a
    *section-scoped* body. A stored summary describes the whole document --
    author-written, derived here at create time, or filled in by the LLM
    metadata worker on an imported document -- and a link cut for one section
    was never granted the rest of it, so that resolver derives instead of
    reading the stored value. Keep this the single definition: two copies of
    "what counts as the summary line" is how the section rules drifted before.
    """
    for line in markdown.split("\n"):
        stripped = line.strip()
        if (
            not stripped
            or stripped.startswith("#")
            or stripped.startswith("---")
            or stripped.startswith("|")
            or stripped.startswith("```")
        ):
            continue
        return stripped[:200]
    return None


def _build_frontmatter(req: DocumentPutRequest, now: datetime) -> dict:
    # Frontmatter no longer carries a `id:` line — the canonical handle
    # is the akb:// URI (vault + path). Path is captured in the .md
    # filename inside the vault's git tree, so a standalone clone of
    # the repo still resolves which doc each file represents.
    fm = {
        "title": req.title,
        "type": req.type,
        "status": req.status,
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
        "tags": req.tags,
    }
    if req.domain:
        fm["domain"] = req.domain
    if req.summary:
        fm["summary"] = req.summary
    else:
        derived = derive_summary(req.content)
        if derived is not None:
            fm["summary"] = derived
    if req.depends_on:
        fm["depends_on"] = req.depends_on
    if req.related_to:
        fm["related_to"] = req.related_to
    return fm


def _compose_markdown(fm_dict: dict, body: str) -> str:
    post = frontmatter.Post(body, **fm_dict)
    return frontmatter.dumps(post)


def _parse_markdown(
    content: str,
    *,
    fallback_metadata: dict | None = None,
) -> tuple[dict, str]:
    """Read canonical Markdown and recover bodies from malformed legacy YAML.

    The retired external-Git importer could persist a source file whose leading
    ``---`` block was not valid YAML.  Such a document still has authoritative
    metadata in PostgreSQL, but a strict ``frontmatter.loads`` made current
    reads and every repair write fail before the new body could replace it.

    Match the established historical-read behavior: strip one complete leading
    frontmatter envelope when parsing fails, otherwise retain the raw text.  A
    caller that is about to rewrite the document may supply the DB-backed
    metadata so the repair commit preserves AKB's known title/lifecycle fields.
    """

    try:
        post = frontmatter.loads(content)
    except Exception:  # noqa: BLE001 - compatibility boundary for legacy payloads
        body = re.sub(
            r"\A---\r?\n.*?\r?\n---(?:\r?\n|\Z)",
            "",
            content,
            count=1,
            flags=re.DOTALL,
        )
        return dict(fallback_metadata or {}), body
    return dict(post.metadata), post.content


def _document_row_frontmatter(row: dict) -> dict:
    """Project DB-authoritative metadata for a malformed legacy repair write."""

    metadata = {
        "title": row["title"],
        "type": row.get("doc_type") or "note",
        "status": row.get("status") or "draft",
        "tags": list(row.get("tags") or []),
    }
    for key in ("created_at", "updated_at", "created_by", "domain", "summary"):
        value = row.get(key)
        if value is not None:
            metadata[key] = value
    return metadata


def _body_content_hash(body: str) -> str:
    return compute_text_content_hash(body)


def _certified_content_hash(md_content: str) -> str:
    """Hash of the body exactly as a later ``get`` will serve it.

    ``get`` parses the stored markdown (``frontmatter.loads``) and hashes
    the parsed body — and python-frontmatter strips surrounding
    whitespace on load. Hashing the raw request body instead certified a
    write-response hash that no later read would ever confirm whenever
    the body had leading/trailing whitespace (issue #181). Parsing the
    composed markdown back makes write-response, DB row, and get agree
    by construction, and turns the read-side ``_ensure_document_hash``
    self-heal into a no-op for fresh writes.
    """
    _, canonical_body = _parse_markdown(md_content)
    return _body_content_hash(canonical_body)


# Reverse publication discovery stays vault scoped. Migration 106 binds Native
# publications to a stable Resource. Only legacy discovery retains an unbound
# URI fallback; native public reads require an exact Resource binding.
_PUBLIC_SLUG_SQL = """
    SELECT slug
      FROM publications
     WHERE vault_id = $1
       AND resource_type = 'document'
       AND (
             document_id = $2::uuid
          OR (document_id IS NULL AND native_document_id IS NULL AND resource_uri = $3)
       )
     ORDER BY created_at DESC
     LIMIT 1
"""


_NATIVE_PUBLIC_SLUG_SQL = """
    SELECT slug
      FROM publications
     WHERE vault_id = $1
       AND resource_type = 'document'
       AND native_document_id = $2::uuid
     ORDER BY created_at DESC
     LIMIT 1
"""


async def newest_public_slug(
    conn,
    *,
    vault_id: uuid.UUID,
    document_id: uuid.UUID | None,
    resource_uri: str,
    native_document_id: uuid.UUID | None = None,
) -> str | None:
    """Discover a bound publication; only legacy discovery permits URI fallback."""
    if native_document_id is not None:
        return await conn.fetchval(_NATIVE_PUBLIC_SLUG_SQL, vault_id, native_document_id)
    return await conn.fetchval(_PUBLIC_SLUG_SQL, vault_id, document_id, resource_uri)


# Vault-name grammar: lowercase alphanumeric segments joined by SINGLE
# hyphens (no leading / trailing / consecutive hyphens). The physical name
# of a vault table is `vt_{sanitize(vault)}__{sanitize(table)}` where
# sanitisation maps `-` → `_` — so a hyphen RUN (or edge hyphen) in a vault
# name forges the `__` separator and fuses with another vault's namespace:
# vault `a--b` + table `c` and vault `a` + table `b__c` both map to
# `vt_a__b__c` (issue #285). Table names already exclude hyphens for the
# same reason (`table_service._TABLE_NAME_RE`); this closes the vault axis.
# Enforced at vault creation only, so pre-existing vaults keep working —
# `create_table`'s physical-name preflight covers those at use time.
_VAULT_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def validate_vault_name(name: str) -> None:
    """Raise ValidationError (422) unless `name` fits the vault grammar."""
    if not name or not _VAULT_NAME_RE.fullmatch(name):
        raise ValidationError(
            f"Invalid vault name: '{name}'. Use lowercase letters and "
            "digits, with single hyphens between segments (no leading, "
            "trailing, or consecutive hyphens)."
        )


class _StaleRead(Exception):
    """What a lock attempt read without a lock changed before it was locked:
    the document's path or collection, or a move's destination collection."""


class DocumentService:
    def __init__(self, git: GitService | None = None):
        # The Git arm's storage handle, NOT part of the service interface.
        # `NativeDocumentService` subclasses this and deliberately does not
        # call `super().__init__()`, so it has no `self.git` — its bodies live
        # in PostgreSQL and Git is only a fallback for unmigrated bridged
        # revisions. Reaching for `.git` through a composed document service
        # therefore raises on a `postgres_native` deployment; that is how
        # every public document publication became a 500 for a long time.
        #
        # Giving the Native subclass a handle to silence that would be worse:
        # an inherited write path would then commit to a store the deployment
        # does not read from, quietly. A loud AttributeError is the better
        # failure, and callers outside this module should use the interface
        # (`get`, `get_at_commit`, ...) instead.
        # Pinned by tests/test_publication_document_service_contract_unit.py.
        self.git = git or GitService()

    async def _repos(self):
        pool = await get_pool()
        return VaultRepository(pool), DocumentRepository(pool), CollectionRepository(pool)

    @asynccontextmanager
    async def _vault_creation_lock(self, name: str):
        """Hold the storage-wide create/rollback mutex without blocking loop."""
        acquire_task = asyncio.create_task(
            asyncio.to_thread(self.git.acquire_vault_creation_lock, name),
            name=f"vault-create-lock:{name}",
        )
        try:
            fd = await asyncio.shield(acquire_task)
        except BaseException:
            # A thread blocked in flock cannot be cancelled. Settle it, then
            # release the acquired fd before propagating cancellation/error.
            while not acquire_task.done():
                try:
                    await asyncio.shield(acquire_task)
                except asyncio.CancelledError:
                    continue
                except BaseException:
                    break
            if not acquire_task.cancelled() and acquire_task.exception() is None:
                await asyncio.to_thread(
                    self.git.release_vault_creation_lock,
                    acquire_task.result(),
                )
            raise
        try:
            yield
        finally:
            # Unlock is tiny but still a filesystem operation on the mounted
            # lock file; settle it even if shutdown cancellation is repeated.
            release_task = asyncio.create_task(
                asyncio.to_thread(self.git.release_vault_creation_lock, fd),
                name=f"vault-create-unlock:{name}",
            )
            pending_cancel: asyncio.CancelledError | None = None
            while not release_task.done():
                try:
                    await asyncio.shield(release_task)
                except asyncio.CancelledError as exc:
                    pending_cancel = exc
                    continue
            release_task.result()
            if pending_cancel is not None:
                raise pending_cancel

    async def _resolve_author_name(self, created_by: str | None) -> str | None:
        """Resolve a `created_by` token to a human display name for the UI.

        The write path stores the actor's ``username`` in ``created_by`` (it is
        the ``agent_id`` passed to ``put``); older rows may store a user UUID.
        Resolve either form to ``display_name`` (falling back to username), or
        None when the token is empty or matches no user (external-git imports).
        """
        if not created_by:
            return None
        names = await resolve_display_names([created_by])
        return names.get(created_by)

    async def _ensure_document_hash(
        self,
        doc_repo,
        row: dict,
        body: str,
        *,
        persist: bool = True,
        conn=None,
    ) -> tuple[str, str]:
        content_hash = _body_content_hash(body)
        current_commit = row.get("current_commit")
        if (
            persist
            and (
                row.get("content_hash") != content_hash
                or row.get("hash_algorithm") != HASH_ALGORITHM
                or row.get("content_hash_commit") != current_commit
            )
        ):
            await doc_repo.update_hash(
                row["id"],
                content_hash=content_hash,
                hash_algorithm=HASH_ALGORITHM,
                content_hash_commit=current_commit,
                conn=conn,
            )
        return content_hash, HASH_ALGORITHM

    @asynccontextmanager
    async def _path_lock(self, vault_id: uuid.UUID, file_path: str, *, vault_name: str):
        """Hold an exclusive (vault_id, path) advisory lock for the duration
        of the with-block. Serializes concurrent put/update/edit/delete on
        the same logical document path so git HEAD never diverges from
        ``documents.current_commit`` under a race.

        Yields the locked connection (already inside a transaction). Callers
        MUST run every DB statement of their critical section on this one
        connection — create, chunks, relations, events, counts — instead of
        acquiring a second pool connection. Holding this connection while
        acquiring another is what deadlocked the pool under a write burst:
        once ``pool_size`` writers each held a lock connection and then
        waited for a second connection, none could free one, so every write
        (and any read needing the pool) stalled until PG's 60s
        ``idle_in_transaction_session_timeout`` killed the lock transactions.
        One connection per writer makes the pool a clean backpressure queue.

        Write-lane admission (``vault_name``) comes FIRST — before the pool
        connection is even requested. Waiting for a busy vault happens as a
        suspended coroutine, so a same-vault backlog holds zero connections
        and zero executor threads; the connection is only occupied for the
        actual work span. Deadline exceeded → WriteBusyError (429), with no
        resources acquired. See services/write_lane.py (round-05). The
        Vault's write admission follows the lane, also before the pool, as
        for every transaction that writes the Vault's events
        (services/vault_write_admission.py).
        """
        async with write_lane(vault_name):
            pool = await get_pool()
            async with admitted_connection(pool, vault_id, vault=vault_name) as lock_conn:
                async with lock_conn.transaction():
                    # Canonical lifecycle order is vault -> document -> asset.
                    # Taking the parent lock before any path/document/attachment
                    # row prevents vault deletion (which locks the parent and
                    # then cascades children) from deadlocking an image-bearing
                    # document write in the opposite order.
                    if not await lock_vault_for_child_write(lock_conn, vault_id):
                        raise NotFoundError("Vault", vault_name)
                    await acquire_path_lock(lock_conn, vault_id, file_path)
                    yield lock_conn

    @asynccontextmanager
    async def _move_lock(self, vault_id: uuid.UUID, path_a: str, path_b: str, *, vault_name: str):
        """Lock BOTH the source and destination paths for a move, in a stable
        (sorted) order so two concurrent moves can't deadlock on each other.
        Same write-lane and Vault write admission as ``_path_lock``."""
        async with write_lane(vault_name):
            pool = await get_pool()
            async with admitted_connection(pool, vault_id, vault=vault_name) as lock_conn:
                async with lock_conn.transaction():
                    if not await lock_vault_for_child_write(lock_conn, vault_id):
                        raise NotFoundError("Vault", vault_name)
                    for p in sorted({path_a, path_b}):
                        await acquire_path_lock(lock_conn, vault_id, p)
                    yield lock_conn

    async def _lock_document(
        self, doc_repo, conn, vault_id: uuid.UUID, doc_ref: str, *, share_collection: bool,
    ) -> dict:
        """Lock the document's collection row, then the document row.

        A recursive collection delete locks the collection first and the
        documents in it afterwards, so a write that held the document while it
        asked for the collection would deadlock with it. The collection is read
        without a lock, locked (``FOR KEY SHARE`` with ``share_collection``,
        otherwise ``FOR NO KEY UPDATE``), and checked again once the document
        row is locked. Each attempt runs in a savepoint: if the document
        changed collection meanwhile, rolling it back releases both locks, and
        the next attempt starts from a fresh read, so a retry never asks for a
        collection while it holds the document.
        """
        for _ in range(3):
            try:
                async with conn.transaction():
                    current = await doc_repo.find_by_ref_with_conn(conn, vault_id, doc_ref)
                    if not current:
                        raise NotFoundError("Document", doc_ref)
                    await lock_collection_rows(
                        conn, [current.get("collection_id")],
                        strength="key share" if share_collection else "no key update",
                    )
                    row = await doc_repo.find_by_ref_with_conn(conn, vault_id, doc_ref, for_update=True)
                    if not row:
                        raise NotFoundError("Document", doc_ref)
                    if (row.get("id"), row.get("collection_id")) != (
                        current.get("id"), current.get("collection_id")
                    ):
                        raise _StaleRead
                    return row
            except _StaleRead:
                continue
        raise ConflictError(f"Document {doc_ref} changed collection during this write; retry it")

    async def _collection_for_write(
        self, coll_repo, vault_id: uuid.UUID, path: str, conn, *,
        also_lock: uuid.UUID | None = None,
    ) -> uuid.UUID:
        """Get or create the collection at ``path`` and lock its row, together
        with ``also_lock``, for a write that will change its counts.

        The lock comes before the Vault's event lock and the Git commit. A
        collection delete that commits between finding the row and locking it,
        or between get_or_create's insert and its read, leaves nothing to lock.
        A put holds no other collection lock here, so it creates the
        collection again and retries in place. A move (``also_lock`` given)
        may then already hold its source collection, and asking for the
        recreated destination, whose id may sort below the source's, would
        break the id order of collection locks; it raises ``_StaleRead``
        instead, so the move's savepoint releases every collection lock before
        it reads again. When get_or_create inserts the collection it locks the
        new collection's ancestors, and ``also_lock`` with them in one
        id-ordered pass; the lock below then finds ``also_lock`` held.
        """
        for _ in range(1 if also_lock is not None else 3):
            try:
                collection_id = await coll_repo.get_or_create(
                    vault_id, path, conn=conn, lock_also=(also_lock,),
                )
            except CollectionVanishedError:
                continue
            if conn is None:
                return collection_id
            if collection_id in await lock_collection_rows(conn, [collection_id, also_lock]):
                return collection_id
        if also_lock is not None:
            raise _StaleRead
        raise ConflictError(f"Collection {path!r} was deleted during this write; retry it")

    async def _resolve_free_path(
        self, doc_repo, vault_id: uuid.UUID, base_path: str,
        doc_id: uuid.UUID, conn, *, self_id: uuid.UUID | None = None,
    ) -> str:
        """Return ``base_path`` if it is free, else disambiguate with
        progressively longer slices of the doc's OWN uuid hex (8→12→16→full).

        The clean path is preferred (predictable). On collision the doc's uuid
        is the disambiguator: distinct docs have distinct uuids, and the full
        hex is globally unique, so this always terminates on a free path. This
        covers the deep cases — a same-title doc already at the target (move
        into a colliding collection), AND the (adversarial/astronomical) case
        where the 8-hex suffix is itself taken. ``self_id`` (move) treats a row
        that IS this doc as free, so re-running a move is a clean no-op rather
        than a self-collision. The advisory lock on the base path + the final
        UNIQUE(vault_id, path) constraint guard the residual concurrent race.
        """
        def _is_free(row) -> bool:
            return row is None or (self_id is not None and row["id"] == self_id)

        if _is_free(await doc_repo.find_by_path(vault_id, base_path, conn=conn)):
            return base_path
        stem = base_path[:-3] if base_path.endswith(".md") else base_path
        hexs = doc_id.hex
        for n in (8, 12, 16, len(hexs)):
            cand = f"{stem}-{hexs[:n]}.md"
            if _is_free(await doc_repo.find_by_path(vault_id, cand, conn=conn)):
                return cand
        # Unreachable in practice (full uuid is unique); fall through to the
        # full-hex form and let the UNIQUE constraint surface any true clash.
        return f"{stem}-{hexs}.md"

    # ── Put ───────────────────────────────────────────────────

    async def put(
        self,
        req: DocumentPutRequest,
        agent_id: str | None = None,
        *,
        allow_unavailable_asset_refs: bool = False,
        skill_internal: bool = False,
        idempotency_actor: uuid.UUID | None = None,
    ) -> DocumentPutResponse:
        if req.idempotency_key is not None:
            from app.services.document_idempotency import DocumentIdempotencyUnsupportedError
            raise DocumentIdempotencyUnsupportedError()
        if req.status not in DOC_STATUSES:
            raise ValidationError(
                f"status must be one of {list(DOC_STATUSES)}, got {req.status!r}"
            )
        skill_policy.check_put(
            _normalize_collection(req.collection), req.type, internal=skill_internal,
        )
        vault_repo, doc_repo, coll_repo = await self._repos()

        vault_id = checked_vault_id(req.vault, await vault_repo.get_id_by_name(req.vault))

        now = datetime.now(timezone.utc)
        # Generate the doc id up front so a collision can disambiguate the path
        # with the doc's short form. The clean path is used when the slug is
        # free; a `-{shortid}` suffix is appended ONLY on collision — the
        # industry-standard pattern for identity-bearing paths (WordPress /
        # Drupal / Rails / Ghost all suffix only on collision, never always).
        # A caller-pinned `req.slug` (e.g. the vault-skill seed) must land at
        # its exact path, so a collision there is a real conflict (no suffix).
        # See docs/designs/doc-identity-slug/00-overview.md.
        doc_id = uuid.uuid4()
        base_slug = slugify(req.slug) if req.slug else slugify(req.title)
        normalized_collection = _normalize_collection(req.collection)
        base_path = _doc_path(normalized_collection, base_slug)

        async with self._path_lock(vault_id, base_path, vault_name=req.vault) as conn:
            return await self._put_locked(
                req=req, agent_id=agent_id, vault_id=vault_id, doc_id=doc_id,
                base_path=base_path, base_slug=base_slug,
                explicit_slug=bool(req.slug), now=now,
                normalized_collection=normalized_collection,
                doc_repo=doc_repo, coll_repo=coll_repo, conn=conn,
                allow_unavailable_asset_refs=allow_unavailable_asset_refs,
            )

    async def _put_locked(
        self, *, req, agent_id, vault_id, doc_id, base_path, base_slug,
        explicit_slug, now, normalized_collection, doc_repo, coll_repo, conn,
        allow_unavailable_asset_refs=False,
    ) -> DocumentPutResponse:
        # Structured graph relations are vault-local. Validate before any Git
        # write or target lookup; ordinary cross-vault Markdown links remain
        # valid body content and are intentionally handled separately.
        validate_new_structured_relation_refs(req.vault, req.depends_on)
        validate_new_structured_relation_refs(req.vault, req.related_to)

        if req.title_conflict_policy == "reject":
            existing = await doc_repo.find_title_conflict(
                vault_id,
                normalized_collection,
                req.title,
                conn=conn,
            )
            if existing:
                raise DocumentTitleConflictError(
                    title=req.title,
                    collection=normalized_collection,
                    existing_path=existing["path"],
                    existing_title=existing["title"],
                )

        # Resolve the final path under the (vault, base_path) advisory lock,
        # which serializes writers racing on the same base slug. If the clean
        # path is free, use it (predictable, human-readable). If taken: a
        # caller-pinned slug is a true conflict (409), but a title-derived slug
        # disambiguates with the doc's short id so two distinct titles that
        # normalize to the same slug both persist. The short id makes the
        # suffixed path unique by construction; create()'s UNIQUE(vault_id,
        # path) is the final guard against the astronomically rare hex clash.
        # Every DB call below reuses `conn` (the lock connection, already in a
        # transaction) so the whole put holds exactly one pool connection.
        from app.exceptions import ConflictError
        from app.repositories.document_repo import drop_resource_alias
        if await doc_repo.find_by_path(vault_id, base_path, conn=conn):
            if explicit_slug:
                # A caller-pinned slug must land at its exact path.
                raise ConflictError(f"Document already exists at path: {base_path}")
            # Title-derived: disambiguate with this doc's own uuid (robust even
            # if the 8-hex form is itself taken).
            file_path = await self._resolve_free_path(
                doc_repo, vault_id, base_path, doc_id, conn
            )
        else:
            file_path = base_path
        # Use the *normalized* path so the `collections` row's `path`
        # matches the document's stored `path`. Passing the raw
        # `req.collection` here would create rows with leading/trailing
        # slashes or whitespace, diverging from the doc path under it.
        # Empty (== vault root) maps to NULL FK, matching the convention
        # used by file_service / table_service / external_git_service —
        # never insert a `path=""` phantom collection row.
        # Locked first, in the order a recursive collection delete takes the
        # collection and then the rows under it (aliases, attachments).
        collection_id = (
            await self._collection_for_write(coll_repo, vault_id, normalized_collection, conn)
            if normalized_collection
            else None
        )

        # Refuse a claimed path BEFORE the git write, not after. `doc_repo.create`
        # runs this same check as the structural backstop — it is the chokepoint
        # every creation goes through — but raising there would leave a commit in
        # git while this transaction rolls back, and git and PG would then
        # disagree about whether the document exists. `move` is placed the same
        # way, for the same reason. `file_path` is final by this point, including
        # the collision-suffixed form, so this checks the path actually claimed.
        # `conn` is None only when a test drives this directly with fakes;
        # every production path arrives holding the `_path_lock` connection.
        # Skipping then costs nothing — the backstop in `doc_repo.create` is
        # unconditional, so the write is still refused, just after the commit.
        if conn is not None:
            from app.services.publication_service import (
                assert_no_orphan_publication_for_document,
            )
            await assert_no_orphan_publication_for_document(
                conn, vault_name=req.vault, path=file_path,
            )

        # A real doc now owns this path → clear any stale rename redirect that
        # pointed elsewhere (a reused path's history resets to the live doc).
        await drop_resource_alias(conn, vault_id, "document", file_path)

        fm_dict = _build_frontmatter(req, now)
        if agent_id:
            fm_dict["created_by"] = agent_id
        md_content = _compose_markdown(fm_dict, req.content)
        content_hash = _certified_content_hash(md_content)

        # A new document cannot inherit a pre-existing broken placeholder:
        # every AKB asset URL it introduces must still be a confirmed attachment
        # in this vault. The row locks serialize a concurrent editor discard.
        asset_ids = await asset_service.claim_document_assets(
            conn,
            vault_id=vault_id,
            markdown=req.content,
            strict=not allow_unavailable_asset_refs,
        )

        # A Git commit does not roll back with this transaction: with the rows
        # this write changes later locked, take the Vault's event lock, so a
        # busy Vault fails it before Git changes and it holds the event lock
        # only while it waits for nothing else.
        if conn is not None:
            await lock_vault_events(conn, vault_id)
        commit_msg = f"[put] {file_path}\n\nagent: {agent_id or 'unknown'}\naction: create\nsummary: {req.title}"
        commit_hash = await run_git_write(
            self.git.commit_file,
            vault_name=req.vault, file_path=file_path,
            content=md_content, message=commit_msg,
            author_name=agent_id or "AKB System",
        )
        logger.info("Document created: %s (commit: %s)", file_path, commit_hash[:8])

        # DB
        # No `id` key — canonical handle is the akb:// URI built from
        # (vault, path), not a short hash. The `metadata` JSONB column is
        # reserved for internal writers (external-git import, LLM auto-tagging)
        # — user document writes never populate it.
        pg_doc_id = await doc_repo.create(
            vault_id=vault_id, collection_id=collection_id, path=file_path,
            title=req.title, doc_type=req.type, status=req.status,
            summary=fm_dict.get("summary") or req.summary, domain=req.domain, created_by=agent_id,
            now=now, commit_hash=commit_hash, content_hash=content_hash,
            hash_algorithm=HASH_ALGORITHM, tags=req.tags, metadata={}, conn=conn,
            doc_id=doc_id, vault_name=req.vault,
        )
        await asset_service.sync_document_assets(
            conn,
            owner=DocumentAssetOwner(vault_id=vault_id, document_id=pg_doc_id),
            document_path=file_path,
            commit_hash=commit_hash,
            asset_ids=asset_ids,
        )

        # Index: write chunks into PG (truth) + best-effort vector-store upsert.
        # Prepend a doc-level metadata header to every chunk so BM25 and
        # dense both see the title/summary/tags regardless of which body
        # section matched.
        meta_header = build_doc_metadata_header(
            vault_name=req.vault, path=file_path, title=req.title,
            summary=fm_dict.get("summary") or req.summary,
            tags=req.tags, doc_type=req.type,
        )
        chunks = chunk_markdown(req.content, metadata_header=meta_header)

        # chunks + relations + event run on the lock connection's existing
        # transaction (opened in `_path_lock`). No second pool.acquire().
        chunks_indexed = await write_source_chunks(
            conn, "document", str(pg_doc_id),
            vault_id=vault_id,
            chunks=chunks,
        )
        await store_document_relations(
            conn, vault_id, req.vault, file_path,
            req.depends_on, req.related_to, [],
            req.content,
        )
        await coll_repo.increment_count(collection_id, now, conn=conn)

        # The Vault's event lock is already held, taken before the Git
        # commit, so this insert does not wait for it.
        await emit_event(
            conn, "document.put",
            vault_id=vault_id,
            resource_uri=doc_uri(req.vault, file_path),
            actor_id=agent_id,
            payload={
                "vault": req.vault,
                "path": file_path,
                "title": req.title,
                "doc_type": req.type,
                "commit_hash": commit_hash,
                "content_hash": content_hash,
                "hash_algorithm": HASH_ALGORITHM,
                "collection": normalized_collection,
            },
        )

        return DocumentPutResponse(
            uri=doc_uri(req.vault, file_path),
            vault=req.vault, path=file_path,
            commit_hash=commit_hash, current_commit=commit_hash,
            content_hash=content_hash, hash_algorithm=HASH_ALGORITHM,
            action="created", chunks_indexed=chunks_indexed, entities_found=0,
        )

    # ── Get ───────────────────────────────────────────────────

    async def _find_current_git_document(
        self, vault: str, doc_ref: str,
    ) -> tuple[DocumentRepository, dict | None]:
        vault_repo, doc_repo, _ = await self._repos()
        vault_id = checked_vault_id(vault, await vault_repo.get_id_by_name(vault))
        return doc_repo, await doc_repo.find_by_ref(vault_id, doc_ref)

    async def _read_git_body(self, vault: str, doc_ref: str, row: dict) -> str:
        # Read the body at the row's recorded commit, NOT the floating vault
        # HEAD. This GET assembles `content` (from git) and `current_commit`
        # (from the DB row) in two separate reads; reading the body at HEAD
        # lets a concurrent writer advance git/DB between them, so a single
        # response could carry a body and a current_commit from *different*
        # writers (E03). Pinning the read to row["current_commit"] makes the
        # (content, current_commit) pair consistent by construction. A NULL
        # current_commit (legacy rows) falls back to HEAD inside read_file.
        content = await asyncio.to_thread(
            self.git.read_file, vault, row["path"], row["current_commit"]
        )
        if content is None:
            raise NotFoundError("Document", doc_ref)
        _, body = _parse_markdown(content)
        return body

    async def read_current_body(self, vault: str, doc_ref: str) -> str | None:
        """Read the pinned body without backfilling its hash. None means no catalog row."""
        _, row = await self._find_current_git_document(vault, doc_ref)
        return await self._read_git_body(vault, doc_ref, row) if row else None

    async def get(self, vault: str, doc_ref: str) -> DocumentResponse:
        doc_repo, row = await self._find_current_git_document(vault, doc_ref)
        if not row:
            raise NotFoundError("Document", doc_ref)
        body = await self._read_git_body(vault, doc_ref, row)
        content_hash, hash_algorithm = await self._ensure_document_hash(doc_repo, row, body)

        # Derive published state from the publications table, keyed on this
        # document's own id.
        public_slug = await self._get_public_slug(row)

        return DocumentResponse(
            uri=doc_uri(row["vault_name"], row["path"]),
            vault=row["vault_name"], path=row["path"],
            title=row["title"], type=row["doc_type"] or "note", status=row["status"],
            summary=row["summary"], domain=row["domain"], created_by=row["created_by"],
            created_by_name=await self._resolve_author_name(row["created_by"]),
            created_at=row["created_at"], updated_at=row["updated_at"],
            current_commit=row["current_commit"],
            content_hash=content_hash, hash_algorithm=hash_algorithm,
            tags=list(row["tags"]) if row["tags"] else [],
            content=body,
            is_public=public_slug is not None,
            public_slug=public_slug,
        )

    async def get_at_commit(self, vault: str, doc_ref: str, version: str) -> DocumentResponse:
        """Return a document's metadata + body as of a specific git commit.

        The metadata (title, type, tags, summary, dates) is read from the
        current PG row — historical metadata is not tracked here. The
        content body is read from git at the requested commit. If the commit
        doesn't have the file at this path, NotFoundError is raised.
        """
        vault_repo, doc_repo, _ = await self._repos()

        vault_id = await vault_repo.get_id_by_name(vault)
        if not vault_id:
            raise NotFoundError("Vault", vault)

        row = await doc_repo.find_by_ref(vault_id, doc_ref)
        if not row:
            raise NotFoundError("Document", doc_ref)

        raw = await asyncio.to_thread(
            self.git.read_file, vault, row["path"], commit=version,
        )
        if raw is None:
            raise NotFoundError("Document version", f"{row['path']}@{version[:8]}")

        # Strip frontmatter. Historical commits may carry malformed YAML
        # or legacy id fields, so prefer the python-frontmatter parser
        # which mirrors MCP's _handle_get behavior. Fall back to a regex
        # strip if the parser chokes — never leak the raw frontmatter
        # header (which can contain legacy d-prefix ids).
        try:
            import frontmatter as _fm
            body = _fm.loads(raw).content
        except Exception:
            import re as _re
            body = _re.sub(
                r"\A---\r?\n.*?\r?\n---\r?\n",
                "",
                raw,
                count=1,
                flags=_re.DOTALL,
            )

        public_slug = await self._get_public_slug(row)
        content_hash = _body_content_hash(body)

        return DocumentResponse(
            uri=doc_uri(row["vault_name"], row["path"]),
            vault=row["vault_name"], path=row["path"],
            title=row["title"], type=row["doc_type"] or "note", status=row["status"],
            summary=row["summary"], domain=row["domain"], created_by=row["created_by"],
            created_by_name=await self._resolve_author_name(row["created_by"]),
            created_at=row["created_at"], updated_at=row["updated_at"],
            current_commit=version,    # report the requested version, not HEAD
            content_hash=content_hash, hash_algorithm=HASH_ALGORITHM,
            tags=list(row["tags"]) if row["tags"] else [],
            content=body,
            is_public=public_slug is not None,
            public_slug=public_slug,
            # Metadata (title/type/tags/...) is read from the live PG row,
            # NOT from frontmatter at the requested commit. Flag this so
            # the UI can render a "metadata may not reflect this version"
            # banner alongside the historical body.
            metadata_is_current=True,
        )

    async def history(self, vault: str, doc_ref: str, limit: int = 20) -> dict:
        """Version history of a document — who changed it, when, and why.

        Single source of truth behind both the ``akb_history`` MCP tool and
        ``GET /api/v1/history/{vault}/{doc}``. Each entry is a git commit.

        A manual/native doc's ``created_at`` is passed to git as a lineage
        boundary so commits from a *previous* document at the same path
        (deleted-and-recreated) don't leak into this doc's history — git keys
        by path, not by document identity. External-Git rows are imported
        after their upstream commits, so their local ``created_at`` is not a
        valid boundary and the upstream path history remains visible. Each
        entry is annotated with a human ``author_name`` resolved from the git
        author.

        Raises ``NotFoundError`` for a missing vault or document; callers
        leave the HTTP/MCP mapping to the global error handlers.
        """
        doc_ref = to_nfc(doc_ref)
        vault_repo, doc_repo, _ = await self._repos()

        vault_id = await vault_repo.get_id_by_name(vault)
        if not vault_id:
            raise NotFoundError("Vault", vault)

        row = await doc_repo.find_by_ref(vault_id, doc_ref)
        if not row:
            raise NotFoundError("Document", doc_ref)

        since_epoch = None
        created_at = row.get("created_at")
        if row.get("source") != "external_git" and created_at is not None:
            since_epoch = int(created_at.timestamp())

        entries = await asyncio.to_thread(
            self.git.file_log,
            vault, row["path"],
            max_count=limit, since_epoch=since_epoch,
        )
        entries = await self._annotate_history_authors(entries)
        return {"uri": doc_uri(row["vault_name"], row["path"]), "history": entries}

    async def _annotate_history_authors(self, entries: list[dict]) -> list[dict]:
        """Add a human ``author_name`` to each ``file_log`` entry.

        The write path sets the git author name to the actor's ``agent_id``,
        which is the user's ``username`` (see ``put``/``update``). Legacy or
        external-git rows may instead carry a user UUID. ``resolve_display_names``
        handles either form; authors that match no user keep only the raw
        ``author``.
        """
        names = await resolve_display_names(e.get("author") for e in entries)
        if not names:
            return entries
        for e in entries:
            author = e.get("author")
            if not author:
                continue
            name = names.get(author)
            if name:
                e["author_name"] = name
        return entries

    async def _get_public_slug(self, row: dict) -> str | None:
        """Newest publication slug for the document `row`, or None.

        Takes the whole row rather than (vault, path): the lookup keys on
        `publications.document_id`, so it needs the identity the caller
        already resolved, and re-deriving it from a path here would put back
        the indirection this keys on the id to avoid. See
        `newest_public_slug`.
        """
        pool = await get_pool()
        async with pool.acquire() as conn:
            return await newest_public_slug(
                conn,
                vault_id=row["vault_id"],
                document_id=row["id"],
                resource_uri=doc_uri(row["vault_name"], row["path"]),
            )

    # ── Update ────────────────────────────────────────────────

    async def update(
        self, vault: str, doc_ref: str, req: DocumentUpdateRequest,
        agent_id: str | None = None, *, skill_internal: bool = False,
        idempotency_actor: uuid.UUID | None = None,
    ) -> DocumentPutResponse:
        if req.idempotency_key is not None:
            from app.services.document_idempotency import DocumentIdempotencyUnsupportedError
            raise DocumentIdempotencyUnsupportedError()
        validate_update_preconditions(
            content=req.content, expected_commit=req.expected_commit,
            expected_content_hash=req.expected_content_hash,
        )
        if req.status is not None and req.status not in DOC_STATUSES:
            raise ValidationError(
                f"status must be one of {list(DOC_STATUSES)}, got {req.status!r}"
            )
        vault_repo, doc_repo, _ = await self._repos()

        vault_id = checked_vault_id(vault, await vault_repo.get_id_by_name(vault))

        # Resolve once to learn the path, then acquire the lock and re-read.
        row = await doc_repo.find_by_ref(vault_id, doc_ref)
        if not row:
            raise NotFoundError("Document", doc_ref)
        file_path = row["path"]
        skill_policy.check_update(file_path, req.type, internal=skill_internal)

        async with self._path_lock(vault_id, file_path, vault_name=vault) as conn:
            # Re-read under the lock so we observe any commit that landed
            # between the initial resolution and lock acquisition. Uses the
            # lock connection so the whole update holds one pool connection.
            # The collection is locked before the document (see _lock_document).
            row = await self._lock_document(doc_repo, conn, vault_id, doc_ref, share_collection=True)

            # Optimistic concurrency: if caller pinned expected_commit, refuse
            # the write when the row has moved on. Caller should re-read and
            # retry against the new HEAD.
            if req.expected_commit is not None and row["current_commit"] != req.expected_commit:
                raise ConflictError(
                    f"current_commit moved: expected {req.expected_commit}, "
                    f"actual {row['current_commit']}"
                )

            if req.title is not None and req.title_conflict_policy == "reject":
                collection_path, _ = _split_doc_path(row["path"])
                existing = await doc_repo.find_title_conflict(
                    vault_id,
                    collection_path,
                    req.title,
                    exclude_id=row["id"],
                    conn=conn,
                )
                if existing:
                    raise DocumentTitleConflictError(
                        title=req.title,
                        collection=collection_path,
                        existing_path=existing["path"],
                        existing_title=existing["title"],
                    )

            response = await self._update_locked(
                req=req, agent_id=agent_id, vault=vault,
                vault_id=vault_id, doc_repo=doc_repo, row=row, conn=conn,
            )

        # POST-COMMIT. `_path_lock` owns the transaction (it yields inside
        # `lock_conn.transaction()`), so it commits only as the `async with`
        # above exits — which is why this cannot live inside `_update_locked`.
        # Invalidating pre-commit leaves a window in which a concurrent reader
        # misses, re-reads the *old* row, and re-caches it; no second
        # invalidation would ever follow, so the stale body would be served for
        # a full TTL.
        if file_path == skill_policy.VAULT_SKILL_PATH:
            from app.services import vault_skill_service
            vault_skill_service.invalidate(vault)
        return response

    async def _update_locked(self, *, req, agent_id, vault, vault_id, doc_repo, row, conn) -> DocumentPutResponse:
        now = datetime.now(timezone.utc)
        pg_doc_id = row["id"]
        file_path = row["path"]

        current_content = await asyncio.to_thread(self.git.read_file, vault, file_path)
        if current_content is None:
            raise NotFoundError("Document file", file_path)

        current_fm, current_body = _parse_markdown(
            current_content,
            fallback_metadata=_document_row_frontmatter(row),
        )
        current_hash, _ = await self._ensure_document_hash(doc_repo, row, current_body, conn=conn)
        if req.expected_content_hash is not None and req.expected_content_hash != current_hash:
            raise ConflictError(
                f"content_hash moved: expected {req.expected_content_hash}, "
                f"actual {current_hash}"
            )

        # Preserve pre-existing cross-vault metadata as inert legacy content so
        # unrelated edits still work, but reject any newly introduced value
        # before the Git commit. Re-extraction below removes any legacy edge.
        if req.depends_on is not None:
            validate_new_structured_relation_refs(
                vault,
                req.depends_on,
                existing_refs=ensure_list(current_fm.get("depends_on", [])),
            )
        if req.related_to is not None:
            validate_new_structured_relation_refs(
                vault,
                req.related_to,
                existing_refs=ensure_list(current_fm.get("related_to", [])),
            )

        # Merge updates
        if req.title:
            current_fm["title"] = req.title
        if req.type:
            current_fm["type"] = req.type
        if req.status:
            current_fm["status"] = req.status
        if req.tags is not None:
            current_fm["tags"] = req.tags
        # Legacy null/omission are no-ops; an explicit empty string clears.
        if req.domain is not None:
            current_fm["domain"] = req.domain
        if req.summary is not None:
            current_fm["summary"] = req.summary
        if req.depends_on is not None:
            current_fm["depends_on"] = req.depends_on
        if req.related_to is not None:
            current_fm["related_to"] = req.related_to
        current_fm["updated_at"] = now.isoformat()

        new_body = req.content if req.content is not None else current_body
        new_md = _compose_markdown(current_fm, new_body)
        previous_hash = current_hash
        content_hash = _certified_content_hash(new_md)

        asset_ids = await asset_service.claim_document_assets(
            conn,
            vault_id=vault_id,
            markdown=new_body,
            strict=False,
            previous_markdown=current_body,
        )

        # The document's implicit edges are rewritten before the Vault's event
        # lock: the rewrite needs nothing from the Git commit, and any edge or
        # insert it has to wait for is then waited for without holding that
        # lock and before Git changes.
        if req.content is not None or req.depends_on is not None or req.related_to is not None:
            depends = current_fm.get("depends_on", []) or []
            related = current_fm.get("related_to", []) or []
            implements = current_fm.get("implements", []) or []
            await store_document_relations(
                conn, vault_id, vault, file_path,
                depends, related, implements,
                new_body,
            )

        # A Git commit does not roll back with this transaction: take the
        # Vault's event lock first, so a busy Vault fails the write before Git
        # changes. The collection and document rows are already locked.
        if conn is not None:
            await lock_vault_events(conn, vault_id)
        message = req.message or f"Update {file_path}"
        commit_msg = f"[update] {file_path}\n\nagent: {agent_id or 'unknown'}\naction: update\nsummary: {message}"
        commit_hash = await run_git_write(
            self.git.commit_file,
            vault_name=vault, file_path=file_path,
            content=new_md, message=commit_msg,
            author_name=agent_id or "AKB System",
        )
        logger.info("Document updated: %s (commit: %s)", file_path, commit_hash[:8])

        await doc_repo.update(
            pg_doc_id, title=req.title, doc_type=req.type, status=req.status,
            summary=req.summary, domain=req.domain, now=now,
            commit_hash=commit_hash, content_hash=content_hash,
            hash_algorithm=HASH_ALGORITHM, content_hash_commit=commit_hash,
            tags=req.tags, conn=conn,
        )
        await asset_service.sync_document_assets(
            conn,
            owner=DocumentAssetOwner(vault_id=vault_id, document_id=pg_doc_id),
            document_path=file_path,
            commit_hash=commit_hash,
            asset_ids=asset_ids,
            previous_commit=row.get("current_commit"),
        )

        chunks_indexed = 0
        # chunks + relations + event run on the lock connection's existing
        # transaction (opened in `_path_lock`), so partial failure rolls back
        # all three together and the whole update holds one pool connection.
        if req.content is not None:
            # Use the values that were actually persisted to DB, not the
            # raw request — e.g. req.title may be None when caller kept
            # the title unchanged.
            meta_header = build_doc_metadata_header(
                vault_name=vault, path=file_path,
                title=req.title or row["title"],
                summary=req.summary if req.summary is not None else row["summary"],
                tags=req.tags if req.tags is not None else (list(row["tags"]) if row["tags"] else []),
                doc_type=req.type or row["doc_type"],
            )
            chunks = chunk_markdown(new_body, metadata_header=meta_header)
            chunks_indexed = await write_source_chunks(
                conn, "document", str(pg_doc_id),
                vault_id=vault_id,
                chunks=chunks,
            )

        await emit_event(
            conn, "document.update",
            vault_id=vault_id,
            resource_uri=doc_uri(vault, file_path),
            actor_id=agent_id,
            payload={
                "vault": vault,
                "path": file_path,
                "commit_hash": commit_hash,
                "content_hash": content_hash,
                "hash_algorithm": HASH_ALGORITHM,
                "content_changed": req.content is not None,
                "resource_id": str(pg_doc_id),
                "previous_status": row["status"],
                "status": req.status if req.status is not None else row["status"],
            },
        )

        return DocumentPutResponse(
            uri=doc_uri(vault, file_path),
            vault=vault, path=file_path,
            commit_hash=commit_hash, current_commit=commit_hash,
            previous_commit=row.get("current_commit"),
            previous_content_hash=previous_hash,
            content_hash=content_hash, hash_algorithm=HASH_ALGORITHM,
            action="updated", chunks_indexed=chunks_indexed, entities_found=0,
        )

    # ── Move / rename ─────────────────────────────────────────

    async def move(
        self, vault: str, doc_ref: str, *,
        collection: str | None = None, slug: str | None = None,
        message: str | None = None, agent_id: str | None = None,
        title_conflict_policy: TitleConflictPolicy = "allow",
        skill_internal: bool = False,
    ) -> DocumentPutResponse:
        """Move/rename a document: change its collection and/or slug while
        keeping its identity (id). The move is a ``git mv``, so ``git log
        --follow`` traces the file's history across it later. The old path is
        recorded in ``resource_aliases`` so old akb:// URIs keep resolving;
        graph edges + publications referencing the old URI are rewritten. At
        least one of ``collection``/``slug`` must be provided, and the resulting
        path must differ from the current one (else it is rejected as a no-op).
        """
        from app.repositories.document_repo import (
            add_resource_alias,
            drop_resource_alias,
        )

        vault_repo, doc_repo, coll_repo = await self._repos()
        vault_id = checked_vault_id(vault, await vault_repo.get_id_by_name(vault))

        if collection is None and slug is None:
            raise ValidationError("move requires at least one of collection or slug")
        # An explicitly-requested slug is a precise rename target — like create,
        # a collision on it rejects rather than silently suffixing.
        explicit_slug = bool(slug)

        row = await doc_repo.find_by_ref(vault_id, doc_ref)
        if not row:
            raise NotFoundError("Document", doc_ref)
        old_path = row["path"]

        # Best-effort target estimate, used only to pick the lock. The
        # AUTHORITATIVE target is recomputed from the fresh row after the lock,
        # since a concurrent move could change this doc's path between this read
        # and lock acquisition (the recompute + UNIQUE(vault_id, path) make the
        # stale-read race safe). When the slug is kept (not re-specified), strip
        # any collision suffix THIS doc added before so a move doesn't nest them.
        def _target(base_path: str, doc_id: uuid.UUID) -> tuple[str, str, str]:
            cur_coll, cur_base = _split_doc_path(base_path)
            nc = _normalize_collection(collection) if collection is not None else cur_coll
            ns = slugify(slug) if slug else _strip_own_suffix(cur_base, doc_id)
            return nc, ns, _doc_path(nc, ns)

        _, _, est_new_path = _target(old_path, row["id"])
        skill_policy.check_move(old_path, est_new_path, internal=skill_internal)

        async with self._move_lock(vault_id, old_path, est_new_path, vault_name=vault) as conn:
            # Re-read under the lock and recompute the target from fresh state.
            # Both collections are locked before the document, in the order a
            # recursive collection delete takes them (see _lock_document); the
            # destination is created here if it is new. Each attempt runs in a
            # savepoint: a document that moved meanwhile rolls it back,
            # releasing the collection and document locks, and the next
            # attempt starts from a fresh read.
            for _ in range(3):
                try:
                    async with conn.transaction():
                        current = await doc_repo.find_by_ref_with_conn(conn, vault_id, doc_ref)
                        if not current:
                            raise NotFoundError("Document", doc_ref)
                        target_coll, _, _ = _target(current["path"], current["id"])
                        new_collection_id = (
                            await self._collection_for_write(
                                coll_repo, vault_id, target_coll, conn,
                                also_lock=current.get("collection_id"),
                            )
                            if target_coll else None
                        )
                        if new_collection_id is None:
                            await lock_collection_rows(conn, [current.get("collection_id")])
                        row = await doc_repo.find_by_ref_with_conn(
                            conn, vault_id, doc_ref, for_update=True,
                        )
                        if not row:
                            raise NotFoundError("Document", doc_ref)
                        if (row.get("id"), row["path"], row.get("collection_id")) != (
                            current.get("id"), current["path"], current.get("collection_id")
                        ):
                            raise _StaleRead
                except _StaleRead:
                    continue
                break
            else:
                raise ConflictError(f"Document {doc_ref} moved during this write; retry it")
            old_path = row["path"]
            pg_doc_id = row["id"]
            old_collection_id = row["collection_id"]

            new_coll, new_base_slug, base_new_path = _target(old_path, pg_doc_id)
            skill_policy.check_move(old_path, base_new_path, internal=skill_internal)
            if base_new_path == old_path:
                raise ValidationError(
                    "move is a no-op: the target path equals the current path"
                )

            if title_conflict_policy == "reject":
                existing = await doc_repo.find_title_conflict(
                    vault_id,
                    new_coll,
                    row["title"],
                    exclude_id=pg_doc_id,
                    conn=conn,
                )
                if existing:
                    raise DocumentTitleConflictError(
                        title=row["title"],
                        collection=new_coll,
                        existing_path=existing["path"],
                        existing_title=existing["title"],
                    )

            # On-collision suffix (same robust rule as create): if the clean
            # target is taken by a DIFFERENT doc, disambiguate with this doc's
            # own uuid. self_id lets a target already held by THIS doc count as
            # free, so a redundant re-move collapses to the no-op check below.
            new_path = await self._resolve_free_path(
                doc_repo, vault_id, base_new_path, pg_doc_id, conn, self_id=pg_doc_id
            )
            if new_path == old_path:
                raise ValidationError("move is a no-op: the target path equals the current path")
            # A suffix was forced (collision) but the caller pinned this slug →
            # reject instead of silently renaming to something they didn't ask for.
            if explicit_slug and new_path != base_new_path:
                raise ConflictError(f"Document already exists at path: {base_new_path}")

            # The destination has no document (resolved free above) — but it
            # may still have a PUBLICATION, left behind by a document that was
            # deleted without its cascade. Publications resolve by path, so
            # landing here would hand this document the stale public slug —
            # the same outcome as creating a new document at that path,
            # reached without creating anything. `move` rewrites publications
            # at the SOURCE uri further down (they follow the document); it has
            # never looked at the destination.
            #
            # Before the git mv, deliberately. Raising after it would leave the
            # commit in place while this transaction rolls back — git and PG
            # would then disagree about where the document lives, which is a
            # worse state than the write we are refusing.
            from app.services.publication_service import (
                assert_no_orphan_publication_for_document,
            )
            await assert_no_orphan_publication_for_document(
                conn, vault_name=vault, path=new_path,
            )

            now = datetime.now(timezone.utc)
            live_asset_ids = await asset_service.list_live_document_asset_ids(
                conn, owner=DocumentAssetOwner(vault_id=vault_id, document_id=pg_doc_id),
            )
            summary = message or f"{old_path} -> {new_path}"
            commit_msg = (
                f"[move] {old_path} -> {new_path}\n\n"
                f"agent: {agent_id or 'unknown'}\naction: move\nsummary: {summary}"
            )
            # A Git commit does not roll back with this transaction. Lock the
            # rows this move changes later (both collections above, the edges
            # here), then the Vault's event lock, so a busy Vault fails it
            # before Git changes and it holds the event lock only while it
            # waits for nothing else.
            await lock_resource_edges(conn, doc_uri(vault, old_path))
            await lock_vault_events(conn, vault_id)
            try:
                commit_hash = await run_git_write(
                    self.git.move_file,
                    vault_name=vault, old_path=old_path, new_path=new_path,
                    message=commit_msg, author_name=agent_id or "AKB System",
                )
            except FileNotFoundError:
                # Crash-recovery idempotence: a prior move committed the git mv
                # but its DB tx didn't commit, so on retry the source is already
                # gone. If the file now lives at new_path, adopt the current HEAD
                # and finish the DB side; otherwise it's a genuine missing file.
                head = await asyncio.to_thread(self.git.current_commit, vault)
                if head is None or await asyncio.to_thread(self.git.read_file, vault, new_path) is None:
                    raise
                logger.warning(
                    "Move recovery: %s already at %s in git — reconciling DB to HEAD %s",
                    old_path, new_path, head[:8],
                )
                commit_hash = head
            logger.info("Document moved: %s -> %s (commit: %s)", old_path, new_path, commit_hash[:8])

            await doc_repo.update_path(
                pg_doc_id, new_path, collection_id=new_collection_id,
                now=now, commit_hash=commit_hash, conn=conn,
            )
            await asset_service.sync_document_assets(
                conn,
                owner=DocumentAssetOwner(vault_id=vault_id, document_id=pg_doc_id),
                document_path=new_path,
                commit_hash=commit_hash,
                asset_ids=live_asset_ids,
                previous_commit=row.get("current_commit"),
                previous_path=old_path,
            )

            # Keep collection doc counts honest when the folder changed.
            if old_collection_id != new_collection_id:
                if old_collection_id:
                    await coll_repo.decrement_count(old_collection_id, now, conn=conn)
                if new_collection_id:
                    await coll_repo.increment_count(new_collection_id, now, conn=conn)

            # Redirect old_path -> this id; clear any stale redirect now shadowed
            # by a real doc landing on new_path.
            await add_resource_alias(conn, vault_id, "document", old_path, pg_doc_id)
            await drop_resource_alias(conn, vault_id, "document", new_path)

            # Rewrite graph edges + publications that referenced the old URI so
            # the live graph stays correct (old links also resolve via alias).
            # Guard edges' UNIQUE(source_uri, target_uri, relation_type): move
            # only rows that won't duplicate an edge already present at the new
            # URI, then drop the leftovers (they ARE such duplicates). Without
            # this, a move onto a path that previously held an equivalent edge
            # would throw a UniqueViolation and abort the whole move.
            old_uri = doc_uri(vault, old_path)
            new_uri = doc_uri(vault, new_path)
            await relink_resource_edges(conn, vault_id, old_uri, new_uri)
            # A move does NOT change which document a publication is bound to:
            # `publications.document_id` is the binding and identity is what a
            # move preserves. This rewrite keeps the DERIVED half — the
            # path-shaped `resource_uri` the API returns and the cleanup /
            # orphan-guard helpers match on — from going stale. Matching on
            # the old URI rather than on `document_id` is deliberate: it also
            # catches rows the migration-058 backfill left with a NULL
            # `document_id`, which are precisely the ones nothing else keeps
            # current.
            await conn.execute(
                "UPDATE publications SET resource_uri = $1 WHERE vault_id = $2 AND resource_uri = $3",
                new_uri, vault_id, old_uri,
            )

            # Re-chunk so the doc-metadata header carries the new path.
            chunks_indexed = 0
            content = await asyncio.to_thread(self.git.read_file, vault, new_path)
            if content is not None:
                _, body = _parse_markdown(content)
                meta_header = build_doc_metadata_header(
                    vault_name=vault, path=new_path, title=row["title"],
                    summary=row["summary"],
                    tags=list(row["tags"]) if row["tags"] else [],
                    doc_type=row["doc_type"],
                )
                chunks = chunk_markdown(body, metadata_header=meta_header)
                chunks_indexed = await write_source_chunks(
                    conn, "document", str(pg_doc_id), vault_id=vault_id, chunks=chunks,
                )
            else:
                # Invariant violation: the file we just `git mv`-ed is unreadable.
                # Don't abort (that would diverge git from DB — the path move is
                # already committed). But DROP the now-orphaned chunks: the
                # re-chunk above (skipped here) would have *replaced* them, so
                # leaving them serves a stale, wrong-path embedding under the new
                # path. Dropping makes the doc honestly UNSEARCHABLE until its
                # next edit/reindex — the correct failure mode here.
                await delete_document_chunks(conn, str(pg_doc_id))
                logger.error(
                    "Move re-index FAILED: %s unreadable right after git mv "
                    "(doc_id=%s, commit=%s) — dropped stale chunks; doc is "
                    "UNSEARCHABLE until next reindex",
                    new_path, pg_doc_id, commit_hash[:8],
                )

            await emit_event(
                conn, "document.move",
                vault_id=vault_id,
                resource_uri=new_uri,
                actor_id=agent_id,
                payload={
                    "vault": vault, "path": new_path, "old_path": old_path,
                    "old_uri": old_uri, "commit_hash": commit_hash,
                    "resource_id": str(pg_doc_id),
                },
            )

            return DocumentPutResponse(
                uri=new_uri, vault=vault, path=new_path,
                commit_hash=commit_hash, current_commit=commit_hash,
                previous_commit=row.get("current_commit"),
                content_hash=row.get("content_hash"),
                hash_algorithm=row.get("hash_algorithm"),
                action="moved", chunks_indexed=chunks_indexed, entities_found=0,
            )

    # ── Edit ──────────────────────────────────────────────────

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
        """Edit a document by replacing exact text in its body.

        Args:
            old_string: Exact text to find. Must be unique unless replace_all=True.
            new_string: Replacement text. Can be empty to delete.
            replace_all: If True, replace all occurrences. If False, old_string must be unique.
            base_commit: Optional OCC pin — reject with 409 if the doc's
                current_commit doesn't match. Use to detect a concurrent
                writer between the agent's read and edit submission.

        Raises:
            EditError: If old_string is empty, not found, or not unique (and replace_all=False).
        """
        validate_token(base_commit, name="base_commit")
        vault_repo, doc_repo, _ = await self._repos()

        vault_id = await vault_repo.get_id_by_name(vault)
        if not vault_id:
            raise NotFoundError("Vault", vault)

        row = await doc_repo.find_by_ref(vault_id, doc_ref)
        if not row:
            raise NotFoundError("Document", doc_ref)
        file_path = row["path"]
        skill_policy.check_update(file_path, None, internal=skill_internal)

        async with self._path_lock(vault_id, file_path, vault_name=vault) as conn:
            row = await self._lock_document(doc_repo, conn, vault_id, doc_ref, share_collection=True)
            if base_commit is not None and row["current_commit"] != base_commit:
                raise ConflictError(
                    f"current_commit moved: expected {base_commit}, "
                    f"actual {row['current_commit']}"
                )
            response = await self._edit_locked(
                vault=vault, vault_id=vault_id, row=row, doc_repo=doc_repo,
                old_string=old_string, new_string=new_string,
                replace_all=replace_all, message=message, agent_id=agent_id,
                conn=conn,
            )

        # POST-COMMIT, for the same reason and with the same placement as
        # `update()`: `_path_lock` owns the transaction and commits only as the
        # `async with` above exits, so invalidating any earlier leaves a window
        # where a concurrent reader re-caches the pre-commit body for a full
        # TTL. `edit` reaches the canonical document through its own lane, so
        # it needs its own hook — update()'s does not cover it.
        if file_path == skill_policy.VAULT_SKILL_PATH:
            from app.services import vault_skill_service
            vault_skill_service.invalidate(vault)
        return response

    async def _edit_locked(
        self, *, vault, vault_id, row, doc_repo,
        old_string, new_string, replace_all, message, agent_id, conn,
    ) -> DocumentPutResponse:
        now = datetime.now(timezone.utc)
        pg_doc_id = row["id"]
        file_path = row["path"]

        current_content = await asyncio.to_thread(self.git.read_file, vault, file_path)
        if current_content is None:
            raise NotFoundError("Document file", file_path)

        current_fm, current_body = _parse_markdown(
            current_content,
            fallback_metadata=_document_row_frontmatter(row),
        )

        # Apply edit — validate old_string and find occurrences
        if not old_string:
            raise EditError("old_string cannot be empty")

        occurrences = current_body.count(old_string)
        if occurrences == 0:
            raise EditError(
                "old_string not found in document body. "
                "Use akb_get to verify current content."
            )
        if occurrences > 1 and not replace_all:
            raise EditError(
                f"old_string appears {occurrences} times in document. "
                f"Add more surrounding context to make it unique, or set replace_all=true."
            )

        if replace_all:
            new_body = current_body.replace(old_string, new_string)
        else:
            new_body = current_body.replace(old_string, new_string, 1)

        if new_body == current_body:
            content_hash, hash_algorithm = await self._ensure_document_hash(
                doc_repo, row, current_body, conn=conn,
            )
            return DocumentPutResponse(
                uri=doc_uri(vault, file_path),
                vault=vault, path=file_path,
                commit_hash=row.get("current_commit") or "",
                current_commit=row.get("current_commit"),
                content_hash=content_hash, hash_algorithm=hash_algorithm,
                action="unchanged", chunks_indexed=0, entities_found=0,
            )

        current_fm["updated_at"] = now.isoformat()
        new_md = _compose_markdown(current_fm, new_body)
        previous_hash = row.get("content_hash") or _body_content_hash(current_body)
        content_hash = _certified_content_hash(new_md)

        asset_ids = await asset_service.claim_document_assets(
            conn,
            vault_id=vault_id,
            markdown=new_body,
            strict=False,
            previous_markdown=current_body,
        )

        # The document's implicit edges are rewritten before the Vault's event
        # lock, as in `_update_locked`.
        depends = current_fm.get("depends_on", []) or []
        related = current_fm.get("related_to", []) or []
        implements = current_fm.get("implements", []) or []
        await store_document_relations(
            conn, vault_id, vault, file_path,
            depends, related, implements,
            new_body,
        )

        # A Git commit does not roll back with this transaction: take the
        # Vault's event lock first, so a busy Vault fails the write before Git
        # changes. The collection and document rows are already locked.
        if conn is not None:
            await lock_vault_events(conn, vault_id)
        msg = message or f"Edit {file_path}"
        commit_msg = f"[edit] {file_path}\n\nagent: {agent_id or 'unknown'}\naction: edit\nsummary: {msg}"
        commit_hash = await run_git_write(
            self.git.commit_file,
            vault_name=vault, file_path=file_path,
            content=new_md, message=commit_msg,
            author_name=agent_id or "AKB System",
        )
        logger.info("Document edited: %s (commit: %s)", file_path, commit_hash[:8])

        await doc_repo.update(
            pg_doc_id, title=None, doc_type=None, status=None,
            summary=None, domain=None, now=now,
            commit_hash=commit_hash, content_hash=content_hash,
            hash_algorithm=HASH_ALGORITHM, content_hash_commit=commit_hash,
            tags=None, conn=conn,
        )
        await asset_service.sync_document_assets(
            conn,
            owner=DocumentAssetOwner(vault_id=vault_id, document_id=pg_doc_id),
            document_path=file_path,
            commit_hash=commit_hash,
            asset_ids=asset_ids,
            previous_commit=row.get("current_commit"),
        )

        # Re-chunk and re-embed (full pipeline — mirrors update())
        meta_header = build_doc_metadata_header(
            vault_name=vault, path=file_path,
            title=row["title"], summary=row["summary"],
            tags=list(row["tags"]) if row["tags"] else [],
            doc_type=row["doc_type"],
        )
        chunks = chunk_markdown(new_body, metadata_header=meta_header)

        # chunks + relations + event run on the lock connection's existing
        # transaction (opened in `_path_lock`) so a crash between them can't
        # leave the chunk index, the edge graph, and the event stream in
        # inconsistent states — and the whole edit holds one pool connection.
        chunks_indexed = await write_source_chunks(
            conn, "document", str(pg_doc_id),
            vault_id=vault_id,
            chunks=chunks,
        )
        await emit_event(
            conn, "document.update",
            vault_id=vault_id,
            resource_uri=doc_uri(vault, file_path),
            actor_id=agent_id,
            payload={
                "vault": vault,
                "path": file_path,
                "commit_hash": commit_hash,
                "content_hash": content_hash,
                "hash_algorithm": HASH_ALGORITHM,
                "content_changed": True,
                "source": "edit",
                "resource_id": str(pg_doc_id),
            },
        )

        return DocumentPutResponse(
            uri=doc_uri(vault, file_path),
            vault=vault, path=file_path,
            commit_hash=commit_hash, current_commit=commit_hash,
            previous_commit=row.get("current_commit"),
            previous_content_hash=previous_hash,
            content_hash=content_hash, hash_algorithm=HASH_ALGORITHM,
            action="updated", chunks_indexed=chunks_indexed, entities_found=0,
        )

    # ── Delete ────────────────────────────────────────────────

    async def delete(self, vault: str, doc_ref: str, agent_id: str | None = None) -> bool:
        vault_repo, doc_repo, coll_repo = await self._repos()

        vault_id = await vault_repo.get_id_by_name(vault)
        if not vault_id:
            raise NotFoundError("Vault", vault)

        row = await doc_repo.find_by_ref(vault_id, doc_ref)
        if not row:
            raise NotFoundError("Document", doc_ref)
        file_path = row["path"]
        skill_policy.check_delete(file_path)

        async with self._path_lock(vault_id, file_path, vault_name=vault) as conn:
            # Re-resolve under the lock — a concurrent delete may have run.
            # The collection is locked before the document (see _lock_document);
            # this delete changes its count.
            row = await self._lock_document(doc_repo, conn, vault_id, doc_ref, share_collection=False)
            return await self._delete_locked(
                vault=vault, vault_id=vault_id, row=row, agent_id=agent_id,
                doc_repo=doc_repo, coll_repo=coll_repo, conn=conn,
            )

    async def _delete_locked(self, *, vault, vault_id, row, agent_id, doc_repo, coll_repo, conn) -> bool:
        pg_doc_id = row["id"]
        file_path = row["path"]
        collection_id = row["collection_id"]

        # A Git commit does not roll back with this transaction. Lock the
        # edges this delete removes later (the collection and document rows
        # are already locked), then the Vault's event lock, so a busy Vault
        # fails it before Git changes and it holds the event lock only while
        # it waits for nothing else.
        if conn is not None:
            await lock_resource_edges(conn, doc_uri(vault, file_path))
            await lock_vault_events(conn, vault_id)
        commit_msg = f"[delete] {file_path}\n\nagent: {agent_id or 'unknown'}\naction: delete"
        # Idempotent: if the git file is already gone (crash-recovery
        # state, manual cleanup, etc.) the DB cleanup below still runs.
        # Without this, a partial-delete leaves an undeletable document
        # row that needs operator intervention.
        try:
            await run_git_write(
                self.git.delete_file, vault_name=vault, file_path=file_path, message=commit_msg,
            )
        except FileNotFoundError:
            logger.warning(
                "Document %s/%s already absent from git — proceeding with DB-only cleanup",
                vault, file_path,
            )

        # All cascade statements run on the lock connection's existing
        # transaction (opened in `_path_lock`): a crash between any two of
        # them can't leave an orphan `documents` row with no
        # chunks/edges/publications, and the whole delete holds one
        # pool connection.
        await delete_document_chunks(conn, str(pg_doc_id))
        await delete_document_relations(conn, vault, file_path)
        # Drop any rename/move redirects that pointed at this doc so no alias
        # outlives the row it targets (a later doc reusing the old path then
        # resolves to itself, not a tombstone).
        from app.repositories.document_repo import drop_aliases_for_resource
        await drop_aliases_for_resource(conn, vault_id, "document", pg_doc_id)
        # The row delete and the publication cascade are ONE call. That
        # cascade used to be an inline DELETE here (between migrations 022
        # and 058 publications had no `document_id`, so nothing cascaded),
        # and the two OTHER per-row delete paths — the collection cascade's
        # doc loop and the external-git tombstone — never got a copy. 058
        # restored a database cascade, but only for rows that carry a
        # `document_id`; rows it could not bind are still removed by this
        # call alone. With no single
        # original to call, writing a new delete path correctly meant
        # knowing to write the second statement at all. It now
        # lives inside `delete_with_publications`, which also takes the row
        # lock that closes the publish/delete race; see that docstring.
        await doc_repo.delete_with_publications(
            conn, doc_id=pg_doc_id, vault_id=vault_id,
        )

        if collection_id:
            await coll_repo.decrement_count(collection_id, datetime.now(timezone.utc), conn=conn)

        # The Vault's event lock is already held, taken before the Git
        # commit, so this insert does not wait for it.
        await emit_event(
            conn, "document.delete",
            vault_id=vault_id,
            resource_uri=doc_uri(vault, file_path),
            actor_id=agent_id,
            payload={
                "vault": vault,
                "path": file_path,
                "resource_id": str(pg_doc_id),
            },
        )

        logger.info("Document deleted: %s", file_path)
        return True

    # ── Browse ────────────────────────────────────────────────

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
        """Unified vault browse.

        ``depth`` is **tree-depth from the browse root**, mirroring the
        ``tree -L N`` convention:

          * ``depth=0`` — only direct children of the browse root;
            no descent into any collection.
          * ``depth=N`` (N ≥ 1) — additionally descend ``N`` levels
            of collections.
          * ``depth=-1`` — unbounded; the entire subtree of the
            browse root.

        Browse root is the vault root when ``collection`` is omitted,
        otherwise it is that collection. ``content_type`` lets callers
        narrow to ``documents`` / ``tables`` / ``files`` only.

        Collection rows themselves are always emitted (they are
        navigation aids — the response would be useless without them),
        with ``path`` scoped to the requested subtree when
        ``collection`` is provided. ``doc`` / ``table`` / ``file`` rows
        are the ones gated by depth.
        """
        from app.services.search_filters import resolve_archive_scope, status_matches

        if page_size is not None or cursor is not None or name_query is not None or content_type in ("collections", "resources"):
            from app.services.browse_pages import browse_page

            return await browse_page(
                self, await get_pool(), vault, native=False, collection=collection, depth=depth,
                content_type=content_type, include_hashes=include_hashes,
                include_archived=include_archived, archive_scope=archive_scope,
                page_size=page_size if page_size is not None else 100, cursor=cursor, name_query=name_query,
            )

        scope = resolve_archive_scope(archive_scope, include_archived)
        include_archived = scope != "unarchived"
        vault_repo, doc_repo, coll_repo = await self._repos()

        browse_path = collection or ""
        vault_row = await vault_repo.get_by_name(vault)

        if not vault_row:
            return BrowseResponse(vault=vault, path=browse_path, items=[], archive_scope=scope)
        vault_id = vault_row["id"]

        if collection:
            collection_row = await coll_repo.get_by_path(vault_id, collection)
            context = BrowseContext(
                type="collection",
                uri=coll_uri(vault, collection),
                name=(collection_row or {}).get("name") or collection.rsplit("/", 1)[-1],
                path=collection,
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
        prefix = collection or ""

        if show_docs:
            # Collections are conceptually navigation aids for the
            # *document* tree (file/table also live under collections,
            # but a `content_type="tables"` caller is asking for tables
            # specifically — they don't want the nav rows). Gating on
            # show_docs keeps the response narrow when content_type
            # excludes documents.
            items.extend(await self._browse_collections(coll_repo, vault, vault_id, prefix))
            items.extend(await self._browse_docs(
                doc_repo, vault, vault_id, prefix=prefix, max_depth=depth,
                include_hashes=include_hashes, include_archived=include_archived,
            ))
        if show_tables:
            items.extend(await self._browse_tables_by_depth(
                vault, vault_id, prefix=prefix, max_depth=depth,
            ))
        if show_files:
            items.extend(await self._browse_files_by_depth(
                vault, vault_id, prefix=prefix, max_depth=depth,
                include_hashes=include_hashes,
            ))

        items = [item for item in items if item.type != "document" or status_matches(item.status, scope)]
        hint = self._browse_hint(vault, collection, items)
        return BrowseResponse(
            vault=vault,
            archive_scope=scope,
            path=browse_path,
            context=context,
            items=items,
            hint=hint,
        )

    async def _browse_collections(self, coll_repo, vault: str, vault_id, prefix: str) -> list[BrowseItem]:
        """Emit collection rows. With ``prefix`` empty, emits every
        collection in the vault. With a non-empty prefix, restricts to
        collections strictly under that subtree (``prefix/X``,
        ``prefix/X/Y``, …) so a scoped browse only shows the relevant
        navigation slice. The collection at ``prefix`` itself is
        excluded — clients already know they are inside it.

        Each emitted row carries the canonical ``akb://V/coll/X`` URI
        so callers can paste it back into ``akb_browse(uri=...)`` to
        drill in — collections are now URI-citizens like docs / tables
        / files (closing the long-standing gap from pre-0.3.0)."""
        all_rows = await coll_repo.list_by_vault(vault_id)
        items: list[BrowseItem] = []
        for r in all_rows:
            if prefix:
                if not r["path"].startswith(prefix + "/"):
                    continue
            items.append(BrowseItem(
                name=r["name"], path=r["path"], type="collection",
                uri=coll_uri(vault, r["path"]),
                summary=r["summary"], doc_count=r["doc_count"],
                last_updated=r["last_updated"],
            ))
        return items

    async def _browse_docs(
        self,
        doc_repo,
        vault: str,
        vault_id,
        *,
        prefix: str,
        max_depth: int,
        include_hashes: bool = False,
        include_archived: bool = False,
    ) -> list[BrowseItem]:
        """Documents under ``prefix`` whose depth (from inside the
        prefix) is ≤ ``max_depth``. ``max_depth < 0`` is unbounded."""
        rows = await doc_repo.list_docs_by_depth(
            vault_id, max_depth, prefix, include_archived=include_archived,
        )
        items: list[BrowseItem] = []
        for r in rows:
            content_hash = r.get("content_hash")
            hash_algorithm = r.get("hash_algorithm")
            if include_hashes and (
                not content_hash
                or hash_algorithm != HASH_ALGORITHM
                or r.get("content_hash_commit") != r.get("current_commit")
            ):
                raw = await asyncio.to_thread(self.git.read_file, vault, r["path"])
                if raw is not None:
                    _, body = _parse_markdown(raw)
                    content_hash, hash_algorithm = await self._ensure_document_hash(
                        doc_repo, r, body,
                    )
            items.append(
                BrowseItem(
                    name=r["title"], path=r["path"], type="document",
                    uri=doc_uri(vault, r["path"]),
                    summary=r["summary"], doc_type=r["doc_type"], status=r["status"],
                    tags=list(r["tags"]) if r["tags"] else [],
                    last_updated=r["updated_at"],
                    current_commit=r.get("current_commit") if include_hashes else None,
                    content_hash=content_hash if include_hashes else None,
                    hash_algorithm=hash_algorithm if include_hashes else None,
                )
            )
        return items

    async def _browse_tables_by_depth(
        self,
        vault: str,
        vault_id,
        *,
        prefix: str,
        max_depth: int,
        include_hashes: bool = False,
    ) -> list[BrowseItem]:
        """Tables under ``prefix`` whose containing-collection depth
        (relative to the prefix) is ≤ ``max_depth``. ``max_depth < 0``
        is unbounded. Mirrors `_browse_docs`'s semantics so the four
        item types share one rule."""
        from app.repositories import table_registry_repo
        items: list[BrowseItem] = []
        pool = await get_pool()
        async with pool.acquire() as conn:
            vault_row = await conn.fetchrow("SELECT name FROM vaults WHERE id = $1", vault_id)
            table_rows = await table_registry_repo.list_for_vault(
                conn, vault_id, max_depth=max_depth, prefix=prefix,
            )
            counts = await table_data_repo.row_counts(conn, [
                table_data_repo.pg_table_name(vault_row["name"], r["name"]) for r in table_rows
            ])
            for r in table_rows:
                row_count = counts.get(table_data_repo.pg_table_name(vault_row["name"], r["name"]), 0)
                cols = ensure_list(r["columns"]) if isinstance(r["columns"], str) else r["columns"]
                items.append(BrowseItem(
                    # `path` is the table name. Pre-0.3.0 it was a
                    # synthetic `_tables/<name>` string, which made
                    # sense before tables had URIs — the prefix
                    # substituted for "what kind of resource is this".
                    # Now `type="table"` + `uri` (which encodes both
                    # location and kind) carry that signal, so the
                    # synthetic prefix is pure noise.
                    name=r["name"], path=r["name"], type="table",
                    uri=table_uri(vault, r["name"], collection=r.get("collection")),
                    summary=r["description"], row_count=row_count,
                    columns=cols,
                    sql_name=table_data_repo.pg_short_name(r["name"]),
                    collection=r.get("collection"),
                    last_updated=r["created_at"],
                ))
        return items

    async def _browse_files_by_depth(
        self,
        vault: str,
        vault_id,
        *,
        prefix: str,
        max_depth: int,
        include_hashes: bool = False,
    ) -> list[BrowseItem]:
        from app.repositories import vault_files_repo
        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await vault_files_repo.list_for_vault(
                conn, vault_id,
                max_depth=max_depth, prefix=prefix,
                # Browse renders the full list — don't apply a 50-row
                # cap silently. If this turns into a performance issue
                # we can paginate at the route layer.
                limit=10_000,
            )
        return [
            BrowseItem(
                name=r["name"],
                # Build the human path from collection + filename. The
                # canonical handle is `uri`; `path` is purely a
                # display string and must not embed the file UUID.
                path=(f"{r.get('collection')}/{r['name']}" if r.get("collection") else r["name"]),
                type="file",
                # Pass collection so the URI takes 0.3.0 canonical form
                # akb://V/coll/<path>/file/<uuid> instead of root-form
                # akb://V/file/<uuid>. Without this, browse → akb_link
                # round-trips re-pollute the edges table with non-canonical
                # URIs that migration 026 already cleaned up.
                uri=file_uri(vault, str(r["id"]), collection=r.get("collection")),
                mime_type=r["mime_type"],
                size_bytes=r["size_bytes"], summary=r["description"],
                collection=r.get("collection"),
                last_updated=r["created_at"],
                content_hash=r.get("content_hash") if include_hashes else None,
                hash_algorithm=r.get("hash_algorithm") if include_hashes else None,
                etag=r.get("etag") if include_hashes else None,
                storage_version=r.get("storage_version") if include_hashes else None,
                version=(r.get("storage_version") or r.get("etag")) if include_hashes else None,
            )
            for r in rows
        ]

    @staticmethod
    def _browse_hint(vault: str, collection: str | None, items: list[BrowseItem]) -> str:
        if collection:
            return 'Use akb_drill_down(uri=...) to read sections, or akb_get(uri=...) for full content. Pass the canonical `uri` from any item above.'
        if items:
            type_counts: dict[str, int] = {}
            for i in items:
                type_counts[i.type] = type_counts.get(i.type, 0) + 1
            parts = []
            if type_counts.get("collection"):
                parts.append(f'{type_counts["collection"]} collections')
            if type_counts.get("table"):
                parts.append(f'{type_counts["table"]} tables')
            if type_counts.get("file"):
                parts.append(f'{type_counts["file"]} files')
            summary_str = ", ".join(parts) if parts else "empty"
            return f'Vault contains: {summary_str}. Use akb_browse(vault="{vault}", collection="...") to drill into a collection, or content_type to filter.'
        return 'Vault is empty. Use akb_put() to add documents, akb_create_table() for tables, or akb_put_file() for files.'

    # ── Vault management ──────────────────────────────────────

    async def _validate_external_git_create(self, external_git: dict) -> "ValidatedRemote":
        """Layer-1 (create-time) validation of an external-git mirror config.
        Returns the validator's ``ValidatedRemote`` — the
        canonical URL + validated branch + resolved host — on success.

        Fail-closed and SIDE-EFFECT-FREE: the caller has created nothing yet, so
        every reject leaves zero rows (no vault, no sidecar, no poller claim).

        * **kill-switch first** — a deployment with ``external_git_enabled=False``
          (managed tenants) refuses a mirror outright, without parsing or
          DNS-resolving the caller-supplied remote.
        * **shape + policy + DNS host check** then run in ONE ``validate``
          call OFF the event loop (``asyncio.to_thread``): ``resolve_and_check_host``
          does blocking, un-cancellable DNS through a bounded disposable resolver,
          so a wedged upstream resolver can never pin the loop.

        Raises ``ExternalGitPolicyError`` — an IS-A ``ValidationError`` (→ 422)
        whose message NEVER carries the raw URL, userinfo, or token —
        on a scheme/userinfo/host/branch/shape violation, and the 503-class
        ``ExternalGitTransientError`` on a DNS timeout/failure (the caller does
        not persist a half-validated mirror; the client retries).
        """
        from app.config import settings
        from app.services import external_git_validation as egv

        if not settings.external_git_enabled:
            raise ValidationError(
                "external_git mirroring is disabled on this server"
            )
        # The whole validator (shape → canonicalize → branch → host) runs in a
        # worker thread because host resolution is blocking, un-cancellable DNS.
        return await asyncio.to_thread(
            egv.validate, external_git, settings=settings, resolve=True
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
        # Validate before touching any dependency so a bad name is a pure
        # 422 with zero side effects.
        validate_vault_name(name)

        # Layer-1 (create-time) external-git validation.
        # Runs BEFORE any repo/pool/git access so an invalid, malformed, or
        # disabled remote rejects as a pure ValidationError (422) with ZERO side
        # effects — no vault row, no external_git sidecar, no poller claim.
        # `validated_git` carries the canonical URL + validated branch that get
        # PERSISTED below (never the caller's raw input).
        validated_git = None
        if external_git is not None:
            validated_git = await self._validate_external_git_create(external_git)

        vault_repo, doc_repo, coll_repo = await self._repos()

        from app.services.access_service import validate_public_access
        public_access = validate_public_access(public_access)

        if await vault_repo.get_by_name(name):
            raise VaultNameUnavailableError()

        uid = uuid.UUID(owner_id) if owner_id else None

        if validated_git is not None:
            # `validated_git` is set iff `external_git` was provided and passed
            # Layer-1 (a failed validation raised above), so the token/interval
            # reads below are on a real dict — narrow it for the type-checker.
            assert external_git is not None
            # Mirror vaults defer the clone to the external_git_poller so
            # the MCP/HTTP caller doesn't block on multi-hundred-MB
            # network I/O. `git_path` still has to be set — store the
            # expected on-disk location; the poller's first reconcile
            # materialises it. Nothing is written to disk here, so no
            # rollback is needed: the two-row insert is atomic via the
            # PG transaction below, and a failure leaves zero side
            # effects.
            #
            # The sidecar is born `sync_state='pending_preflight'` (migration
            # 046 column DEFAULT) with the legacy scheduler columns at their
            # fence DEFAULTs — create() writes NEITHER, so the durable rollout
            # fence CHECK holds and the poller's Layer-2 preflight re-validates
            # before the row can ever go `active`. The PERSISTED remote is the
            # validator's canonical URL + branch (userinfo rejected, default
            # port dropped, host lowercased) — never the caller's raw input —
            # with the token kept in the SEPARATE auth_token column.
            git_path = str(self.git._bare_path(name))
            pool = await get_pool()
            async with pool.acquire() as conn:
                async with role_authority_transaction(conn):
                    vault_id = await vault_repo.create(
                        name, description, git_path,
                        owner_id=uid, public_access=public_access, conn=conn,
                    )
                    await VaultExternalGitRepository(pool).create(
                        vault_id=vault_id,
                        remote_url=validated_git.canonical_url,
                        remote_branch=validated_git.branch,
                        auth_token=external_git.get("auth_token"),
                        poll_interval_secs=int(external_git.get("poll_interval_secs") or 300),
                        conn=conn,
                    )
            # PG-native RBAC: create vault group roles + grant admin to owner,
            # then mirror public_access (no-op if 'none').
            rs = get_role_sync()
            await rs.on_vault_create(vault_id, uid)
            await rs.on_public_access_change(vault_id, public_access)
            logger.info(
                "Vault created (external_git mirror, pending clone): %s host=%s branch=%s",
                name, _safe_remote_host(external_git["url"]),
                external_git.get("branch") or "main",
            )
            return str(vault_id)

        # Standard path: init_vault writes a bare directory to disk
        # *before* the DB INSERT. If anything fails in between
        # (commit_file crashes, request gets cancelled mid-flight, DB
        # write hits a constraint), the bare directory orphans and
        # init_vault's existence check permanently blocks the same
        # name. Wrap as a transaction: cleanup_vault_dirs undoes the
        # disk side, _rollback_vault_rows undoes the DB side once the
        # vaults row exists. BaseException so SIGTERM and
        # KeyboardInterrupt also unwind cleanly.
        #
        # `_create_lock(name)` is the cheap in-process gate; the nested
        # storage-backed creation lock serializes the WHOLE section including
        # rollback across API/worker processes. Without the outer ownership
        # probe below is unsound: A and B race the same name, A's init
        # wins, B's fails, and B's rollback would see the dir "appear
        # during its attempt" and delete A's repo. (Distinct from the
        # write-lane vault gate on purpose — the creation takes that gate
        # below, inside this lock.)
        #
        # `existed_before` guards the cancellation edge: an absorbed
        # cancel inside run_git_write discards init_vault's outcome —
        # including a FileExistsError for a name that already has a
        # vault. Cleaning up in that state would delete the EXISTING
        # vault's repo. Only ever clean up a directory this request
        # itself brought into existence — and under the create lock,
        # "appeared during this section and wasn't there before" implies
        # exactly that. Both gates are intentionally held through compensation.
        #
        # The new Vault's write-lane gate and then its write admission, the
        # order every document write takes them in, are entered before its
        # first Git commit and before its row becomes visible, and held
        # through the seed, whose put() re-enters both without waiting. A
        # request that reaches the Vault as soon as its row commits waits
        # behind the creation; it cannot fill the Vault's admission or hold
        # its gate and fail the seed after the Git commit. Only the gate is
        # held, not a global lane slot: each Git operation takes a slot for
        # itself, so a creation waiting for the role authority lock holds
        # none of the slots other Vaults' writes need.
        new_vault_id = uuid.uuid4()
        async with _create_lock(name):
            async with self._vault_creation_lock(name):
                async with vault_gate(name), vault_write_admission(new_vault_id, vault=name):
                    return await self._create_vault_standard(
                        name=name, description=description, template=template,
                        public_access=public_access, owner_id=owner_id, uid=uid,
                        external_git=external_git, vault_repo=vault_repo,
                        coll_repo=coll_repo, vault_id=new_vault_id,
                    )

    async def _create_vault_standard(
        self, *, name, description, template, public_access, owner_id, uid,
        external_git, vault_repo, coll_repo, vault_id: uuid.UUID,
    ) -> str:
        existed_before = await asyncio.to_thread(self.git.vault_exists, name)
        git_path: str | None = None
        created_vault_id: uuid.UUID | None = None
        collided_before_disk_create = False
        try:
            try:
                git_path = await run_git_write(self.git.init_vault, name)
            except FileExistsError as exc:
                # Another process can win after the advisory DB pre-check but
                # before this request obtains the storage-backed create lock.
                # Keep that race on the same non-disclosing 409 contract as a
                # database UNIQUE collision; the outer handler still performs
                # ownership-aware compensation for failures that happen after
                # this request creates storage.  This request created nothing,
                # so its outer handler must not remove the winner's directory.
                collided_before_disk_create = True
                raise VaultNameUnavailableError() from exc
            vault_yaml = f"name: {name}\ndescription: {description}\n"
            if template:
                vault_yaml += f"template: {template}\n"
            # Commit executor (not the shared to_thread pool), on a lane slot
            # taken for this commit alone.
            await run_git_write(
                self.git.commit_file,
                vault_name=name, file_path=".vault.yaml",
                content=vault_yaml,
                message=f"[init] Initialize vault: {name}",
            )
            await vault_repo.create(
                name, description, git_path, owner_id=uid, public_access=public_access,
                vault_id=vault_id,
            )
            created_vault_id = vault_id
            # PG-native RBAC: create vault group roles + grant admin to owner,
            # then mirror public_access (no-op if 'none'). Done before template
            # application so any tables the template creates inherit grants
            # from the proper group roles.
            rs = get_role_sync()
            await rs.on_vault_create(vault_id, uid)
            await rs.on_public_access_change(vault_id, public_access)
            if template:
                await self._apply_template(name, vault_id, template, coll_repo)
            # Seed overview/vault-skill.md so every non-mirror vault carries a starter
            # skill doc. The vault owner edits this later via akb_edit/akb_update; agents
            # read it via akb_help(topic="vault-skill", vault=...).
            #
            # Unlike `_apply_template` which writes only git (the existing collection-level
            # `_guide.md` files are not reachable via akb_get because no DB row is created),
            # the vault-skill seed writes BOTH git AND a documents row so akb_get /
            # akb_browse / akb_search can find it.
            if not external_git:  # mirror vaults are read-only
                # Route through the canonical put() so chunks/BM25 indexing,
                # frontmatter composition, collection-count increment, and the
                # document.put event all run — fixing I1–I4.
                # put() calls coll_repo.get_or_create internally, so no
                # separate create_empty is needed.
                seed_req = build_vault_skill_seed_request(name)
                await self.put(
                    seed_req,
                    agent_id=str(owner_id) if owner_id else None,
                    skill_internal=True,
                )
        except BaseException:
            if collided_before_disk_create:
                raise
            # run_compensation: the whole rollback runs to COMPLETION even
            # if the cancellation that may be unwinding us keeps firing;
            # the cancel is re-delivered afterwards. Any rollback-internal
            # failure is logged inside, never masks the original error.
            try:
                await run_compensation(self._rollback_vault_create(
                    name=name,
                    existed_before=existed_before,
                    git_path=git_path,
                    created_vault_id=created_vault_id,
                    template=template,
                ))
            except asyncio.CancelledError:
                raise
            except Exception as rb_err:  # noqa: BLE001 — defense in depth; _rollback logs its own failures
                logger.error("create_vault rollback itself failed for %s: %s", name, rb_err)
            raise
        # Post-success, so the vault row and its seed are committed. A name
        # PROBED before it existed left a negative (None, None) entry behind,
        # which would suppress first-touch injection for up to a full TTL on a
        # brand-new vault. A dict pop cannot fail, but it stays inside the
        # never-fail posture: vault creation must not break over a cache hint.
        try:
            from app.services import vault_skill_service
            vault_skill_service.invalidate(name)
        except Exception as e:  # noqa: BLE001 — cache hygiene, never a failure
            logger.warning("vault_skill invalidate skipped for %s: %s", name, e)
        logger.info("Vault created: %s (owner: %s, template: %s)", name, owner_id, template)
        return str(vault_id)

    async def _rollback_vault_create(
        self, *, name: str, existed_before: bool,
        git_path: str | None, created_vault_id: uuid.UUID | None,
        template: str | None,
    ) -> None:
        """Compensation for a failed create_vault.

        SAFETY RULE — never destroy foreign data: the vaults row becomes
        visible the moment it commits, so the owner can already be writing
        documents to the new vault while creation is still seeding. If any
        such write is detected, the destructive rollback is ABORTED and the
        (functional, partially-seeded) vault is left in place; the creation
        error still surfaces to the caller. Enforced by taking the vault's
        write-lane gate — in-flight foreign writers drain first (they hold
        the gate), new ones are excluded while we check and purge.

        Runs under `_create_lock(name)` (caller holds it) and inside
        run_compensation (no cancellation lands here). Order: DB purge
        BEFORE disk — "orphan dirs blocking a recreate" (logged, operator
        rm -rf) beats "live vaults row whose repo is gone" (500 on every
        write).
        """
        if created_vault_id is None:
            # Nothing visible yet — at most an on-disk dir we own.
            await self._rollback_vault_disk(name, existed_before, git_path)
            return
        # Collection paths this creation owns: the seed's 'overview' plus
        # whatever the template declares. Anything else is a foreign
        # akb_create_collection and vetoes the purge.
        from app.services import template_registry
        owned_paths = {"overview"}
        if template:
            tmpl = template_registry.get(template) or {}
            owned_paths.update(
                c["path"] for c in tmpl.get("collections", []) if c.get("path")
            )
        try:
            async with write_lane(name):
                # The lane gate drains in-flight DOCUMENT writers before the
                # repo dirs get removed below; row-level exclusion against
                # ALL writers (tables/files don't take the lane) happens
                # inside the purge transaction via FOR UPDATE.
                purged = await self._rollback_vault_rows(
                    created_vault_id, name, owned_paths=owned_paths,
                )
                if purged:
                    await self._rollback_vault_disk(name, existed_before, git_path)
        except WriteBusyError:
            logger.error(
                "create_vault rollback for %s SKIPPED: write lane saturated — "
                "the half-created vault is left in place; delete it manually.",
                name,
            )

    async def _rollback_vault_disk(
        self, name: str, existed_before: bool, git_path: str | None,
    ) -> None:
        """Disk rollback — only for a directory THIS request created.
        `git_path is not None` covers the normal case; the extra
        vault_exists() probe covers an absorbed-cancel during init where
        the thread completed but the coroutine never received git_path —
        sound because `_vault_creation_lock(name)` excludes concurrent
        same-name creates across every process sharing the storage volume.
        """
        if existed_before or (
            git_path is None
            and not await asyncio.to_thread(self.git.vault_exists, name)
        ):
            return
        try:
            # Commit executor: cleanup blocks on the vault threading.Lock
            # and rmtree's the repo — keep it off the shared read pool.
            await run_git_write(self.git.cleanup_vault_dirs, name, must_complete=True)
        except Exception as cleanup_err:  # noqa: BLE001
            logger.warning(
                "create_vault rollback cleanup failed for %s: %s — operator must "
                "rm -rf the orphan bare/worktree dir manually before retrying",
                name, cleanup_err,
            )

    async def _rollback_vault_rows(
        self, vault_id: uuid.UUID, name: str, *, owned_paths: set[str],
    ) -> bool:
        """Best-effort DB purge for a failed create_vault. Returns True when
        the purge ran (safe to remove the repo dirs too), False when it was
        aborted or failed (the vault must be LEFT IN PLACE).

        TOCTOU-free foreign-write detection: the transaction first locks the
        vaults row with SELECT ... FOR UPDATE. Every FK writer — documents,
        vault_tables (akb_create_table takes no write lane), vault_files —
        holds FOR KEY SHARE on that row until its transaction ends, which
        conflicts with FOR UPDATE. So in-flight foreign writes commit BEFORE
        our lock is granted (the re-check below then sees them and aborts),
        and later ones block until this transaction ends and then fail their
        FK cleanly against the deleted row — the ON DELETE CASCADE on
        vault_tables can never swallow an acknowledged foreign row.

        Foreign = any document off the pinned seed path; any file / table /
        publication (creation makes none of those); any OTHER vault's
        table_query publication referencing this vault by name
        (query_vault_names); any collection outside ``owned_paths`` (seed
        'overview' + template paths). The remaining vaults-FK tables are
        creation-derived or consistent to purge: chunks (derived from the
        seed), edges/resource_aliases (endpoints can only be the seed doc
        once the doc guard passes), vault_access (access metadata shares
        the vault's fate — round-8 disposition). Accepted residual
        ambiguity: a foreign write landing exactly at
        overview/vault-skill.md inside the creation window is
        indistinguishable from our seed.

        Never raises: the original create failure must stay the surfaced
        error; a failed purge is logged for operator follow-up.
        """
        try:
            pool = await get_pool()
            async with acquire_given_back(pool) as conn:
                async with role_authority_transaction(conn):
                    locked = await conn.fetchrow(
                        "SELECT id FROM vaults WHERE id = $1 FOR UPDATE", vault_id,
                    )
                    if locked is None:
                        # Row already gone (competing manual delete) — the
                        # disk dirs are still ours to clean.
                        return True
                    # xvault_pubs: table_query publications OWNED BY OTHER
                    # vaults can reference this vault by NAME via
                    # query_vault_names (TEXT[], no FK) — purging the vault
                    # would break their already-shared public URLs at
                    # resolution time. Name-based, so the FOR UPDATE
                    # serialization does NOT cover it: a publish committing
                    # inside the check→purge window still dangles. Accepted
                    # residual — the window is microseconds and delete_vault
                    # has the identical (pre-existing) dangling hazard.
                    foreign = await conn.fetchrow(
                        """
                        SELECT
                          (SELECT COUNT(*) FROM documents
                            WHERE vault_id = $1 AND path <> 'overview/vault-skill.md') AS docs,
                          -- This is a rollback safety guard, not a UI resource
                          -- count: every concurrent byte write, including a
                          -- hidden editor attachment, must prevent vault purge.
                          (SELECT COUNT(*) FROM vault_files WHERE vault_id = $1) AS files,
                          (SELECT COUNT(*) FROM vault_tables WHERE vault_id = $1) AS tables,
                          (SELECT COUNT(*) FROM publications WHERE vault_id = $1) AS pubs,
                          (SELECT COUNT(*) FROM publications
                            WHERE $3 = ANY(query_vault_names)) AS xvault_pubs,
                          (SELECT COUNT(*) FROM collections
                            WHERE vault_id = $1 AND path <> ALL($2::text[])) AS colls
                        """,
                        vault_id, list(owned_paths), name,
                    )
                    foreign_keys = ("docs", "files", "tables", "pubs", "xvault_pubs", "colls")
                    if any(foreign[k] for k in foreign_keys):
                        logger.error(
                            "create_vault rollback for %s ABORTED: the vault already "
                            "accepted writes from other requests (%s) — leaving it in "
                            "place (partially seeded). The creation error still "
                            "propagates; delete the vault manually if it is unwanted.",
                            name,
                            ", ".join(f"{k}={foreign[k]}" for k in foreign_keys),
                        )
                        return False
                    # events first: the seed put() emitted document.put rows
                    # (events has no vault FK cascade) — leaving them would
                    # feed consumers an event for a vault this rollback is
                    # about to erase. The delete trigger records a retention
                    # watermark for the vault, which the vault's own delete
                    # trigger removes below.
                    await conn.execute("DELETE FROM events WHERE vault_id = $1", vault_id)
                    await conn.execute("DELETE FROM edges WHERE vault_id = $1", vault_id)
                    await delete_vault_chunks(conn, vault_id)
                    await conn.execute("DELETE FROM documents WHERE vault_id = $1", vault_id)
                    await conn.execute("DELETE FROM collections WHERE vault_id = $1", vault_id)
                    await conn.execute("DELETE FROM vault_access WHERE vault_id = $1", vault_id)
                    await conn.execute("DELETE FROM vaults WHERE id = $1", vault_id)
        except Exception as e:  # noqa: BLE001
            logger.error(
                "create_vault rollback: DB purge failed for vault %s (%s): %s — "
                "the half-created vault (rows AND repo) is left in place; "
                "delete the vault manually",
                name, vault_id, e,
            )
            return False
        try:
            await get_role_sync().on_vault_delete(vault_id)
        except Exception as e:  # noqa: BLE001
            logger.warning(
                "create_vault rollback: role cleanup failed for vault %s (%s): %s",
                name, vault_id, e,
            )
        return True

    async def _apply_template(self, vault_name: str, vault_id: uuid.UUID, template: str, coll_repo) -> None:
        """Apply a vault template via the shared TemplateRegistry."""
        from app.services import template_registry

        tmpl = template_registry.get(template)
        if tmpl is None:
            logger.warning("Template not found: %s", template)
            return

        for coll in tmpl.get("collections", []):
            path = coll["path"]
            coll_name = coll.get("name", path)
            guide = coll.get("guide", "")

            # Create collection. Defensive: never call get_or_create
            # with an empty path — that would re-introduce the phantom
            # path='' row that issues #81/#82 fixed. Today every shipped
            # template has a non-empty path; the guard exists so a
            # future template typo can't quietly resurrect the bug.
            if not path:
                logger.warning(
                    "Template %s collection skipped: empty path", template,
                )
                continue
            await coll_repo.get_or_create(vault_id, path)

            # Create _guide.md in collection
            if guide:
                guide_content = f"# {coll_name}\n\n{guide.strip()}"
                suggested = coll.get("suggested_types", [])
                if suggested:
                    guide_content += f"\n\nSuggested document types: {', '.join(suggested)}"

                await run_git_write(
                    self.git.commit_file,
                    vault_name=vault_name,
                    file_path=f"{path}/_guide.md",
                    content=guide_content,
                    message=f"[init] Add guide for {path}",
                )

        logger.info("Applied template '%s' to vault '%s' (%d collections)", template, vault_name, len(tmpl.get("collections", [])))

    async def list_vaults(self) -> list[dict]:
        vault_repo, _, _ = await self._repos()
        return await vault_repo.list_all()
