"""Composition root: wires the graph, governance, RAG and learning services together.

Both the REST API and the MCP server use this container, so they share one policy engine,
one audit log and one graph store.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime

from .governance.audit import AuditLog
from .governance.compliance import (
    ComplianceMonitor,
    audit_chain_rule,
    stale_proposals_rule,
    unapproved_models_rule,
)
from .governance.explain import Explainer
from .governance.knowledge_governance import KnowledgeGovernance
from .governance.lineage import LineageGraph
from .governance.model_registry import ModelRegistry
from .governance.rbac_abac import PolicyEngine
from .graph.search import HybridSearch
from .graph.store import GraphStore, InMemoryGraphStore, UtopiaGraphStore
from .learning.engine import LearningEngine, Outcome
from .memory.hierarchy import HierarchicalMemory
from .ontology.registry import Ontology
from .rag.graph_rag import GraphRAG

ALL_READ = {"ontology", "entities", "facts", "search", "graphrag", "explain", "lineage",
            "proposals"}

# Resource type = first URL path segment. POST maps to "write", so query-style POST routes
# (graphrag, explain, search) need "write" even though they do not mutate the graph.
DEFAULT_ROLE_PERMISSIONS: dict[str, dict[str, set[str]]] = {
    "admin": {"*": {"*"}},
    "analyst": {**{t: {"read"} for t in ALL_READ},
                "graphrag": {"read", "write"}, "explain": {"read", "write"},
                "proposals": {"read", "write"}},
    "steward": {**{t: {"read"} for t in ALL_READ},
                "graphrag": {"read", "write"}, "explain": {"read", "write"},
                "proposals": {"read", "write"}, "facts": {"read", "write"},
                "entities": {"read", "write"}, "learning": {"read", "write"},
                "audit": {"read"}, "compliance": {"read"}},
    "agent": {"search": {"read"}, "entities": {"read"}, "graphrag": {"read", "write"},
              "proposals": {"write"}},
}


def build_store() -> GraphStore:
    if os.environ.get("RESOURCEAI_STORE", "memory") == "utopia":
        return UtopiaGraphStore()
    return InMemoryGraphStore()


@dataclass
class Platform:
    store: GraphStore
    ontology: Ontology
    audit: AuditLog
    policy: PolicyEngine
    governance: KnowledgeGovernance
    lineage: LineageGraph
    models: ModelRegistry
    compliance: ComplianceMonitor
    explainer: Explainer
    search: HybridSearch
    memory: HierarchicalMemory
    rag: GraphRAG
    learning: LearningEngine
    models_in_use: list[str] = field(default_factory=list)

    @classmethod
    def create(cls, store: GraphStore | None = None,
               role_permissions: dict[str, dict[str, set[str]]] | None = None) -> Platform:
        store = store or build_store()
        ontology = Ontology.load()
        audit = AuditLog()
        policy = PolicyEngine(role_permissions or DEFAULT_ROLE_PERMISSIONS, audit=audit)
        governance = KnowledgeGovernance(store, ontology, audit)
        search = HybridSearch(store)
        memory = HierarchicalMemory()
        return cls(
            store=store, ontology=ontology, audit=audit, policy=policy, governance=governance,
            lineage=LineageGraph(), models=ModelRegistry(),
            compliance=ComplianceMonitor(
                [audit_chain_rule(), unapproved_models_rule(), stale_proposals_rule()]),
            explainer=Explainer(store, policy, "entities"), search=search, memory=memory,
            rag=GraphRAG(store, search, memory),
            learning=LearningEngine(store, ontology, governance, audit),
        )

    # --- operations shared by the API and the MCP server ---------------------------
    def search_knowledge(self, query: str, limit: int = 5, type: str | None = None) -> list[dict]:
        return [{"id": e.id, "type": e.type, "name": e.name, "score": round(s, 4)}
                for e, s in self.search.search(query, limit=limit, type=type)]

    def entity_as_of(self, entity_id: str, as_of: datetime | None = None) -> dict | None:
        ent = self.store.get_entity(entity_id)
        if ent is None:
            return None
        return {"entity": ent.model_dump(mode="json"),
                "facts": [f.model_dump(mode="json") for f in self.store.facts(entity_id, as_of)]}

    def find_path(self, src: str, dst: str, as_of: datetime | None = None) -> list[str] | None:
        return self.store.path(src, dst, as_of)

    def graph_rag(self, query: str, k: int = 3, hops: int = 1,
                  as_of: datetime | None = None) -> dict:
        ctx = self.rag.retrieve(query, k=k, hops=hops, as_of=as_of)
        return {"query": query, "context": ctx.render(),
                "seeds": [e.id for e in ctx.seeds],
                "neighbourhood": [e.id for e in ctx.neighbourhood]}

    def record_outcome(self, outcome: Outcome, actor: str) -> dict:
        self.audit.append(actor, "record_outcome", outcome.id, {"success": outcome.success})
        return self.learning.run_cycle([outcome]).model_dump(mode="json")

    def propose(self, kind: str, payload: dict, proposer: str, domain: str = "general") -> dict:
        return self.governance.submit(kind, payload, proposer, domain).model_dump(mode="json")

    def lessons(self, project: str | None = None, limit: int = 20) -> list[dict]:
        out = []
        for e in self.store.list_entities("LessonsLearned"):
            if project and e.properties.get("project") != project:
                continue
            out.append({"id": e.id, "text": e.properties.get("text", e.name),
                        "project": e.properties.get("project"),
                        "best_practice": e.properties.get("best_practice", False)})
        return out[:limit]

    def risk_forecast(self, project: str | None = None) -> dict:
        signals = [s.model_dump(mode="json") for s in self.learning.detect_signals()]
        scores = self.learning.decision_scores()
        if project:
            scores = {k: v for k, v in scores.items() if k == project}
        return {"signals": [s for s in signals if s["kind"] == "emerging_risk"],
                "decision_scores": scores}

    def compliance_context(self) -> dict:
        return {"audit": self.audit, "model_registry": self.models, "governance": self.governance,
                "models_in_use": self.models_in_use}
