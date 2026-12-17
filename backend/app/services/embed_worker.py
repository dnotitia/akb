"""Background indexing worker — atomic embed + sparse + vector-store upsert.

Replaces the legacy two-stage pipeline (NULL → embedding, then
embedded → vector store) with a single per-chunk atomic stage. Main PG no longer stores the dense vector, so there's no value
in splitting the work across two queues.

Per-batch flow:
  1. Claim transaction (very short): mark up to BATCH_SIZE chunks as
     in-flight by pushing their next_attempt_at +10min, then commit.
     SKIP LOCKED keeps peer workers off these rows.
  2. Embedding API call OUTSIDE any transaction: external service
     latency must never lock PG conns or rows.
  3. Per-chunk transaction: encode sparse + vector_store.upsert_one
     (passing this conn — pgvector driver joins our transaction so
     the vector_index INSERT and chunks UPDATE commit together) +
     mark_success. Atomic. Failures back off via mark_failure on a
     separate small transaction. The encoding happens before the
     transaction, so the transaction first holds the term-id fence and
     refuses ids a renumbering replaced in between (akb#687).

The per-chunk model means a vector-store crash mid-batch still leaves
the SoT consistent — only the half-processed chunk reverts and gets
re-claimed on the next cycle.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from app.config import settings
from app.db.postgres import get_pool
from app.services import sparse_encoder
from app.services._backfill import BackfillRunner, MAX_RETRIES, next_attempt_delay
from app.services.index_service import generate_embeddings
from app.services.search_capabilities import file_projection_enabled, native_derived_enabled
from app.services.vector_store import VectorStoreUnavailable, get_vector_store
from app.services.vector_store.base import has_dense
from app.services.vector_store.pgvector import TermIdOutOfRange

logger = logging.getLogger("akb.embed_worker")


def _batch_size() -> int:
    """Read BATCH_SIZE from config at call time so a `kubectl edit
    configmap` followed by a pod restart picks up the new value
    without a code change."""
    return int(getattr(settings, "indexing_batch_size", 16))


async def _claim_batch(conn) -> list[dict]:
    """Atomically claim up to BATCH_SIZE pending chunks. Pushes their
    next_attempt_at out so peer workers (other replicas) skip them via
    SKIP LOCKED.

    Ordering: newest chunks first. A user who just put a document
    expects search to surface it within seconds, not after the backlog
    (re-index after a model swap or migration 016 force-NULL) clears.
    `created_at DESC` keeps interactive writes hot while the backlog
    drains underneath. Retry-backoff (vector_next_attempt_at <= NOW())
    ensures chronically-failing rows still rotate fairly within their
    eligible window — they don't permanently starve.
    """
    rows = await conn.fetch(
        """
        WITH pending AS (
            SELECT id
              FROM chunks
             WHERE vector_indexed_at IS NULL
               AND (vector_next_attempt_at IS NULL OR vector_next_attempt_at <= NOW())
               AND vector_retry_count < $2
               AND vector_abandoned_at IS NULL
             ORDER BY created_at DESC, id
             LIMIT $1
             FOR UPDATE SKIP LOCKED
        )
        UPDATE chunks c
           SET vector_next_attempt_at = NOW() + INTERVAL '10 minutes',
               vector_claimed_at = NOW(),
               vector_retry_count = vector_retry_count + 1
          FROM pending p
         WHERE c.id = p.id
        RETURNING c.id, c.source_type, c.source_id, c.vault_id,
                  c.content, c.section_path, c.chunk_index,
                  c.vector_retry_count, c.vector_claimed_at
        """,
        _batch_size(), MAX_RETRIES,
    )
    return [dict(r) for r in rows]


# How long a keyword-only chunk waits between re-embed attempts. The claim
# bumps `vector_dense_missing_at`, so during an outage the idle worker spends
# one embedding call per batch per interval, not one per pass.
REEMBED_INTERVAL = timedelta(minutes=10)
# Set when a re-embed batch got no vectors: the endpoint is down, so the idle
# worker stops trying other keyword-only batches until the interval passes.
# ponytail: per-process; N worker processes probe N times per interval.
_reembed_paused_until: datetime | None = None


def _reembed_paused() -> bool:
    return _reembed_paused_until is not None and datetime.now(timezone.utc) < _reembed_paused_until


async def _claim_dense_missing(conn) -> list[dict]:
    """Claim indexed chunks that lack a dense vector, for re-embedding.

    Only called when the indexing queue is empty, so new content always goes
    first. These rows are already searchable by keyword; re-embedding replaces
    their point with a dense + sparse one.
    """
    rows = await conn.fetch(
        """
        WITH missing AS (
            SELECT id
              FROM chunks
             WHERE vector_dense_missing_at IS NOT NULL
               AND vector_dense_missing_at <= NOW() - $2::interval
               AND vector_indexed_at IS NOT NULL
             ORDER BY vector_dense_missing_at, id
             LIMIT $1
             FOR UPDATE SKIP LOCKED
        )
        UPDATE chunks c
           SET vector_dense_missing_at = NOW()
          FROM missing m
         WHERE c.id = m.id
        RETURNING c.id, c.source_type, c.source_id, c.vault_id,
                  c.content, c.section_path, c.chunk_index,
                  c.vector_retry_count, c.vector_claimed_at
        """,
        _batch_size(), REEMBED_INTERVAL,
    )
    return [{**dict(r), "reembed": True} for r in rows]


async def _mark_success(conn, chunk_id, dense_missing: bool = False) -> None:
    await conn.execute(
        """
        UPDATE chunks
           SET vector_indexed_at = NOW(),
               vector_dense_missing_at = CASE WHEN $2 THEN NOW() ELSE NULL END,
               vector_retry_count = 0,
               vector_last_error = NULL,
               vector_next_attempt_at = NULL,
               vector_claimed_at = NULL,
               vector_abandoned_at = NULL
         WHERE id = $1
        """,
        chunk_id, dense_missing,
    )


async def _mark_failure(pool, chunk_id, attempt_count: int, error: str) -> None:
    """Failures own a tiny transaction of their own. Done outside the
    upsert path so a single chunk's failure can't poison the rest of
    the batch."""
    terminal = attempt_count >= MAX_RETRIES
    delay = next_attempt_delay(max(0, attempt_count - 1))
    next_at = None if terminal else datetime.now(timezone.utc) + timedelta(seconds=delay)
    async with pool.acquire() as c:
        async with c.transaction():
            await c.execute(
                """
                UPDATE chunks
                   SET vector_last_error = $2,
                       vector_next_attempt_at = $3,
                       vector_claimed_at = NULL,
                       vector_abandoned_at = CASE WHEN $4 THEN NOW() ELSE NULL END
                 WHERE id = $1
                   AND vector_indexed_at IS NULL  -- a re-embed row keeps its indexed point
                """,
                chunk_id, (error or "")[:500], next_at, terminal,
            )


async def _mark_terminal(pool, chunk_id, error: str) -> None:
    """Abandon a chunk on the first failure. For deterministic faults only:
    a retry cannot change the outcome (akb#687 `TermIdOutOfRange`), so the
    retry budget must not be spent on it."""
    async with pool.acquire() as c:
        async with c.transaction():
            await c.execute(
                """
                UPDATE chunks
                   SET vector_last_error = $2,
                       vector_next_attempt_at = NULL,
                       vector_claimed_at = NULL,
                       vector_abandoned_at = NOW()
                 WHERE id = $1
                   AND vector_indexed_at IS NULL  -- a re-embed row keeps its indexed point
                """,
                chunk_id, (error or "")[:500],
            )


async def _release_unattempted(pool, rows: list[dict]) -> None:
    """Return claim budget for rows skipped after a batch-wide outage."""
    if not rows:
        return
    claimed_at = rows[0]["vector_claimed_at"]
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE chunks
               SET vector_retry_count = GREATEST(vector_retry_count - 1, 0),
                   vector_next_attempt_at = NOW(),
                   vector_claimed_at = NULL
             WHERE id = ANY($1::uuid[])
               AND vector_indexed_at IS NULL
               AND vector_abandoned_at IS NULL
               AND vector_claimed_at = $2
            """,
            [row["id"] for row in rows],
            claimed_at,
        )


async def _hand_back_during_renumbering(pool, rows: list[dict], error, done: int) -> int:
    """Return the rest of the batch while a term-id renumbering runs (akb#687).

    Like an outage, it is not these chunks' fault, and it ends when the
    renumbering commits. Spending a retry on each would take every chunk the
    worker reaches during the window toward abandonment, so their claim budget
    goes back and the runner idles until its next pass.
    """
    logger.info("indexing pauses for a BM25 term-id renumbering: %s", error)
    await _release_unattempted(pool, rows)
    return done


async def _process_once() -> int:
    """Process one batch. Returns successfully-indexed count."""
    pool = await get_pool()
    native_processed = 0

    # The guarded native measurement arm feeds the existing chunk/vector
    # pipeline from durable native invalidation intents. This hook runs before
    # the normal claim so newly materialized chunks can be indexed in the same
    # pass; unguarded/default deployments never import or execute the consumer.
    if native_derived_enabled(settings):
        if file_projection_enabled(settings):
            from app.services.native_file_projection import NativeFileProjectionWorker

            native_processed += await NativeFileProjectionWorker(pool).process_once()
        from app.services.native_derived_worker import NativeDerivedWorker

        native_processed += await NativeDerivedWorker(pool).process_once()

    # Stage 1: claim. Tiny transaction; commits before any external
    # work begins.
    async with pool.acquire() as conn:
        async with conn.transaction():
            batch = await _claim_batch(conn)
            if not batch and settings.embed_base_url and not _reembed_paused():
                batch = await _claim_dense_missing(conn)
    if not batch:
        return native_processed
    reembed = bool(batch[0].get("reembed"))

    # Stage 2: embedding API. Outside any PG transaction — the conn
    # pool stays free during the network round-trip. Three failure
    # modes are merged here into the same outcome (sparse-only batch);
    # only the log differs:
    #
    #   (a) `embed_base_url` unset       — embed intentionally disabled.
    #   (b) configured + transient outage — `generate_embeddings` raised.
    #   (c) configured + partial response — len mismatch; treated as
    #       outage rather than guessing which rows were rejected.
    #
    # In all three the per-row loop below sees `None` for that row
    # and sparse-only indexes. Per-row rejects (single-row `[]` from
    # the API while the rest succeeded) can't be distinguished from
    # outages without a richer upstream contract; if that becomes a
    # signal we care about, surface it from `generate_embeddings`.
    texts = [r["content"] or "" for r in batch]
    embed_enabled = bool(settings.embed_base_url)
    embeddings: list[list[float]] = []
    if not embed_enabled:
        logger.debug(
            "embedding disabled (embed_base_url unset); "
            "indexing batch=%d as sparse-only",
            len(batch),
        )
    else:
        try:
            embeddings = await generate_embeddings(texts)
        except Exception as e:  # noqa: BLE001
            logger.warning(
                "embedding API call failed (sparse-only fallback for this batch): %s", e,
            )
            embeddings = []

    # A re-embed batch is already keyword-searchable; without dense vectors
    # there is nothing to improve, and its claim already scheduled the next try.
    if reembed and not embeddings:
        global _reembed_paused_until
        _reembed_paused_until = datetime.now(timezone.utc) + REEMBED_INTERVAL
        return native_processed

    # `generate_embeddings` returns either [] (batch-wide failure / not
    # called) or exactly one list-per-row. Catch any other length here
    # loudly rather than silently mismatching with `zip`.
    if embeddings and len(embeddings) != len(batch):
        logger.error(
            "embedding API returned %d results for batch=%d; treating as outage",
            len(embeddings), len(batch),
        )
        embeddings = []
    # Pad to batch length so the per-row loop always zips. A `None`
    # entry means "no dense vector for this row".
    embeddings_padded: list[list[float] | None] = list(embeddings) + [None] * (
        len(batch) - len(embeddings)
    )

    # Stage 3: per-chunk transaction. Each iteration is atomic over
    # vector_store.upsert + chunks.UPDATE — outer rollback can no
    # longer leave the vector store with an unmarked row.
    store = get_vector_store()
    succeeded = 0
    for position, (row, dense) in enumerate(zip(batch, embeddings_padded)):
        if reembed and not has_dense(dense):
            continue
        content = row["content"] or ""
        try:
            encoded = await sparse_encoder.encode_document_at_epoch(
                content, sparse_shape=getattr(store, "sparse_shape", None),
            )
        except sparse_encoder.VocabularyRenumberingInProgress as e:
            return await _hand_back_during_renumbering(
                pool, batch[position:], e, native_processed + succeeded,
            )
        except Exception as e:  # noqa: BLE001
            await _mark_failure(
                pool, row["id"], row["vector_retry_count"],
                f"sparse encode failed: {e}",
            )
            continue
        sparse_idx, sparse_vals = encoded.indices, encoded.values

        # Refuse useless points up-front: a chunk with neither dense nor
        # sparse signal would write a NULL+empty pgvector row or a
        # vectors={} Qdrant point (the latter is rejected by the driver
        # with a less specific error). Cause is whitespace-only or
        # OOV-only content during an embed-disabled / outage state; the
        # operator should see it as a real failure, not a sparse-only
        # success.
        if not has_dense(dense) and not sparse_idx:
            await _mark_failure(
                pool, row["id"], row["vector_retry_count"],
                "no indexable signal (no dense embedding + empty sparse)",
            )
            continue

        try:
            async with pool.acquire() as conn:
                async with conn.transaction():
                    # The term ids were read before this transaction. Hold the
                    # fence for the rest of it and refuse ids a renumbering has
                    # replaced since: stored, they would name other terms.
                    # First, before this transaction locks anything: a
                    # renumbering holds the fence while it waits for the tables
                    # written below.
                    await sparse_encoder.hold_vocabulary_epoch(conn, encoded.epoch)
                    # Re-check the chunk still exists before upserting.
                    # Between _claim_batch and here, the delete_worker may
                    # have drained the outbox row corresponding to a
                    # document deletion that removed this chunk from PG.
                    # Upserting now would create an orphan in the vector
                    # store (no PG row, no future delete-outbox entry to
                    # clean it up). Lock the row FOR UPDATE so a concurrent
                    # DELETE serializes behind us — if it's already gone,
                    # skip upsert + mark.
                    still_there = await conn.fetchval(
                        "SELECT 1 FROM chunks WHERE id = $1 FOR UPDATE",
                        row["id"],
                    )
                    if not still_there:
                        logger.info(
                            "chunk %s vanished before upsert; skipping",
                            row["id"],
                        )
                        continue
                    await store.upsert_one(
                        conn=conn,  # pgvector joins this transaction
                        chunk_id=str(row["id"]),
                        content=content,
                        section_path=row["section_path"],
                        chunk_index=int(row["chunk_index"] or 0),
                        dense=dense,
                        sparse_indices=sparse_idx,
                        sparse_values=sparse_vals,
                        source_type=row["source_type"] or "document",
                        source_id=str(row["source_id"]),
                        vault_id=str(row["vault_id"]),
                    )
                    # Configured embeddings that produced no vector: the chunk
                    # is keyword-only until the idle pass re-embeds it.
                    await _mark_success(
                        conn, row["id"], dense_missing=embed_enabled and not has_dense(dense),
                    )
        except sparse_encoder.VocabularyRenumberingInProgress as e:
            return await _hand_back_during_renumbering(
                pool, batch[position:], e, native_processed + succeeded,
            )
        except sparse_encoder.VocabularyEpochMoved as e:
            # The retry path encodes the chunk again, under the new numbering.
            await _mark_failure(
                pool, row["id"], row["vector_retry_count"], str(e),
            )
            continue
        except TermIdOutOfRange as e:
            # Deterministic: no retry will ever index this chunk while the
            # vocabulary numbers ids this way (akb#687). Terminate on the
            # first failure instead of spending ~13.6h / ~9 embed calls on
            # retries that cannot succeed. The remedy names itself.
            await _mark_terminal(
                pool, row["id"],
                f"{e} This chunk is abandoned; renumber the vocabulary first.",
            )
            continue
        except VectorStoreUnavailable as e:
            await _mark_failure(
                pool, row["id"], row["vector_retry_count"], str(e),
            )
            # Vector store is down — short-circuit the rest of the batch
            # so we don't hammer it. Remaining rows already have
            # next_attempt_at set by _claim_batch.
            logger.info("vector store unavailable; backing off batch: %s", e)
            await _release_unattempted(pool, batch[position + 1:])
            return native_processed + succeeded
        except Exception as e:  # noqa: BLE001
            await _mark_failure(
                pool, row["id"], row["vector_retry_count"], str(e),
            )
            continue

        succeeded += 1
    return native_processed + succeeded


_runner = BackfillRunner(
    "embed_worker",
    _process_once,
    concurrency=max(1, int(getattr(settings, "indexing_concurrency", 1))),
)
start = _runner.start
stop = _runner.stop


# ── Indexing-queue stats ──────────────────────────────────────────


async def pending_stats(vault_id=None) -> dict:
    """Snapshot of indexing-queue state. Lives here (not in
    `delete_worker`) because embed_worker is what actually drains the
    queue — naming follows responsibility.

    Returns:

        {
            "upsert": { pending, retrying, abandoned, indexed, keyword_only },
            "delete": { pending, abandoned },        # global view only
        }

    Vault-scoped callers (vault_id != None) get only the upsert slice
    — outbox rows don't carry vault_id (the chunks they refer to are
    already gone), so the delete slice can't be narrowed.
    """
    from app.services import delete_worker

    pool = await get_pool()
    async with pool.acquire() as conn:
        if vault_id is None:
            chunk_row = await conn.fetchrow(
                """
                SELECT
                    COUNT(*) FILTER (WHERE vector_indexed_at IS NULL AND vector_abandoned_at IS NULL)          AS pending,
                    COUNT(*) FILTER (WHERE vector_indexed_at IS NULL
                                     AND vector_abandoned_at IS NULL
                                     AND vector_retry_count > 0)                                                AS retrying,
                    COUNT(*) FILTER (WHERE vector_indexed_at IS NULL AND vector_abandoned_at IS NOT NULL)       AS abandoned,
                    COUNT(*) FILTER (WHERE vector_indexed_at IS NOT NULL)                                       AS indexed,
                    COUNT(*) FILTER (WHERE vector_dense_missing_at IS NOT NULL AND vector_indexed_at IS NOT NULL) AS keyword_only,
                    -- Age of the head of the queue. Folded into the aggregate
                    -- that is already scanning this table so it costs nothing;
                    -- a separate MIN() would be a second pass. NULL when the
                    -- queue is empty, which the caller keeps as absence.
                    MIN(created_at) FILTER (WHERE vector_indexed_at IS NULL
                                            AND vector_abandoned_at IS NULL)                                    AS oldest_pending
                  FROM chunks
                """,
            )
        else:
            chunk_row = await conn.fetchrow(
                """
                SELECT
                    COUNT(*) FILTER (WHERE vector_indexed_at IS NULL AND vector_abandoned_at IS NULL)          AS pending,
                    COUNT(*) FILTER (WHERE vector_indexed_at IS NULL
                                     AND vector_abandoned_at IS NULL
                                     AND vector_retry_count > 0)                                                AS retrying,
                    COUNT(*) FILTER (WHERE vector_indexed_at IS NULL AND vector_abandoned_at IS NOT NULL)       AS abandoned,
                    COUNT(*) FILTER (WHERE vector_indexed_at IS NOT NULL)                                       AS indexed,
                    COUNT(*) FILTER (WHERE vector_dense_missing_at IS NOT NULL AND vector_indexed_at IS NOT NULL) AS keyword_only,
                    MIN(created_at) FILTER (WHERE vector_indexed_at IS NULL
                                            AND vector_abandoned_at IS NULL)                                    AS oldest_pending
                  FROM chunks
                 WHERE vault_id = $1
                """,
                vault_id,
            )

    stats = {
        "upsert": {
            "pending":   int(chunk_row["pending"]),
            "retrying":  int(chunk_row["retrying"]),
            "abandoned": int(chunk_row["abandoned"]),
            "indexed":   int(chunk_row["indexed"]),
            # Indexed during an embedding outage: keyword-searchable only until
            # the idle worker re-embeds them.
            "keyword_only": int(chunk_row["keyword_only"]),
        },
    }
    # Absent, not epoch and not 0: an empty queue has no oldest item, and a
    # zero timestamp would age forever on whatever dashboard consumed it.
    oldest_pending = chunk_row["oldest_pending"]
    if oldest_pending is not None:
        stats["upsert"]["oldest_pending_enqueued_at"] = oldest_pending.isoformat()
    if vault_id is None:
        # Do this after releasing the chunks stats connection. Holding one pool
        # slot while awaiting another can deadlock /health under concurrent probes.
        stats["delete"] = await delete_worker.delete_outbox_stats()
    return stats
