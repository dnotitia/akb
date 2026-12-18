"""A document row of a Native listing says how large the document's body is.

An agent that lists a vault picks between reading a document whole and reading
one section of it. Without a size on the row it finds out only by reading.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.services.document_service import _parse_markdown
from app.services.native_document_service import NativeDocumentService

_VAULT_ID = uuid.UUID("00000000-0000-0000-0000-0000000000aa")


def _snapshot(path: str, text: str) -> SimpleNamespace:
    return SimpleNamespace(
        resource_id=uuid.uuid4(),
        revision_id="rev-1",
        path=path,
        text=text,
        resource_updated_at=datetime(2026, 1, 2, tzinfo=UTC),
    )


def _document(title: str, body: str) -> str:
    return (
        "---\n"
        f"title: {title}\n"
        "type: note\n"
        "status: active\n"
        "tags: []\n"
        "---\n"
        f"{body}"
    )


async def _rows(monkeypatch, snapshots, **kwargs):
    service = NativeDocumentService(pool=object())
    native = SimpleNamespace(list_live_head_snapshots=AsyncMock(return_value=snapshots))
    monkeypatch.setattr(service, "_native", AsyncMock(return_value=native))
    monkeypatch.setattr(service, "_legacy_projection_rows", AsyncMock(return_value={}))
    return await service._browse_native_documents(
        "v", _VAULT_ID, prefix="", max_depth=-1,
        include_hashes=kwargs.get("include_hashes", False), include_archived=False,
    )


async def test_the_row_gives_the_utf8_size_of_the_body(monkeypatch):
    korean = _document("가나다", "# 제목\n\n한글 본문입니다.\n")
    ascii_only = _document("abc", "# Title\n\nplain body\n")

    rows = await _rows(monkeypatch, [_snapshot("notes/ko.md", korean), _snapshot("notes/en.md", ascii_only)])

    by_path = {row.path: row for row in rows}
    for path, text in (("notes/ko.md", korean), ("notes/en.md", ascii_only)):
        _, body = _parse_markdown(text)
        assert by_path[path].size_bytes == len(body.encode("utf-8"))
    # Bytes, not characters: the Korean body is longer in UTF-8 than in code points.
    _, korean_body = _parse_markdown(korean)
    assert by_path["notes/ko.md"].size_bytes > len(korean_body)


async def test_the_size_is_of_the_body_not_of_the_stored_payload(monkeypatch):
    """Frontmatter is metadata the row already carries; it is not part of what
    a reader gets as the document's content, so it is not counted."""
    text = _document("t", "body\n")
    _, body = _parse_markdown(text)

    rows = await _rows(monkeypatch, [_snapshot("a.md", text)])

    assert body == "body"
    assert rows[0].size_bytes == len(body.encode("utf-8")) == 4
    assert rows[0].size_bytes < len(text.encode("utf-8"))


async def test_the_size_does_not_depend_on_asking_for_hashes(monkeypatch):
    text = _document("t", "body\n")

    without = await _rows(monkeypatch, [_snapshot("a.md", text)], include_hashes=False)
    with_hashes = await _rows(monkeypatch, [_snapshot("a.md", text)], include_hashes=True)

    assert without[0].size_bytes == with_hashes[0].size_bytes == 4
    assert without[0].content_hash is None
    assert with_hashes[0].content_hash


async def test_an_empty_body_is_zero_not_missing(monkeypatch):
    rows = await _rows(monkeypatch, [_snapshot("a.md", _document("t", ""))])

    assert rows[0].size_bytes == 0
