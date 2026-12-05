"""Ontology platform: hierarchy, packs, composition, induction, validation, diff, export."""
import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from mcp.server.fastmcp.exceptions import ToolError
from test_feat003 import SECRET, hdr

from resourceai.api.app import create_app
from resourceai.governance.audit import AuditLog
from resourceai.graph.models import Entity
from resourceai.graph.store import InMemoryGraphStore
from resourceai.mcp.server import create_mcp_server
from resourceai.ontology.export import to_jsonld, to_turtle
from resourceai.ontology.platform import (
    OntologyConflict,
    PackRegistry,
    compose,
    diff,
    induce,
    load_overlay,
    validate_graph,
)
from resourceai.ontology.registry import Ontology, OntologyError, Property
from resourceai.platform import OntologyIncompatible, Platform
from resourceai.security.zerotrust import TokenVerifier

ORG = {"pack": "acme", "namespace": "https://example.org/acme/",
       "entity_types": {"Divisions": {"parent": "Teams",
                                      "properties": {"cost_centre": {"required": True}}}},
       "relation_types": {"Funds": {"domain": ["Divisions"], "range": ["Projects"]}}}


def small() -> Ontology:
    return Ontology.from_dict({
        "entity_types": {
            "Thing": {"properties": {"label": {"datatype": "string", "required": True}}},
            "Pump": {"parent": "Thing", "properties": {
                "power": "number", "state": {"enum": ["on", "off"]}, "since": "date"}},
            "Site": {}},
        "relation_types": {"LocatedAt": {"domain": ["Thing"], "range": ["Site"],
                                         "cardinality": "one"}}})


def test_hierarchy_cycle_and_inheritance():
    o = small()
    assert o.ancestors("Pump") == ["Thing"]
    assert set(o.all_properties("Pump")) == {"label", "power", "state", "since"}
    assert o.check_relation("LocatedAt", "Pump", "Site")  # subclass satisfies domain
    with pytest.raises(OntologyError):
        Ontology.from_dict({"entity_types": {"A": {"parent": "B"}, "B": {"parent": "A"}}})
    with pytest.raises(OntologyError):
        Ontology.from_dict({"entity_types": {"A": {"parent": "Missing"}}})
    with pytest.raises(OntologyError):
        Ontology.from_dict({"entity_types": {"A": {"properties": {"x": "blob"}}}})
    with pytest.raises(OntologyError):
        o.add_entity_type("X", parent="Nope")
    o.add_entity_type("Fan", parent="Thing", properties=[Property("rpm", "number")])
    assert "rpm" in o.all_properties("Fan")


def test_packs_compose_and_conflict():
    reg = PackRegistry()
    assert {"core", "construction", "manufacturing", "financial_services"} <= set(reg.names())
    assert Ontology.load().entity_types  # enterprise.yaml still loads
    composed = reg.compose_names(["core", "construction"], load_overlay(ORG))
    assert "Subcontractors" in composed.entity_types and "Divisions" in composed.entity_types
    assert composed.ancestors("Subcontractors") == ["Contractors"]
    assert composed.namespace == "https://example.org/acme/"
    composed.validate()
    for name in reg.names():
        reg.compose_names(["core", name])
    bad = load_overlay({"pack": "bad", "entity_types": {"Permits": {"parent": "Tasks"}}})
    with pytest.raises(OntologyConflict) as ei:
        reg.compose_names(["core", "construction"], bad)
    assert any("Permits" in c for c in ei.value.conflicts)
    clash = load_overlay({"pack": "clash", "relation_types": {
        "Owns": {"domain": ["People"], "range": ["Assets"]}}})
    with pytest.raises(OntologyConflict):
        compose(reg.get("core"), clash)
    with pytest.raises(OntologyError):
        reg.get("../etc")


def test_diff():
    reg = PackRegistry()
    a = reg.get("core")
    b = reg.compose_names(["core", "construction"])
    b.deprecate("Risks")
    d = diff(a, b)
    assert "entity:Permits" in d["added"] and "relation:Inspects" in d["added"]
    assert d["deprecated"] == ["entity:Risks"] and d["removed"] == []
    assert diff(b, a)["removed"] and diff(a, a) == {
        "added": [], "removed": [], "deprecated": [], "changed": []}


def seeded() -> InMemoryGraphStore:
    s = InMemoryGraphStore()
    s.upsert_entity(Entity(id="p1", type="Pump", name="P1",
                           properties={"label": "a", "power": 3.5, "since": "2024-01-02"}))
    s.upsert_entity(Entity(id="p2", type="Pump", name="P2",
                           properties={"label": "b", "power": 4, "state": "on"}))
    s.upsert_entity(Entity(id="s1", type="Site", name="S1"))
    s.upsert_entity(Entity(id="s2", type="Site", name="S2"))
    s.add_fact("p1", "LocatedAt", "s1", is_relation=True)
    s.add_fact("p2", "LocatedAt", "s2", is_relation=True)
    return s


def test_induce():
    ind = induce(seeded())
    o = ind.ontology
    assert set(o.entity_types) == {"Pump", "Site"}
    pump = o.entity_types["Pump"].properties
    assert pump["label"].required and pump["label"].datatype == "string"
    assert pump["power"].datatype == "number" and pump["power"].required
    assert pump["since"].datatype == "date" and not pump["since"].required
    rel = o.relation_types["LocatedAt"]
    assert rel.domain == ["Pump"] and rel.range == ["Site"] and rel.cardinality == "one"
    s = seeded()
    s.upsert_entity(Entity(id="v1", type="Valve", name="V", properties={"label": "x"}))
    s.upsert_entity(Entity(id="p3", type="SmartPump", name="SP",
                           properties={"label": "y", "power": 1, "since": "2024-01-01T00:00:00"}))
    sug = induce(s).parent_suggestions
    assert {"child": "SmartPump", "parent": "Valve"}.items() <= sug[0].items() or any(
        x["child"] == "SmartPump" for x in sug)


def test_validate_graph():
    o = small()
    s = seeded()
    assert validate_graph(s, o) == []
    s.upsert_entity(Entity(id="x1", type="Ghost", name="G"))
    s.upsert_entity(Entity(id="p3", type="Pump", name="P3",
                           properties={"power": "high", "state": "broken", "since": "soon"}))
    s.add_fact("p1", "LocatedAt", "s2", is_relation=True)  # second target breaks cardinality
    s.add_fact("s1", "LocatedAt", "s2", is_relation=True)  # Site is not a Thing
    s.add_fact("s1", "Mystery", "s2", is_relation=True)
    codes = {v["code"] for v in validate_graph(s, o)}
    assert codes == {"unknown_type", "missing_required", "bad_datatype", "bad_enum",
                     "cardinality", "relation_domain_range", "unknown_relation"}


def test_export_contains_all_live_terms():
    o = PackRegistry().compose_names(["core", "construction", "manufacturing"])
    o.deprecate("Risks")
    ttl = "\n" + to_turtle(o)
    ids = {n["@id"] for n in to_jsonld(o)["@graph"]}
    for term in [*o.entity_types.values(), *o.relation_types.values()]:
        assert (f"\n:{term.name} " in ttl) == (not term.deprecated)
        assert (term.name in ids) == (not term.deprecated)
    assert "rdfs:subClassOf :Contractors" in ttl and "owl:FunctionalProperty" in ttl
    assert to_jsonld(o)["@context"]["@vocab"] == o.namespace


@pytest.fixture
def client():
    p = Platform.create(InMemoryGraphStore())
    return TestClient(create_app(p, TokenVerifier(SECRET, "resourceai", "resourceai-core")))


def test_api_authz_and_flow(client):
    analyst, steward = hdr(sub="a", roles=("analyst",)), hdr(sub="s", roles=("steward",))
    body = {"packs": ["core", "construction"], "overlay": ORG}
    assert client.post("/ontology/compose", json=body, headers=analyst).status_code == 403
    assert client.post("/ontology/induce", headers=analyst).status_code == 403
    assert client.get("/ontology/packs", headers=analyst).status_code == 200
    r = client.post("/ontology/compose", json=body, headers=steward)
    assert r.status_code == 200 and not r.json()["applied"]
    bad = {"packs": ["core"], "overlay": {"entity_types": {"Tasks": {"parent": "Teams"}}}}
    assert client.post("/ontology/compose", json=bad, headers=steward).status_code == 409
    assert client.post("/ontology/compose", json={"packs": ["nope"]},
                       headers=steward).status_code == 422
    n_before = len(client.app.state.platform.audit.events)
    assert client.post("/ontology/compose", json={**body, "apply": True},
                       headers=steward).status_code == 403
    admin = hdr(sub="root", roles=("admin",))
    r = client.post("/ontology/compose", json={**body, "apply": True}, headers=admin)
    assert r.json()["version"] == 2
    assert any(e.action == "ontology_composed"
               for e in client.app.state.platform.audit.events[n_before:])
    assert client.get("/ontology/validate", headers=analyst).json()["valid"]
    d = client.get("/ontology/diff", params={"a": "core", "b": "core,construction"},
                   headers=analyst).json()
    assert "entity:Permits" in d["added"]
    assert client.get("/ontology/diff", params={"a": "zzz"}, headers=analyst).status_code == 422
    ttl = client.get("/ontology/export", params={"format": "turtle"}, headers=analyst)
    assert ttl.headers["content-type"].startswith("text/turtle") and ":Divisions " in ttl.text
    ld = client.get("/ontology/export", headers=analyst).json()
    assert ld["@type"] == "owl:Ontology"
    assert client.get("/ontology/export", params={"format": "x"},
                      headers=analyst).status_code == 422
    r = client.post("/ontology/induce", headers=steward)
    assert r.status_code == 200 and "entity_types" in r.json()


def test_abac_filters_validation_and_induction(client):
    root = hdr(sub="root", roles=("admin",), clearance="secret")
    client.post("/entities", headers=root, json={
        "id": "s1", "type": "Projects", "name": "Hidden",
        "properties": {"access": {"classification": "secret"}}})
    p = client.app.state.platform
    p.store.upsert_entity(Entity(id="bad", type="Ghost", name="g",
                                 properties={"access": {"classification": "secret"}}))
    st = hdr(sub="s", roles=("steward",))
    assert client.get("/ontology/validate", headers=st).json()["valid"]
    assert not client.get("/ontology/validate", headers=root).json()["valid"]
    assert "Ghost" not in client.post("/ontology/induce", headers=st).json()["entity_types"]
    assert "Ghost" in client.post("/ontology/induce", headers=root).json()["entity_types"]


def test_mcp_ontology_tools():
    p = Platform.create(InMemoryGraphStore())
    server = create_mcp_server(p, roles={"steward"})
    res = asyncio.run(server.call_tool("describe_ontology", {}))
    blocks = res[0] if isinstance(res, tuple) else res
    data = json.loads(blocks[0].text)
    assert "construction" in data["available_packs"] and "People" in data["entity_types"]
    res = asyncio.run(server.call_tool("validate_graph", {}))
    blocks = res[0] if isinstance(res, tuple) else res
    assert json.loads(blocks[0].text)["valid"] is True
    agent = create_mcp_server(p, roles={"agent"})
    with pytest.raises(ToolError):
        asyncio.run(agent.call_tool("describe_ontology", {}))


def test_apply_rejects_incompatible_graph_and_keeps_ontology():
    p = Platform.create(InMemoryGraphStore())
    app = TestClient(create_app(p, TokenVerifier(SECRET, "resourceai", "resourceai-core")))
    admin = hdr(sub="root", roles=("admin",))
    p.store.upsert_entity(Entity(id="y", type="Pump", name="Y"))
    p.ontology.add_entity_type("Pump")
    p.store.upsert_entity(Entity(id="z", type="Pump", name="Z"))
    composed = p.ontology_packs.compose_names(["core"])
    assert "Pump" not in composed.entity_types
    v = p.ontology.version
    with pytest.raises(OntologyIncompatible) as ei:
        p.apply_ontology(composed)
    assert {x["code"] for x in ei.value.violations} == {"unknown_type"}
    assert p.ontology.version == v and "Pump" in p.ontology.entity_types
    r = app.post("/ontology/compose", json={"packs": ["core"], "apply": True}, headers=admin)
    assert r.status_code == 409 and r.json()["detail"]["violations"]


def test_audit_write_failure_leaves_memory_unchanged():
    class Boom:
        def load_audit(self):
            return []

        def save_audit(self, seq, row):
            raise RuntimeError("disk full")

    log = AuditLog(Boom())
    with pytest.raises(RuntimeError):
        log.append("a", "x", "r")
    assert log.events == [] and log.verify()


def test_rollback_keeps_snapshot_labels_unique():
    p = Platform.create(InMemoryGraphStore())
    prop = p.governance.submit("ontology_entity_type", {"name": "Widget"}, "ann")
    p.governance.assign_steward("general", "sam")
    p.governance.approve(prop.id, "sam")
    p.governance.rollback(prop.id, "sam")
    labels = [k for k in p.ontology_snapshots() if k.startswith("v")]
    assert p.ontology.version == 3 and sorted(labels) == ["v2", "v3"]
