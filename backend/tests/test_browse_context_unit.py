from app.models.document import BrowseContext, BrowseItem, BrowseResponse
from mcp_server.response_projection import browse_payload


def _response() -> BrowseResponse:
    return BrowseResponse(
        vault="reef-akb",
        path="research",
        context=BrowseContext(
            type="collection",
            uri="akb://reef-akb/coll/research",
            name="research",
            path="research",
            summary="Technical comparisons and AKB recommendations",
        ),
        items=[
            BrowseItem(
                name="designs",
                path="research/designs",
                type="collection",
                uri="akb://reef-akb/coll/research/designs",
                summary="Approved and proposed designs",
            ),
            BrowseItem(
                name="catalog.md",
                path="research/catalog.md",
                type="document",
                uri="akb://reef-akb/coll/research/doc/catalog.md",
                summary="A large resource summary",
            ),
            BrowseItem(
                name="evidence.pdf",
                path="research/evidence.pdf",
                type="file",
                uri="akb://reef-akb/coll/research/file/00000000-0000-0000-0000-000000000001",
                summary="Another large resource summary",
            ),
        ],
    )


def test_default_browse_keeps_collection_intent_but_drops_resource_summaries():
    payload = browse_payload(_response(), include_summary=False)

    assert payload["context"]["summary"] == "Technical comparisons and AKB recommendations"
    assert payload["items"][0]["summary"] == "Approved and proposed designs"
    assert "summary" not in payload["items"][1]
    assert "summary" not in payload["items"][2]


def test_include_summary_keeps_every_resource_summary():
    payload = browse_payload(_response(), include_summary=True)

    assert [item["summary"] for item in payload["items"]] == [
        "Approved and proposed designs",
        "A large resource summary",
        "Another large resource summary",
    ]


# ── Rows carry the fields of their own type ─────────────────────────
#
# `BrowseItem` is one model for collections, documents, tables and files. The
# MCP projection leaves out the fields of the other types and keeps a row's
# own fields even when they are null.

_ROW_FIELDS = {
    "collection": {"name", "path", "type", "uri", "summary", "last_updated", "doc_count"},
    "document": {
        "name", "path", "type", "uri", "summary", "last_updated",
        "doc_type", "status", "tags", "size_bytes",
        "current_commit", "content_hash", "hash_algorithm",
    },
    "table": {
        "name", "path", "type", "uri", "summary", "last_updated",
        "collection", "row_count", "columns", "sql_name",
    },
    "file": {
        "name", "path", "type", "uri", "summary", "last_updated",
        "collection", "mime_type", "size_bytes",
        "content_hash", "hash_algorithm", "etag", "storage_version", "version",
    },
}


def _rows() -> BrowseResponse:
    return BrowseResponse(
        vault="v",
        path="",
        items=[
            BrowseItem(name="notes", path="notes", type="collection", uri="akb://v/coll/notes", doc_count=2),
            BrowseItem(
                name="a.md", path="notes/a.md", type="document", uri="akb://v/coll/notes/doc/a.md",
                doc_type="note", status="active", tags=["x"], size_bytes=1200,
            ),
            BrowseItem(
                name="records", path="records", type="table", uri="akb://v/table/records",
                columns=[{"name": "label", "type": "text"}], sql_name="records",
            ),
            BrowseItem(
                name="evidence.pdf", path="evidence.pdf", type="file",
                uri="akb://v/file/00000000-0000-0000-0000-000000000001",
                mime_type="application/pdf", size_bytes=4096,
            ),
        ],
    )


def test_each_row_carries_exactly_the_fields_of_its_type():
    payload = browse_payload(_rows(), include_summary=True)

    for row in payload["items"]:
        assert set(row) == _ROW_FIELDS[row["type"]], row["type"]


def test_the_row_fields_cover_the_whole_model():
    """A field added to `BrowseItem` must be given to a row type on purpose.

    Otherwise the projection would drop it from every row without anyone
    having decided that.
    """
    assert set().union(*_ROW_FIELDS.values()) == set(BrowseItem.model_fields)


def test_a_field_of_the_rows_own_type_stays_when_it_is_null():
    """`null` keeps meaning "applies, but empty", so its key is still there."""
    by_type = {row["type"]: row for row in browse_payload(_rows(), include_summary=True)["items"]}

    # A document listed without `include_hashes`, with no summary.
    assert by_type["document"]["content_hash"] is None
    assert by_type["document"]["current_commit"] is None
    assert by_type["document"]["summary"] is None
    # A table and a file at the vault root.
    assert by_type["table"]["collection"] is None
    assert by_type["table"]["row_count"] is None
    assert by_type["file"]["collection"] is None
    assert by_type["file"]["etag"] is None
    # A collection whose count the listing did not take.
    assert by_type["collection"]["last_updated"] is None


def test_a_row_does_not_carry_another_types_fields():
    by_type = {row["type"]: row for row in browse_payload(_rows(), include_summary=True)["items"]}

    for absent in ("row_count", "columns", "sql_name", "mime_type", "etag", "doc_count", "collection"):
        assert absent not in by_type["document"]
    for absent in ("doc_type", "status", "tags", "size_bytes", "content_hash", "columns"):
        assert absent not in by_type["collection"]
    for absent in ("doc_type", "status", "tags", "mime_type", "content_hash"):
        assert absent not in by_type["table"]
    for absent in ("doc_type", "status", "tags", "row_count", "columns", "current_commit"):
        assert absent not in by_type["file"]


def test_what_a_program_reads_from_each_row_type_is_still_there():
    """Clients that list a vault in code read these keys per row type.

    Sync and maintenance clients pick rows by `type`, then read a document's
    status, tags, title and hash; a file's name, collection, MIME type and
    hash; a table's columns and location. Losing one of these would break
    them, whatever else the projection leaves out.
    """
    by_type = {row["type"]: row for row in browse_payload(_rows(), include_summary=False)["items"]}

    for key in ("type", "uri", "name", "path", "status", "tags", "last_updated", "content_hash"):
        assert key in by_type["document"]
    for key in ("type", "uri", "name", "collection", "mime_type", "content_hash", "hash_algorithm"):
        assert key in by_type["file"]
    for key in ("type", "uri", "name", "collection", "columns"):
        assert key in by_type["table"]
    for key in ("type", "uri", "name", "path"):
        assert key in by_type["collection"]


def test_a_row_of_an_unknown_type_is_returned_whole():
    response = BrowseResponse(
        vault="v", path="",
        items=[BrowseItem(name="x", path="x", type="widget", row_count=3, mime_type="a/b")],
    )

    row = browse_payload(response, include_summary=True)["items"][0]

    assert set(row) == set(BrowseItem.model_fields)


def test_the_envelope_around_the_rows_is_unchanged():
    response = _rows()
    payload = browse_payload(response, include_summary=False)

    whole = response.model_dump()
    assert {k: v for k, v in payload.items() if k != "items"} == {
        k: v for k, v in whole.items() if k != "items"
    }
    assert [row["uri"] for row in payload["items"]] == [row["uri"] for row in whole["items"]]


def test_an_empty_listing_stays_empty():
    payload = browse_payload(BrowseResponse(vault="v", path="", items=[]), include_summary=False)

    assert payload["items"] == []
