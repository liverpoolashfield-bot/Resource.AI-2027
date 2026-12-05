"""Tests for the fixes from the 2026-12-05 review."""
import asyncio
import json

import pytest
import yaml
from fastapi.testclient import TestClient
from test_feat003 import ROOT, SECRET, hdr

from resourceai.api.app import create_app
from resourceai.governance.sovereignty import SovereigntyPolicy
from resourceai.graph.models import Entity
from resourceai.graph.store import InMemoryGraphStore
from resourceai.mcp import server as mcp_server
from resourceai.platform import Platform
from resourceai.security.zerotrust import ReplayCache, TokenVerifier, sign_request

SVC = "service-secret-1234567890"
SECRET_ENT = {"id": "s1", "type": "Projects", "name": "Tunnel Classified",
              "properties": {"access": {"classification": "secret"}}}
OPEN_ENT = {"id": "o1", "type": "Projects", "name": "Tunnel Open"}


@pytest.fixture
def platform():
    return Platform.create(InMemoryGraphStore())


@pytest.fixture
def client(platform):
    app = create_app(platform, TokenVerifier(SECRET, "resourceai", "resourceai-core"),
                     service_secret=SVC)
    return TestClient(app)


def seed(client):
    h = hdr(sub="root", roles=("admin",), clearance="secret")
    for e in (SECRET_ENT, OPEN_ENT):
        assert client.post("/entities", json=e, headers=h).status_code == 201
    client.post("/facts", json={"subject": "s1", "predicate": "Impacts", "object": "o1"},
                headers=h)


def propose(client, proposer="agent1"):
    r = client.post("/proposals", headers=hdr(sub=proposer, roles=("agent",)),
                    json={"kind": "ontology_entity_type", "payload": {"name": "Permits"}})
    assert r.status_code == 201
    return r.json()["id"]


# 1 approval permission
def test_analyst_and_agent_cannot_approve(client):
    pid = propose(client)
    for role in ("analyst", "agent"):
        r = client.post(f"/proposals/{pid}/approve", json={}, headers=hdr(sub="x", roles=(role,)))
        assert r.status_code == 403
        r = client.post(f"/proposals/{pid}/reject", json={}, headers=hdr(sub="x", roles=(role,)))
        assert r.status_code == 403
    r = client.post(f"/proposals/{pid}/approve", json={}, headers=hdr(sub="st", roles=("steward",)))
    assert r.json()["status"] == "approved"


def test_malformed_approved_proposal_is_409_not_500(client):
    h = hdr(sub="a", roles=("analyst",))
    pid = client.post("/proposals", headers=h, json={"kind": "entity", "payload": {}}).json()["id"]
    r = client.post(f"/proposals/{pid}/approve", json={}, headers=hdr(sub="st", roles=("steward",)))
    assert r.status_code == 409


# 2 learning cannot write relations directly
def test_learning_relations_become_proposals(client, platform):
    seed(client)
    body = {"outcomes": [{"id": "o9", "project": "o1", "summary": "s", "success": True,
                          "relations": [["s1", "Impacts", "o1"]]}]}
    r = client.post("/learning/cycle", json=body, headers=hdr(sub="st", roles=("steward",)))
    assert r.status_code == 200
    assert len(r.json()["relation_proposals"]) == 1
    assert r.json()["relationships_added"] == 0
    assert not [f for f in platform.store.facts("s1") if f.is_relation]
    assert platform.governance.pending()[-1].kind == "relation"


def test_relation_proposal_checked_against_ontology(client):
    seed(client)
    h = hdr(sub="a", roles=("analyst",))
    pid = client.post("/proposals", headers=h, json={"kind": "relation", "payload": {
        "subject": "o1", "predicate": "Nope", "object": "s1"}}).json()["id"]
    r = client.post(f"/proposals/{pid}/approve", json={}, headers=hdr(sub="st", roles=("steward",)))
    assert r.status_code == 409


# 3 ABAC everywhere
def test_abac_on_search_rag_facts_lineage_lessons(client, platform):
    seed(client)
    low = hdr(sub="bob", roles=("analyst",))
    top = hdr(sub="eve", roles=("analyst",), clearance="secret")
    assert {h["id"] for h in client.get("/search?q=tunnel", headers=low).json()} == {"o1"}
    assert {h["id"] for h in client.get("/search?q=tunnel", headers=top).json()} == {"s1", "o1"}
    rag = client.post("/graphrag/query", json={"query": "tunnel", "hops": 2}, headers=low).json()
    assert "Classified" not in rag["context"] and "s1" not in rag["seeds"] + rag["neighbourhood"]
    assert client.get("/facts?subject=s1", headers=low).json() == []
    assert client.get("/facts?subject=s1", headers=top).json()
    assert client.get("/lineage/entity:s1", headers=low).status_code == 403
    assert client.get("/lineage/entity:s1", headers=top).status_code == 200
    # write path: a facts:write caller cannot attach facts to a restricted entity
    r = client.post("/facts", json={"subject": "s1", "predicate": "Impacts", "object": "o1"},
                    headers=hdr(sub="st", roles=("steward",)))
    assert r.status_code == 403


def test_rag_does_not_traverse_hidden_nodes(client, platform):
    seed(client)
    h = hdr(sub="root", roles=("admin",), clearance="secret")
    client.post("/entities", json={"id": "o2", "type": "Risks", "name": "Beyond"}, headers=h)
    client.post("/facts", json={"subject": "o2", "predicate": "Impacts", "object": "s1",
                                "is_relation": True}, headers=h)
    rag = platform.graph_rag("tunnel open", hops=3, subject=_subject("bob"))
    assert "o2" not in rag["neighbourhood"]


def _subject(name, roles=("analyst",), **attrs):
    from resourceai.governance.rbac_abac import Subject
    return Subject(name, set(roles), attrs)


def test_mcp_tools_apply_abac_and_policy(platform):
    platform.store.upsert_entity(Entity(**SECRET_ENT))
    platform.store.upsert_entity(Entity(**OPEN_ENT))
    server = mcp_server.create_mcp_server(platform)  # default role: agent

    def call(name, **args):
        res = asyncio.run(server.call_tool(name, args))
        blocks = res[0] if isinstance(res, tuple) else res
        return [json.loads(b.text) for b in blocks]

    assert [h["id"] for h in call("search_knowledge", query="tunnel")] == ["o1"]
    with pytest.raises(Exception, match="insufficient clearance"):
        call("get_entity_as_of", entity_id="s1")
    with pytest.raises(Exception, match="default deny"):
        call("record_outcome", id="x", project="o1", summary="s", success=True)


# 5 MCP http fails closed
def test_mcp_http_refuses_without_token(monkeypatch):
    monkeypatch.delenv("RESOURCEAI_MCP_TOKEN", raising=False)
    with pytest.raises(SystemExit):
        mcp_server.main(["--transport", "streamable-http"])


# 6 and 7 service HMAC
def test_service_hmac_works_with_default_roles(client):
    seed(client)
    path = "/search?q=tunnel"
    h = sign_request(SVC, "GET", path, b"")
    assert client.get(path, headers=h).status_code == 200


def test_service_role_is_read_only(client):
    body = json.dumps(OPEN_ENT).encode()
    h = sign_request(SVC, "POST", "/entities", body) | {"Content-Type": "application/json"}
    assert client.post("/entities", content=body, headers=h).status_code == 403


def test_service_hmac_signs_query_and_blocks_replay(client):
    seed(client)
    h = sign_request(SVC, "GET", "/search?q=tunnel", b"")
    assert client.get("/search?q=tunnel", headers=h).status_code == 200
    assert client.get("/search?q=tunnel", headers=h).status_code == 401  # replay
    h2 = sign_request(SVC, "GET", "/search?q=tunnel&limit=1", b"")
    assert client.get("/search?q=tunnel&limit=50", headers=h2).status_code == 401  # tampered


def test_replay_cache_expires():
    c = ReplayCache(ttl=10)
    assert c.check_and_add("a", now=0) and not c.check_and_add("a", now=5)
    assert c.check_and_add("a", now=20)


# 10 audit flooding
def test_list_entities_audits_once(client, platform):
    seed(client)
    for i in range(5):
        platform.store.upsert_entity(Entity(id=f"x{i}", type="Projects", name=f"X{i}"))
    before = len(platform.audit.events)
    assert len(client.get("/entities", headers=hdr(sub="bob", roles=("analyst",))).json()) >= 6
    assert len(platform.audit.events) - before <= 2
    assert platform.audit.verify()


# 12 sovereignty strict
def test_sovereignty_strict_denies_unlabelled():
    assert SovereigntyPolicy().permits(None, "eu")
    assert not SovereigntyPolicy(strict=True).permits(None, "eu")


# 13 deploy hygiene
def test_deploy_pins_and_mcp_healthcheck():
    svc = yaml.safe_load((ROOT / "deploy" / "docker-compose.yml").read_text())["services"]
    for name in ("open-webui", "ollama"):
        img = svc[name]["image"]
        assert ":main" not in img and ":latest" not in img
    assert "8765" in " ".join(svc["resourceai-mcp"]["healthcheck"]["test"])


