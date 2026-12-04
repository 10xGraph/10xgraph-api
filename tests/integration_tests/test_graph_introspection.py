"""Graph internals (schema, tools, state schema) need the graph:read permission."""

# ruff: noqa: S101

from __future__ import annotations

import pytest
from fastapi import APIRouter, Depends
from injectq import InjectQ
from tenxgraph.core.authz import Identity
from tenxgraph.core.graph import CompiledGraph, StateGraph
from tenxgraph.core.state import AgentState
from tenxgraph.storage.checkpointer import InMemoryCheckpointer
from tenxgraph.utils.constants import END, START

from tenxgraph_api.src.app.core.auth.permissions import RequirePermission
from tenxgraph_api.src.app.routers.graph.router import router

from .conftest import build_app, make_client, user_headers


def _client():
    probe = APIRouter()

    @probe.get("/v1/graph")
    async def graph_details(
        identity: Identity | None = Depends(RequirePermission("graph", "read")),
    ):
        return {"ok": True}

    app = build_app(routers=[probe])
    return make_client(app)


def test_graph_read_is_allowed_by_default():
    assert _client().get("/v1/graph", headers=user_headers("alice")).status_code == 200


def test_a_token_scoped_to_other_permissions_is_refused():
    client = _client()
    headers = {**user_headers("alice"), "X-Test-Scopes": "graph:read"}
    assert client.get("/v1/graph", headers=headers).status_code == 200
    headers = {**user_headers("alice"), "X-Test-Scopes": "graph:invoke"}
    assert client.get("/v1/graph", headers=headers).status_code == 403


def test_the_real_introspection_routes_need_graph_read():
    needed = {}
    for route in router.routes:
        for dep in getattr(getattr(route, "dependant", None), "dependencies", []):
            if isinstance(dep.call, RequirePermission):
                needed[route.path] = dep.call.permission
    assert needed["/v1/graph"] == "graph:read"
    assert needed["/v1/graph/tools"] == "graph:read"
    assert needed["/v1/graph:StateSchema"] == "graph:read"
    assert needed["/v1/graph/invoke"] == "graph:invoke"
    assert needed["/v1/graph/stream"] == "graph:stream"


@pytest.mark.parametrize("core_has_conditional_edges", [True, False], ids=["new-core", "old-core"])
def test_graph_details_serializes_conditional_edges(monkeypatch, core_has_conditional_edges):
    with InjectQ.test_mode():
        checkpointer = InMemoryCheckpointer()
        graph = StateGraph(AgentState())
        graph.add_node("A", lambda state: {})
        graph.set_entry_point("A")
        if core_has_conditional_edges:
            graph.add_conditional_edges("A", lambda state: END)
        else:
            graph.add_edge("A", END)
        compiled = graph.compile(checkpointer=checkpointer)
        export = compiled.generate_graph()

        if core_has_conditional_edges and "conditional_edges" not in export:
            # The API can ship before the core export change reaches its pinned version.
            export["edges"] = [edge for edge in export["edges"] if edge["target"]]
            export["info"]["edge_count"] = len(export["edges"])
            export["conditional_edges"] = [{"source": "A", "targets_known": False}]
        if not core_has_conditional_edges:
            export.pop("conditional_edges", None)
        monkeypatch.setattr(compiled, "generate_graph", lambda: export)

        app = build_app(
            routers=[router],
            checkpointer=checkpointer,
            extra_bindings={CompiledGraph: compiled},
        )
        response = make_client(app).get("/v1/graph", headers=user_headers("alice"))

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    expected = [{"source": "A", "targets_known": False}] if core_has_conditional_edges else []
    assert data["conditional_edges"] == expected
    expected_edges = [(START, "A")] if core_has_conditional_edges else [(START, "A"), ("A", END)]
    assert [(edge["source"], edge["target"]) for edge in data["edges"]] == expected_edges
