"""FastAPI app. Every route passes ZeroTrustMiddleware (authn + RBAC/ABAC) and is audited."""
from __future__ import annotations

import os
from datetime import datetime

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from ..governance.rbac_abac import Resource, Subject
from ..graph.models import Entity
from ..learning.engine import Outcome
from ..platform import Platform
from ..security.zerotrust import TokenVerifier, ZeroTrustMiddleware, secret_from_env


class FactIn(BaseModel):
    subject: str
    predicate: str
    object: str | int | float | bool
    is_relation: bool = False
    exclusive: bool = False
    valid_from: datetime | None = None
    source: str = "api"


class RagQuery(BaseModel):
    query: str
    k: int = 3
    hops: int = 1
    as_of: datetime | None = None


class ProposalIn(BaseModel):
    kind: str
    payload: dict
    domain: str = "general"


class ReviewIn(BaseModel):
    reason: str = ""


class CycleIn(BaseModel):
    outcomes: list[Outcome]


class ExplainIn(BaseModel):
    answer: str
    evidence_ids: list[str] = Field(default_factory=list)
    path_between: tuple[str, str] | None = None


def verifier_from_env() -> TokenVerifier:
    return TokenVerifier(
        secret_from_env("RESOURCEAI_JWT_SECRET"),
        issuer=os.environ.get("RESOURCEAI_JWT_ISSUER", "resourceai"),
        audience=os.environ.get("RESOURCEAI_JWT_AUDIENCE", "resourceai-core"),
        algorithms=[os.environ.get("RESOURCEAI_JWT_ALG", "HS256")],
    )


def create_app(platform: Platform | None = None, verifier: TokenVerifier | None = None,
               service_secret: str | None = None) -> FastAPI:
    p = platform or Platform.create()
    verifier = verifier or verifier_from_env()
    service_secret = service_secret or os.environ.get("RESOURCEAI_SERVICE_SECRET") or None
    app = FastAPI(title="Resource.AI core", version="0.1.0",
                  description="Knowledge graph, Graph RAG, learning and governance API.")
    app.add_middleware(ZeroTrustMiddleware, verifier=verifier, policy=p.policy,
                       service_secret=service_secret)
    app.state.platform = p

    def who(request: Request) -> Subject:
        return request.state.subject

    def log(request: Request, action: str, resource: str, detail: dict | None = None) -> None:
        p.audit.append(who(request).id, action, resource, detail)

    @app.get("/health", operation_id="health")
    def health() -> dict:
        return {"status": "ok", "ontology_version": p.ontology.version}

    @app.get("/ontology", operation_id="get_ontology")
    def get_ontology() -> dict:
        o = p.ontology
        return {
            "version": o.version,
            "entity_types": [t.name for t in o.entity_types.values() if not t.deprecated],
            "relation_types": {r.name: {"domain": r.domain, "range": r.range}
                               for r in o.relation_types.values() if not r.deprecated},
            "knowledge_domains": o.knowledge_domains,
            "history": [vars(h) for h in o.history],
        }

    @app.get("/entities", operation_id="list_entities")
    def list_entities(request: Request, type: str | None = None) -> list[dict]:
        out = []
        for e in p.store.list_entities(type):
            res = Resource("entities", e.properties.get("access", {}))
            if p.policy.decide(who(request), res, "read").allowed:
                out.append(e.model_dump(mode="json"))
        return out

    @app.get("/entities/{entity_id}", operation_id="get_entity")
    def get_entity(entity_id: str, request: Request, as_of: datetime | None = None) -> dict:
        data = p.entity_as_of(entity_id, as_of)
        if data is None:
            raise HTTPException(404, "entity not found")
        ent = data["entity"]
        res = Resource("entities", ent["properties"].get("access", {}))
        if not p.policy.decide(who(request), res, "read").allowed:
            raise HTTPException(403, "forbidden for this entity")
        return data

    @app.post("/entities", operation_id="upsert_entity", status_code=201)
    def upsert_entity(entity: Entity, request: Request) -> dict:
        if not p.ontology.is_entity_type(entity.type):
            raise HTTPException(422, f"unknown entity type {entity.type}")
        res = Resource("entities", entity.properties.get("access", {}))
        if not p.policy.decide(who(request), res, "write").allowed:
            raise HTTPException(403, "forbidden for this entity")
        saved = p.store.upsert_entity(entity)
        log(request, "entity_upserted", entity.id, {"type": entity.type})
        p.lineage.record(f"source:api:{who(request).id}", f"transform:upsert:{entity.id}",
                         f"entity:{entity.id}")
        return saved.model_dump(mode="json")

    @app.get("/facts", operation_id="list_facts")
    def list_facts(subject: str, as_of: datetime | None = None) -> list[dict]:
        return [f.model_dump(mode="json") for f in p.store.facts(subject, as_of)]

    @app.post("/facts", operation_id="add_fact", status_code=201)
    def add_fact(fact: FactIn, request: Request) -> dict:
        if fact.is_relation:
            s, o = p.store.get_entity(fact.subject), p.store.get_entity(str(fact.object))
            if not (s and o and p.ontology.check_relation(fact.predicate, s.type, o.type)):
                raise HTTPException(422, "relation violates the ontology or entities are unknown")
        saved = p.store.add_fact(fact.subject, fact.predicate, fact.object, fact.valid_from,
                                 fact.is_relation, fact.exclusive)
        log(request, "fact_added", saved.id, {"subject": fact.subject, "predicate": fact.predicate})
        p.lineage.record(f"source:{fact.source}", f"transform:add_fact:{saved.id}",
                         f"fact:{saved.id}")
        return saved.model_dump(mode="json")

    @app.get("/search", operation_id="search_knowledge")
    def search(q: str, limit: int = 5, type: str | None = None) -> list[dict]:
        return p.search_knowledge(q, limit, type)

    @app.post("/graphrag/query", operation_id="graphrag_query")
    def graphrag_query(body: RagQuery, request: Request) -> dict:
        log(request, "graphrag_query", "graphrag", {"query": body.query})
        return p.graph_rag(body.query, body.k, body.hops, body.as_of)

    @app.post("/learning/cycle", operation_id="run_learning_cycle")
    def learning_cycle(body: CycleIn, request: Request) -> dict:
        log(request, "learning_cycle_requested", "learning", {"outcomes": len(body.outcomes)})
        return p.learning.run_cycle(body.outcomes).model_dump(mode="json")

    @app.get("/proposals", operation_id="list_proposals")
    def list_proposals(status: str | None = None) -> list[dict]:
        return [x.model_dump(mode="json") for x in p.governance.proposals.values()
                if status in (None, x.status)]

    @app.post("/proposals", operation_id="submit_proposal", status_code=201)
    def submit_proposal(body: ProposalIn, request: Request) -> dict:
        return p.propose(body.kind, body.payload, who(request).id, body.domain)

    def _review(action: str, pid: str, body: ReviewIn, request: Request) -> dict:
        if pid not in p.governance.proposals:
            raise HTTPException(404, "proposal not found")
        try:
            fn = p.governance.approve if action == "approve" else p.governance.reject
            return fn(pid, who(request).id, body.reason).model_dump(mode="json")
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        except ValueError as e:
            raise HTTPException(409, str(e)) from e

    @app.post("/proposals/{pid}/approve", operation_id="approve_proposal")
    def approve(pid: str, body: ReviewIn, request: Request) -> dict:
        return _review("approve", pid, body, request)

    @app.post("/proposals/{pid}/reject", operation_id="reject_proposal")
    def reject(pid: str, body: ReviewIn, request: Request) -> dict:
        return _review("reject", pid, body, request)

    @app.get("/audit", operation_id="get_audit")
    def get_audit(limit: int = 100) -> dict:
        return {"intact": p.audit.verify(), "first_invalid": p.audit.first_invalid(),
                "events": [e.model_dump(mode="json") for e in p.audit.events[-limit:]]}

    @app.get("/lineage/{node_id:path}", operation_id="get_lineage")
    def get_lineage(node_id: str) -> dict:
        return {"node": node_id, "upstream": p.lineage.upstream(node_id),
                "sources": p.lineage.sources(node_id),
                "downstream": p.lineage.downstream(node_id)}

    @app.get("/compliance", operation_id="get_compliance")
    def get_compliance() -> dict:
        findings = p.compliance.run(p.compliance_context())
        return {"compliant": not findings,
                "findings": [{"rule": f.rule, "severity": f.severity, "message": f.message}
                             for f in findings]}

    @app.post("/explain", operation_id="explain_answer")
    def explain(body: ExplainIn, request: Request) -> dict:
        ex = p.explainer.explain(body.answer, who(request), body.evidence_ids, body.path_between)
        return {"answer": ex.answer, "evidence": ex.evidence, "path": ex.path,
                "policy_decisions": ex.policy_decisions, "redacted": ex.redacted,
                "confidence": ex.confidence}

    return app
