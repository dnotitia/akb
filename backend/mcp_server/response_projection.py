"""Pure response-shaping helpers for MCP tool envelopes."""

from __future__ import annotations

from app.models.document import BrowseResponse

# `BrowseItem` is one model for four kinds of row, so every row carried the
# fields of the other three as nulls: a document row listed `row_count`,
# `columns`, `mime_type`, `etag` and so on. On a listing of a few hundred
# documents those nulls were over a quarter of the response an agent reads.
#
# The MCP projection keeps, for each row type, the fields that type can have.
# A field of another type is left out. A field that belongs to the row's type
# stays even when it has no value, so `null` still means "applies, but empty"
# (a document's `content_hash` without `include_hashes`, a table at the vault
# root with no `collection`) and a client may rely on the key being there.
# REST keeps the whole model; this is a projection of it, not a second model.
_EVERY_ROW = ("name", "path", "type", "uri", "summary", "last_updated")
_BROWSE_ROW_FIELDS: dict[str, frozenset[str]] = {
    "collection": frozenset((*_EVERY_ROW, "doc_count")),
    "document": frozenset((
        *_EVERY_ROW, "doc_type", "status", "tags", "size_bytes",
        "current_commit", "content_hash", "hash_algorithm",
    )),
    "table": frozenset((
        *_EVERY_ROW, "collection", "row_count", "columns", "sql_name",
    )),
    "file": frozenset((
        *_EVERY_ROW, "collection", "mime_type", "size_bytes",
        "content_hash", "hash_algorithm", "etag", "storage_version", "version",
    )),
}


def _row_of_its_type(item: dict) -> dict:
    """The row with only the fields its type can have.

    A row of a type this table does not know is returned whole: dropping
    fields from something unrecognised could hide the very field a newer
    server added for it.
    """
    row_type = item.get("type")
    fields = _BROWSE_ROW_FIELDS.get(row_type) if isinstance(row_type, str) else None
    if fields is None:
        return item
    return {key: value for key, value in item.items() if key in fields}


def browse_payload(result: BrowseResponse, *, include_summary: bool) -> dict:
    """Keep navigation context while bounding large resource summaries.

    Collection summaries are small, first-class navigation context and stay
    visible by default. Document, table, and file summaries retain the
    historical opt-in behavior to avoid inflating large browse responses.
    Each row carries the fields of its own type only.
    """
    payload = result.model_dump()
    items = payload.get("items")
    if items:
        items = [_row_of_its_type(item) for item in items]
        payload["items"] = items
        if not include_summary:
            for item in items:
                if item.get("type") != "collection":
                    item.pop("summary", None)
    return payload
