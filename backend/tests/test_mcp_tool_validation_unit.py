"""Unit tests for MCP tool-call validation surface.

Two concerns covered here:

  1. ``fuzzy_hint`` (``app.util.text``) — shared between SQL column /
     table not-exist enrichment and ``_dispatch`` unknown-arg
     rejection. Verify the "Did you mean…?" and fallback shapes so the
     tone stays uniform across both callers.

  2. ``TOOLS`` ↔ ``_HANDLERS`` sync — every advertised tool must have
     a registered handler and vice versa. Without this test, a tool
     can drift (declared but unhandled, or registered but absent from
     ``tools/list``) and the agent would only learn at call time.

The handler list is extracted via AST grep instead of importing
``mcp_server.server`` (which transitively imports psycopg / kiwipiepy /
fs setup). Same dependency-avoidance pattern as ``test_mcp_init_unit``.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app.util.text import fuzzy_hint
from mcp_server.tools import TOOLS


# ── fuzzy_hint ────────────────────────────────────────────────


def test_fuzzy_hint_close_match():
    out = fuzzy_hint("athor", ["author", "vault", "limit"], label="arguments")
    assert out == "Did you mean: author?"


def test_fuzzy_hint_no_match_falls_back_to_list():
    out = fuzzy_hint("xyz", ["alpha", "beta", "gamma"], label="arguments")
    assert out.startswith("Available arguments: ")
    assert "alpha" in out and "gamma" in out


def test_fuzzy_hint_truncates_long_candidate_list():
    candidates = [f"cand{i}" for i in range(30)]
    out = fuzzy_hint("zzz_no_match", candidates, label="tables")
    assert " …" in out


# ── TOOLS ↔ _HANDLERS sync ────────────────────────────────────


def _extract_registered_handlers() -> set[str]:
    """Pick the name string out of every ``@_h("X")`` in server.py."""
    server_py = Path(__file__).resolve().parents[1] / "mcp_server" / "server.py"
    tree = ast.parse(server_py.read_text())
    names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Name) and func.id == "_h"):
            continue
        if not node.args:
            continue
        first = node.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            names.add(first.value)
    return names


def test_tools_and_handlers_are_in_sync():
    declared = {t.name for t in TOOLS}
    registered = _extract_registered_handlers()

    missing_handler = declared - registered
    missing_tool = registered - declared

    assert not missing_handler, (
        f"Tools declared in TOOLS but no @_h handler in server.py: "
        f"{sorted(missing_handler)}"
    )
    assert not missing_tool, (
        f"@_h handlers in server.py but not in TOOLS list: "
        f"{sorted(missing_tool)}"
    )


def test_relation_tool_descriptions_match_the_vault_boundary():
    tools = {tool.name: tool for tool in TOOLS}

    for tool_name in ("akb_put", "akb_update"):
        properties = tools[tool_name].input_schema["properties"]
        for field in ("depends_on", "related_to"):
            description = properties[field]["description"].lower()
            assert "same-vault" in description
            assert "ordinary markdown link" in description
            assert "cross-vault" in description

    assert "same-vault knowledge graph" in tools["akb_graph"].description.lower()
    assert "visible same-vault relations" in tools["akb_provenance"].description.lower()

    relations = tools["akb_relations"].description.lower()
    assert "explicit" in relations and "implicit" in relations
    unlink = tools["akb_unlink"].description.lower()
    assert "explicit" in unlink and "implicit" in unlink


def test_akb_link_advertises_edge_type_from_the_shared_vocabulary():
    from app.services.kg_service import EDGE_TYPES

    link = next(tool for tool in TOOLS if tool.name == "akb_link")
    edge_type = link.input_schema["properties"]["edge_type"]

    assert edge_type["enum"] == list(EDGE_TYPES)
    assert "edge_type" not in link.input_schema["required"]
    # No advertised default. An omitted `edge_type` keeps an existing edge's
    # strength, and a client that fills schema defaults into a call would turn
    # "name nothing" into "strong" and promote every weak edge it links again.
    assert "default" not in edge_type
    # One short sentence on the tool, and the same words on the parameter.
    sentence = "strong or weak; body links are always weak. Omit it to keep an existing link's strength"
    assert sentence in link.description
    assert sentence in edge_type["description"]
    assert "a new link is strong" in link.description
    assert "a new link is strong" in edge_type["description"]


@pytest.mark.parametrize("name", [
    "akb_delete_vault", "akb_set_public", "akb_explain_access",
    "akb_list_vaults", "akb_provenance",
])
def test_help_examples_are_valid_advertised_calls(name):
    from jsonschema import validate
    from mcp_server.help import _resolve_help

    topic = _resolve_help(name)
    examples = [line for line in topic.splitlines() if line.startswith("akb_")]
    assert examples, f"missing examples in help for {name}"
    tools = {tool.name: tool for tool in TOOLS}
    for line in examples:
        call = ast.parse(line, mode="eval").body
        assert isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
        assert call.func.id == name and not call.args
        arguments = {kw.arg: ast.literal_eval(kw.value) for kw in call.keywords}
        schema = tools[call.func.id].input_schema
        assert arguments.keys() <= schema["properties"].keys()
        validate(arguments, schema)
