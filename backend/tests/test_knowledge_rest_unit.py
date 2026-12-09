"""DB-free runtime serialization contracts for graph and provenance routes."""

from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.api.routes import knowledge


VAULT = "graphunit"
URI = f"akb://{VAULT}/doc/specs/a.md"
COLLECTION_URI = f"akb://{VAULT}/coll/specs"


class _FakeUser:
    user_id = "u-test"
    username = "tester"


@pytest.fixture
def client(monkeypatch):
    async def _reader(*_args, **_kwargs):
        return {"vault_id": uuid.uuid4(), "role": "reader", "status": "active"}

    monkeypatch.setattr(knowledge, "check_vault_access", _reader)
    app = FastAPI()
    app.include_router(knowledge.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = lambda: _FakeUser()
    return TestClient(app)


def _overview_payload():
    return {
        "nodes": [{"uri": URI, "name": "A", "resource_type": "doc", "degree": 1}],
        "edges": [{
            "source": URI,
            "target": f"akb://{VAULT}/doc/specs/b.md",
            "relation": "references",
            "kind": "explicit",
            "edge_type": "strong",
        }],
        "nodes_total": 2,
        "edges_total": 1,
        "returned": 2,
        "truncated": False,
        "orphans_returned": 0,
        "orphans_truncated": False,
    }


def test_graph_uri_and_legacy_vault_select_distinct_union_branches(client, monkeypatch):
    async def _graph(_vault, resource_uri=None, **_kwargs):
        if resource_uri:
            return {
                "nodes": [{"uri": URI, "name": "A", "resource_type": "doc", "depth": 0}],
                "edges": [],
            }
        return _overview_payload()

    monkeypatch.setattr(knowledge, "get_graph", _graph)
    neighbors = client.get("/api/v1/graph", params={"uri": URI}).json()
    overview = client.get("/api/v1/graph", params={"vault": VAULT}).json()

    assert neighbors["kind"] == "graph_neighbors"
    assert set(neighbors) == {"kind", "nodes", "edges"}
    assert "degree" not in neighbors["nodes"][0]
    assert overview["kind"] == "graph_overview"
    assert set(_overview_payload()).issubset(overview)


def test_graph_neighbors_edges_carry_edge_type_next_to_kind(client, monkeypatch):
    async def _graph(_vault, resource_uri=None, **_kwargs):
        return {
            "nodes": [{"uri": URI, "name": "A", "resource_type": "doc", "depth": 0}],
            "edges": [
                {"source": URI, "target": f"akb://{VAULT}/doc/specs/b.md",
                 "relation": "references", "kind": "explicit", "edge_type": "weak"},
                {"source": URI, "target": f"akb://{VAULT}/doc/specs/c.md",
                 "relation": "links_to", "kind": "implicit", "edge_type": "weak"},
                {"source": f"akb://{VAULT}/doc/specs/d.md", "target": URI,
                 "relation": "depends_on", "kind": "explicit", "edge_type": "strong"},
            ],
        }

    monkeypatch.setattr(knowledge, "get_graph", _graph)
    body = client.get("/api/v1/graph", params={"uri": URI}).json()

    assert body["kind"] == "graph_neighbors"
    assert [(e["kind"], e["edge_type"]) for e in body["edges"]] == [
        ("explicit", "weak"), ("implicit", "weak"), ("explicit", "strong"),
    ]


STAMP = "2026-10-20T13:08:25Z"


def test_graph_nodes_serve_updated_at_when_known_and_leave_it_out_when_not(client, monkeypatch):
    """The time a resource last changed rides on the node as a string, and a node
    the service gave none stays without the key (never `null`) through the models."""
    known = {"uri": URI, "name": "A", "resource_type": "doc", "updated_at": STAMP}
    unknown = {"uri": f"akb://{VAULT}/doc/specs/gone.md", "name": "specs/gone.md", "resource_type": "doc"}

    async def _graph(_vault, resource_uri=None, **_kwargs):
        return {"nodes": [{**known, "depth": 0}, {**unknown, "depth": 1}], "edges": []}

    async def _overview(*_args, **_kwargs):
        return {**_overview_payload(), "nodes": [{**known, "degree": 1}, {**unknown, "degree": 1}]}

    async def _health(*_args, **_kwargs):
        return {"hubs": [{**known, "degree": 5}], "orphans": {"count": 0, "sample": []}}

    monkeypatch.setattr(knowledge, "get_graph", _graph)
    monkeypatch.setattr(knowledge, "get_overview", _overview)
    monkeypatch.setattr(knowledge, "get_health", _health)
    neighbors = client.get("/api/v1/graph", params={"uri": URI}).json()
    overview = client.get("/api/v1/graph/overview", params={"vault": VAULT}).json()
    health = client.get("/api/v1/graph/health", params={"vault": VAULT}).json()

    for body in (neighbors, overview):
        assert body["nodes"][0]["updated_at"] == STAMP
        assert "updated_at" not in body["nodes"][1]
    assert health["hubs"][0]["updated_at"] == STAMP


def test_graph_rejects_collection_uri_before_response_validation(client):
    response = client.get("/api/v1/graph", params={"uri": COLLECTION_URI})
    assert response.status_code == 400
    assert "doc, table, or file" in response.json()["detail"]


def test_overview_and_health_keep_existing_nested_shape(client, monkeypatch):
    async def _overview(*_args, **_kwargs):
        return _overview_payload()

    async def _health(*_args, **_kwargs):
        return {
            "hubs": [{"uri": URI, "name": "A", "resource_type": "doc", "degree": 2}],
            "orphans": {
                "count": 1,
                "sample": [{"uri": f"akb://{VAULT}/doc/orphan.md", "name": "O", "resource_type": "doc"}],
            },
        }

    monkeypatch.setattr(knowledge, "get_overview", _overview)
    monkeypatch.setattr(knowledge, "get_health", _health)
    overview = client.get("/api/v1/graph/overview", params={"vault": VAULT}).json()
    health = client.get("/api/v1/graph/health", params={"vault": VAULT}).json()

    assert overview["kind"] == "graph_overview"
    assert overview["edges"][0]["kind"] == "explicit"
    assert overview["edges"][0]["edge_type"] == "strong"
    assert health["kind"] == "graph_health"
    assert health["orphans"]["count"] == 1
    assert "degree" not in health["orphans"]["sample"][0]


def test_provenance_keeps_flat_payload_and_explicit_null(client, monkeypatch):
    async def _provenance(ref, *, vault_id):
        assert ref == "specs/a.md"
        assert isinstance(vault_id, uuid.UUID)
        return {
            "doc_id": "doc-id",
            "title": "A",
            "path": "specs/a.md",
            "vault": VAULT,
            "uri": URI,
            "created_by": None,
            "created_at": None,
            "updated_at": "2026-07-20T00:00:00+00:00",
            "current_commit": None,
            "relations": [],
        }

    monkeypatch.setattr(knowledge, "get_provenance", _provenance)
    body = client.get("/api/v1/provenance", params={"uri": URI}).json()
    assert body["kind"] == "provenance"
    assert "provenance" not in body
    assert body["created_by"] is None
    assert body["current_commit"] is None


def test_provenance_authorizes_before_catalog_resolution(client, monkeypatch):
    from fastapi import HTTPException

    async def denied(*_args, **_kwargs):
        raise HTTPException(403, "No reader access")

    async def unexpected(*_args, **_kwargs):
        pytest.fail("unauthorized caller must not reach the document catalog")

    monkeypatch.setattr(knowledge, "check_vault_access", denied)
    monkeypatch.setattr(knowledge, "get_provenance", unexpected)
    assert client.get("/api/v1/provenance", params={"uri": URI}).status_code == 403


def test_provenance_maps_missing_catalog_entry_to_404(client, monkeypatch):
    async def missing(*_args, **_kwargs):
        return {"error": "Document not found", "code": "not_found"}

    monkeypatch.setattr(knowledge, "get_provenance", missing)
    assert client.get("/api/v1/provenance", params={"uri": URI}).status_code == 404
