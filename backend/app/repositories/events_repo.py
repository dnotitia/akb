"""Repository for the `events` outbox.

`emit_event` is the only insertion point — every domain service that
wants to broadcast a change calls it from inside its own transaction so
the event lands atomically with the change. The publisher worker drains
the table separately (`delete_worker` pattern).

Why no class wrapper: each call is a one-shot INSERT; class state
(pool, etc.) buys nothing and the explicit `conn` arg makes the
transactional contract obvious at the call site.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from typing import Any

from app.services.vault_write_admission import note_event_write


async def emit_event(
    conn,
    kind: str,
    *,
    vault_id: uuid.UUID | str | None = None,
    resource_uri: str | None = None,
    actor_id: str | None = None,
    payload: dict[str, Any] | None = None,
) -> int:
    """Append one event to the outbox. MUST run inside the same
    transaction as the domain change so a rollback also drops the
    event — that's the only way to guarantee subscribers never see an
    event for a write that didn't actually land.

    `kind` is the canonical event name. Convention: `<resource>.<verb>`
    (e.g. `document.put`, `document.update`, `document.delete`,
    `vault.grant`, `publication.publish`). Keep it short and stable;
    subscribers will filter on it.

    `resource_uri` is the canonical akb:// handle for the resource the
    event is about — same format MCP clients see. Use the doc_uri /
    table_uri / file_uri helpers from `app.services.uri_service` to
    build it. Pass None for events that don't reference an in-vault
    resource (user / vault / collection — collections aren't URI-
    addressable; their identity goes in `payload.path` if needed).

    `actor_id` is TEXT — mirrors `documents.created_by`. The MCP path
    passes a username, not a UUID, so we don't try to coerce.

    `payload` is a small JSON blob — keep it bounded. Don't dump the
    full document body here; subscribers can `akb_get` if they need
    content. Useful: title, path, doc_type, prior commit hash, etc.

    Returns the new event id. A transaction that writes an event for a
    Vault enters ``vault_write_admission`` for it before taking its pool
    connection (see ``app.services.vault_write_admission``).
    """
    vault_uuid = _to_uuid_or_none(vault_id)
    note_event_write(vault_uuid, kind)
    payload_json = json.dumps(payload or {})
    event_id = await conn.fetchval(
        """
        INSERT INTO events (vault_id, kind, resource_uri, actor_id, payload)
        VALUES ($1, $2, $3, $4, $5::jsonb)
        RETURNING id
        """,
        vault_uuid, kind, resource_uri, actor_id, payload_json,
    )
    from app.services.notification_producer import enqueue_domain_event
    await enqueue_domain_event(
        conn, event_id, kind, vault_id=vault_uuid, actor_id=actor_id,
        payload=payload or {},
    )
    return event_id


async def lock_vault_events(conn, vault_id: uuid.UUID | str) -> None:
    """Take the Vault's event-order lock now, in ``conn``'s transaction.

    A write that does work its transaction cannot undo, such as a bare Git
    commit, takes the lock before that work: a busy Vault then fails here,
    before anything changed, instead of at the later event insert. The wait
    ends after 5 seconds with SQLSTATE 55P03 (``asyncpg.LockNotAvailableError``)
    and the constraint name ``akb_event_lock_timeout``, which the API reports
    as a retryable ``write_busy``. Rows the write will lock after its Git
    commit must be locked before this call, so that it holds this lock only
    while it waits for nothing else. The event insert's own trigger finds the
    lock already held.
    """
    vault_uuid = _to_uuid_or_none(vault_id)
    note_event_write(vault_uuid, "vault event lock")
    await conn.execute("SELECT public.akb_lock_vault_events($1)", vault_uuid)


class EventBuffer:
    """Events a transaction inserts after its last other locking statement.

    Inserting an event with a Vault takes that Vault's event lock and holds it
    until the transaction ends (migration 132). A transaction that still has
    work to do after an event — DDL, row updates, another service's checks —
    collects the event here and inserts it at the end, so it never waits for
    another lock while other writers of the Vault wait for it.
    """

    def __init__(self) -> None:
        self._pending: list[tuple[str, dict[str, Any]]] = []

    def __len__(self) -> int:
        return len(self._pending)

    def vault_ids(self) -> set[uuid.UUID]:
        """The Vaults the collected events belong to."""
        return {
            v if isinstance(v, uuid.UUID) else uuid.UUID(str(v))
            for _, fields in self._pending if (v := fields["vault_id"]) is not None
        }

    def add(
        self,
        kind: str,
        *,
        vault_id: uuid.UUID | str | None = None,
        resource_uri: str | None = None,
        actor_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        """Collect one event; the arguments are those of `emit_event`."""
        self._pending.append((kind, {
            "vault_id": vault_id,
            "resource_uri": resource_uri,
            "actor_id": actor_id,
            "payload": payload,
        }))

    @contextmanager
    def savepoint(self) -> Iterator[None]:
        """Drop the events collected in the block when it raises.

        Pair it with a database savepoint: a rolled-back step's events must
        not outlive the work they describe.
        """
        mark = len(self._pending)
        try:
            yield
        except BaseException:
            del self._pending[mark:]
            raise

    async def flush(self, conn) -> list[int]:
        """Insert the collected events in the order they were collected."""
        pending, self._pending = self._pending, []
        return [await emit_event(conn, kind, **event) for kind, event in pending]


@asynccontextmanager
async def deferred_events(conn) -> AsyncIterator[EventBuffer]:
    """Collect a transaction body's events and insert them as it completes.

    Enter it inside the transaction, around the whole body. Every normal exit,
    a ``return`` included, inserts the events as the transaction's last
    statements; an exception discards them along with the rolled-back work.
    """
    events = EventBuffer()
    yield events
    await events.flush(conn)


async def get_vault_event_bounds(
    conn,
    vault_id: uuid.UUID | str,
) -> tuple[int | None, int | None, int]:
    """Return the retained ``events.id`` range for one Vault, and its watermark.

    The watermark is the highest id of the Vault's events that retention has
    deleted, 0 if none (migration 133). The range deliberately ignores kind
    filters. A filtered consumer still advances across every retained event,
    emitting checkpoints for kinds it did not select, so retention-gap
    validation must use the complete Vault tail rather than only the selected
    subset.
    """
    vault_uuid = _to_uuid_or_none(vault_id)
    row = await conn.fetchrow(
        """
        SELECT MIN(e.id) AS earliest_id,
               MAX(e.id) AS latest_id,
               (SELECT w.deleted_through
                  FROM event_retention_watermarks w
                 WHERE w.vault_id = $1) AS deleted_through
          FROM events e
         WHERE e.vault_id = $1
        """,
        vault_uuid,
    )
    return (
        int(row["earliest_id"]) if row["earliest_id"] is not None else None,
        int(row["latest_id"]) if row["latest_id"] is not None else None,
        int(row["deleted_through"] or 0),
    )


class VaultEventBatch(list):
    """A batch of one Vault's events, and the Vault's watermark read with it.

    ``deleted_through`` is the highest id of the Vault's events that has been
    deleted, 0 if none (migration 133), read in the statement that read the
    rows, so the two come from one snapshot. A reader whose position is below
    it never received a deleted event; the rows alone cannot show that, as
    they skip over it.
    """

    deleted_through: int = 0


async def list_vault_events(
    conn,
    vault_id: uuid.UUID | str,
    *,
    after_id: int,
    limit: int = 100,
) -> VaultEventBatch:
    """Read retained Vault events in their monotonic database order, with the Vault's watermark."""
    if limit < 1:
        raise ValueError("event batch limit must be positive")

    vault_uuid = _to_uuid_or_none(vault_id)
    rows = await conn.fetch(
        """
        SELECT mark.deleted_through,
               e.id, e.occurred_at, e.vault_id, e.kind, e.resource_uri, e.actor_id, e.payload
          FROM (
              SELECT COALESCE(
                  (SELECT w.deleted_through
                     FROM event_retention_watermarks w
                    WHERE w.vault_id = $1),
                  0) AS deleted_through
          ) mark
          LEFT JOIN LATERAL (
              SELECT id, occurred_at, vault_id, kind, resource_uri, actor_id, payload
                FROM events
               WHERE vault_id = $1
                 AND id > $2
               ORDER BY id ASC
               LIMIT $3
          ) e ON TRUE
         ORDER BY e.id ASC
        """,
        vault_uuid, after_id, limit,
    )
    batch = VaultEventBatch(
        {key: value for key, value in row.items() if key != "deleted_through"}
        for row in rows
        if row["id"] is not None
    )
    batch.deleted_through = int(rows[0]["deleted_through"] or 0) if rows else 0
    return batch


def _to_uuid_or_none(v: uuid.UUID | str | None) -> uuid.UUID | None:
    if v is None:
        return None
    if isinstance(v, uuid.UUID):
        return v
    return uuid.UUID(str(v))
