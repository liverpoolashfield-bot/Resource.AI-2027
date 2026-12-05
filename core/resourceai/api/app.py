"""FastAPI app. Every route passes ZeroTrustMiddleware (authn + RBAC/ABAC) and is audited."""
from __future__ import annotations

import os
from datetime import datetime
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from ..governance.rbac_abac import Resource, Subject
from ..graph.models import Entity
from ..learning.engine import Outcome
from ..ontology.export import to_jsonld, to_turtle
from ..ontology.platform import OntologyConflict, diff, load_overlay
from ..ontology.registry import Ontology, OntologyError
from ..platform import OntologyIncompatible, Platform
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


class ComposeIn(BaseModel):
    packs: list[str] = Field(min_length=1)
    overlay: dict | None = None
    apply: bool = False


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
            "snapshots": p.ontology_snapshots(),
        }

    def _spec(spec: str | None) -> Ontology:
        """'current' (or empty) is the live ontology; a snapshot label (v3, induced-1);
        otherwise comma separated pack names."""
        if not spec or spec == "current":
            return p.ontology
        snap = p.snapshot_ontology(spec.strip())
        if snap is not None:
            return snap
        try:
            return p.ontology_packs.compose_names([n.strip() for n in spec.split(",")])
        except OntologyError as e:
            raise HTTPException(422, str(e)) from e

    @app.get("/ontology/packs", operation_id="list_ontology_packs")
    def list_packs() -> list[dict]:
        return p.ontology_packs.describe()

    @app.post("/ontology/compose", operation_id="compose_ontology")
    def compose_ontology(body: ComposeIn, request: Request) -> dict:
        try:
            overlays = [load_overlay(body.overlay)] if body.overlay else []
            composed = p.ontology_packs.compose_names(body.packs, *overlays)
        except OntologyConflict as e:
            raise HTTPException(409, {"conflicts": e.conflicts}) from e
        except OntologyError as e:
            raise HTTPException(422, str(e)) from e
        version = None
        if body.apply:
            # Applying bypasses the proposal flow, so it is admin-only and must not orphan data.
            if "admin" not in who(request).roles:
                raise HTTPException(403, "applying a composed ontology requires the admin role")
            try:
                version = p.apply_ontology(composed)
            except OntologyIncompatible as e:
                raise HTTPException(409, {"violations": e.violations}) from e
        log(request, "ontology_composed", "ontology",
            {"packs": body.packs, "overlay": bool(body.overlay), "applied": body.apply})
        return {"pack": composed.pack, "applied": body.apply, "version": version,
                "diff_from_current": diff(p.ontology, composed) if not body.apply else {},
                "entity_types": len(composed.entity_types),
                "relation_types": len(composed.relation_types)}

    @app.post("/ontology/induce", operation_id="induce_ontology")
    def induce_ontology(request: Request) -> dict:
        log(request, "ontology_induced", "ontology")
        return p.induce_ontology(who(request))

    @app.get("/ontology/validate", operation_id="validate_graph")
    def validate_ontology(request: Request) -> dict:
        return p.validate_ontology(who(request))

    @app.get("/ontology/diff", operation_id="diff_ontology")
    def diff_ontology(a: str = "current", b: str = "current") -> dict:
        return diff(_spec(a), _spec(b))

    @app.get("/ontology/export", operation_id="export_ontology")
    def export_ontology(format: Literal["jsonld", "turtle"] = "jsonld",
                        packs: str | None = None):
        onto = _spec(packs)
        if format == "turtle":
            return PlainTextResponse(to_turtle(onto), media_type="text/turtle")
        return to_jsonld(onto)

    @app.get("/layout/graph", operation_id="layout_graph")
    def layout_graph_route(request: Request, engine: Literal["layered", "force"] = "layered",
                           type: str | None = None, limit: int = 100) -> dict:
        # Hidden entities are removed before layout; one audit record (the authz event).
        return p.layout_graph(engine, type, limit, who(request))

    @app.get("/layout/schema", operation_id="layout_schema")
    def layout_schema_route() -> dict:
        return p.layout_schema()

    @app.get("/semantic/model", operation_id="get_semantic_model")
    def semantic_model(request: Request) -> dict:
        return p.semantic_model(who(request))

    @app.get("/entities", operation_id="list_entities")
    def list_entities(request: Request, type: str | None = None) -> list[dict]:
        # One audit record per request (the middleware's authz event); per-entity filtering
        # is silent so a list of N entities does not append N events.
        subject = who(request)
        out = [e.model_dump(mode="json") for e in p.store.list_entities(type)
               if p.can_see(subject, e)]
        log(request, "entities_listed", "entities", {"type": type, "returned": len(out)})
        return out

    @app.get("/entities/{entity_id}", operation_id="get_entity")
    def get_entity(entity_id: str, request: Request, as_of: datetime | None = None) -> dict:
        try:
            data = p.entity_as_of(entity_id, as_of, who(request))
        except PermissionError as e:
            raise HTTPException(403, "forbidden for this entity") from e
        if data is None:
            raise HTTPException(404, "entity not found")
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
    def list_facts(subject: str, request: Request, as_of: datetime | None = None) -> list[dict]:
        return [f.model_dump(mode="json")
                for f in p.visible_facts(subject, as_of, who(request))]

    @app.post("/facts", operation_id="add_fact", status_code=201)
    def add_fact(fact: FactIn, request: Request) -> dict:
        for eid in (fact.subject, str(fact.object) if fact.is_relation else None):
            ent = p.store.get_entity(eid) if eid else None
            if ent is not None:
                res = Resource("entities", ent.properties.get("access", {}))
                if not p.policy.decide(who(request), res, "write").allowed:
                    raise HTTPException(403, "forbidden for this entity")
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
    def search(request: Request, q: str, limit: int = 5, type: str | None = None) -> list[dict]:
        return p.search_knowledge(q, limit, type, who(request))

    @app.post("/graphrag/query", operation_id="graphrag_query")
    def graphrag_query(body: RagQuery, request: Request) -> dict:
        log(request, "graphrag_query", "graphrag", {"query": body.query})
        return p.graph_rag(body.query, body.k, body.hops, body.as_of, who(request))

    @app.post("/learning/cycle", operation_id="run_learning_cycle")
    def learning_cycle(body: CycleIn, request: Request) -> dict:
        log(request, "learning_cycle_requested", "learning", {"outcomes": len(body.outcomes)})
        # Relations in outcomes are turned into proposals; they never write to the graph here.
        return p.record_outcomes(body.outcomes, who(request).id)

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
    def get_lineage(node_id: str, request: Request) -> dict:
        subject = who(request)

        def shown(nid: str) -> bool:
            if not nid.startswith("entity:"):
                return True
            ent = p.store.get_entity(nid.removeprefix("entity:"))
            return ent is None or p.can_see(subject, ent)

        if not shown(node_id):
            raise HTTPException(403, "forbidden for this entity")
        return {"node": node_id, "upstream": [n for n in p.lineage.upstream(node_id) if shown(n)],
                "sources": p.lineage.sources(node_id),
                "downstream": [n for n in p.lineage.downstream(node_id) if shown(n)]}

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
