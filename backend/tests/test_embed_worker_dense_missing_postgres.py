"""Keyword-only chunk bookkeeping, against the migrated schema.

The unit tests replace every SQL statement; these run the real ones: marking
a chunk keyword-only, counting it, claiming it for re-embedding with the lease
and interval, and keeping queue-failure writes off an indexed row.
"""
from __future__ import annotations

import uuid

import pytest

from app.services import embed_worker
from tests.test_event_tail_postgres import _fresh_database, _make_vault

pytestmark = [pytest.mark.asyncio, pytest.mark.live_services]


async def _chunk(pool, vault_id, *, indexed: bool) -> uuid.UUID:
    chunk_id = uuid.uuid4()
    await pool.execute(
        """
        INSERT INTO chunks(id, source_type, source_id, vault_id, section_path, content, chunk_index,
                           vector_indexed_at)
        VALUES ($1, 'document', $2, $3, '', 'alpha beta', 0,
                CASE WHEN $4 THEN NOW() ELSE NULL END)
        """,
        chunk_id, uuid.uuid4(), vault_id, indexed,
    )
    return chunk_id


async def _missing_at(pool, chunk_id):
    return await pool.fetchval("SELECT vector_dense_missing_at FROM chunks WHERE id = $1", chunk_id)


async def test_keyword_only_lifecycle(application_schema_template):
    async with _fresh_database(application_schema_template) as pool:
        vault = await _make_vault(pool, "dense-missing")
        chunk = await _chunk(pool, vault, indexed=False)
        queued = await _chunk(pool, vault, indexed=False)

        # Indexed during an outage: flagged and counted.
        async with pool.acquire() as conn:
            await embed_worker._mark_success(conn, chunk, dense_missing=True)
        assert await _missing_at(pool, chunk) is not None
        stats = await embed_worker.pending_stats(vault)
        assert stats["upsert"]["keyword_only"] == 1
        assert stats["upsert"]["pending"] == 1

        # A flagged chunk sent back to the queue is pending, not keyword-only.
        await pool.execute(
            "UPDATE chunks SET vector_dense_missing_at = NOW() WHERE id = $1", queued,
        )
        assert (await embed_worker.pending_stats(vault))["upsert"]["keyword_only"] == 1

        # Not re-embedded before the interval has passed.
        async with pool.acquire() as conn:
            assert await embed_worker._claim_dense_missing(conn) == []

        await pool.execute(
            "UPDATE chunks SET vector_dense_missing_at = NOW() - INTERVAL '1 hour' WHERE id = ANY($1)",
            [chunk, queued],
        )
        async with pool.acquire() as conn:
            claimed = await embed_worker._claim_dense_missing(conn)
        assert [row["id"] for row in claimed] == [chunk]  # the queued row is the indexer's
        assert claimed[0]["reembed"] is True
        # The claim is the lease: a second pass finds nothing.
        async with pool.acquire() as conn:
            assert await embed_worker._claim_dense_missing(conn) == []

        # Queue-failure bookkeeping leaves an indexed row alone.
        await embed_worker._mark_failure(pool, chunk, embed_worker.MAX_RETRIES, "boom")
        await embed_worker._mark_terminal(pool, chunk, "boom")
        row = await pool.fetchrow(
            "SELECT vector_last_error, vector_abandoned_at, vector_indexed_at FROM chunks WHERE id = $1",
            chunk,
        )
        assert row["vector_last_error"] is None
        assert row["vector_abandoned_at"] is None
        assert row["vector_indexed_at"] is not None

        # Re-embedded: the flag clears.
        async with pool.acquire() as conn:
            await embed_worker._mark_success(conn, chunk, dense_missing=False)
        assert await _missing_at(pool, chunk) is None
        assert (await embed_worker.pending_stats(vault))["upsert"]["keyword_only"] == 0
