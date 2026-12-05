import asyncio
import json
import shutil
import subprocess
import time
from pathlib import Path

import jwt
import pytest
import yaml
from fastapi.testclient import TestClient

from resourceai.api.app import create_app
from resourceai.export_openapi import DEFAULT_PATH, render
from resourceai.graph.store import InMemoryGraphStore
from resourceai.mcp.clients import McpRegistry
from resourceai.mcp.server import create_mcp_server
from resourceai.platform import Platform
from resourceai.security.zerotrust import TokenVerifier

SECRET = "test-secret-with-enough-length-1234567890"
ROOT = Path(__file__).resolve().parents[2]


def token(sub="alice", roles=("analyst",), **extra):
    claims = {"sub": sub, "roles": list(roles), "iss": "resourceai", "aud": "resourceai-core",
              "exp": int(time.time()) + 600, **extra}
    return jwt.encode(claims, SECRET, algorithm="HS256")


def hdr(**kw):
    return {"Authorization": f"Bearer {token(**kw)}"}


@pytest.fixture
def platform():
    return Platform.create(InMemoryGraphStore())


@pytest.fixture
def client(platform):
    app = create_app(platform, TokenVerifier(SECRET, "resourceai", "resourceai-core"))
    return TestClient(app)


def seed(client):
    h = hdr(sub="root", roles=("admin",))
    for i, (t, n) in enumerate([("Projects", "Bridge Alpha"), ("Risks", "Supplier delay")]):
        r = client.post("/entities", json={"id": f"e{i}", "type": t, "name": n}, headers=h)
        assert r.status_code == 201, r.text
    r = client.post("/facts", json={"subject": "e1", "predicate": "Impacts", "object": "e0",
                                    "is_relation": True}, headers=h)
    assert r.status_code == 201, r.text


def test_unauthenticated_and_health(client):
    assert client.get("/health").status_code == 200
    assert client.get("/ontology").status_code == 401
    assert client.get("/ontology", headers={"Authorization": "Bearer junk"}).status_code == 401


def test_authz_denials(client):
    assert client.get("/ontology", headers=hdr()).status_code == 200
    assert client.get("/audit", headers=hdr()).status_code == 403  # analyst has no audit access
    assert client.post("/entities", json={"id": "x", "type": "Projects", "name": "x"},
                       headers=hdr()).status_code == 403
    assert client.get("/ontology", headers=hdr(roles=())).status_code == 403  # deny by default
    assert client.delete("/entities/e0", headers=hdr(roles=("admin",))).status_code in (404, 405)


def test_abac_entity_clearance(client):
    admin = hdr(sub="root", roles=("admin",))
    body = {"id": "s1", "type": "Documents", "name": "Secret plan",
            "properties": {"access": {"classification": "secret"}}}
    # admin without clearance cannot create secret entity
    assert client.post("/entities", json=body, headers=admin).status_code == 403
    cleared = hdr(sub="root", roles=("admin",), clearance="secret")
    assert client.post("/entities", json=body, headers=cleared).status_code == 201
    assert client.get("/entities/s1", headers=hdr()).status_code == 403
    assert client.get("/entities/s1", headers=cleared).status_code == 200
    ids = [e["id"] for e in client.get("/entities", headers=hdr()).json()]
    assert "s1" not in ids


def test_routes_and_audit(client, platform):
    seed(client)
    h = hdr()
    assert client.get("/entities/e0", headers=h).json()["entity"]["name"] == "Bridge Alpha"
    assert client.get("/facts", params={"subject": "e1"}, headers=h).json()[0]["object"] == "e0"
    assert client.get("/search", params={"q": "bridge"}, headers=h).json()[0]["id"] == "e0"
    rag = client.post("/graphrag/query", json={"query": "bridge risks"}, headers=h).json()
    assert "Bridge Alpha" in rag["context"]
    assert client.post("/entities", json={"id": "z", "type": "Nope", "name": "z"},
                       headers=hdr(roles=("admin",))).status_code == 422
    bad = client.post("/facts", json={"subject": "e0", "predicate": "Impacts", "object": "e1",
                                      "is_relation": True}, headers=hdr(roles=("admin",)))
    assert bad.status_code == 422
    cyc = client.post("/learning/cycle", headers=hdr(roles=("steward",)), json={"outcomes": [{
        "id": "o1", "project": "e0", "summary": "late", "success": False,
        "lessons": ["order steel early"], "risks": ["e1"]}]}).json()
    assert cyc["lessons_created"] == ["lesson:o1:1"]
    ex = client.post("/explain", headers=h, json={"answer": "a", "evidence_ids": ["e0"],
                                                  "path_between": ["e1", "e0"]}).json()
    assert ex["path"] == ["e1", "e0"] and ex["confidence"] > 0
    assert client.get("/lineage/entity:e0", headers=hdr(roles=("steward",))).json()["sources"]
    actions = {e.action for e in platform.audit.events}
    assert {"entity_upserted", "fact_added", "graphrag_query", "learning_cycle_requested",
            "authz:read", "authz:write"} <= actions
    audit = client.get("/audit", headers=hdr(sub="st", roles=("steward",))).json()
    assert audit["intact"] is True
    platform.audit.events[2].detail["tampered"] = True
    comp = client.get("/compliance", headers=hdr(sub="st", roles=("steward",))).json()
    assert not comp["compliant"] and comp["findings"][0]["rule"] == "audit_chain_intact"


def test_proposal_workflow(client):
    created = client.post("/proposals", headers=hdr(sub="alice"), json={
        "kind": "ontology_entity_type", "payload": {"name": "Permits"}}).json()
    pid = created["id"]
    assert client.get("/proposals", headers=hdr()).json()[0]["status"] == "pending"
    steward = hdr(sub="alice", roles=("steward",))
    assert client.post(f"/proposals/{pid}/approve", json={}, headers=steward).status_code == 403
    bob = hdr(sub="bob", roles=("steward",))
    assert client.post(f"/proposals/{pid}/approve", json={}, headers=bob).json()["status"] == (
        "approved")
    assert client.post(f"/proposals/{pid}/approve", json={}, headers=bob).status_code == 409
    assert client.post("/proposals/nope/approve", json={}, headers=bob).status_code == 404
    assert "Permits" in client.get("/ontology", headers=hdr()).json()["entity_types"]


def test_openapi_is_up_to_date():
    assert DEFAULT_PATH.read_text(encoding="utf-8") == render(), (
        "run `python -m resourceai.export_openapi` and commit core/openapi.json")
    paths = json.loads(render())["paths"]
    for p in ["/health", "/ontology", "/entities", "/facts", "/search", "/graphrag/query",
              "/learning/cycle", "/proposals", "/audit", "/compliance", "/explain"]:
        assert p in paths
    assert any(p.startswith("/lineage") for p in paths)


def test_mcp_tools(platform):
    server = create_mcp_server(platform, roles={"steward"})
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert names == {"search_knowledge", "get_entity_as_of", "find_path", "graph_rag_answer",
                     "record_outcome", "propose_fact", "list_lessons", "risk_forecast",
                     "describe_ontology", "validate_graph", "get_semantic_model"}

    def call(name, **args):
        res = asyncio.run(server.call_tool(name, args))
        blocks = res[0] if isinstance(res, tuple) else res
        texts = [json.loads(b.text) for b in blocks]
        return texts[0] if len(texts) == 1 and isinstance(texts[0], dict) else texts

    platform.store.upsert_entity(__import__("resourceai.graph.models", fromlist=["Entity"]).Entity(
        id="p1", type="Projects", name="Tunnel"))
    assert call("search_knowledge", query="tunnel")
    assert call("get_entity_as_of", entity_id="p1")
    rep = call("record_outcome", id="o9", project="p1", summary="s", success=True,
               lessons=["pour concrete early"])
    assert rep
    assert platform.lessons("p1")[0]["text"] == "pour concrete early"
    prop = call("propose_fact", kind="ontology_entity_type", payload={"name": "Permits"})
    assert platform.governance.proposals[prop["id"]].status == (
        "pending")
    assert call("list_lessons", project="p1")
    assert call("risk_forecast")
    assert any(e.action.startswith("mcp:") for e in platform.audit.events)


def test_mcp_registry(monkeypatch):
    env = {"UTOPIA_KB": "kb1", "UTOPIA_TOKEN": "utp_pat_x", "RESOURCEAI_MCP_TOKEN": "t"}
    reg = McpRegistry.load(ROOT / "deploy" / "mcp.json", env=env)
    u = reg.get("utopia")
    assert u.url == "http://utopia:1516/api/v1/kbs/kb1/mcp"
    assert u.headers["Authorization"] == "Bearer utp_pat_x"
    assert {"erp", "crm", "email", "project-management", "bim", "iot"} <= set(reg.names())
    assert [i.name for i in reg.enabled()] == ["resourceai", "utopia"]
    with pytest.raises(KeyError):
        McpRegistry.load(ROOT / "deploy" / "mcp.json", env={})


def test_compose_structure():
    compose = yaml.safe_load((ROOT / "deploy" / "docker-compose.yml").read_text())
    svc = compose["services"]
    assert ":main" not in svc["open-webui"]["image"]
    assert "ghcr.io/deeplethe/utopia" in svc["utopia"]["image"]
    assert "1516" in svc["utopia"]["environment"]["UTOPIA_BIND_ADDR"]
    assert "pgvector" in svc["utopia-db"]["image"]
    assert svc["resourceai-core"]["build"] == "../core"
    assert svc["ollama"]["profiles"] == ["ollama"] and svc["proxy"]["profiles"] == ["tls"]
    assert svc["resourceai-core"]["environment"]["UTOPIA_URL"] == "http://utopia:1516"
    assert (ROOT / "core" / "Dockerfile").exists() and (ROOT / "deploy" / ".env.example").exists()
    assert not (ROOT / "deploy" / ".env").exists()


def _compose_usable() -> bool:
    if not shutil.which("docker"):
        return False
    r = subprocess.run(["docker", "compose", "version"], check=False, capture_output=True)
    return r.returncode == 0


@pytest.mark.skipif(not _compose_usable(), reason="docker compose not available")
def test_compose_config_validates():
    r = subprocess.run(
        ["docker", "compose", "-f", str(ROOT / "deploy" / "docker-compose.yml"), "--env-file",
         str(ROOT / "deploy" / ".env.example"), "--profile", "tls", "--profile", "ollama",
         "config", "-q"], check=False, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
