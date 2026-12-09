"""Graph node and relation labels — DB-free coverage.

A graph node, a vault-overview node, a health hub and a relation row each name a
resource through ``kg_service._batch_resolve_names``. Its document arm reads
``_graph_document_rows``, the helper every graph read shares, so a document is
named by its title from the selected authority: the current Native Head
frontmatter (with the retained-row fill) or the legacy catalog. Besides the name,
a label carries ``title``, ``doc_type``, ``tags``, ``path`` and ``updated_at`` for
a document, and ``title`` and ``updated_at`` for a table or file.

This file pins what needs no database: the label shape and its fallbacks, the
label fields ``_graph_document_rows`` returns on each authority, the query budget
(one document lookup and one statement per other resource type, however many
nodes), the UTC stamp, and how every projection applies a label. What the SQL and
the Native ledger do with real rows runs against PostgreSQL in
``test_graph_node_labels_postgres.py``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.services import kg_service
from app.services.document_service import _compose_markdown
from app.services.native_revision_service import NativeRevisionService
from app.services.uri_service import doc_uri, file_uri, table_uri

VAULT = "labels"
OTHER = "elsewhere"
VAULT_ID = uuid.uuid4()
A, B, C = "specs/a.md", "specs/b.md", "notes/c.md"

# Two moments a store can date a resource by, and what the label serves for them
# (UTC to the second, truncated). T1 carries microseconds on purpose.
T1 = datetime(2026, 10, 20, 13, 8, 25, 987654, tzinfo=UTC)
T1_STAMP = "2026-10-20T13:08:25Z"
T2 = datetime(2026, 10, 21, 2, 0, 0, tzinfo=UTC)
T2_STAMP = "2026-10-21T02:00:00Z"


class _Acquire:
    def __init__(self, conn) -> None:
        self.conn = conn

    async def __aenter__(self):
        return self.conn

    async def __aexit__(self, *_args):
        return None


class _Pool:
    def __init__(self, conn) -> None:
        self.conn = conn

    def acquire(self):
        return _Acquire(self.conn)


def _use_connection(monkeypatch, conn) -> None:
    async def _pool():
        return _Pool(conn)

    monkeypatch.setattr(kg_service, "get_pool", _pool)


def _authority(monkeypatch, *, native: bool) -> None:
    monkeypatch.setattr(
        "app.services.document_counters.native_documents_are_authoritative", lambda: native,
    )


def _row(path: str, title: str, doc_type=None, tags=None, updated_at=None) -> dict:
    """A document as ``_graph_document_rows(label_fields=True)`` returns it."""
    return {"path": path, "title": title, "doc_type": doc_type, "tags": tags, "updated_at": updated_at}


class _Documents:
    """Stands in for ``kg_service._graph_document_rows``.

    It holds the rows the selected authority would return and records every call,
    so a test can see what the resolver asked for and how often.
    """

    def __init__(self, *rows: dict) -> None:
        self.rows = {row["path"]: row for row in rows}
        self.calls: list[dict] = []

    async def __call__(
        self, conn, vault_id, *, paths=None, excluded_paths=None, limit=None,
        include_archived=False, label_fields=False,
    ) -> list[dict]:
        self.calls.append({
            "vault_id": vault_id, "paths": paths, "excluded_paths": excluded_paths, "limit": limit,
            "include_archived": include_archived, "label_fields": label_fields,
        })
        keys = ("path", "title", "doc_type", "tags", "updated_at") if label_fields else ("path", "title")
        found = [
            {key: row[key] for key in keys}
            for path, row in self.rows.items()
            if (paths is None or path in paths) and path not in (excluded_paths or ())
        ]
        return found if limit is None else found[:limit]


def _documents(monkeypatch, *rows: dict) -> _Documents:
    documents = _Documents(*rows)
    monkeypatch.setattr(kg_service, "_graph_document_rows", documents)
    return documents


class _CatalogConn:
    """Answers the table and file label statements and records them."""

    def __init__(self, *, tables=(), files=()) -> None:
        self.tables = list(tables)
        self.files = list(files)
        self.queries: list[str] = []

    async def fetch(self, query: str, *args):
        self.queries.append(query)
        if "FROM vault_tables" in query:
            names, _vault_id = args
            return [row for row in self.tables if row["name"] in names]
        if "FROM vault_files" in query:
            ids, _vault_id = args
            return [row for row in self.files if row["id"] in ids]
        raise AssertionError(f"unexpected query: {query}")


async def _labels(conn, *uris_and_types: tuple[str, str], vault: str = VAULT) -> dict:
    return await kg_service._batch_resolve_names(
        conn, list(uris_and_types), vault_id=VAULT_ID, vault_name=vault,
    )


def _doc(path: str, vault: str = VAULT) -> tuple[str, str]:
    return doc_uri(vault, path), "doc"


# ── The label of a document ──────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_document_is_named_by_its_title_and_described(monkeypatch):
    _documents(monkeypatch, _row(A, "Alpha spec", "spec", ["x", "y"]))

    labels = await _labels(_CatalogConn(), _doc(A))

    assert labels == {
        doc_uri(VAULT, A): {
            "name": "Alpha spec",
            "title": "Alpha spec",
            "doc_type": "spec",
            "tags": ["x", "y"],
            "path": A,
        },
    }


@pytest.mark.asyncio
async def test_a_document_whose_title_is_empty_brings_no_name(monkeypatch):
    """The name stays the caller's fallback, exactly as before the label fields."""
    _documents(monkeypatch, _row(B, ""))

    label = (await _labels(_CatalogConn(), _doc(B)))[doc_uri(VAULT, B)]

    assert label == {"doc_type": "note", "tags": [], "path": B}


@pytest.mark.asyncio
async def test_a_document_the_vault_does_not_hold_is_named_by_its_path_only(monkeypatch):
    _documents(monkeypatch)

    labels = await _labels(_CatalogConn(), _doc(A))

    assert labels == {doc_uri(VAULT, A): {"name": A, "path": A}}


@pytest.mark.asyncio
async def test_a_uri_from_another_vault_is_ignored_not_echoed(monkeypatch):
    documents = _documents(monkeypatch, _row(A, "Alpha spec"))

    labels = await _labels(_CatalogConn(), _doc(A, vault=OTHER), _doc(A))

    assert set(labels) == {doc_uri(VAULT, A)}
    assert [call["paths"] for call in documents.calls] == [[A]]


@pytest.mark.asyncio
async def test_every_spelling_of_a_document_gets_its_label(monkeypatch):
    """An edge may name a document in the legacy or the canonical URI form; both
    spellings are one identifier and one lookup."""
    documents = _documents(monkeypatch, _row(A, "Alpha spec"))
    legacy_spelling = f"akb://{VAULT}/doc/{A}"

    labels = await _labels(_CatalogConn(), (legacy_spelling, "doc"), _doc(A))

    assert labels[legacy_spelling]["name"] == labels[doc_uri(VAULT, A)]["name"] == "Alpha spec"
    assert [call["paths"] for call in documents.calls] == [[A]]


@pytest.mark.asyncio
async def test_tables_and_files_keep_their_name_and_repeat_it_as_title(monkeypatch):
    _documents(monkeypatch)
    file_id = str(uuid.uuid4())
    conn = _CatalogConn(
        tables=[
            {"name": "metrics", "description": "Key metrics"},
            {"name": "plain", "description": None},
        ],
        files=[{"id": file_id, "name": "diagram.png"}],
    )

    labels = await _labels(
        conn,
        (table_uri(VAULT, "metrics"), "table"),
        (table_uri(VAULT, "plain"), "table"),
        (table_uri(VAULT, "ghost"), "table"),
        (file_uri(VAULT, file_id), "file"),
        (file_uri(VAULT, "no-such-file"), "file"),
    )

    assert labels[table_uri(VAULT, "metrics")] == {"name": "Key metrics", "title": "Key metrics"}
    assert labels[table_uri(VAULT, "plain")] == {"name": "plain", "title": "plain"}
    assert labels[file_uri(VAULT, file_id)] == {"name": "diagram.png", "title": "diagram.png"}
    # Unresolved: the identifier, and nothing that claims it was found.
    assert labels[table_uri(VAULT, "ghost")] == {"name": "ghost"}
    assert labels[file_uri(VAULT, "no-such-file")] == {"name": "no-such-file"}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (["a", " ", "b"], ["a", "b"]),
        ("solo", ["solo"]),
        (["a", 2, 3.5], ["a", "2", "3.5"]),
        ([["nested"], {"k": 1}, None], []),
        (None, []),
        (7, []),
    ],
)
def test_tags_are_a_list_of_non_blank_strings(raw, expected):
    assert kg_service._tag_list(raw) == expected


# ── The query budget ─────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [1, 7, 200])
async def test_labels_cost_one_lookup_per_resource_type_however_many_nodes(monkeypatch, count):
    """The reason the label is batched: a 200-node graph is not 200 lookups."""
    paths = [f"bulk/doc-{i}.md" for i in range(count)]
    names = [f"t{i}" for i in range(count)]
    file_ids = [str(uuid.uuid4()) for _ in range(count)]
    documents = _documents(monkeypatch, *[_row(p, f"Title {p}", updated_at=T1) for p in paths])
    conn = _CatalogConn(
        tables=[{"name": n, "description": None, "updated_at": T2} for n in names],
        files=[{"id": fid, "name": fid, "updated_at": T2} for fid in file_ids],
    )

    labels = await _labels(
        conn,
        *[_doc(p) for p in paths],
        *[(table_uri(VAULT, n), "table") for n in names],
        *[(file_uri(VAULT, fid), "file") for fid in file_ids],
    )

    assert len(labels) == 3 * count
    # One document lookup for every path, archived documents included, with the
    # label fields; one statement each for tables and files.
    assert documents.calls == [{
        "vault_id": VAULT_ID, "paths": paths, "excluded_paths": None, "limit": None,
        "include_archived": True, "label_fields": True,
    }]
    assert len(conn.queries) == 2, conn.queries
    # The times came out of those same statements.
    assert {labels[doc_uri(VAULT, p)]["updated_at"] for p in paths} == {T1_STAMP}
    assert {labels[table_uri(VAULT, n)]["updated_at"] for n in names} == {T2_STAMP}
    assert {labels[file_uri(VAULT, fid)]["updated_at"] for fid in file_ids} == {T2_STAMP}


@pytest.mark.asyncio
async def test_nothing_to_resolve_asks_nothing(monkeypatch):
    documents = _documents(monkeypatch)
    conn = _CatalogConn()

    assert await _labels(conn) == {}
    assert documents.calls == [] and conn.queries == []


# ── The label fields `_graph_document_rows` reads on each authority ──────


class _LegacyConn:
    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows
        self.queries: list[tuple[str, tuple]] = []

    async def fetch(self, query: str, *args):
        self.queries.append((query, args))
        return self.rows


@pytest.mark.asyncio
async def test_the_legacy_catalog_gives_the_label_fields_only_when_asked(monkeypatch):
    _authority(monkeypatch, native=False)
    plain = _LegacyConn([{"path": A, "title": "Alpha"}])
    labelled = _LegacyConn([_row(A, "Alpha", "spec", ["x"], T1)])

    rows = await kg_service._graph_document_rows(plain, VAULT_ID, paths=[A], include_archived=True)
    with_fields = await kg_service._graph_document_rows(
        labelled, VAULT_ID, paths=[A], include_archived=True, label_fields=True,
    )

    ((plain_query, plain_args),) = plain.queries
    ((query, args),) = labelled.queries
    assert plain_query.startswith("SELECT path, title FROM documents WHERE ")
    assert query.startswith("SELECT path, title, doc_type, tags, updated_at FROM documents WHERE ")
    assert plain_args == args == (VAULT_ID, [A])
    assert rows == [{"path": A, "title": "Alpha"}]
    assert with_fields == [_row(A, "Alpha", "spec", ["x"], T1)]


@dataclass(frozen=True)
class _Snapshot:
    """The fields of a live Head snapshot `_graph_document_rows` reads."""

    path: str
    text: str
    resource_id: uuid.UUID
    resource_updated_at: datetime


class _Transaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None


class _NativeConn:
    """The caller's connection on a Native installation: a read-only snapshot and
    the retained-row lookup for Heads whose frontmatter is incomplete."""

    def __init__(self, retained: list[dict] = ()) -> None:
        self.retained = {row["id"]: row for row in retained}
        self.queries: list[str] = []
        self.transactions: list[dict] = []

    def transaction(self, **kwargs):
        self.transactions.append(kwargs)
        return _Transaction()

    async def fetch(self, query: str, *args):
        self.queries.append(query)
        assert "FROM documents" in query and "id = ANY" in query, query
        _vault_id, ids = args
        return [self.retained[i] for i in ids if i in self.retained]


def _heads(monkeypatch, conn: _NativeConn, *snapshots: _Snapshot) -> list[dict]:
    """Serve ``snapshots`` as the one page of live Heads; record each listing."""
    _authority(monkeypatch, native=True)
    _use_connection(monkeypatch, conn)
    listings: list[dict] = []

    async def _list(_self, **kwargs):
        listings.append(kwargs)
        return list(snapshots) if len(listings) == 1 else []

    monkeypatch.setattr(NativeRevisionService, "list_live_head_snapshots", _list)
    return listings


def _head(path: str, *, at: datetime = T1, body: str = "body", **frontmatter) -> _Snapshot:
    return _Snapshot(path, _compose_markdown(frontmatter, body), uuid.uuid4(), at)


@pytest.mark.asyncio
async def test_a_native_head_gives_its_frontmatter_fields_and_the_resource_time(monkeypatch):
    """The time is the resource's, never one the body states for itself."""
    conn = _NativeConn()
    head = _head(
        A, at=T1, title="Alpha design", type="spec", tags=["graph"], status="active",
        created_at="1998-01-01T00:00:00Z", updated_at="1999-01-01T00:00:00Z",
    )
    listings = _heads(monkeypatch, conn, head)

    rows = await kg_service._graph_document_rows(
        conn, VAULT_ID, paths=[A], include_archived=True, label_fields=True,
    )

    assert rows == [_row(A, "Alpha design", "spec", ["graph"], T1)]
    assert [(listing["paths"], listing["conn"]) for listing in listings] == [([A], conn)]
    assert conn.transactions == [{"isolation": "repeatable_read", "readonly": True}]
    assert conn.queries == []  # a complete frontmatter needs no retained row


@pytest.mark.asyncio
async def test_without_label_fields_a_native_row_keeps_its_shape(monkeypatch):
    conn = _NativeConn()
    _heads(monkeypatch, conn, _head(A, title="Alpha design", type="spec", tags=["graph"]))

    rows = await kg_service._graph_document_rows(conn, VAULT_ID, paths=[A], include_archived=True)

    assert rows == [{"path": A, "title": "Alpha design"}]


@pytest.mark.asyncio
async def test_a_retained_row_fills_only_what_the_head_leaves_out_and_never_dates_it(monkeypatch):
    """A document migrated at cutover keeps its catalog row; its preserved body may
    not state the metadata the catalog served. The Head states first, the row fills."""
    untitled = _head(A, at=T2, type="decision")
    stated = _head(B, at=T2, title="Fresh title", tags=["new"])
    conn = _NativeConn(retained=[
        {"id": untitled.resource_id, "title": "Catalog title", "doc_type": "note", "tags": ["old"],
         "updated_at": T1},
        {"id": stated.resource_id, "title": "Stale title", "doc_type": "spec", "tags": ["old"],
         "updated_at": T1},
    ])
    _heads(monkeypatch, conn, untitled, stated)

    rows = await kg_service._graph_document_rows(
        conn, VAULT_ID, paths=[A, B], include_archived=True, label_fields=True,
    )

    assert rows == [
        # The body states the type, so the row does not override it; the row
        # supplies the title and tags the body leaves out.
        _row(A, "Catalog title", "decision", ["old"], T2),
        # The body wins over a stale row; the row fills only the type.
        _row(B, "Fresh title", "spec", ["new"], T2),
    ]
    assert len(conn.queries) == 1  # one retained-row lookup for the page


@pytest.mark.asyncio
async def test_a_native_head_without_a_title_is_named_by_its_file_name(monkeypatch):
    """As the Native document API names it."""
    conn = _NativeConn()
    _heads(monkeypatch, conn, _Snapshot(B, "# just a heading\n\nand prose\n", uuid.uuid4(), T1))

    rows = await kg_service._graph_document_rows(
        conn, VAULT_ID, paths=[B], include_archived=True, label_fields=True,
    )
    label = kg_service._doc_label(rows[0])

    assert label == {"name": "b.md", "title": "b.md", "doc_type": "note", "tags": [], "path": B,
                     "updated_at": T1_STAMP}


# ── When the resource last changed ───────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        # UTC to the second, and truncated, never rounded up past the change.
        (T1, T1_STAMP),
        (datetime(2026, 10, 20, 13, 8, 25, 999999, tzinfo=UTC), T1_STAMP),
        (datetime(2026, 10, 20, 13, 8, 25, tzinfo=UTC), T1_STAMP),
        # Another offset is converted, not printed as it came.
        (datetime(2026, 10, 20, 22, 8, 25, 1, tzinfo=timezone(timedelta(hours=9))), T1_STAMP),
        (datetime(2026, 10, 20, 8, 8, 25, tzinfo=timezone(timedelta(hours=-5))), T1_STAMP),
        # A naive value is UTC, whatever the host zone is.
        (datetime(2026, 10, 20, 13, 8, 25, 5), T1_STAMP),
        # No time to give: unknown stays unknown instead of becoming a string.
        (None, None),
        (T1_STAMP, None),
        (1_760_965_705, None),
        # PostgreSQL's `infinity` / `-infinity` come through as the ends of the range
        # and name no moment.
        (datetime.max, None),
        (datetime.min, None),
        (datetime.max.replace(tzinfo=UTC), None),
        (datetime.min.replace(tzinfo=UTC), None),
        # A value whose offset pushes it out of range does not convert; that is
        # "unknown", not an error.
        (datetime(9999, 12, 31, 23, 0, 0, tzinfo=timezone(timedelta(hours=-5))), None),
        (datetime(1, 1, 1, 1, 0, 0, tzinfo=timezone(timedelta(hours=5))), None),
    ],
)
def test_a_time_is_served_as_utc_to_the_second_or_not_at_all(value, expected):
    assert kg_service._utc_stamp(value) == expected


@pytest.mark.asyncio
async def test_a_document_carries_the_time_its_row_gives(monkeypatch):
    _documents(monkeypatch, _row(A, "Alpha spec", "spec", ["x"], updated_at=T1))

    labels = await _labels(_CatalogConn(), _doc(A))

    assert labels == {
        doc_uri(VAULT, A): {
            "name": "Alpha spec",
            "title": "Alpha spec",
            "doc_type": "spec",
            "tags": ["x"],
            "path": A,
            "updated_at": T1_STAMP,
        },
    }


@pytest.mark.asyncio
async def test_tables_and_files_are_dated_by_their_own_rows(monkeypatch):
    _documents(monkeypatch)
    file_id = str(uuid.uuid4())
    conn = _CatalogConn(
        tables=[
            {"name": "metrics", "description": "Key metrics", "updated_at": T1},
            {"name": "plain", "description": None, "updated_at": T2},
        ],
        files=[{"id": file_id, "name": "diagram.png", "updated_at": T2}],
    )

    labels = await _labels(
        conn,
        (table_uri(VAULT, "metrics"), "table"),
        (table_uri(VAULT, "plain"), "table"),
        (file_uri(VAULT, file_id), "file"),
    )

    assert labels[table_uri(VAULT, "metrics")] == {
        "name": "Key metrics", "title": "Key metrics", "updated_at": T1_STAMP,
    }
    assert labels[table_uri(VAULT, "plain")]["updated_at"] == T2_STAMP
    assert labels[file_uri(VAULT, file_id)] == {
        "name": "diagram.png", "title": "diagram.png", "updated_at": T2_STAMP,
    }


@pytest.mark.asyncio
async def test_a_resource_with_no_time_states_none(monkeypatch):
    """Absent, never null and never a made-up date: the row is the only source."""
    _documents(monkeypatch, _row(A, "Alpha", updated_at=None))
    file_id = str(uuid.uuid4())
    conn = _CatalogConn(
        tables=[{"name": "metrics", "description": None, "updated_at": None}],
        files=[{"id": file_id, "name": "diagram.png"}],  # no `updated_at` key at all reads like a null
    )

    labels = await _labels(
        conn, _doc(A), (table_uri(VAULT, "metrics"), "table"), (file_uri(VAULT, file_id), "file"),
    )

    assert len(labels) == 3
    assert all("updated_at" not in label for label in labels.values()), labels


@pytest.mark.asyncio
async def test_a_resource_the_vault_does_not_hold_states_no_time(monkeypatch):
    _documents(monkeypatch, _row(B, "Other", updated_at=T1))

    labels = await _labels(
        _CatalogConn(), _doc(A), (table_uri(VAULT, "ghost"), "table"), (file_uri(VAULT, "no-such-file"), "file"),
    )

    assert labels == {
        doc_uri(VAULT, A): {"name": A, "path": A},
        table_uri(VAULT, "ghost"): {"name": "ghost"},
        file_uri(VAULT, "no-such-file"): {"name": "no-such-file"},
    }


# ── The label reaches every projection ───────────────────────────────────


class _GraphConn(_CatalogConn):
    """Edges for the projections, plus the table and file catalogs."""

    def __init__(self, *, edges=(), **kwargs) -> None:
        super().__init__(**kwargs)
        self.edges = list(edges)

    async def fetchrow(self, query: str, *_args):
        return {"edges_total": len(self.edges), "nodes_total": len({u for e in self.edges for u in e[:2]})}

    async def fetch(self, query: str, *args):
        if "FROM edges" in query or "FROM scoped_edges" in query:
            return self._edge_rows(query, args)
        return await super().fetch(query, *args)

    def _edge_rows(self, query: str, args):
        if "count(*) AS degree" in query:
            degree: dict[str, int] = {}
            for source, target, *_ in self.edges:
                degree[source] = degree.get(source, 0) + 1
                degree[target] = degree.get(target, 0) + 1
            floor = args[2] if "HAVING" in query else 0  # the hub query's `degree >= $3`
            return [
                {"uri": u, "rtype": "doc", "degree": d}
                for u, d in sorted(degree.items()) if d >= floor
            ]
        if "UNION" in query:  # the connected set
            return [{"uri": u} for e in self.edges for u in e[:2]]
        if "relation_type, kind" in query and "ANY($3" in query:  # the overview's induced edges
            return [self._row(e) for e in self.edges]
        if "source_uri = ANY" in query or "e.source_uri = $1" in query:
            seeds = args[0] if isinstance(args[0], list) else [args[0]]
            return [self._row(e) for e in self.edges if e[0] in seeds]
        seeds = args[0] if isinstance(args[0], list) else [args[0]]
        return [self._row(e) for e in self.edges if e[1] in seeds]

    @staticmethod
    def _row(edge) -> dict:
        source, target, relation = edge
        return {
            "source_uri": source, "target_uri": target, "target_type": "doc", "source_type": "doc",
            "relation_type": relation, "kind": "explicit", "stored_edge_type": None,
        }


@pytest.mark.asyncio
async def test_a_relation_row_names_the_other_end_and_carries_its_time(monkeypatch):
    documents = _documents(monkeypatch, _row(B, "Beta notes", "note", ["n"], updated_at=T1))
    _use_connection(monkeypatch, _GraphConn(edges=[(doc_uri(VAULT, A), doc_uri(VAULT, B), "references")]))

    (outgoing,) = await kg_service.get_resource_relations(VAULT, doc_uri(VAULT, A), vault_id=VAULT_ID)
    # Seen from the other end, the row describes A, which this vault does not hold.
    (incoming,) = await kg_service.get_resource_relations(VAULT, doc_uri(VAULT, B), vault_id=VAULT_ID)

    assert outgoing == {
        "direction": "outgoing", "relation": "references", "uri": doc_uri(VAULT, B),
        "resource_type": "doc", "kind": "explicit", "edge_type": "strong",
        "name": "Beta notes", "title": "Beta notes", "doc_type": "note", "tags": ["n"], "path": B,
        "updated_at": T1_STAMP,
    }
    assert (incoming["uri"], incoming["name"], incoming["path"]) == (doc_uri(VAULT, A), A, A)
    assert "updated_at" not in incoming and "title" not in incoming
    assert len(documents.calls) == 2  # one batch per call, never one per row


@pytest.mark.asyncio
async def test_neighbourhood_and_overview_nodes_carry_the_label_and_their_own_times(monkeypatch):
    ghost = doc_uri(VAULT, "gone/ghost.md")
    _documents(
        monkeypatch, _row(A, "Alpha", "spec", ["a"], updated_at=T2), _row(B, "Beta", updated_at=T1),
    )
    _use_connection(monkeypatch, _GraphConn(edges=[
        (doc_uri(VAULT, A), doc_uri(VAULT, B), "references"),
        (doc_uri(VAULT, A), ghost, "references"),
    ]))

    graph = await kg_service.get_graph(VAULT, doc_uri(VAULT, A), hops=1, vault_id=VAULT_ID)
    overview = await kg_service.get_overview(VAULT, vault_id=VAULT_ID, include_orphans=False)

    for nodes in (graph["nodes"], overview["nodes"]):
        by_uri = {n["uri"]: n for n in nodes}
        alpha = by_uri[doc_uri(VAULT, A)]
        assert {k: alpha[k] for k in ("name", "title", "doc_type", "tags", "path", "updated_at")} == {
            "name": "Alpha", "title": "Alpha", "doc_type": "spec", "tags": ["a"], "path": A,
            "updated_at": T2_STAMP,
        }
        assert (by_uri[doc_uri(VAULT, B)]["name"], by_uri[doc_uri(VAULT, B)]["doc_type"]) == ("Beta", "note")
        assert by_uri[doc_uri(VAULT, B)]["updated_at"] == T1_STAMP
        # An edge whose document is gone is still drawn, named by its path, and
        # claims no time.
        assert (by_uri[ghost]["name"], by_uri[ghost]["path"]) == ("gone/ghost.md", "gone/ghost.md")
        assert "updated_at" not in by_uri[ghost]
    # Existing node fields are untouched.
    assert {n["uri"]: n["depth"] for n in graph["nodes"]} == {
        doc_uri(VAULT, A): 0, doc_uri(VAULT, B): 1, ghost: 1,
    }
    assert {n["degree"] for n in overview["nodes"]} == {1, 2}


@pytest.mark.asyncio
async def test_every_caller_keeps_its_fallback_name_for_an_untitled_document(monkeypatch):
    """A document whose title is empty brings no name: a node keeps its URI and a
    relation row states none, as they did before the label fields."""
    _documents(monkeypatch, _row(A, "Alpha"), _row(B, "", "note", ["n"]))
    _use_connection(monkeypatch, _GraphConn(edges=[(doc_uri(VAULT, A), doc_uri(VAULT, B), "references")]))

    graph = await kg_service.get_graph(VAULT, doc_uri(VAULT, A), hops=1, vault_id=VAULT_ID)
    overview = await kg_service.get_overview(VAULT, vault_id=VAULT_ID, include_orphans=False)
    (row,) = await kg_service.get_resource_relations(VAULT, doc_uri(VAULT, A), vault_id=VAULT_ID)

    for nodes in (graph["nodes"], overview["nodes"]):
        untitled = next(n for n in nodes if n["uri"] == doc_uri(VAULT, B))
        assert untitled["name"] == doc_uri(VAULT, B) and "title" not in untitled
        assert (untitled["doc_type"], untitled["tags"], untitled["path"]) == ("note", ["n"], B)
    assert "name" not in row and "title" not in row and row["path"] == B


@pytest.mark.asyncio
async def test_the_overview_resolves_all_its_nodes_in_one_batch(monkeypatch):
    hub = doc_uri(VAULT, "hub.md")
    spokes = [f"spokes/s-{i}.md" for i in range(60)]
    documents = _documents(
        monkeypatch, _row("hub.md", "Hub", updated_at=T2), *[_row(s, f"Spoke {s}", updated_at=T1) for s in spokes],
    )
    _use_connection(monkeypatch, _GraphConn(edges=[(hub, doc_uri(VAULT, s), "references") for s in spokes]))

    overview = await kg_service.get_overview(VAULT, vault_id=VAULT_ID, include_orphans=False)

    assert len(overview["nodes"]) == 61
    assert {n["name"] for n in overview["nodes"] if n["uri"] != hub} == {f"Spoke {s}" for s in spokes}
    assert {n["updated_at"] for n in overview["nodes"] if n["uri"] != hub} == {T1_STAMP}
    assert next(n for n in overview["nodes"] if n["uri"] == hub)["updated_at"] == T2_STAMP
    assert len(documents.calls) == 1


@pytest.mark.asyncio
async def test_health_hubs_carry_the_label_and_their_time(monkeypatch):
    hub = doc_uri(VAULT, A)
    spokes = [doc_uri(VAULT, f"s/{i}.md") for i in range(5)]
    _documents(monkeypatch, _row(A, "Alpha spec", "spec", ["x"], updated_at=T1))
    _use_connection(monkeypatch, _GraphConn(edges=[(hub, s, "references") for s in spokes]))

    health = await kg_service.get_health(VAULT, vault_id=VAULT_ID, hub_threshold=5)

    (top,) = health["hubs"]
    assert (top["uri"], top["name"], top["degree"], top["updated_at"]) == (hub, "Alpha spec", 5, T1_STAMP)
    assert (top["title"], top["doc_type"], top["tags"], top["path"]) == ("Alpha spec", "spec", ["x"], A)


@pytest.mark.asyncio
async def test_orphan_nodes_are_labelled_and_dated_like_connected_ones(monkeypatch):
    documents = _documents(
        monkeypatch,
        _row(A, "Alpha spec", "spec", ["x"], updated_at=T1),
        _row(B, "", None, None, updated_at=None),
        _row(C, "Linked elsewhere"),
    )

    class _OrphanConn:
        def __init__(self) -> None:
            self.queries: list[str] = []

        async def fetch(self, query: str, *_args):
            self.queries.append(query)
            if "FROM vault_tables" in query:
                return [{"name": "metrics", "description": "Key metrics", "updated_at": T2, "coll": None}]
            return [{"id": "f1", "name": "diagram.png", "updated_at": T2, "coll": None}]

    conn = _OrphanConn()
    nodes, truncated = await kg_service._fetch_orphan_nodes(
        conn, VAULT, VAULT_ID, doc_paths={C}, table_names=set(), file_ids=set(), limit=10,
    )

    by_uri = {n["uri"]: n for n in nodes}
    assert truncated is False
    assert by_uri[doc_uri(VAULT, A)] == {
        "uri": doc_uri(VAULT, A), "resource_type": "doc", "degree": 0, "name": "Alpha spec",
        "title": "Alpha spec", "doc_type": "spec", "tags": ["x"], "path": A, "updated_at": T1_STAMP,
    }
    untitled = by_uri[doc_uri(VAULT, B)]
    assert untitled["name"] == doc_uri(VAULT, B) and "title" not in untitled  # the URI, as before
    assert (untitled["doc_type"], untitled["tags"], "updated_at" in untitled) == ("note", [], False)
    assert doc_uri(VAULT, C) not in by_uri  # a connected document is not an orphan
    assert by_uri[table_uri(VAULT, "metrics")] == {
        "uri": table_uri(VAULT, "metrics"), "resource_type": "table", "degree": 0,
        "name": "Key metrics", "title": "Key metrics", "updated_at": T2_STAMP,
    }
    assert by_uri[file_uri(VAULT, "f1")]["updated_at"] == T2_STAMP
    # The documents come from the shared lookup with the label fields; tables
    # and files from one statement each: no lookup per orphan.
    assert documents.calls == [{
        "vault_id": VAULT_ID, "paths": None, "excluded_paths": [C], "limit": 10,
        "include_archived": False, "label_fields": True,
    }]
    assert len(conn.queries) == 2
