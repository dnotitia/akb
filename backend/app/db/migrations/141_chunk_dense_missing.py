"""Record chunks indexed without a dense vector while embeddings were down.

During an embedding outage the indexing worker still upserts the BM25 sparse
vector so new content stays keyword-searchable, and marks the chunk indexed.
Without this column nothing remembered that the dense half was missing, so the
chunk never reached meaning-based search after the outage and every status
surface reported a clean queue. ``vector_dense_missing_at`` is set on such a
chunk (and bumped on each re-embed attempt); the worker re-embeds these chunks
when its queue is idle and clears it on success.
"""


async def migrate(conn=None):
    if conn is None:
        from app.db.postgres import get_pool

        pool = await get_pool()
        async with pool.acquire() as connection:
            await migrate(connection)
        return
    await conn.execute(
        """
        ALTER TABLE chunks ADD COLUMN IF NOT EXISTS vector_dense_missing_at TIMESTAMPTZ;
        CREATE INDEX IF NOT EXISTS idx_chunks_dense_missing
            ON chunks (vector_dense_missing_at, id)
         WHERE vector_dense_missing_at IS NOT NULL;
        """
    )
