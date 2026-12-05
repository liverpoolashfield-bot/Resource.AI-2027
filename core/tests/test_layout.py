"""Semantic layout: deterministic engines, routes, ABAC, semantic model, MCP tool."""
import asyncio
import json
import math

import pytest
from fastapi.testclient import TestClient
from test_feat003 import SECRET, hdr

from resourceai.api.app import create_app
from resourceai.graph.models import Entity
from resourceai.graph.store import InMemoryGraphStore
from resourceai.layout import force_layout, layered_layout
from resourceai.layout.engines import MIN_DISTANCE
from resourceai.mcp.server import create_mcp_server
from resourceai.platform import Platform
from resourceai.security.zerotrust import TokenVerifier

SECRET_ACCESS = {"access": {"classification": "secret"}}


@pytest.fixture
def platform():
    p = Platform.create(InMemoryGraphStore())
    for i in range(6):
        p.store.upsert_entity(Entity(id=f"p{i}", type="Projects", name=f"Project {i}"))
    for i in range(4):
        p.store.upsert_entity(Entity(id=f"r{i}", type="Risks", name=f"Risk {i}"))
    p.store.upsert_entity(Entity(id="hid", type="Risks", name="Hidden", properties=SECRET_ACCESS))
    for i in range(4):
        p.store.add_fact(f"p{i}", "hasRisk", f"r{i}", is_relation=True)
    p.store.add_fact("p0", "hasRisk", "hid", is_relation=True)
    return p


@pytest.fixture
def client(platform):
    return TestClient(create_app(platform, TokenVerifier(SECRET, "resourceai", "resourceai-core")))


def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def test_engines_deterministic_and_order_independent():
    nodes = [f"n{i}" for i in range(12)]
    edges = [(f"n{i}", f"n{(i * 3 + 1) % 12}") for i in range(12)]
    groups = {n: "A" if int(n[1:]) % 2 else "B" for n in nodes}
    assert force_layout(nodes, edges, groups) == force_layout(nodes[::-1], edges[::-1], groups)
    assert force_layout(nodes, edges, groups) == force_layout(nodes, edges, groups)
    assert layered_layout(nodes, edges) == layered_layout(nodes[::-1], edges[::-1])


def test_layered_orders_and_survives_cycles():
    pos, layer = layered_layout(["a", "b", "c"], [("a", "b"), ("b", "c"), ("c", "a")])
    assert sorted(layer.values()) == [0, 1, 2]
    pos, layer = layered_layout(["a", "b", "c"], [("a", "b"), ("a", "c")])
    assert layer == {"a": 0, "b": 1, "c": 1}
    assert pos["b"][1] == pos["c"][1] > pos["a"][1]


def test_no_overlap_even_for_one_group():
    nodes = [f"n{i}" for i in range(30)]
    pos = force_layout(nodes, [], {n: "g" for n in nodes})
    pts = list(pos.values())
    assert min(dist(a, b) for i, a in enumerate(pts) for b in pts[i + 1:]) >= MIN_DISTANCE
    lay, _ = layered_layout(nodes, [])
    assert len(set(lay.values())) == len(nodes)


def test_force_groups_cluster_by_type(client):
    h = hdr(sub="a", roles=("analyst",))
    nodes = client.get("/layout/graph?engine=force", headers=h).json()["nodes"]
    cent = {}
    for t in {n["type"] for n in nodes}:
        pts = [(n["x"], n["y"]) for n in nodes if n["type"] == t]
        cent[t] = (sum(x for x, _ in pts) / len(pts), sum(y for _, y in pts) / len(pts))
    for n in nodes:
        own = dist((n["x"], n["y"]), cent[n["type"]])
        other = min(dist((n["x"], n["y"]), c) for t, c in cent.items() if t != n["type"])
        assert own < other


def test_route_stable_limit_type_and_abac(client):
    a = hdr(sub="a", roles=("analyst",))
    r1 = client.get("/layout/graph?engine=force", headers=a).json()
    assert r1 == client.get("/layout/graph?engine=force", headers=a).json()
    ids = {n["id"] for n in r1["nodes"]}
    assert "hid" not in ids and len(ids) == 10
    assert all(e["target"] != "hid" for e in r1["edges"]) and len(r1["edges"]) == 4
    root = hdr(sub="root", roles=("admin",), clearance="secret")
    assert "hid" in {n["id"] for n in client.get("/layout/graph", headers=root).json()["nodes"]}
    assert len(client.get("/layout/graph?limit=3", headers=a).json()["nodes"]) == 3
    only = client.get("/layout/graph?type=Risks", headers=a).json()
    assert {n["type"] for n in only["nodes"]} == {"Risks"} and only["edges"] == []
    lay = client.get("/layout/graph", headers=a).json()
    assert lay["nodes"][0]["layer"] == 0 and all("layer" in n for n in lay["nodes"])
    assert client.get("/layout/graph?engine=bogus", headers=a).status_code == 422


def test_audit_not_per_entity(client, platform):
    a = hdr(sub="a", roles=("analyst",))
    before = len(platform.audit.events)
    client.get("/layout/graph", headers=a)
    assert len(platform.audit.events) - before <= 2


def test_schema_layout_counts(client, platform):
    o = platform.ontology
    live = [t for t in o.entity_types.values() if not t.deprecated]
    hier = [t for t in live if t.parent in {x.name for x in live}]
    rel = sum(len(r.domain) * len(r.range) for r in o.relation_types.values()
              if not r.deprecated)
    s = client.get("/layout/schema", headers=hdr(sub="a", roles=("analyst",))).json()
    assert len(s["nodes"]) == len(live)
    kinds = [e["kind"] for e in s["edges"]]
    assert kinds.count("hierarchy") == len(hier) and kinds.count("relation") == rel
    layers = {n["id"]: n["layer"] for n in s["nodes"]}
    for e in s["edges"]:
        if e["kind"] == "hierarchy":
            assert layers[e["source"]] < layers[e["target"]]


def test_semantic_model_and_abac(client):
    a = client.get("/semantic/model", headers=hdr(sub="a", roles=("analyst",))).json()
    risks = next(c for c in a["classes"] if c["name"] == "Risks")
    assert risks["count"] == 4 and len(risks["examples"]) == 3
    assert a["knowledge_domains"] and a["totals"]["relation_facts"] == 4
    assert a["unmodeled_relations"] == ["hasRisk"]
    root = hdr(sub="root", roles=("admin",), clearance="secret")
    b = client.get("/semantic/model", headers=root).json()
    assert next(c for c in b["classes"] if c["name"] == "Risks")["count"] == 5
    assert client.get("/semantic/model", headers={}).status_code == 401


def test_agent_role_denied_and_mcp_tool(platform):
    client = TestClient(create_app(platform, TokenVerifier(SECRET, "resourceai", "resourceai-core")))
    assert client.get("/layout/schema", headers=hdr(sub="x", roles=("agent",))).status_code == 403
    server = create_mcp_server(platform, roles={"analyst"})
    res = asyncio.run(server.call_tool("get_semantic_model", {}))
    blocks = res[0] if isinstance(res, tuple) else res
    data = json.loads(blocks[0].text)
    assert next(c for c in data["classes"] if c["name"] == "Risks")["count"] == 4
