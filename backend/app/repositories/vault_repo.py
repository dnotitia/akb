"""Repository for vault operations."""

from __future__ import annotations

import uuid

import asyncpg

from app.services.role_authority import role_authority_transaction
from app.services.vault_write_admission import acquire_given_back
from app.exceptions import VaultNameUnavailableError


async def lock_vault_for_child_write(conn, vault_id: uuid.UUID) -> bool:
    """Hold the parent vault before locking or writing child resources.

    Vault deletion takes ``FOR UPDATE`` on this row before cascading through
    documents and files. Every child-write transaction must therefore take the
    compatible parent lock first; centralising the query keeps background
    writers and request paths on the same lock order.
    """
    locked_id = await conn.fetchval(
        "SELECT id FROM vaults WHERE id = $1 FOR KEY SHARE",
        vault_id,
    )
    return locked_id is not None


def _vault_lifecycle_key(vault_id: uuid.UUID) -> str:
    return f"akb:vault-lifecycle:{vault_id}"


async def share_vault_lifecycle(conn, vault_id: uuid.UUID) -> None:
    """Keep the Vault's delete waiting until this transaction ends.

    For a transaction that locks a row of the Vault before it reaches the
    Vault row: a Native mutation, the derived worker's apply, a File's
    confirmation or delete, a File's or a table's re-index. Vault deletion
    locks the Vault row and then deletes the Vault's rows, so such a
    transaction and the delete could each hold what the other waited for.
    The delete takes this lock exclusively
    before the Vault row (``hold_vault_lifecycle``): it waits for the
    transactions already holding it, later ones wait behind it, and none of
    them holds a row of the Vault while the delete holds the Vault row.

    An advisory lock, not the Vault row: ``lock_vault_for_child_write`` held
    for a whole transaction keeps a waiting ``FOR UPDATE`` of the Vault row
    (an access change, an ownership transfer) out for as long as writers
    overlap, because a share lock never queues behind it. Nothing but a Vault
    delete waits for this one.
    """
    await conn.execute(
        "SELECT pg_advisory_xact_lock_shared(hashtextextended($1, 0))",
        _vault_lifecycle_key(vault_id),
    )


async def share_vault_lifecycles(conn, vault_ids: list[uuid.UUID]) -> None:
    """Share several Vaults' lifecycle locks in one round trip.

    The batch form of :func:`share_vault_lifecycle` for a reader that declares
    more than one Vault (``akb_sql``). Each key is the one that Vault's writers
    share, so every declared Vault's delete waits for this transaction; the keys
    are taken in a stable order so concurrent multi-Vault readers never form a
    wait cycle.
    """
    if not vault_ids:
        return
    keys = sorted(_vault_lifecycle_key(vault_id) for vault_id in vault_ids)
    await conn.execute(
        "SELECT pg_advisory_xact_lock_shared(hashtextextended(key, 0)) "
        "FROM unnest($1::text[]) AS t(key)",
        keys,
    )


async def hold_vault_lifecycle(conn, vault_id: uuid.UUID) -> None:
    """Vault deletion only: wait for every holder of ``share_vault_lifecycle``, and keep new ones waiting."""
    await conn.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
        _vault_lifecycle_key(vault_id),
    )


class VaultRepository:
    def __init__(self, pool: asyncpg.Pool):
        self.pool = pool

    async def get_by_name(self, name: str) -> dict | None:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT * FROM vaults WHERE name = $1", name)
            return dict(row) if row else None

    async def get_id_by_name(self, name: str) -> uuid.UUID | None:
        async with acquire_given_back(self.pool) as conn:
            row = await conn.fetchrow("SELECT id FROM vaults WHERE name = $1", name)
            return row["id"] if row else None

    async def list_all(self) -> list[dict]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("SELECT id, name, description, created_at FROM vaults ORDER BY name")
            return [
                {
                    "id": str(r["id"]),
                    "name": r["name"],
                    "description": r["description"],
                    "created_at": r["created_at"].isoformat() if r["created_at"] else None,
                }
                for r in rows
            ]

    async def create(
        self,
        name: str,
        description: str,
        git_path: str,
        owner_id: uuid.UUID | None = None,
        public_access: str = "none",
        conn=None,
        *,
        vault_id: uuid.UUID | None = None,
    ) -> uuid.UUID:
        """Insert the Vault row. ``vault_id`` lets a creator that already
        holds the new Vault's write admission give the row that id."""
        vault_id = vault_id or uuid.uuid4()
        sql = "INSERT INTO vaults (id, name, description, git_path, owner_id, public_access) VALUES ($1, $2, $3, $4, $5, $6)"
        args = (vault_id, name, description, git_path, owner_id, public_access)
        try:
            if conn is not None:
                async with role_authority_transaction(conn):
                    await conn.execute(sql, *args)
            else:
                async with acquire_given_back(self.pool) as acq:
                    async with role_authority_transaction(acq):
                        await acq.execute(sql, *args)
        except asyncpg.UniqueViolationError as exc:
            # The database is the final authority for globally unique Vault
            # names.  Mapping here keeps standard, native, external-git, REST,
            # and MCP create paths identical when concurrent requests both
            # pass an advisory pre-check.  Other UNIQUE constraints remain
            # programming/data errors and must not be mislabeled.
            if exc.constraint_name == "vaults_name_key":
                raise VaultNameUnavailableError() from exc
            raise
        return vault_id
