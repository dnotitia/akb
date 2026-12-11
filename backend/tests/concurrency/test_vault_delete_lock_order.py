"""A Vault delete and the writers of the Vault's Native rows lock the Vault row first.

``access_service.delete_vault`` locks the Vault row (``FOR UPDATE``) and then
deletes the Vault's rows; the delete of the Vault row itself cascades into the
Vault's Native resources. A transaction that locked one of those resources
first, and reached the Vault row only later through the foreign key of a row
it inserted, waited for the delete while the delete waited for it. PostgreSQL's
deadlock detection then failed one of the two, and a failed delete was an HTTP
500. The derived worker that indexes Native documents did this, and so did the
Native core's own mutations, such as a document update.

Every writer of a Vault's rows now takes the Vault row first
(``lock_vault_for_child_write``), as document writes through the facade's path
lock already did. Each test below pauses a writer while it holds a resource,
starts the delete, waits until the delete waits for a lock, and lets the writer
go on: both must succeed.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import uuid

import asyncpg
import pytest

from app.models.document import DocumentPutRequest, DocumentUpdateRequest
from app.repositories.native_revision_repo import NativeRevisionRepository
from app.services.native_derived_worker import NativeDerivedWorker
from tests.helpers.pg_database import TestDatabase, temporary_database


pytestmark = [pytest.mark.asyncio, pytest.mark.live_services]

_DSN = os.environ.get("AKB_TEST_DSN", "postgresql://akb:akb@localhost:15432/akb")  # pragma: allowlist secret
_DOCUMENT = "notes/native.md"


class _RoleSync:
    async def on_vault_create_in_conn(self, conn, vault_id, owner_id) -> None:
        pass

    async def on_public_access_change_in_conn(self, conn, vault_id, access) -> None:
        pass

    async def on_vault_delete(self, vault_id) -> None:
        pass


@contextlib.asynccontextmanager
async def _native_vault(template: TestDatabase, monkeypatch, tmp_path):
    """A fresh database with one Native Vault holding one Document."""
    from app.config import settings
    from app.db import postgres
    from app.services import access_service
    from app.services import native_document_service as native_documents

    async with temporary_database(_DSN, "akb_vault_delete_lock_order_", template=template) as database:
        async with asyncpg.create_pool(database.dsn, min_size=1, max_size=8) as pool:
            monkeypatch.setattr(postgres, "_pool", pool)
            monkeypatch.setattr(native_documents, "get_role_sync", lambda: _RoleSync())
            monkeypatch.setattr(access_service, "get_role_sync", lambda: _RoleSync())
            monkeypatch.setattr(settings, "git_storage_path", str(tmp_path))
            owner_id = uuid.uuid4()
            await pool.execute(
                "INSERT INTO users (id, username, email, password_hash) VALUES ($1, $2, $3, 'test')",
                owner_id,
                f"owner-{owner_id.hex}",
                f"{owner_id.hex}@example.test",
            )
            documents = native_documents.NativeDocumentService(pool=pool)
            name = f"lock-order-{uuid.uuid4().hex[:12]}"
            vault_id = uuid.UUID(await documents.create_vault(name, owner_id=str(owner_id)))
            put = await documents.put(
                DocumentPutRequest(
                    vault=name, collection="notes", slug="native", title="Native note",
                    content="the body the derived worker indexes",
                ),
                agent_id=str(owner_id),
            )
            yield {
                "pool": pool, "dsn": database.dsn, "documents": documents,
                "name": name, "id": vault_id, "owner": str(owner_id), "commit": put.commit_hash,
            }


async def _until_a_transaction_waits_for_a_lock(dsn: str) -> None:
    observer = await asyncpg.connect(dsn)
    try:
        for _ in range(500):
            if await observer.fetchval(
                "SELECT count(*) FROM pg_stat_activity"
                " WHERE datname = current_database() AND wait_event_type = 'Lock'"
            ):
                return
            await asyncio.sleep(0.02)
        pytest.fail("the Vault delete never waited for a lock")
    finally:
        await observer.close()


async def _delete_while_paused(vault: dict, writer, holding: asyncio.Event, release: asyncio.Event):
    """Run ``writer`` until it holds its resource, delete the Vault meanwhile, then resume it."""
    from app.services import access_service

    writing = asyncio.create_task(writer)
    await asyncio.wait_for(holding.wait(), 10)
    deleting = asyncio.create_task(access_service.delete_vault(vault["owner"], vault["name"]))
    await _until_a_transaction_waits_for_a_lock(vault["dsn"])
    release.set()
    return await asyncio.wait_for(asyncio.gather(writing, deleting, return_exceptions=True), 30)


async def _assert_nothing_of_the_vault_is_left(pool: asyncpg.Pool, vault_id: uuid.UUID) -> None:
    for table, column in (
        ("vaults", "id"),
        ("native_resources", "namespace_id"),
        ("native_invalidation_intents", "namespace_id"),
        ("native_derived_heads", "namespace_id"),
        ("native_derived_chunks", "namespace_id"),
        ("chunks", "vault_id"),
    ):
        assert await pool.fetchval(f"SELECT count(*) FROM {table} WHERE {column} = $1", vault_id) == 0, table


@pytest.mark.parametrize("head", ["live", "deleted"])
async def test_a_vault_delete_waits_for_the_derived_worker_applying_one_of_its_documents(
    application_schema_template, monkeypatch, tmp_path, head,
):
    """The worker that indexes a Document, or removes a deleted one's index, finishes first."""
    async with _native_vault(application_schema_template, monkeypatch, tmp_path) as vault:
        pool = vault["pool"]
        worker = NativeDerivedWorker(pool)
        assert await worker.process_once() == 1  # the Vault skill seeded at creation
        if head == "deleted":
            assert await worker.process_once() == 1  # index the Document first
            assert await vault["documents"].delete(vault["name"], _DOCUMENT, agent_id=vault["owner"])

        holding, release = asyncio.Event(), asyncio.Event()
        drop_chunks = NativeDerivedWorker._drop_chunks

        async def paused(self, conn, resource_id, source_type):
            # The apply holds the resource here, and has written nothing yet.
            holding.set()
            await release.wait()
            return await drop_chunks(self, conn, resource_id, source_type)

        monkeypatch.setattr(NativeDerivedWorker, "_drop_chunks", paused)

        applied, deleted = await _delete_while_paused(vault, worker.process_once(), holding, release)

        assert deleted == {"deleted": True, "vault": vault["name"]}
        assert applied == 1
        await _assert_nothing_of_the_vault_is_left(pool, vault["id"])


async def test_a_vault_delete_waits_for_a_document_update_holding_the_document(
    application_schema_template, monkeypatch, tmp_path,
):
    """An update of a Native Document, paused once it holds the Document, commits first."""
    async with _native_vault(application_schema_template, monkeypatch, tmp_path) as vault:
        holding, release = asyncio.Event(), asyncio.Event()
        lock_resource = NativeRevisionRepository.lock_resource

        async def paused(conn, resource_id):
            locked = await lock_resource(conn, resource_id)
            holding.set()
            await release.wait()
            return locked

        monkeypatch.setattr(NativeRevisionRepository, "lock_resource", staticmethod(paused))
        update = vault["documents"].update(
            vault["name"], _DOCUMENT,
            DocumentUpdateRequest(content="an update racing the delete", expected_commit=vault["commit"]),
            agent_id=vault["owner"],
        )

        updated, deleted = await _delete_while_paused(vault, update, holding, release)

        assert deleted == {"deleted": True, "vault": vault["name"]}
        assert not isinstance(updated, BaseException), repr(updated)
        await _assert_nothing_of_the_vault_is_left(vault["pool"], vault["id"])


async def test_a_claim_skips_a_superseded_intent_another_transaction_holds(
    application_schema_template, monkeypatch, tmp_path,
):
    """Closing a Document's older intents never waits for one of them.

    A claim that waited for an intent here would hold the older intents it
    had already closed, and a Vault delete removes the same intents in an
    order of its own: the two could wait for each other. A held intent is left
    for a later claim instead.
    """
    async with _native_vault(application_schema_template, monkeypatch, tmp_path) as vault:
        pool = vault["pool"]
        worker = NativeDerivedWorker(pool)
        assert await worker.process_once() == 1  # the Vault skill seeded at creation
        await vault["documents"].update(
            vault["name"], _DOCUMENT,
            DocumentUpdateRequest(content="a newer head", expected_commit=vault["commit"]),
            agent_id=vault["owner"],
        )
        older, newer = [
            row["intent_id"]
            for row in await pool.fetch(
                "SELECT intent_id FROM native_invalidation_intents"
                " WHERE namespace_id = $1 AND completed_at IS NULL ORDER BY occurred_at, intent_id",
                vault["id"],
            )
        ]

        holder = await asyncpg.connect(vault["dsn"])
        try:
            async with holder.transaction():
                await holder.execute(
                    "SELECT 1 FROM native_invalidation_intents WHERE intent_id = $1 FOR UPDATE", older,
                )
                claimed = await asyncio.wait_for(worker._claim_one(), 5)
        finally:
            await holder.close()

        assert claimed is not None and claimed["intent_id"] == newer
        assert await pool.fetchval(
            "SELECT completed_at IS NULL FROM native_invalidation_intents WHERE intent_id = $1", older,
        )
        # Once it is free, the next claim closes it.
        assert await worker._claim_one() is None
        assert await pool.fetchval(
            "SELECT delivery_outcome FROM native_invalidation_intents WHERE intent_id = $1", older,
        ) == "superseded"
