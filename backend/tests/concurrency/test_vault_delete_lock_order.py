"""A Vault delete waits for the writers that lock the Vault's rows before the Vault row.

``access_service.delete_vault`` locks the Vault row (``FOR UPDATE``) and then
deletes the Vault's rows; the delete of the Vault row itself cascades into the
Vault's Native resources and Files. A transaction that locked one of those
rows first, and needed a row the delete had taken only later, waited for the
delete while the delete waited for it. PostgreSQL's deadlock detection then
failed one of the two, and a failed delete was an HTTP 500. The derived worker
that indexes Native documents did this, and so did a Native document update or
move, the move's edge relink, a File delete, and the re-index of a File's or a
table's metadata chunk.

Each of them now takes the Vault's lifecycle lock first
(``share_vault_lifecycle``), and the delete takes it exclusively before the
Vault row. Each test below pauses a writer while it holds its row, starts the
delete, waits until the delete waits for a lock, and lets the writer go on:
both must succeed. The lock is an advisory lock and not the Vault row, so an
access change, which locks the Vault row, does not wait for those writers.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import uuid

import asyncpg
import pytest

from app.models.document import DocumentPutRequest, DocumentUpdateRequest
from app.repositories import vault_files_repo
from app.repositories.native_revision_repo import NativeRevisionRepository
from app.services import native_document_service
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

    async with temporary_database(_DSN, "akb_vault_delete_lock_order_", template=template) as database:
        async with asyncpg.create_pool(database.dsn, min_size=1, max_size=8) as pool:
            monkeypatch.setattr(postgres, "_pool", pool)
            monkeypatch.setattr(native_document_service, "get_role_sync", lambda: _RoleSync())
            monkeypatch.setattr(access_service, "get_role_sync", lambda: _RoleSync())
            monkeypatch.setattr(settings, "git_storage_path", str(tmp_path))
            owner_id = uuid.uuid4()
            await pool.execute(
                "INSERT INTO users (id, username, email, password_hash) VALUES ($1, $2, $3, 'test')",
                owner_id,
                f"owner-{owner_id.hex}",
                f"{owner_id.hex}@example.test",
            )
            documents = native_document_service.NativeDocumentService(pool=pool)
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
    """Run ``writer`` until it holds its row, delete the Vault meanwhile, then resume it."""
    from app.services import access_service

    writing = asyncio.create_task(writer)
    await asyncio.wait_for(holding.wait(), 10)
    deleting = asyncio.create_task(access_service.delete_vault(vault["owner"], vault["name"]))
    await _until_a_transaction_waits_for_a_lock(vault["dsn"])
    release.set()
    return await asyncio.wait_for(asyncio.gather(writing, deleting, return_exceptions=True), 30)


def _pause_after_resource_lock(monkeypatch, holding: asyncio.Event, release: asyncio.Event) -> None:
    lock_resource = NativeRevisionRepository.lock_resource

    async def paused(conn, resource_id):
        locked = await lock_resource(conn, resource_id)
        holding.set()
        await release.wait()
        return locked

    monkeypatch.setattr(NativeRevisionRepository, "lock_resource", staticmethod(paused))


async def _assert_nothing_of_the_vault_is_left(pool: asyncpg.Pool, vault_id: uuid.UUID) -> None:
    for table, column in (
        ("vaults", "id"),
        ("native_resources", "namespace_id"),
        ("native_invalidation_intents", "namespace_id"),
        ("native_derived_heads", "namespace_id"),
        ("native_derived_chunks", "namespace_id"),
        ("chunks", "vault_id"),
        ("edges", "vault_id"),
        ("vault_files", "vault_id"),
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


@pytest.mark.parametrize("mutation", ["update", "move"])
async def test_a_vault_delete_waits_for_a_document_mutation_holding_the_document(
    application_schema_template, monkeypatch, tmp_path, mutation,
):
    """An update or move of a Native Document, paused once it holds the Document, commits first."""
    async with _native_vault(application_schema_template, monkeypatch, tmp_path) as vault:
        holding, release = asyncio.Event(), asyncio.Event()
        _pause_after_resource_lock(monkeypatch, holding, release)
        documents = vault["documents"]
        if mutation == "update":
            writer = documents.update(
                vault["name"], _DOCUMENT,
                DocumentUpdateRequest(content="an update racing the delete", expected_commit=vault["commit"]),
                agent_id=vault["owner"],
            )
        else:
            writer = documents.move(vault["name"], _DOCUMENT, collection="moved", agent_id=vault["owner"])

        written, deleted = await _delete_while_paused(vault, writer, holding, release)

        assert deleted == {"deleted": True, "vault": vault["name"]}
        assert not isinstance(written, BaseException), repr(written)
        await _assert_nothing_of_the_vault_is_left(vault["pool"], vault["id"])


async def test_a_vault_delete_waits_for_a_move_relinking_the_documents_edges(
    application_schema_template, monkeypatch, tmp_path,
):
    """After a move commits, its edge relink holds the Document while it rewrites the edges.

    The delete deletes the Vault's edges before it reaches the Documents, so a
    relink that held the Document and then rewrote one of those edges waited
    for the delete while the delete waited for the Document.
    """
    from app.services import document_counters

    # Edge targets resolve to Native documents only on a Native installation;
    # the suite's configuration is Bare Git.
    monkeypatch.setattr(document_counters, "native_documents_are_authoritative", lambda: True)
    async with _native_vault(application_schema_template, monkeypatch, tmp_path) as vault:
        pool, documents = vault["pool"], vault["documents"]
        await documents.put(
            DocumentPutRequest(
                vault=vault["name"], collection="notes", slug="linker", title="Linker",
                content="points at the moved note", depends_on=[f"akb://{vault['name']}/doc/{_DOCUMENT}"],
            ),
            agent_id=vault["owner"],
        )
        worker = NativeDerivedWorker(pool)
        while await worker.process_once():
            pass
        assert await pool.fetchval("SELECT count(*) FROM edges WHERE vault_id = $1", vault["id"]) > 0

        holding, release = asyncio.Event(), asyncio.Event()
        relink = native_document_service.sync_native_document_edge_uris

        async def paused(conn, *args, **kwargs):
            # The relink holds the moved Document here, and rewrites its edges next.
            holding.set()
            await release.wait()
            return await relink(conn, *args, **kwargs)

        monkeypatch.setattr(native_document_service, "sync_native_document_edge_uris", paused)
        move = documents.move(vault["name"], _DOCUMENT, collection="moved", agent_id=vault["owner"])

        moved, deleted = await _delete_while_paused(vault, move, holding, release)

        assert deleted == {"deleted": True, "vault": vault["name"]}
        assert not isinstance(moved, BaseException), repr(moved)
        await _assert_nothing_of_the_vault_is_left(pool, vault["id"])


async def test_a_vault_delete_waits_for_a_file_delete_holding_the_file(
    application_schema_template, monkeypatch, tmp_path,
):
    """A File delete, paused once it holds the File's row, commits first.

    The Vault delete removes the File's chunk before the File's row, and the
    File delete removes them in the other order.
    """
    from app.services.file_service import FileService

    async with _native_vault(application_schema_template, monkeypatch, tmp_path) as vault:
        pool = vault["pool"]
        file_id = uuid.uuid4()
        await pool.execute(
            "INSERT INTO vault_files (id, vault_id, name, s3_key, mime_type, size_bytes, created_at)"
            " VALUES ($1, $2, 'f.bin', $3, 'application/octet-stream', 0, NOW())",
            file_id, vault["id"], f"lock-order/{file_id}",
        )
        await pool.execute(
            "INSERT INTO chunks (id, source_type, source_id, vault_id, chunk_index, content)"
            " VALUES (gen_random_uuid(), 'file', $1, $2, 0, 'f')",
            file_id, vault["id"],
        )
        holding, release = asyncio.Event(), asyncio.Event()
        find_for_update = vault_files_repo.find_by_id_for_update

        async def paused(conn, vault_id, fid):
            locked = await find_for_update(conn, vault_id, fid)
            holding.set()
            await release.wait()
            return locked

        monkeypatch.setattr(vault_files_repo, "find_by_id_for_update", paused)
        file_delete = FileService().delete(vault["id"], str(file_id), actor_id=vault["owner"])

        removed, deleted = await _delete_while_paused(vault, file_delete, holding, release)

        assert deleted == {"deleted": True, "vault": vault["name"]}
        assert not isinstance(removed, BaseException), repr(removed)
        await _assert_nothing_of_the_vault_is_left(pool, vault["id"])


@pytest.mark.parametrize("source", ["file", "table"])
async def test_a_vault_delete_waits_for_a_reindex_replacing_a_chunk(
    application_schema_template, monkeypatch, tmp_path, source,
):
    """A File's or a table's re-index, paused once its old chunk is gone, commits first.

    The re-index deletes the old chunk and inserts the new one, whose foreign
    key reaches the Vault row; the Vault delete deletes the same chunk while it
    holds the Vault row. A File's re-index runs right after a replacement
    commits, which is when a Vault delete queued behind the replacement starts.
    """
    from app.services import index_service
    from app.services.file_service import index_file_metadata
    from app.services.table_service import index_table_metadata

    async with _native_vault(application_schema_template, monkeypatch, tmp_path) as vault:
        pool, source_id = vault["pool"], uuid.uuid4()
        if source == "file":
            await pool.execute(
                "INSERT INTO vault_files (id, vault_id, name, s3_key, mime_type, size_bytes, created_at)"
                " VALUES ($1, $2, 'f.bin', $3, 'application/octet-stream', 0, NOW())",
                source_id, vault["id"], f"lock-order/{source_id}",
            )
            reindex = index_file_metadata(
                str(source_id), vault["id"], vault["name"], "", "f.bin", "application/octet-stream", 0, "",
            )
        else:
            await pool.execute(
                "INSERT INTO vault_tables (id, vault_id, name, description, columns, created_at)"
                " VALUES ($1, $2, 't', '', '[]'::jsonb, NOW())",
                source_id, vault["id"],
            )
            reindex = index_table_metadata(str(source_id), vault["id"], vault["name"], "t", "", [])
        await pool.execute(
            "INSERT INTO chunks (id, source_type, source_id, vault_id, chunk_index, content)"
            " VALUES (gen_random_uuid(), $1, $2, $3, 0, 'old')",
            source, source_id, vault["id"],
        )
        holding, release = asyncio.Event(), asyncio.Event()
        drop = index_service._drop_source_chunks_with_outbox

        async def paused(conn, source_type, dropped_id):
            dropped = await drop(conn, source_type, dropped_id)
            if not holding.is_set():  # the re-index's drop, not the Vault delete's
                holding.set()
                await release.wait()
            return dropped

        monkeypatch.setattr(index_service, "_drop_source_chunks_with_outbox", paused)

        indexed, deleted = await _delete_while_paused(vault, reindex, holding, release)

        assert deleted == {"deleted": True, "vault": vault["name"]}
        assert not isinstance(indexed, BaseException), repr(indexed)
        await _assert_nothing_of_the_vault_is_left(pool, vault["id"])


async def test_an_access_change_does_not_wait_for_a_document_write_in_flight(
    application_schema_template, monkeypatch, tmp_path,
):
    """Only a Vault delete waits for a Native write; a lock of the Vault row does not.

    An access change or an ownership transfer locks the Vault row
    (``FOR UPDATE``). A writer that held the Vault row for its whole
    transaction, even as a share lock, kept such a lock waiting for as long as
    writers overlapped, since a share lock does not queue behind it.
    """
    async with _native_vault(application_schema_template, monkeypatch, tmp_path) as vault:
        holding, release = asyncio.Event(), asyncio.Event()
        _pause_after_resource_lock(monkeypatch, holding, release)
        update = asyncio.create_task(vault["documents"].update(
            vault["name"], _DOCUMENT,
            DocumentUpdateRequest(content="an update in flight", expected_commit=vault["commit"]),
            agent_id=vault["owner"],
        ))
        try:
            await asyncio.wait_for(holding.wait(), 10)
            admin = await asyncpg.connect(vault["dsn"])
            try:
                async with admin.transaction():
                    await admin.execute("SET LOCAL lock_timeout = '2s'")
                    assert await admin.fetchval(
                        "SELECT id FROM vaults WHERE id = $1 FOR UPDATE", vault["id"],
                    ) == vault["id"]
            finally:
                await admin.close()
        finally:
            release.set()
        updated = await asyncio.wait_for(update, 30)
        assert updated.commit_hash != vault["commit"]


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


async def test_a_vault_delete_waits_for_an_akb_sql_read_of_two_of_its_tables(
    application_schema_template, monkeypatch, tmp_path,
):
    """An ``akb_sql`` read of two of a vault's tables no longer deadlocks the delete.

    A read takes ``ACCESS SHARE`` on each table it reads; the Vault delete drops
    the Vault's tables with ``ACCESS EXCLUSIVE``. When the two take the pair of
    table locks in opposite orders, each held one the other needed:
    PostgreSQL's deadlock detector then failed one, and a failed delete was an
    HTTP 500. The read now shares the Vault's lifecycle lock before any table
    lock, and the delete holds it exclusively before it drops a table
    (``hold_vault_lifecycle``), so one waits for the other instead of forming a
    cycle.

    The delete is paused once it holds the first of two data tables and before
    it reaches the second. The read then takes the second table (still free)
    and waits for the first; letting the delete go on makes it reach for the
    second. Without the shared lifecycle lock the two deadlock; with it the
    read waits at the lifecycle lock, holding no table, and the delete
    finishes first.
    """
    from app.repositories import table_data_repo
    from app.services import access_service, index_service
    from app.services.user_sql_executor import UserSqlExecutor

    async with _native_vault(application_schema_template, monkeypatch, tmp_path) as vault:
        pool, name, vault_id, owner = (
            vault["pool"], vault["name"], vault["id"], vault["owner"],
        )
        # The read runs as a system admin so PostgreSQL does not need the
        # per-user role the mocked role-sync never provisions. The lifecycle
        # lock is derived from the declared Vault, not the role, so this still
        # exercises it.
        await pool.execute(
            "UPDATE users SET is_admin = TRUE WHERE id = $1", uuid.UUID(owner),
        )

        # Two data-bearing tables of the Vault. The delete drops them one at a
        # time; the read reads both.
        pg_by_table_id: dict[str, str] = {}
        for table_name in ("ta", "tb"):
            table_id = uuid.uuid4()
            await pool.execute(
                "INSERT INTO vault_tables (id, vault_id, name, description, columns, created_at)"
                " VALUES ($1, $2, $3, '', '[]'::jsonb, NOW())",
                table_id, vault_id, table_name,
            )
            pg_name = table_data_repo.pg_table_name(name, table_name)
            await pool.execute(f"CREATE TABLE {pg_name} (id int)")
            pg_by_table_id[str(table_id)] = pg_name

        holding, release = asyncio.Event(), asyncio.Event()
        captured: dict[str, str] = {}
        calls = {"table": 0}
        drop = index_service._drop_source_chunks_with_outbox

        async def paused(conn, source_type, source_id):
            await drop(conn, source_type, source_id)
            if source_type != "table":
                return
            calls["table"] += 1
            # Pause entering the second table's drop: the first table's
            # ``DROP TABLE`` has run (its lock is held), the second has not.
            if calls["table"] == 2:
                captured["free_id"] = source_id
                holding.set()
                await release.wait()

        monkeypatch.setattr(index_service, "_drop_source_chunks_with_outbox", paused)

        deleting = asyncio.create_task(access_service.delete_vault(owner, name))
        await asyncio.wait_for(holding.wait(), 15)

        free_pg = pg_by_table_id[captured["free_id"]]
        held_pg = pg_by_table_id[
            next(tid for tid in pg_by_table_id if tid != captured["free_id"])
        ]

        # The read locks the still-free table first, then the one the delete
        # holds — the order that deadlocks without the lifecycle lock.
        reading = asyncio.create_task(UserSqlExecutor(pool).execute(
            user_id=owner, actor_id=owner,
            sql=f"SELECT count(*) FROM {free_pg}, {held_pg}",
            is_admin=True, vault_names=[name], read_only=True,
        ))
        await _until_a_transaction_waits_for_a_lock(vault["dsn"])
        release.set()

        read_result, deleted = await asyncio.wait_for(
            asyncio.gather(reading, deleting, return_exceptions=True), 30,
        )

        # Neither side is a deadlock victim, and the delete returns cleanly.
        assert not isinstance(deleted, asyncpg.exceptions.DeadlockDetectedError), repr(deleted)
        assert not isinstance(
            read_result, asyncpg.exceptions.DeadlockDetectedError,
        ), repr(read_result)
        assert deleted == {"deleted": True, "vault": name}
        # The read waited at the lifecycle lock holding no table, so the delete
        # dropped both tables first and the read then finds them gone — proof it
        # serialized behind the delete rather than racing its table drops.
        assert isinstance(read_result, asyncpg.exceptions.UndefinedTableError), repr(read_result)
        await _assert_nothing_of_the_vault_is_left(pool, vault_id)
