"""Chunks indexed keyword-only during an embedding outage are remembered and
re-embedded once embeddings work again, instead of looking fully indexed."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.config import settings
from app.services import embed_worker, sparse_encoder


class _Transaction:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *_args):
        return None


class _Connection:
    def transaction(self):
        return _Transaction()

    async def fetchval(self, *_args):
        return 1  # the chunk still exists


class _Acquire:
    async def __aenter__(self):
        return _Connection()

    async def __aexit__(self, *_args):
        return None


class _Pool:
    def acquire(self):
        return _Acquire()


def _row(reembed=False):
    row = {
        "id": "c1", "source_type": "document", "source_id": "s1", "vault_id": "v1",
        "content": "hello world", "section_path": None, "chunk_index": 0,
        "vector_retry_count": 1, "vector_claimed_at": None,
    }
    if reembed:
        row["reembed"] = True
    return row


@pytest.fixture
def worker(monkeypatch):
    seen = SimpleNamespace(upserts=[], marked=[], queue=[], missing=[])

    async def get_pool():
        return _Pool()

    async def claim(_conn):
        return seen.queue

    async def claim_missing(_conn):
        return seen.missing

    async def encode(_content, sparse_shape=None):
        return SimpleNamespace(indices=[1], values=[1.0], epoch=0)

    async def hold(_conn, _epoch):
        return None

    async def upsert_one(**kwargs):
        seen.upserts.append(kwargs["dense"])

    async def mark_success(_conn, chunk_id, dense_missing=False):
        seen.marked.append((chunk_id, dense_missing))

    monkeypatch.setattr(embed_worker, "get_pool", get_pool)
    monkeypatch.setattr(embed_worker, "native_derived_enabled", lambda _s: False)
    monkeypatch.setattr(embed_worker, "_claim_batch", claim)
    monkeypatch.setattr(embed_worker, "_claim_dense_missing", claim_missing)
    monkeypatch.setattr(embed_worker, "_mark_success", mark_success)
    monkeypatch.setattr(embed_worker, "get_vector_store", lambda: SimpleNamespace(upsert_one=upsert_one))
    monkeypatch.setattr(sparse_encoder, "encode_document_at_epoch", encode)
    monkeypatch.setattr(sparse_encoder, "hold_vocabulary_epoch", hold)
    monkeypatch.setattr(settings, "embed_base_url", "http://embed.invalid/v1")
    monkeypatch.setattr(embed_worker, "_reembed_paused_until", None)
    return seen


def _embeddings(monkeypatch, ok: bool, empty_rows: bool = False):
    async def generate(texts, **_kw):
        if empty_rows:
            return [[] for _ in texts]  # the shape a per-item rejection returns
        if not ok:
            raise RuntimeError("embedding API down")
        return [[0.1, 0.2] for _ in texts]

    monkeypatch.setattr(embed_worker, "generate_embeddings", generate)


@pytest.mark.asyncio
async def test_outage_indexes_keyword_only_and_marks_dense_missing(worker, monkeypatch):
    _embeddings(monkeypatch, ok=False)
    worker.queue = [_row()]
    assert await embed_worker._process_once() == 1
    assert worker.upserts == [None]
    assert worker.marked == [("c1", True)]


@pytest.mark.asyncio
async def test_disabled_embeddings_are_not_a_missing_dense_vector(worker, monkeypatch):
    _embeddings(monkeypatch, ok=False)
    monkeypatch.setattr(settings, "embed_base_url", "")
    worker.queue = [_row()]
    worker.missing = [_row(reembed=True)]
    assert await embed_worker._process_once() == 1
    assert worker.marked == [("c1", False)]


@pytest.mark.asyncio
async def test_idle_worker_leaves_keyword_only_chunks_alone_while_outage_lasts(worker, monkeypatch):
    _embeddings(monkeypatch, ok=False)
    worker.missing = [_row(reembed=True)]
    assert await embed_worker._process_once() == 0
    assert worker.upserts == []
    assert worker.marked == []


@pytest.mark.asyncio
async def test_idle_worker_re_embeds_keyword_only_chunks_after_recovery(worker, monkeypatch):
    _embeddings(monkeypatch, ok=True)
    worker.missing = [_row(reembed=True)]
    assert await embed_worker._process_once() == 1
    assert worker.upserts == [[0.1, 0.2]]
    assert worker.marked == [("c1", False)]


@pytest.mark.asyncio
async def test_empty_vectors_from_the_api_count_as_missing(worker, monkeypatch):
    _embeddings(monkeypatch, ok=True, empty_rows=True)
    worker.queue = [_row()]
    assert await embed_worker._process_once() == 1
    assert worker.marked == [("c1", True)]
    worker.queue, worker.marked = [], []
    worker.missing = [_row(reembed=True)]
    assert await embed_worker._process_once() == 0
    assert worker.marked == []


@pytest.mark.asyncio
async def test_a_failed_re_embed_pauses_further_claims(worker, monkeypatch):
    _embeddings(monkeypatch, ok=False)
    claims = []

    async def claim_missing(_conn):
        claims.append(1)
        return [_row(reembed=True)]

    monkeypatch.setattr(embed_worker, "_claim_dense_missing", claim_missing)
    assert await embed_worker._process_once() == 0
    assert await embed_worker._process_once() == 0
    assert claims == [1]
