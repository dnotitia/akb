"""Detailed MCP product regressions through the official Python SDK."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from mcp import Client

from .helpers import Actor
from .mcp_client import (
    SecondaryMcpSession,
    call_json,
    create_vault,
    mcp_actor as mcp_actor,
    mcp_client as mcp_client,
    secondary_mcp_client as secondary_mcp_client,
)
from .search_fixtures import drain_search_index as drain_search_index

pytestmark = pytest.mark.live_services

# `updated_at` on a graph node or a relation row: UTC to the second.
_UTC_STAMP = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z"


def _relation_count(result: dict[str, Any]) -> int:
    return len(result.get("outgoing", [])) + len(result.get("relations", []))


async def test_whole_body_update_requires_original_read_predicates(
    mcp_client: Client,
) -> None:
    vault = await create_vault(mcp_client, "write-predicates")
    for body in ({}, {"content": None}, {"content": False}, {"content": 1}, {"content": []}, {"content": {}}):
        rejected = await call_json(mcp_client, "akb_put", {
            "vault": vault, "title": "Rejected input", **body,
        }, expect_error=True)
        assert rejected["code"] == "invalid_argument"
        assert rejected["details"]["field"] == "/content"
    original = await call_json(mcp_client, "akb_put", {
        "vault": vault, "collection": "notes", "title": "Predicate contract", "content": "body A",
    })
    uri = original["uri"]
    for content in (False, 1, [], {}):
        rejected = await call_json(mcp_client, "akb_update", {
            "uri": uri, "content": content, "expected_commit": original["current_commit"],
        }, expect_error=True)
        assert rejected["code"] == "invalid_argument"
        assert rejected["details"]["field"] == "/content"
    await call_json(mcp_client, "akb_update", {
        "uri": uri, "title": "Metadata without body", "tags": [], "domain": "", "summary": "",
    })
    unchanged_body = await call_json(mcp_client, "akb_get", {"uri": uri})
    assert unchanged_body["content"] == "body A"
    assert unchanged_body["title"] == "Metadata without body"
    for content in ("stale body", ""):
        rejected = await call_json(mcp_client, "akb_update", {
            "uri": uri, "content": content,
        }, expect_error=True)
        assert rejected["code"] == "invalid_argument"
    for token in ("", " ", "a" * 40 + "\x00"):
        rejected = await call_json(mcp_client, "akb_update", {
            "uri": uri, "content": "private rejected body", "expected_commit": token,
        }, expect_error=True)
        assert rejected["code"] == "invalid_argument"
        assert "private rejected body" not in str(rejected)

    await call_json(mcp_client, "akb_update", {
        "uri": uri, "content": None, "summary": "metadata only",
    })
    changed = await call_json(mcp_client, "akb_update", {
        "uri": uri, "content": "body B", "expected_content_hash": original["content_hash"],
    })
    for conditions in (
        {"expected_commit": original["current_commit"], "expected_content_hash": changed["content_hash"]},
        {"expected_commit": changed["current_commit"], "expected_content_hash": original["content_hash"]},
    ):
        conflict = await call_json(mcp_client, "akb_update", {
            "uri": uri, "content": "must not publish", **conditions,
        }, expect_error=True)
        assert conflict["code"] == "conflict"
    await call_json(mcp_client, "akb_update", {
        "uri": uri, "content": "", "expected_commit": changed["current_commit"],
        "expected_content_hash": changed["content_hash"],
    })
    current = await call_json(mcp_client, "akb_get", {"uri": uri})
    assert current["content"] == "" and current["summary"] == "metadata only"


async def test_exact_text_edit_contract_and_permissions(
    mcp_client: Client,
    secondary_mcp_client: SecondaryMcpSession,
) -> None:
    """Preserve exact-text edit semantics, errors, history, and writer ACL."""

    catalog = await mcp_client.list_tools(cache_mode="bypass")
    tool_names = {tool.name for tool in catalog.tools}
    assert "akb_edit" in tool_names
    assert "akb_patch" not in tool_names
    edit_tool = next(tool for tool in catalog.tools if tool.name == "akb_edit")
    assert "old_string" in edit_tool.input_schema.get("required", [])

    vault = await create_vault(mcp_client, "edit-detail")
    document = await call_json(
        mcp_client,
        "akb_put",
        {
            "vault": vault,
            "collection": "edit-tests",
            "title": "Edit Target",
            "content": (
                "# Introduction\n\nThis is the original introduction paragraph.\n\n"
                "## Section A\n\nContent of section A is here.\n\n"
                "## Section B\n\nContent of section B is here.\n\n"
                "## Conclusion\n\nOriginal conclusion."
            ),
        },
    )
    document_uri = document["uri"]

    edited = await call_json(
        mcp_client,
        "akb_edit",
        {
            "uri": document_uri,
            "old_string": "Content of section A is here.",
            "new_string": "Content of section A has been updated.",
            "message": "Update section A",
        },
    )
    assert edited.get("commit_hash")
    assert edited.get("chunks_indexed", 0) > 0
    current = await call_json(mcp_client, "akb_get", {"uri": document_uri})
    assert "Content of section A has been updated." in current["content"]
    assert "Content of section A is here." not in current["content"]

    not_found = await call_json(
        mcp_client,
        "akb_edit",
        {
            "uri": document_uri,
            "old_string": "this string definitely does not exist in document xyz",
            "new_string": "replacement",
        },
        expect_error=True,
    )
    assert not_found.get("code") == "edit_failed"
    assert "not found" in str(not_found.get("error", "")).lower()
    assert "hint" in not_found

    duplicate = await call_json(
        mcp_client,
        "akb_put",
        {
            "vault": vault,
            "collection": "edit-tests",
            "title": "Duplicate Content",
            "content": "# Doc\n\nDUPLICATE LINE\nother stuff\nDUPLICATE LINE\nmore stuff\nDUPLICATE LINE",
        },
    )
    not_unique = await call_json(
        mcp_client,
        "akb_edit",
        {
            "uri": duplicate["uri"],
            "old_string": "DUPLICATE LINE",
            "new_string": "X",
        },
        expect_error=True,
    )
    assert not_unique.get("code") == "edit_failed"
    assert "appears 3 times" in str(not_unique.get("error", ""))

    replaced = await call_json(
        mcp_client,
        "akb_edit",
        {
            "uri": duplicate["uri"],
            "old_string": "DUPLICATE LINE",
            "new_string": "REPLACED",
            "replace_all": True,
        },
    )
    assert replaced.get("commit_hash")
    duplicate_body = await call_json(
        mcp_client,
        "akb_get",
        {"uri": duplicate["uri"]},
    )
    assert duplicate_body["content"].count("REPLACED") == 3
    assert "DUPLICATE LINE" not in duplicate_body["content"]

    empty_old = await call_json(
        mcp_client,
        "akb_edit",
        {"uri": document_uri, "old_string": "", "new_string": "anything"},
        expect_error=True,
    )
    assert empty_old.get("code") == "edit_failed"
    assert "empty" in str(empty_old.get("error", "")).lower()

    no_op = await call_json(
        mcp_client,
        "akb_edit",
        {
            "uri": document_uri,
            "old_string": "Original conclusion.",
            "new_string": "Original conclusion.",
        },
    )
    assert no_op.get("chunks_indexed") == 0

    deletion = await call_json(
        mcp_client,
        "akb_put",
        {
            "vault": vault,
            "collection": "edit-tests",
            "title": "Deletion Test",
            "content": "# Start\n\nkeep this\nDELETE_ME_LINE\nkeep that",
        },
    )
    deletion_edit = await call_json(
        mcp_client,
        "akb_edit",
        {
            "uri": deletion["uri"],
            "old_string": "DELETE_ME_LINE\n",
            "new_string": "",
        },
    )
    assert deletion_edit.get("commit_hash")
    deletion_body = await call_json(
        mcp_client,
        "akb_get",
        {"uri": deletion["uri"]},
    )
    assert "DELETE_ME_LINE" not in deletion_body["content"]
    assert "keep this" in deletion_body["content"] and "keep that" in deletion_body["content"]

    multiline = await call_json(
        mcp_client,
        "akb_put",
        {
            "vault": vault,
            "collection": "edit-tests",
            "title": "Multiline Test",
            "content": "# Doc\n\n## Old Section\n\nLine one\nLine two\nLine three\n\n## Keep\n\nkeep me",
        },
    )
    await call_json(
        mcp_client,
        "akb_edit",
        {
            "uri": multiline["uri"],
            "old_string": "## Old Section\n\nLine one\nLine two\nLine three",
            "new_string": "## New Section\n\nRewritten entirely.",
        },
    )
    multiline_body = await call_json(
        mcp_client,
        "akb_get",
        {"uri": multiline["uri"]},
    )
    assert "New Section" in multiline_body["content"]
    assert "Line one" not in multiline_body["content"]
    assert "keep me" in multiline_body["content"]

    literal = await call_json(
        mcp_client,
        "akb_put",
        {
            "vault": vault,
            "collection": "edit-tests",
            "title": "Regex Literal Test",
            "content": "# Regex Test\n\nVersion check: foo.*bar\nPattern: a[bc]+d",
        },
    )
    await call_json(
        mcp_client,
        "akb_edit",
        {
            "uri": literal["uri"],
            "old_string": "foo.*bar",
            "new_string": "REPLACED_FOO_BAR",
        },
    )
    await call_json(
        mcp_client,
        "akb_edit",
        {
            "uri": literal["uri"],
            "old_string": "a[bc]+d",
            "new_string": "CHARCLASS_GONE",
        },
    )
    literal_body = await call_json(
        mcp_client,
        "akb_get",
        {"uri": literal["uri"]},
    )
    assert "REPLACED_FOO_BAR" in literal_body["content"]
    assert "CHARCLASS_GONE" in literal_body["content"]
    assert "foo.*bar" not in literal_body["content"]

    frontmatter = await call_json(
        mcp_client,
        "akb_edit",
        {"uri": document_uri, "old_string": "Edit Target", "new_string": "Hacked Title"},
        expect_error=True,
    )
    assert frontmatter.get("code") == "edit_failed"
    unchanged = await call_json(mcp_client, "akb_get", {"uri": document_uri})
    assert unchanged.get("title") == "Edit Target"

    await call_json(
        mcp_client,
        "akb_grant",
        {"vault": vault, "user": secondary_mcp_client.username, "role": "reader"},
    )
    reader_edit = await call_json(
        secondary_mcp_client.client,
        "akb_edit",
        {
            "uri": document_uri,
            "old_string": "Content of section B is here.",
            "new_string": "reader attempted edit",
        },
        expect_error=True,
    )
    assert any(marker in str(reader_edit).lower() for marker in ("403", "forbidden", "permission", "writer", "role"))

    history = await call_json(mcp_client, "akb_history", {"uri": document_uri})
    assert any("edit" in str(entry).lower() for entry in history.get("history", []))

    missing_document = await call_json(
        mcp_client,
        "akb_edit",
        {
            "uri": f"akb://{vault}/doc/nonexistent/missing.md",
            "old_string": "a",
            "new_string": "b",
        },
        expect_error=True,
    )
    assert "error" in missing_document or "not found" in str(missing_document).lower()

    edit_help = await call_json(
        mcp_client,
        "akb_help",
        {"topic": "akb_edit"},
    )
    assert "akb_edit" in edit_help.get("help", "")
    assert "old_string" in edit_help.get("help", "")
    documents_help = await call_json(
        mcp_client,
        "akb_help",
        {"topic": "documents"},
    )
    assert "akb_edit" in documents_help.get("help", "")
    assert "akb_patch" not in documents_help.get("help", "")


async def test_document_body_hash_and_expected_content_occ(
    mcp_client: Client,
) -> None:
    """Keep body hashes stable across metadata updates and reject stale OCC."""

    vault = await create_vault(mcp_client, "hash-detail")
    body = "# Hash Contract\n\nStable body for hashing."
    expected_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
    created = await call_json(
        mcp_client,
        "akb_put",
        {
            "vault": vault,
            "collection": "specs",
            "title": "Hash Contract",
            "content": body,
            "type": "spec",
        },
    )
    document_uri = created["uri"]
    assert created.get("content_hash") == expected_hash
    assert created.get("current_commit")

    fetched = await call_json(mcp_client, "akb_get", {"uri": document_uri})
    assert fetched.get("content_hash") == expected_hash
    assert fetched.get("current_commit") == created.get("current_commit")

    metadata_update = await call_json(
        mcp_client,
        "akb_update",
        {
            "uri": document_uri,
            "summary": "metadata only",
            "expected_content_hash": expected_hash,
        },
    )
    assert metadata_update.get("content_hash") == expected_hash
    assert metadata_update.get("current_commit") != created.get("current_commit")

    stale = await call_json(
        mcp_client,
        "akb_update",
        {
            "uri": document_uri,
            "content": "changed",
            "expected_content_hash": hashlib.sha256(b"stale").hexdigest(),
        },
        expect_error=True,
    )
    assert "content_hash" in str(stale).lower()

    browsed = await call_json(
        mcp_client,
        "akb_browse",
        {"vault": vault, "content_type": "documents", "include_hashes": True},
    )
    item = next(item for item in browsed.get("items", []) if item.get("uri") == document_uri)
    assert item.get("content_hash") == expected_hash


async def test_collection_lifecycle_boundaries(
    mcp_client: Client,
) -> None:
    """Preserve collection normalization, idempotency, and deletion boundaries."""

    vault = await create_vault(mcp_client, "collection-detail")

    created = await call_json(
        mcp_client,
        "akb_create_collection",
        {"vault": vault, "path": "specs"},
    )
    assert created.get("ok") is True
    assert created.get("created") is True
    assert created.get("collection", {}).get("path") == "specs"
    assert created.get("collection", {}).get("doc_count") == 0
    browsed = await call_json(mcp_client, "akb_browse", {"vault": vault})
    specs = next(item for item in browsed.get("items", []) if item.get("name") == "specs")
    assert specs.get("type") == "collection" and specs.get("doc_count") == 0

    repeated = await call_json(
        mcp_client,
        "akb_create_collection",
        {"vault": vault, "path": "specs"},
    )
    assert repeated.get("created") is False

    normalized = await call_json(
        mcp_client,
        "akb_create_collection",
        {"vault": vault, "path": "  /api-specs/  "},
    )
    assert normalized.get("collection", {}).get("path") == "api-specs"
    browsed = await call_json(mcp_client, "akb_browse", {"vault": vault})
    assert any(item.get("name") == "api-specs" for item in browsed.get("items", []))

    for path in ("", "/", "../etc", "a/../b"):
        invalid = await call_json(
            mcp_client,
            "akb_create_collection",
            {"vault": vault, "path": path},
            expect_error=True,
        )
        assert invalid.get("code") == "invalid_path"

    deleted_empty = await call_json(
        mcp_client,
        "akb_delete_collection",
        {"vault": vault, "path": "specs"},
    )
    assert deleted_empty.get("ok") is True
    assert deleted_empty.get("deleted_docs") == 0
    assert deleted_empty.get("deleted_files") == 0
    browsed = await call_json(mcp_client, "akb_browse", {"vault": vault})
    assert not any(item.get("name") == "specs" for item in browsed.get("items", []))

    await call_json(
        mcp_client,
        "akb_create_collection",
        {"vault": vault, "path": "docs"},
    )
    document = await call_json(
        mcp_client,
        "akb_put",
        {"vault": vault, "collection": "docs", "title": "DocsDoc", "content": "## body"},
    )
    conflict = await call_json(
        mcp_client,
        "akb_delete_collection",
        {"vault": vault, "path": "docs"},
        expect_error=True,
    )
    assert conflict.get("code") == "conflict"
    assert conflict.get("details", {}).get("doc_count", 0) >= 1
    still_exists = await call_json(
        mcp_client,
        "akb_get",
        {"uri": document["uri"]},
    )
    assert still_exists.get("title") == "DocsDoc"

    cascaded = await call_json(
        mcp_client,
        "akb_delete_collection",
        {"vault": vault, "path": "docs", "recursive": True},
    )
    assert cascaded.get("ok") is True and cascaded.get("deleted_docs", 0) >= 1
    gone = await call_json(
        mcp_client,
        "akb_get",
        {"uri": document["uri"]},
        expect_error=True,
    )
    assert gone.get("code") == "not_found"

    await call_json(
        mcp_client,
        "akb_create_collection",
        {"vault": vault, "path": "keepempty"},
    )
    empty_document = await call_json(
        mcp_client,
        "akb_put",
        {"vault": vault, "collection": "keepempty", "title": "OnlyDoc", "content": "## c"},
    )
    await call_json(mcp_client, "akb_delete", {"uri": empty_document["uri"]})
    browsed = await call_json(mcp_client, "akb_browse", {"vault": vault})
    keepempty = next(item for item in browsed.get("items", []) if item.get("name") == "keepempty")
    assert keepempty.get("doc_count") == 0

    await call_json(
        mcp_client,
        "akb_create_collection",
        {"vault": vault, "path": "nested/inner"},
    )
    nested_conflict = await call_json(
        mcp_client,
        "akb_delete_collection",
        {"vault": vault, "path": "nested"},
        expect_error=True,
    )
    assert nested_conflict.get("code") == "conflict"
    assert nested_conflict.get("details", {}).get("sub_collection_count", 0) >= 1
    nested_deleted = await call_json(
        mcp_client,
        "akb_delete_collection",
        {"vault": vault, "path": "nested", "recursive": True},
    )
    assert nested_deleted.get("ok") is True
    assert nested_deleted.get("deleted_sub_collections", 0) >= 1
    browsed = await call_json(mcp_client, "akb_browse", {"vault": vault})
    assert not any(str(item.get("path", "")).startswith("nested") for item in browsed.get("items", []))


async def test_unicode_graph_grep_and_ownership(
    mcp_client: Client,
    secondary_mcp_client: SecondaryMcpSession,
    mcp_actor: Actor,
    drain_search_index: Callable[[], Awaitable[None]],
) -> None:
    """Preserve Unicode search, graph edges, bounded grep replacement, and transfer."""

    vault = await create_vault(mcp_client, "graph-detail")
    unicode_document = await call_json(
        mcp_client,
        "akb_put",
        {
            "vault": vault,
            "collection": "한글컬렉션",
            "title": "제안요청서 분석 📄",
            "content": "# 한글 제목\n\n본문에 한글과 이모지 🎉 포함\n\n## 기술 요건\n- 가나다라\n- αβγδ\n- 中文テスト",
            "tags": ["한글", "테스트", "유니코드"],
        },
    )
    unicode_body = await call_json(
        mcp_client,
        "akb_get",
        {"uri": unicode_document["uri"]},
    )
    assert "가나다라" in unicode_body["content"]
    assert "中文" in unicode_body["content"]
    exact_unicode = await call_json(
        mcp_client,
        "akb_grep",
        {"pattern": "가나다라", "vault": vault},
    )
    assert exact_unicode.get("total_matches", 0) >= 1
    await drain_search_index()
    semantic_unicode = await call_json(
        mcp_client,
        "akb_search",
        {"query": "기술 요건 가나다라", "vault": vault},
    )
    assert int(semantic_unicode.get("total", 0)) >= 1 or semantic_unicode.get("results")

    first = await call_json(
        mcp_client,
        "akb_put",
        {"vault": vault, "collection": "specs", "title": "API Spec", "content": "# API Spec\nEndpoint definitions"},
    )
    second = await call_json(
        mcp_client,
        "akb_put",
        {"vault": vault, "collection": "specs", "title": "Data Model", "content": "# Data Model\nSchema definitions"},
    )
    linked = await call_json(
        mcp_client,
        "akb_link",
        {"source": first["uri"], "target": second["uri"], "relation": "depends_on"},
    )
    assert linked.get("linked") or linked.get("created") or linked.get("edge_id")
    # An explicit link is strong unless the caller says weak.
    assert linked["edge_type"] == "strong"
    relations = await call_json(
        mcp_client,
        "akb_relations",
        {"uri": first["uri"]},
    )
    assert _relation_count(relations) >= 1
    assert [(row["kind"], row["edge_type"]) for row in relations["relations"]] == [("explicit", "strong")]
    # A row names the document at the other end by its title, not by its path,
    # and says when that document last changed (UTC to the second).
    assert [(row["name"], row["title"]) for row in relations["relations"]] == [("Data Model", "Data Model")]
    assert all(re.fullmatch(_UTC_STAMP, row["updated_at"]) for row in relations["relations"])
    graph = await call_json(
        mcp_client,
        "akb_graph",
        {"uri": first["uri"], "hops": 1},
    )
    assert len(graph.get("nodes", [])) >= 2
    assert len(graph.get("edges", [])) >= 1
    assert {(edge["kind"], edge["edge_type"]) for edge in graph["edges"]} == {("explicit", "strong")}
    assert {"API Spec", "Data Model"} <= {node["name"] for node in graph["nodes"]}
    assert all(re.fullmatch(_UTC_STAMP, node["updated_at"]) for node in graph["nodes"])
    assert graph["truncated"] is False
    # An outward walk follows a resource's own edges: `first` depends on `second`, so
    # it reaches it. `second` has that edge incoming, and an incoming `depends_on` is one
    # of the two an outward walk follows (the other is `derived_from`): `first` depends on
    # it, so it is reached as a dependent. Both walks cross the edge.
    outward_from_first = await call_json(
        mcp_client,
        "akb_graph",
        {"uri": first["uri"], "hops": 1, "direction": "outward"},
    )
    assert {node["uri"] for node in outward_from_first["nodes"]} == {first["uri"], second["uri"]}
    assert [(edge["source"], edge["target"]) for edge in outward_from_first["edges"]] == [(first["uri"], second["uri"])]
    outward_from_second = await call_json(
        mcp_client,
        "akb_graph",
        {"uri": second["uri"], "hops": 1, "direction": "outward"},
    )
    assert {node["uri"] for node in outward_from_second["nodes"]} == {first["uri"], second["uri"]}
    assert [(edge["source"], edge["target"]) for edge in outward_from_second["edges"]] == [(first["uri"], second["uri"])]
    assert outward_from_second["truncated"] is False
    both_from_second = await call_json(
        mcp_client,
        "akb_graph",
        {"uri": second["uri"], "hops": 1, "direction": "both"},
    )
    assert {node["uri"] for node in both_from_second["nodes"]} == {first["uri"], second["uri"]}
    # Any other incoming relation is some other resource's context: `third` only points at
    # `second` with `related_to`, so an outward walk from `second` stops short of it while
    # the default walk takes it.
    third = await call_json(
        mcp_client,
        "akb_put",
        {
            "vault": vault,
            "collection": "specs",
            "title": "Related Doc",
            "content": "# Related Doc\nPoints at the data model",
        },
    )
    await call_json(
        mcp_client,
        "akb_link",
        {"source": third["uri"], "target": second["uri"], "relation": "related_to"},
    )
    outward_past_related = await call_json(
        mcp_client,
        "akb_graph",
        {"uri": second["uri"], "hops": 1, "direction": "outward"},
    )
    assert {node["uri"] for node in outward_past_related["nodes"]} == {first["uri"], second["uri"]}
    both_with_related = await call_json(
        mcp_client,
        "akb_graph",
        {"uri": second["uri"], "hops": 1, "direction": "both"},
    )
    assert {node["uri"] for node in both_with_related["nodes"]} == {first["uri"], second["uri"], third["uri"]}
    await call_json(
        mcp_client,
        "akb_unlink",
        {"source": third["uri"], "target": second["uri"], "relation": "related_to"},
    )
    # Linking the same edge again updates it, edge_type included.
    relinked = await call_json(
        mcp_client,
        "akb_link",
        {"source": first["uri"], "target": second["uri"], "relation": "depends_on", "edge_type": "weak"},
    )
    assert relinked["edge_type"] == "weak"
    # ... and a re-link that names no strength leaves it where it is.
    bare_relink = await call_json(
        mcp_client,
        "akb_link",
        {"source": first["uri"], "target": second["uri"], "relation": "depends_on"},
    )
    assert bare_relink["edge_type"] == "weak"
    weak_relations = await call_json(
        mcp_client,
        "akb_relations",
        {"uri": first["uri"]},
    )
    assert [(row["kind"], row["edge_type"]) for row in weak_relations["relations"]] == [("explicit", "weak")]
    # A strength-aware walk follows only edges of that strength: the weak link is
    # invisible to a strong walk and the only edge of a weak one.
    strong_walk = await call_json(
        mcp_client,
        "akb_graph",
        {"uri": first["uri"], "hops": 1, "edge_type": "strong"},
    )
    assert [node["uri"] for node in strong_walk["nodes"]] == [first["uri"]]
    assert strong_walk["edges"] == [] and strong_walk["truncated"] is False
    weak_walk = await call_json(
        mcp_client,
        "akb_graph",
        {"uri": first["uri"], "hops": 1, "edge_type": "weak"},
    )
    assert {node["uri"] for node in weak_walk["nodes"]} == {first["uri"], second["uri"]}
    assert [(edge["kind"], edge["edge_type"]) for edge in weak_walk["edges"]] == [("explicit", "weak")]
    # The vault overview is not strength-aware, so the pairing is refused.
    refused_walk = await call_json(
        mcp_client,
        "akb_graph",
        {"vault": vault, "edge_type": "strong"},
        expect_error=True,
    )
    assert refused_walk.get("code") == "invalid_argument"
    # ... and so is a direction: the overview has none to restrict.
    refused_outward = await call_json(
        mcp_client,
        "akb_graph",
        {"vault": vault, "direction": "outward"},
        expect_error=True,
    )
    assert refused_outward.get("code") == "invalid_argument"
    invalid_direction = await call_json(
        mcp_client,
        "akb_graph",
        {"uri": first["uri"], "direction": "sideways"},
        expect_error=True,
    )
    assert invalid_direction.get("code") == "invalid_argument"
    invalid_edge_type = await call_json(
        mcp_client,
        "akb_link",
        {"source": first["uri"], "target": second["uri"], "relation": "depends_on", "edge_type": "medium"},
        expect_error=True,
    )
    assert invalid_edge_type.get("code") == "invalid_argument"
    unlinked = await call_json(
        mcp_client,
        "akb_unlink",
        {"source": first["uri"], "target": second["uri"], "relation": "depends_on"},
    )
    assert unlinked.get("unlinked", 0) >= 1 or unlinked.get("removed", 0) >= 1 or unlinked.get("deleted")
    relations_after = await call_json(
        mcp_client,
        "akb_relations",
        {"uri": first["uri"]},
    )
    assert _relation_count(relations_after) == 0

    for index in range(1, 4):
        await call_json(
            mcp_client,
            "akb_put",
            {
                "vault": vault,
                "collection": "replaceable",
                "title": f"Replace Doc {index}",
                "content": f"# Doc {index}\nThis uses OLD_PLACEHOLDER text.\nAnother line with OLD_PLACEHOLDER here.",
            },
        )
    budget = await call_json(
        mcp_client,
        "akb_grep",
        {
            "pattern": "OLD_PLACEHOLDER",
            "vault": vault,
            "replace": "SHOULD_NOT_APPEAR",
            "limit": 1,
            "max_replacements": 2,
        },
        expect_error=True,
    )
    assert budget.get("code") == "bulk_too_large"
    assert budget.get("replacement_complete") is False
    assert budget.get("replacements") == []

    replacement = await call_json(
        mcp_client,
        "akb_grep",
        {
            "pattern": "OLD_PLACEHOLDER",
            "vault": vault,
            "replace": "NEW_VALUE",
            "limit": 1,
            "max_replacements": 3,
        },
    )
    assert replacement.get("returned_docs") == 1
    assert replacement.get("total_docs") == 3
    assert replacement.get("truncated") is True
    assert replacement.get("replaced_docs") == 3
    assert replacement.get("replacement_complete") is True
    assert len(replacement.get("replacements", [])) == 3
    assert all(item.get("previous_commit") for item in replacement["replacements"])
    old_remaining = await call_json(
        mcp_client,
        "akb_grep",
        {"pattern": "OLD_PLACEHOLDER", "vault": vault, "count_only": True},
    )
    new_found = await call_json(
        mcp_client,
        "akb_grep",
        {"pattern": "NEW_VALUE", "vault": vault, "count_only": True},
    )
    assert old_remaining.get("total_matches") == 0
    assert new_found.get("total_matches", 0) >= 6

    regex_document = await call_json(
        mcp_client,
        "akb_put",
        {
            "vault": vault,
            "collection": "replaceable",
            "title": "Regex Doc",
            "content": "# Regex\nVersion: v1.2.3\nRelease: v4.5.6",
        },
    )
    regex_replacement = await call_json(
        mcp_client,
        "akb_grep",
        {
            "pattern": r"v(\d+)\.(\d+)\.(\d+)",
            "regex": True,
            "vault": vault,
            "collection": "replaceable",
            "replace": r"v\1.\2.99",
        },
    )
    assert regex_replacement.get("replaced_docs", 0) >= 1
    regex_body = await call_json(
        mcp_client,
        "akb_get",
        {"uri": regex_document["uri"]},
    )
    assert "v1.2.99" in regex_body["content"]
    assert "v4.5.99" in regex_body["content"]

    ownership_vault = await create_vault(
        secondary_mcp_client.client,
        "ownership-detail",
    )
    transferred = await call_json(
        secondary_mcp_client.client,
        "akb_transfer_ownership",
        {"vault": ownership_vault, "new_owner": mcp_actor.username},
    )
    assert transferred.get("transferred") is True
    owner_write = await call_json(
        mcp_client,
        "akb_put",
        {
            "vault": ownership_vault,
            "collection": "owned",
            "title": "I own this now",
            "content": "# Mine",
        },
    )
    assert isinstance(owner_write.get("uri"), str)
    old_owner_transfer = await call_json(
        secondary_mcp_client.client,
        "akb_transfer_ownership",
        {"vault": ownership_vault, "new_owner": secondary_mcp_client.username},
        expect_error=True,
    )
    assert "error" in old_owner_transfer or "denied" in str(old_owner_transfer).lower()
