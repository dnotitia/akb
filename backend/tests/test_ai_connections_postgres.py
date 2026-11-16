"""Real PostgreSQL proofs for the AI connection registry.

The throttle, the first-insert notification and the PAT cascade are decided by
PostgreSQL, not by Python, so they are only checked against a real server.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import asyncpg
import pytest

from app.services import ai_connections
from app.services import notification_service as inbox
from app.services.auth_service import AuthenticatedUser
from tests.test_event_tail_postgres import _fresh_database

pytestmark = pytest.mark.asyncio

T0 = datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _clean_registry():
    ai_connections.reset()
    yield
    ai_connections.reset()


async def _user(conn, name: str, kind: str = "human") -> uuid.UUID:
    return await conn.fetchval(
        "INSERT INTO users(username,email,password_hash,account_kind) VALUES($1,$2,'unused',$3) RETURNING id",
        name, f"{name}@example.invalid", kind,
    )


async def _token(conn, user_id: uuid.UUID, name: str = "laptop") -> uuid.UUID:
    return await conn.fetchval(
        "INSERT INTO tokens(user_id,name,token_hash,token_prefix) VALUES($1,$2,$3,'akb_test') RETURNING id",
        user_id, name, uuid.uuid4().hex,
    )


def _init(name: str, version: str = "1") -> dict:
    return {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": name, "version": version}}}


def _pat(user_id, token_id) -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id=str(user_id), username="u", email="u@example.invalid", display_name=None,
        is_admin=False, auth_method="pat", token_id=str(token_id), key_class="pat",
    )


def _oauth(user_id, azp="dcr-client-1") -> AuthenticatedUser:
    return AuthenticatedUser(
        user_id=str(user_id), username="u", email="u@example.invalid", display_name=None,
        is_admin=False, auth_method="oauth", oauth_scopes=["vault:read"], oauth_client_id=azp,
    )


def _queue(user, *, at: datetime, name=None, version=None, user_agent=None):
    """Put one observation straight into the pending map at a chosen time.

    Bypasses the in-process throttle on purpose: these tests are about the
    database throttle, which must hold across replicas that each have their
    own in-process state. Each call stands for one replica's flush.
    """
    key, token_id = ai_connections.connection_key(user)
    ai_connections._pending[key] = ai_connections._Observation(
        token_id=token_id, first_at=at, last_at=at, client_name=name, client_version=version,
        client_at=at if name is not None else None, user_agent=user_agent,
    )
    ai_connections._held.add(key)


async def _row(conn, user_id):
    return await conn.fetchrow("SELECT * FROM ai_connections WHERE user_id=$1", user_id)


async def _drain_notifications(conn):
    async with conn.transaction():
        for work in await conn.fetch("SELECT * FROM notification_work WHERE processed_at IS NULL ORDER BY id"):
            await inbox.process_work(conn, work)


async def test_first_sighting_records_the_connection_and_notifies_once():
    async with _fresh_database() as pool, pool.acquire() as conn:
        alice = await _user(conn, "conn-alice")
        _queue(_oauth(alice), at=T0, name="claude-code", version="2.1.0", user_agent="claude-code/2.1.0")
        assert await ai_connections.flush_once() == 1

        row = await _row(conn, alice)
        assert (row["auth_kind"], row["client_key"], row["token_id"]) == ("oauth", "dcr-client-1", None)
        assert (row["client_name"], row["client_version"]) == ("claude-code", "2.1.0")
        assert row["first_seen_at"] == row["last_seen_at"] == T0

        # A second replica sees the same connection a minute later: an update,
        # never a second "new app" notice.
        _queue(_oauth(alice), at=T0 + timedelta(minutes=5), name="claude-code", version="2.1.0")
        await ai_connections.flush_once()
        work = await conn.fetch("SELECT * FROM notification_work")
        assert len(work) == 1
        assert work[0]["kind"] == "account.ai_connection"
        assert work[0]["recipient_ids"] == [alice]
        assert work[0]["resource_id"] == row["id"]

        await _drain_notifications(conn)
        page = await inbox.list_notifications(conn, alice, "all", None, 20)
        [item] = page["items"]
        assert item["kind"] == "account.ai_connection"
        assert item["title"] == "A new AI app connected to your account: claude-code"
        assert item["message"] == "A new AI app connected to your account"
        assert item["target"] is None
        assert page["unread_count"] == 1
        # Account notices are not vault access notices.
        assert (await inbox.list_notifications(conn, alice, "all", None, 20, "access"))["items"] == []


async def test_last_seen_is_written_at_most_once_a_minute():
    async with _fresh_database() as pool, pool.acquire() as conn:
        alice = await _user(conn, "conn-throttle")
        user = _oauth(alice)
        _queue(user, at=T0, name="claude-code", version="1")
        await ai_connections.flush_once()

        for seconds in (1, 30, 59):
            _queue(user, at=T0 + timedelta(seconds=seconds), user_agent=None)
            await ai_connections.flush_once()
            assert (await _row(conn, alice))["last_seen_at"] == T0

        _queue(user, at=T0 + timedelta(seconds=60))
        await ai_connections.flush_once()
        assert (await _row(conn, alice))["last_seen_at"] == T0 + timedelta(seconds=60)

        # An out-of-order (requeued) observation never moves it backwards.
        _queue(user, at=T0 + timedelta(seconds=200))
        await ai_connections.flush_once()
        _queue(user, at=T0 + timedelta(seconds=120), name="claude-code", version="2")
        await ai_connections.flush_once()
        row = await _row(conn, alice)
        assert row["last_seen_at"] == T0 + timedelta(seconds=200)
        assert row["first_seen_at"] == T0


async def test_reported_name_and_version_track_the_client_inside_the_window():
    async with _fresh_database() as pool, pool.acquire() as conn:
        alice = await _user(conn, "conn-version")
        user = _oauth(alice)
        _queue(user, at=T0, name="claude-code", version="2.1.0")
        await ai_connections.flush_once()

        # An upgrade inside the window is written straight away.
        _queue(user, at=T0 + timedelta(seconds=10), name="claude-code", version="2.2.0")
        await ai_connections.flush_once()
        assert (await _row(conn, alice))["client_version"] == "2.2.0"

        # A later User-Agent-only request keeps the reported name, adds the agent.
        _queue(user, at=T0 + timedelta(seconds=20), user_agent="claude-code/2.2.0")
        await ai_connections.flush_once()
        row = await _row(conn, alice)
        assert (row["client_name"], row["client_version"], row["user_agent"]) == (
            "claude-code", "2.2.0", "claude-code/2.2.0",
        )
        assert await conn.fetchval("SELECT count(*) FROM notification_work") == 1


async def test_listing_is_per_account_and_falls_back_to_the_user_agent():
    async with _fresh_database() as pool, pool.acquire() as conn:
        alice = await _user(conn, "conn-list-alice")
        bob = await _user(conn, "conn-list-bob")
        token = await _token(conn, alice, "work laptop")
        _queue(_pat(alice, token), at=T0, user_agent="codex_cli_rs/0.46.0 (Mac OS; arm64)")
        _queue(_oauth(alice), at=T0 + timedelta(minutes=1), name="claude-code", version="2.1.0")
        _queue(_oauth(bob, "bob-client"), at=T0, name="other-app")
        await ai_connections.flush_once()

        listed = await ai_connections.list_connections(str(alice))
        assert [c["auth_kind"] for c in listed] == ["oauth", "pat"]  # most recent first
        oauth, pat = listed
        assert (oauth["client_name"], oauth["client_version"]) == ("claude-code", "2.1.0")
        assert oauth["token_id"] is None and oauth["token_prefix"] is None and oauth["token_name"] is None
        assert (pat["client_name"], pat["client_version"]) == ("codex_cli_rs", "0.46.0")
        assert (pat["token_id"], pat["token_prefix"], pat["token_name"]) == (str(token), "akb_test", "work laptop")
        assert pat["first_seen_at"] == T0.isoformat()
        assert all("user_agent" not in c and "client_key" not in c for c in listed)

        assert [c["client_name"] for c in await ai_connections.list_connections(str(bob))] == ["other-app"]


async def test_revoking_a_pat_removes_its_connection_but_not_its_notice():
    async with _fresh_database() as pool, pool.acquire() as conn:
        alice = await _user(conn, "conn-revoke")
        token = await _token(conn, alice)
        _queue(_pat(alice, token), at=T0, name="codex", version="0.46")
        await ai_connections.flush_once()
        await _drain_notifications(conn)

        await conn.execute("DELETE FROM tokens WHERE id=$1", token)
        assert await ai_connections.list_connections(str(alice)) == []
        [item] = (await inbox.list_notifications(conn, alice, "all", None, 20))["items"]
        assert item["title"] == "A new AI app connected to your account: codex"


async def test_a_shared_pat_never_renames_the_first_connection_notice():
    """A connects, B uses the same PAT, the PAT is revoked: one notice, titled A throughout."""
    async with _fresh_database() as pool, pool.acquire() as conn:
        alice = await _user(conn, "conn-shared")
        token = await _token(conn, alice)
        shared = _pat(alice, token)

        async def notices():
            return (await inbox.list_notifications(conn, alice, "all", None, 20))["items"]

        _queue(shared, at=T0, name="app-a", version="1")
        await ai_connections.flush_once()
        await _drain_notifications(conn)
        [first] = await notices()
        assert first["title"] == "A new AI app connected to your account: app-a"

        _queue(shared, at=T0 + timedelta(minutes=5), name="app-b", version="7")
        await ai_connections.flush_once()
        await _drain_notifications(conn)
        assert [c["client_name"] for c in await ai_connections.list_connections(str(alice))] == ["app-b"]
        [after_b] = await notices()
        assert (after_b["id"], after_b["title"]) == (first["id"], first["title"])

        await conn.execute("DELETE FROM tokens WHERE id=$1", token)
        [after_revoke] = await notices()
        assert (after_revoke["id"], after_revoke["title"]) == (first["id"], first["title"])
        assert await conn.fetchval("SELECT count(*) FROM notification_work") == 1


async def test_a_notice_created_without_a_name_keeps_the_name_free_title():
    async with _fresh_database() as pool, pool.acquire() as conn:
        alice = await _user(conn, "conn-unnamed")
        _queue(_oauth(alice), at=T0)  # neither clientInfo nor a User-Agent
        await ai_connections.flush_once()
        await _drain_notifications(conn)
        _queue(_oauth(alice), at=T0 + timedelta(minutes=5), name="named-later")
        await ai_connections.flush_once()
        [item] = (await inbox.list_notifications(conn, alice, "all", None, 20))["items"]
        assert item["title"] == "A new AI app connected to your account"


async def test_a_user_agent_never_names_the_notice():
    """With several replicas a `tools/list` can be written before its
    `initialize`: the notice must not be named after the User-Agent product."""
    async with _fresh_database() as pool, pool.acquire() as conn:
        alice = await _user(conn, "conn-ua-first")
        _queue(_oauth(alice), at=T0, user_agent="node")
        await ai_connections.flush_once()
        _queue(_oauth(alice), at=T0 + timedelta(seconds=1), name="claude-code", version="2")
        await ai_connections.flush_once()
        await _drain_notifications(conn)
        [item] = (await inbox.list_notifications(conn, alice, "all", None, 20))["items"]
        assert item["title"] == "A new AI app connected to your account"
        # The connection itself still shows the reported name once it arrives.
        assert [c["client_name"] for c in await ai_connections.list_connections(str(alice))] == ["claude-code"]


async def _columns(conn, table):
    rows = await conn.fetch(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = $1",
        table,
    )
    return {r["column_name"] for r in rows}


async def _constraints(conn, table):
    rows = await conn.fetch("SELECT conname, convalidated FROM pg_constraint WHERE conrelid = $1::regclass", table)
    return {r["conname"]: r["convalidated"] for r in rows}


async def test_a_fresh_install_has_the_client_info_and_notice_columns():
    async with _fresh_database() as pool, pool.acquire() as conn:
        assert "client_seen_at" in await _columns(conn, "ai_connections")
        assert "subject_label" in await _columns(conn, "user_notifications")
        assert (await _constraints(conn, "ai_connections"))["ai_connections_client_seen"] is True
        assert (await _constraints(conn, "user_notifications"))["user_notifications_subject_label_length"] is True


async def test_a_database_that_applied_the_first_135_is_upgraded_by_136():
    """A database that booted the first version of this PR has 135 recorded as
    applied, without `client_seen_at` or `subject_label`. Booting the current
    code must add both, or every notification kind fails in `process_work`."""
    from pathlib import Path

    from app.db import postgres as postgres_module
    from app.repositories.notifications_repo import enqueue_notification_event

    async with _fresh_database() as pool, pool.acquire() as conn:
        # Reduce the schema to exactly what the first 135 left behind.
        await conn.execute("ALTER TABLE ai_connections DROP CONSTRAINT ai_connections_client_seen")
        await conn.execute("ALTER TABLE ai_connections DROP COLUMN client_seen_at")
        await conn.execute("ALTER TABLE user_notifications DROP CONSTRAINT user_notifications_subject_label_length")
        await conn.execute("ALTER TABLE user_notifications DROP COLUMN subject_label")
        await conn.execute("DELETE FROM schema_migrations WHERE filename = '136_ai_connection_client_info.py'")
        assert await conn.fetchval("SELECT 1 FROM schema_migrations WHERE filename = '135_ai_connections.py'") == 1
        alice = await _user(conn, "conn-upgrade")
        await conn.execute(
            """INSERT INTO ai_connections(user_id,auth_kind,client_key,client_name,client_version,first_seen_at,last_seen_at)
               VALUES ($1,'oauth','named',$2,'1',$3,$3), ($1,'oauth','unnamed',NULL,NULL,$3,$3)""",
            alice, "app", T0,
        )

        # Boot the current code: init.sql first, then pending migrations.
        init_sql = (Path(postgres_module.__file__).parent / "init.sql").read_text()
        await postgres_module._run_boot_schema(conn, init_sql=init_sql)

        rows = await conn.fetch("SELECT client_key, client_seen_at FROM ai_connections ORDER BY client_key")
        assert [(r["client_key"], r["client_seen_at"]) for r in rows] == [("named", T0), ("unnamed", None)]
        assert "subject_label" in await _columns(conn, "user_notifications")
        assert "ai_connections_client_seen" in await _constraints(conn, "ai_connections")
        assert "user_notifications_subject_label_length" in await _constraints(conn, "user_notifications")
        # The constraints bind new rows even though they were added NOT VALID.
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "UPDATE ai_connections SET client_seen_at = NULL WHERE client_key = $1", "named",
            )

        # Notices of every kind are delivered again, and new connections work.
        await enqueue_notification_event(
            conn, "access.granted", source_key="upgrade-access", recipient_ids=[str(alice)],
        )
        _queue(_oauth(alice, "after-upgrade"), at=T0, name="claude-code", version="2")
        assert await ai_connections.flush_once() == 1
        await _drain_notifications(conn)
        titles = sorted(i["title"] for i in (await inbox.list_notifications(conn, alice, "all", None, 20))["items"])
        assert titles == ["A new AI app connected to your account: claude-code", "Your vault access was granted"]


@pytest.mark.parametrize("newer_first", [False, True])
async def test_write_order_never_changes_the_recorded_times_or_version(newer_first):
    """v1 seen at 09:00:00 on one replica, v2 at 09:00:10 on another, written in either order."""
    async with _fresh_database() as pool, pool.acquire() as conn:
        alice = await _user(conn, f"conn-order-{int(newer_first)}")
        token = await _token(conn, alice)
        user = _pat(alice, token)
        v1 = dict(at=T0, name="app", version="1", user_agent="app/1")
        v2 = dict(at=T0 + timedelta(seconds=10), name="app", version="2", user_agent="app/2")
        for observation in ((v2, v1) if newer_first else (v1, v2)):
            _queue(user, **observation)
            await ai_connections.flush_once()

        row = await _row(conn, alice)
        assert (row["first_seen_at"], row["last_seen_at"]) == (T0, T0 + timedelta(seconds=10))
        assert (row["client_version"], row["client_seen_at"], row["user_agent"]) == (
            "2", T0 + timedelta(seconds=10), "app/2",
        )
        assert await conn.fetchval("SELECT count(*) FROM notification_work") == 1

        # A later User-Agent-only request moves last seen and keeps v2.
        _queue(user, at=T0 + timedelta(minutes=2), user_agent="app/2")
        await ai_connections.flush_once()
        row = await _row(conn, alice)
        assert row["last_seen_at"] == T0 + timedelta(minutes=2)
        assert (row["first_seen_at"], row["client_version"]) == (T0, "2")


async def test_a_database_outage_never_grows_the_backlog_and_recovers_exactly_once(monkeypatch):
    """Cap 2. A and B wait through two failed writes while C..F arrive and are dropped.

    After recovery A and B each have one row and one first-connection notice;
    C has neither until it calls again, and then exactly one of each.
    """
    monkeypatch.setattr(ai_connections, "MAX_PENDING", 2)
    async with _fresh_database() as pool, pool.acquire() as conn:
        alice = await _user(conn, "conn-outage")
        a, b, c, d, e, f = (_oauth(alice, f"client-{n}") for n in "abcdef")
        ai_connections.observe(a, body=_init("app-a"))
        ai_connections.observe(b, body=_init("app-b"))
        arrivals = iter([(c, d), (e, f)])
        depth_while_writing: list[int] = []

        async def unavailable():
            for newcomer in next(arrivals):
                ai_connections.observe(newcomer, body=_init("late"))
            depth_while_writing.append(ai_connections.pending_depth())
            raise ConnectionError("database unavailable")

        real_get_pool = ai_connections.get_pool
        monkeypatch.setattr(ai_connections, "get_pool", unavailable)
        for _ in range(2):
            await ai_connections.flush_once()
            assert ai_connections.pending_depth() <= 2
        assert depth_while_writing == [2, 2]
        assert ai_connections.dropped_count() == 4

        monkeypatch.setattr(ai_connections, "get_pool", real_get_pool)
        assert await ai_connections.flush_once() == 2
        await _drain_notifications(conn)
        rows = await conn.fetch("SELECT client_key FROM ai_connections ORDER BY client_key")
        assert [r["client_key"] for r in rows] == ["client-a", "client-b"]
        titles = sorted(i["title"] for i in (await inbox.list_notifications(conn, alice, "all", None, 20))["items"])
        assert titles == [
            "A new AI app connected to your account: app-a",
            "A new AI app connected to your account: app-b",
        ]

        # C calls again after recovery: stored now, with one row and one notice.
        ai_connections.observe(c, body=_init("app-c"))
        assert await ai_connections.flush_once() == 1
        await _drain_notifications(conn)
        stored_c = await conn.fetchval("SELECT count(*) FROM ai_connections WHERE client_key=$1", "client-c")
        assert stored_c == 1
        assert await conn.fetchval("SELECT count(*) FROM notification_work") == 3
        assert await conn.fetchval("SELECT count(*) FROM user_notifications WHERE user_id=$1", alice) == 3


async def test_a_credential_revoked_before_the_flush_is_dropped_not_retried():
    async with _fresh_database() as pool, pool.acquire() as conn:
        alice = await _user(conn, "conn-race")
        token = await _token(conn, alice)
        _queue(_pat(alice, token), at=T0, name="codex")
        _queue(_oauth(alice), at=T0, name="claude-code")
        await conn.execute("DELETE FROM tokens WHERE id=$1", token)

        assert await ai_connections.flush_once() == 1
        assert ai_connections.pending_depth() == 0
        assert ai_connections.dropped_count() == 1
        assert [c["auth_kind"] for c in await ai_connections.list_connections(str(alice))] == ["oauth"]
        assert await conn.fetchval("SELECT count(*) FROM notification_work") == 1


async def test_the_schema_rejects_an_inconsistent_pat_row():
    async with _fresh_database() as pool, pool.acquire() as conn:
        alice = await _user(conn, "conn-schema")
        token = await _token(conn, alice)
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                """INSERT INTO ai_connections(user_id,auth_kind,client_key,token_id,first_seen_at,last_seen_at)
                   VALUES($1,'pat','not-the-token',$2,now(),now())""",
                alice, token,
            )
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                """INSERT INTO ai_connections(user_id,auth_kind,client_key,token_id,first_seen_at,last_seen_at)
                   VALUES($1,'oauth','azp',$2,now(),now())""",
                alice, token,
            )


async def test_deleting_the_account_removes_its_connections():
    async with _fresh_database() as pool, pool.acquire() as conn:
        alice = await _user(conn, "conn-delete")
        _queue(_oauth(alice), at=T0, name="claude-code")
        await ai_connections.flush_once()
        await conn.execute("DELETE FROM users WHERE id=$1", alice)
        assert await conn.fetchval("SELECT count(*) FROM ai_connections") == 0


async def test_a_user_sql_role_cannot_read_the_registry():
    async with _fresh_database() as pool, pool.acquire() as conn:
        role = f"ai_conn_probe_{uuid.uuid4().hex[:8]}"
        await conn.execute(f'CREATE ROLE "{role}" NOLOGIN')
        try:
            readable = await conn.fetchval(
                "SELECT has_table_privilege($1, 'ai_connections', 'SELECT')", role,
            )
            assert readable is False
        finally:
            await conn.execute(f'DROP ROLE "{role}"')
