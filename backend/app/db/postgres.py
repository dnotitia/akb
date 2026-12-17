import asyncio
import logging
import os
import time
import asyncpg
from collections.abc import Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from pathlib import Path

from app.config import settings

logger = logging.getLogger(__name__)

_pool: asyncpg.Pool | None = None
_MIGRATION_LOCK_KEY = 0x414B425F4D494752  # ``AKB_MIGR``

# The readiness probe's own connection (see `readiness_ping`). It is never
# lent to a request, so it stays usable however busy the pool is.
_readiness_conn: asyncpg.Connection | None = None
_readiness_lock = asyncio.Lock()
# Names the probe's session in pg_stat_activity, apart from request traffic.
READINESS_APPLICATION_NAME = "akb-readiness-probe"

# Completed acquires of the request pool, counted by its `setup` hook (see
# get_pool). A busy pool keeps handing its connections to the next caller and
# this keeps moving; a wedged pool, whose holders never give a connection
# back, stops it. Readiness tells the two apart by it (see pool_progress).
_acquires_total = 0
_last_acquire_at: float | None = None
# Set while readiness takes pool connections itself, and inherited by the
# tasks it starts. Those acquires say nothing about whether requests are
# being served, and one whose connection then fails must not let the next
# probe skip checking the pool, so they are not counted.
_readiness_acquiring: ContextVar[bool] = ContextVar("akb_readiness_acquiring", default=False)


@contextmanager
def readiness_acquires() -> Iterator[None]:
    """Acquires made inside this block do not count as pool progress."""
    token = _readiness_acquiring.set(True)
    try:
        yield
    finally:
        _readiness_acquiring.reset(token)


async def _count_acquire(_conn) -> None:
    """The request pool's ``setup`` hook. asyncpg awaits it on every acquire,
    just before it hands out the connection. It must stay cheap and must not
    raise: asyncpg closes the connection when ``setup`` fails."""
    if _readiness_acquiring.get():
        return
    global _acquires_total, _last_acquire_at
    _acquires_total += 1
    _last_acquire_at = time.monotonic()
    _wake_progress_waiters()


# Futures from `pool_progress_waiter`, each from its own loop.
_progress_waiters: set[asyncio.Future] = set()


def _wake_progress_waiters() -> None:
    while _progress_waiters:
        waiter = _progress_waiters.pop()
        try:
            if not waiter.done() and not waiter.get_loop().is_closed():
                waiter.set_result(None)
        except Exception:  # noqa: BLE001 — the hook must not fail an acquire
            logger.debug("pool progress waiter could not be woken", exc_info=True)


def pool_progress_waiter() -> asyncio.Future:
    """A future that the next acquire counted as pool progress resolves.

    It is registered before this returns, so no such acquire that completes
    after the call is missed. Hand it to `forget_pool_progress_waiter` when
    done with it.
    """
    waiter = asyncio.get_running_loop().create_future()
    _progress_waiters.add(waiter)
    return waiter


def forget_pool_progress_waiter(waiter: asyncio.Future) -> None:
    _progress_waiters.discard(waiter)
    if not waiter.done():
        waiter.cancel()


def pool_progress() -> tuple[int, float | None]:
    """Completed request-pool acquires so far, and seconds since the latest.

    The age is None until the first acquire. A pool built without the hook
    never moves either value.
    """
    if _last_acquire_at is None:
        return _acquires_total, None
    return _acquires_total, max(0.0, time.monotonic() - _last_acquire_at)


def _pool_sizes() -> tuple[int, int]:
    """Resolve main-pool sizing: env > app.yaml > defaults.

    AKB_PG_POOL_MIN_SIZE / AKB_PG_POOL_MAX_SIZE are deliberate env-var
    exceptions to the YAML-only config rule; app.config's module docstring
    lists every such exception. The akb-platform operator and k8s operators
    tune pool size per deployment without re-rendering config files. Invalid
    values fail startup loudly rather than silently falling back — same
    philosophy as Settings' extra="forbid".
    """

    def resolve(env_key: str, fallback: int) -> int:
        raw = os.getenv(env_key)
        if raw is None or raw.strip() == "":
            return fallback
        try:
            return int(raw)
        except ValueError:
            raise RuntimeError(f"{env_key} must be an integer, got {raw!r}") from None

    min_size = resolve("AKB_PG_POOL_MIN_SIZE", settings.pg_pool_min_size)
    max_size = resolve("AKB_PG_POOL_MAX_SIZE", settings.pg_pool_max_size)
    if min_size < 0 or max_size < 1 or min_size > max_size:
        raise RuntimeError(
            f"invalid PG pool sizing: min_size={min_size}, max_size={max_size} "
            "(need 0 <= min_size <= max_size and max_size >= 1)"
        )
    return min_size, max_size


async def get_pool() -> asyncpg.Pool:
    global _pool
    if _pool is None:
        min_size, max_size = _pool_sizes()
        for attempt in range(10):
            try:
                _pool = await asyncpg.create_pool(
                    dsn=settings.asyncpg_dsn,
                    min_size=min_size,
                    max_size=max_size,
                    # Per-statement timeout. Without this a hung query holds
                    # its pool slot forever; an upstream service freeze can
                    # drain the pool in minutes (observed 2026-04-16).
                    command_timeout=30.0,
                    # Server-side guards so a stuck transaction can't pin a
                    # connection indefinitely from the database side.
                    server_settings={
                        "statement_timeout": "30000",
                        "idle_in_transaction_session_timeout": "60000",
                    },
                    # Counts completed acquires for readiness. This pool has no
                    # other setup hook; chain into this one if one is added.
                    setup=_count_acquire,
                )
                break
            except ConnectionRefusedError, OSError:
                if attempt < 9:
                    await asyncio.sleep(2)
                else:
                    raise
    return _pool


async def close_pool() -> None:
    """Close the pool and clear the module handle.

    The handle is cleared BEFORE the await on purpose: if `close()` raises
    or is cancelled, leaving `_pool` set would hand the next `get_pool()` a
    half-closed pool — and in tests, one still pointing at the previous
    database.
    """
    global _pool
    if _pool is not None:
        pool, _pool = _pool, None
        await pool.close()


async def readiness_ping(*, timeout: float) -> None:
    """Run ``SELECT 1`` on the readiness probe's dedicated connection.

    Readiness used to borrow a request-pool connection for this ping. When
    requests held every pool connection, the probe queued behind them and
    timed out, so a busy pool read as an unreachable database, and every
    replica reported that at the same moment. Connecting and the ping are
    each bounded by ``timeout``. Raises on failure; the caller decides what
    that means.
    """
    await with_readiness_connection(lambda conn: conn.fetchval("SELECT 1"), timeout=timeout)


async def with_readiness_connection[T](use: Callable[[asyncpg.Connection], Awaitable[T]], *, timeout: float) -> T:
    """Run ``use`` on the readiness probe's dedicated connection.

    The connection is opened on first use with the pool's DSN, reused by later
    calls, and replaced after any failure. It is never lent to a request, so it
    stays usable however busy the pool is. Opening it is bounded by
    ``timeout``, and so is each statement unless the caller bounds it sooner.
    """
    global _readiness_conn
    async with _readiness_lock:
        conn = _readiness_conn
        if conn is not None and conn.is_closed():
            # The server ended the session while it sat idle (a restart, an
            # administrator, an idle-session limit): open a new one now rather
            # than reporting the stale handle as an outage.
            _readiness_conn = conn = None
        try:
            if conn is None:
                conn = await asyncpg.connect(
                    dsn=settings.asyncpg_dsn,
                    timeout=timeout,
                    command_timeout=timeout,
                    server_settings={"application_name": READINESS_APPLICATION_NAME},
                )
                _readiness_conn = conn
            return await use(conn)
        except BaseException:
            # Includes cancellation by the caller's deadline: a statement cut
            # off mid-protocol leaves the session in an unknown state, and
            # terminating it waits on nothing. The next call opens a fresh one.
            if conn is not None:
                if _readiness_conn is conn:
                    _readiness_conn = None
                _terminate_quietly(conn)
            raise


def _terminate_quietly(conn: asyncpg.Connection) -> None:
    try:
        conn.terminate()
    except Exception:  # noqa: BLE001 — the connection is being discarded either way
        logger.debug("readiness probe connection could not be terminated", exc_info=True)


async def close_readiness_connection(timeout: float = 2.0) -> None:
    """Close the readiness probe's connection, if one is open.

    The handle is cleared before the await, for the same reason as in
    ``close_pool``. A connection that does not close within ``timeout`` is
    aborted; shutdown is not held up by it.
    """
    global _readiness_conn
    conn, _readiness_conn = _readiness_conn, None
    if conn is None or conn.is_closed():
        return
    try:
        await conn.close(timeout=timeout)
    except Exception as exc:  # noqa: BLE001 — asyncpg has already aborted it
        logger.warning("readiness probe connection did not close cleanly: %s", type(exc).__name__)


@asynccontextmanager
async def _migration_pool():
    """Use one dedicated connection without request-path query timeouts.

    Data migrations can legitimately scan or rewrite an existing corpus for
    longer than the 30-second request budget.  They still run under the
    migration runner's bounded ``lock_timeout``, so waiting to acquire a table
    lock remains fail-fast while work performed after the lock is acquired can
    finish atomically.
    """
    pool = await asyncpg.create_pool(
        dsn=settings.asyncpg_dsn,
        min_size=1,
        max_size=1,
        command_timeout=None,
        server_settings={
            "application_name": "akb-schema-migration",
            "idle_in_transaction_session_timeout": "60000",
            "statement_timeout": "0",
        },
    )
    try:
        yield pool
    finally:
        await pool.close()


async def init_db(max_retries: int = 10, delay: float = 2.0) -> None:
    """Run init.sql to create tables, then apply pending migrations.
    Retries on connection failure.

    Main PG no longer holds embedding vectors (moved to the vector store
    in Phase 4 of the driver abstraction), so init.sql is plain
    PostgreSQL — no extension prerequisites, no dimension placeholder
    substitution.
    """
    sql = (Path(__file__).parent / "init.sql").read_text()
    for attempt in range(max_retries):
        try:
            # One connection, one lock, both halves. `init.sql` used to run on
            # the request pool outside the migration lock, and two pods booting
            # at once deadlocked on the `chunks`/`documents` pair — observed on
            # a rolling deploy as exit 3, recovered only by the restart.
            #
            # It runs on the migration pool now, so the DDL is not subject to
            # the request pool's 30-second statement timeout either.
            async with _migration_pool() as migration_pool:
                async with migration_pool.acquire() as conn:
                    await _run_boot_schema(conn, init_sql=sql)
            return
        except ConnectionRefusedError, asyncpg.CannotConnectNowError, OSError:
            if attempt < max_retries - 1:
                logger.warning(
                    "DB not ready (attempt %d/%d), retrying in %.1fs...",
                    attempt + 1,
                    max_retries,
                    delay,
                )
                await asyncio.sleep(delay)
            else:
                raise


def _load_migration(filename: str):
    """Load a migration module by filename (handles digit-prefixed names)."""
    import importlib.util as _ilu

    mig_path = Path(__file__).parent / "migrations" / filename
    if not mig_path.exists():
        return None
    spec = _ilu.spec_from_file_location(f"akb_mig_{filename}", str(mig_path))
    if spec is None or spec.loader is None:
        return None
    module = _ilu.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@asynccontextmanager
async def _migration_connection(pool_or_conn):
    """Accept a pool for direct tests or the applier's leader connection."""
    if hasattr(pool_or_conn, "acquire"):
        async with pool_or_conn.acquire() as conn:
            yield conn
    else:
        yield pool_or_conn


async def _run_one_migration(pool_or_conn, filename: str, module, *, retries: int = 10, backoff: float = 4.0) -> None:
    """Apply one migration under a bounded lock_timeout, retrying on a lock
    conflict, then record it in the ledger.

    Migrations that ALTER `chunks` need an ACCESS EXCLUSIVE lock. During a
    rolling deploy the outgoing pod's workers may still hold an open
    transaction on that table. A short lock_timeout makes us fail fast and
    retry until the lock clears (the server also kills idle-in-transaction
    holders at 60s). Once acquired, the dedicated migration pool allows a
    large atomic data rewrite to exceed the request path's 30-second budget.
    The pooled connection's state is reset on release, so the per-migration
    `SET lock_timeout` does not leak to other callers.
    """
    import logging

    log = logging.getLogger("akb.migrations")
    for attempt in range(retries):
        try:
            async with _migration_connection(pool_or_conn) as conn:
                await conn.execute("SET lock_timeout = '5s'")
                if hasattr(conn, "transaction"):
                    # Migration effects and their ledger receipt are one unit.
                    # Nested transaction blocks in individual migrations become
                    # savepoints under asyncpg and remain compatible.
                    async with conn.transaction():
                        await module.migrate(conn=conn)
                        await conn.execute(
                            "INSERT INTO schema_migrations (filename) VALUES ($1) ON CONFLICT (filename) DO NOTHING",
                            filename,
                        )
                else:  # minimal connection fakes used by unit tests
                    await module.migrate(conn=conn)
                    await conn.execute(
                        "INSERT INTO schema_migrations (filename) VALUES ($1) ON CONFLICT (filename) DO NOTHING",
                        filename,
                    )
            return
        except (
            asyncpg.DeadlockDetectedError,
            asyncpg.LockNotAvailableError,
        ) as e:
            if attempt < retries - 1:
                log.warning(
                    "Migration %s blocked on a lock (attempt %d/%d): %s — retrying in %.0fs",
                    filename,
                    attempt + 1,
                    retries,
                    e,
                    backoff,
                )
                await asyncio.sleep(backoff)
            else:
                raise


async def _apply_migrations(pool=None) -> None:
    """Apply migration scripts once each, in order. Safe to call repeatedly.

    A `schema_migrations` ledger records applied files so steady-state boots
    run ZERO migration DDL — see the ledger note in init.sql for why that
    matters (the `chunks` ALTERs take an ACCESS EXCLUSIVE lock that races
    live workers during a rolling deploy). Unrecorded migrations run via
    :func:`_run_one_migration` (bounded lock_timeout + retry).
    """
    if pool is None:
        pool = await get_pool()
    async with pool.acquire() as conn:
        await _run_boot_schema(conn)


async def _run_boot_schema(conn, *, init_sql: str | None = None) -> None:
    """Everything a boot does to the schema, on one connection under one lock.

    Session lock serializes the read-of-ledger + apply + ledger-write sequence
    across API/worker pods during a rolling deployment, and — when the caller
    passes it — the `init.sql` that runs first.

    The lock must be taken once. `pg_advisory_lock` is re-entrant within a
    session but not across them, so a caller that held it on one connection and
    then called a helper that took it on another would wait on itself forever.
    That is why this is a single function rather than two nested ones.
    """
    await conn.execute("SELECT pg_advisory_lock($1)", _MIGRATION_LOCK_KEY)
    try:
        if init_sql is not None:
            await _run_init_schema(conn, init_sql)
        applied = {
            r["filename"]
            for r in await conn.fetch("SELECT filename FROM schema_migrations")
        }
        await _apply_pending_migrations(conn, applied)
    finally:
        await conn.execute("SELECT pg_advisory_unlock($1)", _MIGRATION_LOCK_KEY)


async def _run_init_schema(
    conn, init_sql: str, *, retries: int = 5, lock_timeout: float = 5.0, backoff: float = 1.0,
) -> None:
    """Retry only the atomic bootstrap DDL after a writer lock conflict.

    The outer session lock serializes boot callers, but existing workers do not
    take it. Even CREATE INDEX IF NOT EXISTS locks existing tables and can meet
    an opposite-order documents/chunks writer. Each failed attempt must roll
    back all bootstrap locks before waiting; migration bodies are not replayed.
    """
    for attempt in range(retries):
        try:
            async with conn.transaction():
                await conn.execute("SELECT set_config('lock_timeout', $1, true)", f"{lock_timeout}s")
                await conn.execute(init_sql)
            return
        except (asyncpg.DeadlockDetectedError, asyncpg.LockNotAvailableError):
            if attempt == retries - 1:
                raise
            logger.warning("Bootstrap schema blocked on a lock (attempt %d/%d); retrying", attempt + 1, retries)
            await asyncio.sleep(backoff)


async def _apply_pending_migrations(conn, applied: set[str]) -> None:
    for filename in (
        "002_public_shares.py",  # legacy is_public/public_slug → public_shares
        "003_rename_public_shares.py",  # public_shares → publications
        "004_embed_retry_columns.py",  # chunks: embed_retry_count/last_error/next_attempt_at
        "005_qdrant_index.py",  # chunks.qdrant_*, qdrant_delete_outbox, bm25_vocab/stats
        "006_indexable_chunks.py",  # chunks.source_type/source_id (docs/tables/files)
        "007_outbox_sweep_index.py",  # partial index for outbox sweep worker
        "008_drop_legacy_document_id.py",  # chunks/outbox document_id column removed
        "009_rename_qdrant_columns.py",  # chunks.qdrant_* → vector_*, outbox table rename
        "010_external_git_mirror.py",  # vault_external_git, documents.source/external_*/llm_metadata_at
        "011_external_doc_collections.py",  # backfill collection_id on external_git docs missing it
        "012_drop_llm_metadata_cache.py",  # cache was low-yield, removed
        "014_chunks_vault_id.py",  # denormalize vault_id onto chunks
        "015_events_outbox.py",  # transactional outbox + NOTIFY trigger
        "016_chunks_drop_embedding.py",  # drop embedding + embed_* cols (vector store owns the dense vec now)
        "017_chunks_indexing_queue_index.py",  # partial index for new-first claim order
        "018_drop_redundant_pending_index.py",  # idx_chunks_vector_pending is dead weight after 017
        "019_s3_delete_outbox.py",  # s3_delete_outbox + indices for atomic file deletion
        "020_unify_collection_membership.py",  # vault_tables/vault_files collection_id FK; drop legacy vault_files.collection TEXT
        "021_events_resource_uri.py",  # collapse events (ref_type, ref_id) → events.resource_uri (URI canonical)
        "022_publications_resource_uri.py",  # collapse publications (document_id, file_id) → publications.resource_uri (URI canonical)
        "023_drop_metadata_id.py",  # strip legacy d-prefix `metadata.id` from documents (cosmetic; SQL lookup arm already removed)
        "024_tokens_revoked_before.py",  # users.tokens_revoked_before for JWT revocation (default epoch — pre-existing JWTs unaffected)
        "025_drop_phantom_root_collection.py",  # drop path='' collection rows that legacy put() created when collection was omitted (issues #81/#82)
        "026_uri_collection_prefix.py",  # rewrite edges/publications/events URIs to 0.3.0 canonical (akb://V[/coll/<path>]/<type>/<id>)
        "027_collection_path_reserved_segments.py",  # WARN about pre-existing collection paths whose segments collide with URI structural markers (coll/doc/table/file)
        "028_edges_kind.py",  # edges.kind ('implicit' rewriteable | 'explicit' akb_link-created) so akb_link edges survive akb_update rewrites
        "029_outbox_chunk_id_index.py",  # partial index on vector_delete_outbox(chunk_id) WHERE processed_at IS NULL for reaper dedup lookups
        "030_resource_content_hash.py",  # documents/vault_files content_hash projection for manifests and preconditions
        "031_drop_memories_sessions.py",  # drop legacy memories+sessions tables; agent memory is now vault-shaped
        "032_drop_supersedes.py",  # drop never-used documents.supersedes column (status leaned to draft/active/archived)
        "033_users_auth_provider.py",  # users.auth_provider ('local' default | 'keycloak' for JIT-provisioned SSO accounts)
        "034_oidc_transients.py",  # namespaced single-use state for separated admin and ordinary browser flows
        "035_fix_wikilink_alias_edges.py",  # repair edges whose target_uri carries a wikilink alias ([[…|label]] → …|label); strip alias, re-validate existence, drop orphans
        "036_resource_aliases.py",  # rename/move redirect table (old path/name → current resource id); old akb:// URIs keep resolving after a move
        "037_table_unique_keys_indexes.py",  # vault_tables.unique_keys + .indexes JSONB (declarative DDL metadata; AKB #215)
        "038_dynamic_table_updated_at_trigger.py",  # akb_set_updated_at() + BEFORE UPDATE trigger on vt_* tables (PG has no ON UPDATE CURRENT_TIMESTAMP)
        "039_edges_vault_endpoint_indexes.py",  # composite (vault_id, source_uri)/(vault_id, target_uri) indexes for graph reads (overview/BFS/degree; AKB graph viewer Phase 2)
        "040_tokens_vault_scope.py",  # tokens.vault_scope JSONB (per-PAT vault scope; NULL = unscoped)
        "041_tokens_key_class.py",  # tokens.key_class ('pat' default, 'service' BFF key, 'publishable' reserved seam)
        "042_vault_migrations.py",  # vault_migrations catalog for table migration idempotency/checksum replay
        "043_workspace_account_governance.py",  # users account status/kind + stable external OIDC identities
        "044_vault_write_policy.py",  # vault_write_policy + vault_write_grants: vault-grain token-allowlist substrate
        "045_vault_write_grant_actions.py",  # additive action limits; existing grants backfill to wildcard
        "046_tool_usage.py",  # tool_calls + tool_usage_daily: MCP usage analytics (inert until enabled)
        "047_app_registry.py",  # app definitions, immutable releases, installations, grants, and owned resources
        "048_native_revision_core.py",  # M1 PostgreSQL-native resource/revision ledger + reference payload substrate
        "049_external_git_quarantine.py",  # external_git sync_state machine (pending_preflight/active/quarantined) + rollout fence for the pre-hardening poller
        "050_drop_todos.py",  # archive todos → todos_archive, drop todos: entrypoint-less since PR #43 and the source of the NOT NULL account-deletion failure
        "051_app_credentials.py",  # exchange-only deployment credentials for app principals
        "052_app_inventory.py",  # observed installation state and sealed rollout snapshots
        "053_native_revision_m1_pg_body.py",  # explicit M1 PostgreSQL BodyStore candidate profile
        "054_native_revision_searchable_derived.py",  # M1 searchable derived state + durable invalidation delivery
        "055_native_revision_m1_file_storage.py",  # M1 confirmed-only File transfer/CAS metadata
        "056_native_revision_m1_file_constraints.py",  # M1 File placement discriminator integrity
        "057_native_revision_m1_payload_placement.py",  # M1 placement-scoped payload deduplication
        "058_publication_document_identity.py",  # publications.document_id + composite FK (document_id, vault_id) → documents(id, vault_id) ON DELETE CASCADE; conservative backfill
        "059_native_file_searchable_derived.py",  # chunks.source_type admits 'native_file' so text Files reach the chunk/index/embedding pipeline on the Document's Resource/Revision basis
        "060_native_revision_migration_bridge.py",  # additive C9 migration runs, observations, and retained legacy selector mappings
        "061_native_revision_authority.py",  # explicit new-database Native authority claim/pending/marker records
        "062_app_rollout.py",  # durable app release rollout job/target/step ledger
        "063_document_image_assets.py",  # vault_files.kind separates hidden editor attachments from standalone Files
        "064_document_image_asset_lifecycle.py",  # first-claim marker; 065 adds bounded live/revision reference lifecycle
        "065_document_image_asset_references.py",  # live document refs + bounded Git-revision manifests for attachment ACL/GC
        "066_document_image_asset_gc_index.py",  # retain_until-first index for bounded expired-manifest collection
        "067_vault_file_upload_state.py",  # distinguish pending uploads from hashless legacy confirmed Files
        "068_vault_file_lifecycle_indexes.py",  # indexed attachment health counts + stale pending File collection
        "069_document_asset_revision_lock_order.py",  # remove redundant vault FK so manifest writes keep vault→asset lock order
        "070_vault_files_s3_key_lookup.py",  # physical-key reachability + pending-delete barrier indexes
        "071_recovery_admin.py",  # explicit singleton recovery administrator + external username snapshot
        "072_admin_browser_sessions.py",  # short-lived opaque sessions for the dedicated SSO admin client
        "073_sso_bootstrap_receipt.py",  # durable proof that the temporary bundled-Keycloak client was retired
        "073_app_rollout_resume.py",  # immutable-source new-attempt rollout resume ledger
        "074_sso_browser_sessions.py",  # encrypted ordinary-user SSO browser-session custody
        "075_sso_callback_receipt.py",  # bind current SSO receipts to the effective back-channel callback
        "076_sso_session_epoch.py",  # monotonic auth boundary + rollback-compatible epoch bridge/legacy-write guard
        "077_legacy_adoptions.py",  # immutable legacy app adoption plans, targets, and bounded audit
        "078_recovery_admin_authority_handover.py",  # provider-scoped recovery authority during local-to-SSO cutover
        "079_worker_claim_lifecycle.py",  # attempt-at-claim + explicit claimed/abandoned timestamps for durable queues
        "080_local_forced_credential_change.py",  # local parity for the identity provider's UPDATE_PASSWORD: a delivered credential is owed a replacement until its holder changes it
        "081_service_identities.py",  # non-human (issuer, client) → AKB service account bindings, kept out of the human external_identities population
        "082_pending_admissions.py",  # the arrival invite_only refuses, kept so an administrator can approve that exact identity instead of guessing a subject in advance
        "083_edge_vault_boundary.py",  # graph edges are vault-local: owner/source/target authorities agree; legacy rows stay hidden pending reviewed cleanup
        "084_bm25_corpus_revision.py",  # mutation revision replaces mismatched chunk-count/eligible-doc BM25 refresh gate
        "085_vault_access_contributions.py",  # why a pair holds the role it holds: independent grant bases behind the effective vault_access row, backfilled as 'direct' so nothing moves
        "086_dynamic_table_rows_changed.py",  # statement-level transition-table wake-up events for dynamic table DML
        "087_tenant_activity_daily.py",  # closed-once daily activity windows served by /stats; NULL counts mean "not computable", never 0
        "088_native_revision_existing_cutover.py",  # group existing vault-scoped Native backfills for fixture-led cutover verification
        "089_native_file_projection_outbox.py",  # durable S3 File mutation reconciliation into Native text projection
        "090_native_revision_vault_purge_fence.py",  # allow an authorized exact-vault lifecycle purge after cutover authority commits
        "091_native_revision_committed_receipt_guard.py",  # freeze a committed cutover's durable authority receipt set
        "092_native_revision_plan_supersession.py",  # release never-applied aborted-plan reservations for a fresh coverage version
        "093_external_git_retirement.py",  # durable offline retirement receipt for a Collector-adopted external Git mirror
        "094_native_revision_completed_reservation_transfer.py",  # let a fresh coverage run adopt completed work from an aborted pre-authority cutover
        "095_app_release_manifest_v2.py",  # strict app release manifest v2 registry shape
        "096_native_revision_cutover_fence.py",  # short durable two-phase authority fence
        "097_native_revision_migration_inventory.py",  # one immutable fixed-ref inventory per run
        "098_native_revision_nul_payload.py",  # permit UTF-8 NUL bytes in Native text payloads while retaining DB validation
        "099_personal_notifications.py",  # independent durable personal inbox and watches
        "100_native_revision_cutover_file_applied_path.py",  # record the native path each cutover File was published at
        "101_local_session_generation.py",  # monotonic local session revocation
        "102_account_self_lifecycle.py",  # independent deletion cleanup and confirmation budget
        "103_sso_account_lifecycle.py",  # SSO browser logout and managed account sync
        "104_file_write_capability_key.py",  # the one object key a file write capability grants
        "105_bridge_body_digest.py",  # a bridged revision body readable without the git volume
        "106_native_document_publications.py",  # bind Native public links to vault-scoped Document identity
        "107_native_document_asset_refs.py",  # let an inline image be owned by a Native document
        "108_table_row_commit_cas.py",  # row_commit CAS token + bump trigger on vt_* tables
        "109_users_email_lower_uniq.py",  # case-insensitive uniqueness on users.email (#551)
        "110_search_degradation_daily.py",  # daily search degradation counters + per-cause breakdown (akb#612)
        "111_bm25_recompute_resume.py",  # durable BM25 recompute cursor + term accumulator (akb#616)
        "112_edges_resource_identity.py",  # anchor graph edges to native resource identity (akb#654/#655/#656)
        "113_bm25_vocab_epoch.py",  # term-id numbering epoch; writers refuse ids from an earlier one (akb#687)
        "114_user_avatars.py",  # private account photo state/revisions and bounded writes
        "115_legacy_adoption_history.py",  # retain adoption history without preventing Vault deletion
        "116_publication_password_budgets.py",  # shared password-attempt accounting across API replicas
        "117_native_recent_order.py",  # newest-first live document feed, without a catalog-wide sort
        "118_table_page_order.py",  # default stable table pages use an ordered index, not a full-table sort
        "121_sso_identity_operations.py",  # exact short-lived migration authority and provider ownership
        "122_sso_management_targets.py",
        "123_sso_callback_evidence.py",
        "124_prepared_sso_targets.py",  # adopt an explicitly prepared target without replacing source history
        "125_sso_operation_attempts.py",
        "126_platform_service_bootstrap.py",  # permanent fixed-purpose service credential lineage
        "127_sso_operation_requests.py",  # human-approved, hash-bound service-key operation requests
        "128_approval_service_bootstrap.py",  # non-secret requester credential lineage
        "129_sso_request_recovery.py",  # permanent requester nonce and stable history paging
        "130_drop_duplicate_tokens_hash_index.py",  # tokens.token_hash keeps only its UNIQUE index
        "131_events_notify_vault.py",  # events NOTIFY names the Vault, so an event wakes only that Vault's tails
        "132_events_commit_order.py",  # a Vault's event ids follow commit order, so a tail cursor never skips a late commit
        "133_event_retention_watermark.py",  # per-Vault highest deleted event id; the tail's 410 boundary
        "134_event_retention_backfill.py",  # starting marks, read outside 133's lock on events
        "137_mcp_monitoring.py",
        "138_monitoring_access.py",
        "139_mcp_call_error_code.py",
        "140_mcp_error_diagnostic.py",
        "141_chunk_dense_missing.py",
    ):
        if filename in applied:
            continue
        module = _load_migration(filename)
        if module is None:
            continue
        await _run_one_migration(conn, filename, module)
