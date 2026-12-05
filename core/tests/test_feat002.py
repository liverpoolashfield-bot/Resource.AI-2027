import time

import httpx
import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from resourceai.agents.orchestrator import Orchestrator
from resourceai.agents.tools import Tool, ToolRegistry
from resourceai.governance.audit import AuditLog
from resourceai.governance.compliance import (
    ComplianceMonitor,
    audit_chain_rule,
    unapproved_models_rule,
)
from resourceai.governance.explain import Explainer
from resourceai.governance.knowledge_governance import KnowledgeGovernance
from resourceai.governance.lineage import LineageGraph
from resourceai.governance.model_registry import ModelRegistry
from resourceai.governance.rbac_abac import DenyRule, PolicyEngine, Resource, Subject
from resourceai.governance.sovereignty import SovereigntyPolicy, SovereigntyViolation
from resourceai.graph.models import Entity
from resourceai.graph.store import InMemoryGraphStore
from resourceai.learning.engine import LearningEngine, Outcome
from resourceai.llm.providers import (
    FakeProvider,
    LLMResponse,
    ModelRouter,
    ToolCall,
    make_provider,
)
from resourceai.ontology.registry import Ontology
from resourceai.security.zerotrust import (
    AuthError,
    TokenVerifier,
    ZeroTrustMiddleware,
    secret_from_env,
    sign_request,
    verify_service_request,
)


def test_audit_chain_and_tamper():
    log = AuditLog()
    for i in range(3):
        log.append("alice", "write", f"r{i}", {"n": i})
    assert log.verify()
    log.events[1].detail["n"] = 99
    assert not log.verify()
    assert log.first_invalid() == 2


def test_audit_deleted_record_detected():
    log = AuditLog()
    for i in range(3):
        log.append("a", "x", str(i))
    del log.events[1]
    assert not log.verify()


def make_policy():
    return PolicyEngine({"analyst": {"Projects": {"read"}, "Risks": {"read", "write"}},
                         "admin": {"*": {"*"}}})


def test_abac_deny_cases():
    p = make_policy()
    ok = Subject("u", {"analyst"}, {"clearance": "confidential", "projects": ["P1"],
                                    "regions": ["eu"]})
    assert p.decide(ok, Resource("Risks", {"project": "P1", "region": "eu"}), "write").allowed
    assert not p.decide(Subject("n", set()), Resource("Risks"), "read").allowed  # default deny
    assert not p.decide(ok, Resource("Risks"), "delete").allowed  # action not granted
    assert not p.decide(ok, Resource("Contracts"), "read").allowed  # type not granted
    assert not p.decide(ok, Resource("Risks", {"classification": "secret"}), "read").allowed
    assert not p.decide(ok, Resource("Risks", {"project": "P2"}), "read").allowed
    assert not p.decide(ok, Resource("Risks", {"region": "us"}), "read").allowed
    p.deny_rules.append(DenyRule("no-writes", lambda s, r, a: a == "write"))
    assert not p.decide(ok, Resource("Risks"), "write").allowed
    with pytest.raises(PermissionError):
        p.check(ok, Resource("Risks"), "write")


def test_policy_decisions_audited():
    log = AuditLog()
    p = PolicyEngine(audit=log)
    p.decide(Subject("u"), Resource("X"), "read")
    assert log.events[-1].detail["allowed"] is False


def test_sovereignty_block():
    log = AuditLog()
    pol = SovereigntyPolicy({"eu": {"eu"}}, audit=log)
    pol.check_model_call("eu", "eu")
    with pytest.raises(SovereigntyViolation):
        pol.check_model_call("eu", "us", model="gpt")
    assert log.events[-1].detail["allowed"] is False
    router = ModelRouter(FakeProvider(region="us"), pol)
    with pytest.raises(SovereigntyViolation):
        router.chat([{"role": "user", "content": "x"}], data_region="eu")
    router.register_domain_model("Risk Analyst", FakeProvider(name="small", region="eu"))
    assert router.route("Risk Analyst", "eu").name == "small"
    assert router.route("Researcher", None).name == "fake"


def test_lineage():
    g = LineageGraph()
    g.record("erp:invoice1", "normalizer", "fact:f1")
    g.record("email:9", "extractor", "fact:f1")
    assert set(g.sources("fact:f1")) == {"erp:invoice1", "email:9"}
    assert "fact:f1" in g.downstream("erp:invoice1")
    with pytest.raises(KeyError):
        g.link("nope", "fact:f1")


def test_compliance_and_model_registry():
    reg = ModelRegistry()
    mv = reg.register("m", "1", "high", registered_by="dev")
    with pytest.raises(PermissionError):
        reg.approve("m", "1", "dev")
    with pytest.raises(ValueError):
        reg.approve("m", "1", "boss")  # no metrics
    reg.record_eval("m", "1", {"accuracy": 0.9})
    reg.approve("m", "1", "boss")
    assert mv.state == "approved" and reg.get_approved("m") is mv
    log = AuditLog()
    log.append("a", "b", "c")
    mon = ComplianceMonitor([audit_chain_rule(), unapproved_models_rule()])
    ctx = {"audit": log, "model_registry": reg, "models_in_use": ["m", "rogue"]}
    assert [f.rule for f in mon.run(ctx)] == ["approved_models_only"]
    log.events[0].actor = "evil"
    assert "audit_chain_intact" in [f.rule for f in mon.run(ctx)]


def test_knowledge_governance_workflow_and_rollback():
    store, onto = InMemoryGraphStore(), Ontology.load()
    kg = KnowledgeGovernance(store, onto)
    kg.assign_steward("risk", "steward1")
    p = kg.submit("entity", {"id": "r1", "type": "Risks", "name": "Flood"}, "bot", "risk")
    assert store.get_entity("r1") is None  # proposals do not write
    with pytest.raises(PermissionError):
        kg.approve(p.id, "bot")
    with pytest.raises(PermissionError):
        kg.approve(p.id, "random")
    kg.approve(p.id, "steward1")
    assert store.get_entity("r1")
    # rejecting an applied proposal rolls it back
    kg.reject(p.id, "steward1", "wrong")
    assert store.get_entity("r1") is None and p.status == "rejected"
    # relation and ontology rollback
    store.upsert_entity(Entity(id="t1", type="Tasks", name="T"))
    store.upsert_entity(Entity(id="r2", type="Risks", name="R"))
    rp = kg.submit("relation", {"subject": "t1", "predicate": "Mitigates", "object": "r2"}, "bot")
    op = kg.submit("ontology_entity_type", {"name": "Hazards"}, "bot")
    kg.approve(rp.id, "h")
    kg.approve(op.id, "h")
    assert store.neighbors("t1") == ["r2"] and onto.is_entity_type("Hazards")
    kg.rollback(rp.id, "h")
    kg.rollback(op.id, "h")
    assert store.neighbors("t1") == [] and not onto.is_entity_type("Hazards")
    assert rp.status == "rolled_back"
    with pytest.raises(ValueError):
        kg.rollback(rp.id, "h")
    pend = kg.submit("entity", {"id": "x", "type": "Risks", "name": "X"}, "bot")
    kg.reject(pend.id, "h")
    assert store.get_entity("x") is None and kg.audit.verify()


def test_explain_redacts_and_scores():
    store = InMemoryGraphStore()
    store.upsert_entity(Entity(id="a", type="Risks", name="A"))
    store.upsert_entity(Entity(id="b", type="Risks", name="B",
                               properties={"access": {"classification": "secret"}}))
    store.add_fact("a", "Causes", "b", is_relation=True)
    ex = Explainer(store, make_policy()).explain(
        "answer", Subject("u", {"analyst"}), ["a", "b", "zz"], ("a", "b"))
    assert ex.redacted == ["b"] and len(ex.evidence) == 1
    assert ex.path == ["a", "b"] and 0 < ex.confidence < 1


def sample_outcomes():
    return [
        Outcome(id="o1", project="p1", summary="s", success=False,
                lessons=["Late steel delivery delayed slab"], risks=["r1"], defects=["d1"],
                observed_types=["Hazards"], recommendation_id="rec1", accepted=True,
                accepted_rank=2),
        Outcome(id="o2", project="p1", summary="s", success=True,
                lessons=["Early supplier engagement avoided delay"], risks=["r1"],
                defects=["d1"], observed_types=["Hazards", "People"],
                recommendation_id="rec2", accepted=False),
    ]


def test_learning_cycle():
    store, onto = InMemoryGraphStore(), Ontology.load()
    log = AuditLog()
    kg = KnowledgeGovernance(store, onto, log)
    for eid, t in [("p1", "Projects"), ("r1", "Risks"), ("d1", "Defects")]:
        store.upsert_entity(Entity(id=eid, type=t, name=eid))
    eng = LearningEngine(store, onto, kg, log, retrain_threshold=3)
    rep = eng.run_cycle(sample_outcomes())
    assert len(rep.lessons_created) == 2 and rep.best_practices == ["lesson:o2:1"]
    assert store.get_entity("lesson:o1:1").type == "LessonsLearned"
    assert "p1" in store.neighbors("lesson:o1:1") and "r1" in store.neighbors("lesson:o1:1")
    assert rep.relationships_added == 6
    assert len(rep.ontology_proposals) == 1
    prop = kg.proposals[rep.ontology_proposals[0]]
    assert prop.payload["name"] == "Hazards" and prop.status == "pending"
    assert not onto.is_entity_type("Hazards")
    assert rep.embeddings_refreshed >= 5 and "lesson:o1:1" in eng.embeddings
    assert rep.acceptance_rate == 0.5 and rep.mrr == 0.25
    assert rep.retrain_jobs == [] and rep.feedback_records == 2
    assert any(s.kind == "emerging_risk" and s.items == ["r1", "d1"] for s in rep.signals)
    assert 0 < rep.decision_scores["p1"] <= 1
    # second cycle: no duplicate ontology proposal, retrain triggers on volume
    rep2 = eng.run_cycle([Outcome(id="o3", project="p1", summary="s", success=True,
                                  lessons=["a one", "b two"], observed_types=["Hazards"])])
    assert rep2.ontology_proposals == [] and len(rep2.retrain_jobs) == 1
    assert rep2.relationships_added == 2
    kg.approve(prop.id, "steward")
    assert onto.is_entity_type("Hazards")
    assert log.verify()


def test_agents_function_calling_and_policy():
    store = InMemoryGraphStore()
    store.upsert_entity(Entity(id="s1", type="Suppliers", name="Acme Steel"))
    reg = ToolRegistry()
    reg.register(Tool("search", "Search graph", {"type": "object", "properties": {
        "q": {"type": "string"}}}, lambda q: [e.id for e in store.search(q)],
        "read", "Suppliers"))
    reg.register(Tool("wipe", "Danger", {"type": "object", "properties": {}}, lambda: "x",
                      "delete", "Suppliers"))
    assert reg.schemas(["search"])[0]["function"]["name"] == "search"
    fake = FakeProvider([
        LLMResponse(tool_calls=[ToolCall("1", "search", {"q": "steel"}),
                                ToolCall("2", "wipe", {})]),
        LLMResponse(content="found s1"),
        LLMResponse(content="risk summary"),
    ])
    log = AuditLog()
    policy = PolicyEngine({"agent": {"Suppliers": {"read"}}})
    orch = Orchestrator(ModelRouter(fake), reg, policy, log)
    orch.add_role("Researcher", ["search", "wipe"], Subject("res", {"agent"}))
    orch.add_role("Risk Analyst")
    out = orch.run_workflow("find steel supplier", ["Researcher", "Risk Analyst"])
    assert out == {"Researcher": "found s1", "Risk Analyst": "risk summary"}
    tool_msgs = [m["content"] for m in fake.calls[1] if m["role"] == "tool"]
    assert '"s1"' in tool_msgs[0] and "forbidden" in tool_msgs[1]
    assert log.verify()
    with pytest.raises(KeyError):
        orch.add_role("Wizard")


def test_openai_compat_provider():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        return httpx.Response(200, json={"choices": [{"message": {"content": None, "tool_calls": [
            {"id": "c1", "function": {"name": "search", "arguments": '{"q": "x"}'}}]}}]})
    client = httpx.Client(base_url="http://llm/v1", transport=httpx.MockTransport(handler))
    for preset in ("gpt", "claude", "gemini", "deepseek", "llama-ollama"):
        prov = make_provider(preset, "m", client=client)
        r = prov.chat([{"role": "user", "content": "hi"}], [{"type": "function"}])
        assert r.tool_calls[0].arguments == {"q": "x"}


SECRET = "s" * 40


def token(**over):
    claims = {"sub": "u1", "iss": "idp", "aud": "resourceai", "exp": int(time.time()) + 60,
              "roles": ["analyst"], "clearance": "internal"} | over
    return jwt.encode(claims, SECRET, algorithm="HS256")


def test_zero_trust_middleware():
    verifier = TokenVerifier(SECRET, "idp", "resourceai")
    app = FastAPI()
    app.add_middleware(ZeroTrustMiddleware, verifier=verifier, policy=make_policy(),
                       service_secret="svc-secret")

    @app.get("/risks")
    def risks():
        return {"ok": True}

    @app.delete("/risks")
    def delete_risks():
        return {"ok": True}

    @app.get("/health")
    def health():
        return {"ok": True}

    c = TestClient(app)
    h = lambda t: {"Authorization": f"Bearer {t}"}
    assert c.get("/health").status_code == 200
    assert c.get("/risks").status_code == 401
    assert c.get("/risks", headers=h("garbage")).status_code == 401
    assert c.get("/risks", headers=h(token(exp=1))).status_code == 401
    assert c.get("/risks", headers=h(token(aud="other"))).status_code == 401
    assert c.get("/risks", headers=h(token())).status_code == 403  # type name is 'risks' != Risks
    pol = PolicyEngine({"analyst": {"risks": {"read"}}, "service": {"risks": {"read"}}})
    app2 = FastAPI()
    app2.add_middleware(ZeroTrustMiddleware, verifier=verifier, policy=pol,
                        service_secret="svc-secret")
    app2.get("/risks")(lambda: {"ok": True})
    app2.delete("/risks")(lambda: {"ok": True})
    c2 = TestClient(app2)
    assert c2.get("/risks", headers=h(token())).status_code == 200
    assert c2.delete("/risks", headers=h(token())).status_code == 403
    assert c2.get("/risks", headers=sign_request("svc-secret", "GET", "/risks", b"")).status_code == 200
    assert c2.get("/risks", headers=sign_request("wrong", "GET", "/risks", b"")).status_code == 401


def test_service_hmac_and_secrets(monkeypatch):
    hdr = sign_request("k", "POST", "/x", b"body", ts=1000)
    verify_service_request("k", "POST", "/x", b"body", hdr, now=1010)
    with pytest.raises(AuthError):
        verify_service_request("k", "POST", "/x", b"tampered", hdr, now=1010)
    with pytest.raises(AuthError):
        verify_service_request("k", "POST", "/x", b"body", hdr, now=5000)
    with pytest.raises(AuthError):
        verify_service_request("k", "POST", "/x", b"body", {}, now=1010)
    monkeypatch.delenv("RAI_SECRET", raising=False)
    with pytest.raises(AuthError):
        secret_from_env("RAI_SECRET")
    monkeypatch.setenv("RAI_SECRET", "v")
    assert secret_from_env("RAI_SECRET") == "v"
    with pytest.raises(ValueError):
        TokenVerifier("k", "i", "a", ["none"])
