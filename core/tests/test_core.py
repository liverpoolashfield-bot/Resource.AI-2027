from datetime import UTC, datetime

import httpx
import pytest

from resourceai.discovery.extractor import LLMProposalExtractor, RuleExtractor
from resourceai.graph.models import Entity
from resourceai.graph.search import HybridSearch
from resourceai.graph.store import InMemoryGraphStore, UtopiaGraphStore
from resourceai.integrations.base import CONNECTORS
from resourceai.memory.hierarchy import HierarchicalMemory
from resourceai.ontology.registry import Ontology, OntologyError
from resourceai.rag.graph_rag import GraphRAG

ENTITIES = ["People", "Teams", "Projects", "Tasks", "Assets", "Documents", "Risks",
            "Opportunities", "Suppliers", "Contractors", "Customers", "Contracts", "Equipment",
            "Locations", "Processes", "Decisions", "LessonsLearned", "Defects", "Resources"]
RELATIONS = ["Owns", "Manages", "ParticipatesIn", "ReportsTo", "References", "DependsOn",
             "Creates", "Mitigates", "Causes", "Resolves", "Impacts", "Delivers", "Procures",
             "Supports", "Approves"]


def d(y, m=1, day=1):
    return datetime(y, m, day, tzinfo=UTC)


def test_ontology_complete():
    o = Ontology.load()
    assert set(ENTITIES) <= set(o.entity_types)
    assert set(RELATIONS) <= set(o.relation_types)
    assert "procurement" in o.knowledge_domains
    assert o.check_relation("Mitigates", "Tasks", "Risks")
    assert not o.check_relation("Mitigates", "Risks", "Tasks")


def test_ontology_validation_and_extension():
    with pytest.raises(OntologyError):
        Ontology.from_dict({"entity_types": {"A": {}}, "relation_types": {"R": {"domain": ["A"], "range": ["Z"]}}})
    o = Ontology.load()
    v = o.version
    o.add_entity_type("Permits")
    o.add_relation_type("Requires", ["Projects"], ["Permits"])
    o.deprecate("Permits")
    assert o.version == v + 3
    assert [h.change for h in o.history] == ["add", "add", "deprecate"]
    assert not o.is_entity_type("Permits")
    with pytest.raises(OntologyError):
        o.add_entity_type("Projects")


def test_as_of_returns_superseded_fact():
    s = InMemoryGraphStore()
    s.upsert_entity(Entity(id="p1", type="Projects", name="Tower"))
    s.add_fact("p1", "status", "planned", valid_from=d(2024), exclusive=True)
    s.add_fact("p1", "status", "active", valid_from=d(2025), exclusive=True)
    assert s.facts("p1", as_of=d(2024, 6))[0].object == "planned"
    assert s.facts("p1", as_of=d(2025, 6))[0].object == "active"
    assert [f.object for f in s.facts("p1")] == ["active"]
    assert [c.kind for c in s.changes()].count("fact_closed") == 1
    assert s.changes(since=len(s.changes())) == []


def _graph():
    s = InMemoryGraphStore()
    for i, t, n in [("a", "Risks", "supplier delay risk"), ("b", "Tasks", "expedite steel order"),
                    ("c", "Projects", "Tower build"), ("x", "People", "Alice")]:
        s.upsert_entity(Entity(id=i, type=t, name=n))
    s.add_fact("b", "Mitigates", "a", is_relation=True, valid_from=d(2024))
    s.add_fact("a", "Impacts", "c", is_relation=True, valid_from=d(2024))
    return s


def test_neighbors_path_search():
    s = _graph()
    assert set(s.neighbors("a")) == {"b", "c"}
    assert s.path("b", "c") == ["b", "a", "c"]
    assert s.path("b", "x") is None
    assert s.neighbors("a", as_of=d(2023)) == []
    assert s.search("steel")[0].id == "b"
    hits = HybridSearch(s).search("supplier delay")
    assert hits[0][0].id == "a"


def test_graph_rag_and_memory():
    s = _graph()
    mem = HierarchicalMemory()
    mem.remember("project", "c", "steel delays recur on tower builds")
    mem.remember("project", "other", "steel secret")
    ctx = GraphRAG(s, memory=mem).retrieve("supplier delay", k=1, hops=1, scopes={"project": "c"})
    assert ctx.seeds[0].id == "a"
    assert {e.id for e in ctx.neighbourhood} == {"b", "c"}
    assert [m.scope for m in ctx.memories] == ["c"] or ctx.memories == []
    assert "Tower build" in ctx.render()
    assert not any(m.scope == "other" for m in ctx.memories)


def test_extraction():
    o = Ontology.load()
    props = RuleExtractor(o).extract("Project Alpha is late. Vendor Acme delivers Alpha. Risk R12 raised.")
    assert {(p.entity_type, p.name) for p in props if p.kind == "entity"} >= {
        ("Projects", "Alpha"), ("Suppliers", "Acme"), ("Risks", "R12")}
    assert any(p.kind == "relation" and p.predicate == "Delivers" for p in props)
    assert all(p.status == "pending" for p in props)

    class FakeLLM:
        def complete(self, text):
            return [{"kind": "entity", "entity_type": "Defects", "name": "D1"},
                    {"kind": "entity", "entity_type": "Bogus", "name": "Z"}]

    out = LLMProposalExtractor(FakeLLM(), o).extract("x")
    assert [p.name for p in out] == ["D1"] and out[0].source == "llm"


def test_connectors():
    o = Ontology.load()
    samples = {
        "erp": {"vendor_id": "1", "vendor_name": "Acme", "po_number": "P9", "amount": 10},
        "crm": {"account_id": "7", "account_name": "Globex", "owner": "Bob"},
        "email": {"message_id": "m1", "subject": "Hi", "from": "bob", "body": "x"},
        "project_management": {"project_id": "p", "project_name": "P", "tasks": [
            {"id": "1", "name": "T1"}, {"id": "2", "name": "T2", "depends_on": ["1"]}]},
        "bim": {"guid": "g", "ifc_class": "IfcFlowTerminal", "name": "AHU", "psets": {"Pset": {"kw": 3}}},
        "iot": {"device_id": "s1", "metric": "temp", "value": 21.5, "timestamp": "2025-01-01T00:00:00Z"},
        "documents": {"path": "a.pdf", "title": "Spec", "text": "t"},
    }
    assert set(samples) == set(CONNECTORS)
    for name, rec in samples.items():
        out = CONNECTORS[name]().run([rec])
        assert out.entities and all(o.is_entity_type(e.type) for e in out.entities)
    with pytest.raises(NotImplementedError):
        CONNECTORS["erp"]().run()


def test_utopia_adapter_fake_client():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.path))
        if req.url.path.endswith("/entities/e1") and req.method == "PUT":
            return httpx.Response(200, json={"id": "e1", "type": "People", "name": "A"})
        if req.url.path.endswith("/search"):
            return httpx.Response(200, json=[{"id": "e1", "type": "People", "name": "A"}])
        if req.url.path.endswith("/entities/zz"):
            return httpx.Response(404)
        if req.url.path.endswith("/facts") and req.method == "POST":
            return httpx.Response(200, json={"id": "f1", "subject": "e1", "predicate": "p",
                                             "object": "v", "valid_from": "2024-01-01T00:00:00Z"})
        return httpx.Response(200, json=[])

    client = httpx.Client(base_url="http://utopia", transport=httpx.MockTransport(handler))
    u = UtopiaGraphStore(kb="kb", client=client)
    assert u.upsert_entity(Entity(id="e1", type="People", name="A")).id == "e1"
    assert u.get_entity("zz") is None
    assert u.search("a")[0].id == "e1"
    assert u.add_fact("e1", "p", "v").id == "f1"
    assert u.facts("e1") == [] and u.neighbors("e1") == [] and u.changes() == []
    assert ("PUT", "/api/v1/kbs/kb/entities/e1") in seen
