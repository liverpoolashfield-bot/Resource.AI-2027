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
from .governance.rbac_abac import PolicyEngine, Resource, Subject
from .graph.models import Entity
from .graph.search import HybridSearch
from .graph.store import GraphStore, InMemoryGraphStore, UtopiaGraphStore
from .layout.service import layout_graph, layout_schema
from .learning.engine import LearningEngine, Outcome
from .memory.hierarchy import HierarchicalMemory
from .ontology.platform import PackRegistry, induce, validate_graph
from .ontology.registry import Ontology, VersionRecord
from .ontology.semantic_layer import build_semantic_model
from .rag.graph_rag import GraphRAG
from .storage import StatePort
from .storage.sqlite import SqliteState

ALL_READ = {"ontology", "entities", "facts", "search", "graphrag", "explain", "lineage",
            "proposals", "layout", "semantic"}

# "proposals:write" submits a proposal; only "proposals:approve" (steward, admin) may approve
# or reject one.
# Resource type = first URL path segment. POST maps to "write", so query-style POST routes
# (graphrag, explain, search) need "write" even though they do not mutate the graph.
DEFAULT_ROLE_PERMISSIONS: dict[str, dict[str, set[str]]] = {
    "admin": {"*": {"*"}},
    "analyst": {**{t: {"read"} for t in ALL_READ},
                "graphrag": {"read", "write"}, "explain": {"read", "write"},
                "proposals": {"read", "write"}},
    "steward": {**{t: {"read"} for t in ALL_READ},
                "graphrag": {"read", "write"}, "explain": {"read", "write"},
                "proposals": {"read", "write", "approve"}, "facts": {"read", "write"},
                "entities": {"read", "write"}, "learning": {"read", "write"},
                "ontology": {"read", "write"}, "audit": {"read"}, "compliance": {"read"}},
    # Signed service-to-service calls (HMAC): read-only plus the query-style POST routes.
    "service": {**{t: {"read"} for t in ALL_READ},
                "graphrag": {"read", "write"}, "explain": {"read", "write"}},
    "agent": {"search": {"read"}, "entities": {"read"}, "graphrag": {"read", "write"},
              "proposals": {"write"}},
}


def build_store() -> GraphStore:
    if os.environ.get("RESOURCEAI_STORE", "memory") == "utopia":
        return UtopiaGraphStore()
    return InMemoryGraphStore()


def build_state() -> StatePort | None:
    """Durable governance state when RESOURCEAI_STATE_DB names a SQLite file, else None."""
    path = os.environ.get("RESOURCEAI_STATE_DB")
    return SqliteState(path) if path else None


class OntologyIncompatible(Exception):
    def __init__(self, violations: list[dict]) -> None:
        super().__init__(f"{len(violations)} new violations")
        self.violations = violations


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
    ontology_packs: PackRegistry = field(default_factory=PackRegistry)
    state: StatePort | None = None
    snapshots: dict[str, dict] = field(default_factory=dict)

    @classmethod
    def create(cls, store: GraphStore | None = None,
               role_permissions: dict[str, dict[str, set[str]]] | None = None,
               state: StatePort | None = None) -> Platform:
        store = store or build_store()
        state = state or build_state()
        ontology = Ontology.load()
        saved = state.live_ontology() if state else None
        if saved:
            ontology.restore(Ontology.from_state(saved))
        audit = AuditLog(state)
        policy = PolicyEngine(role_permissions or DEFAULT_ROLE_PERMISSIONS, audit=audit)
        governance = KnowledgeGovernance(store, ontology, audit, state)
        search = HybridSearch(store)
        memory = HierarchicalMemory()
        plat = cls(
            store=store, ontology=ontology, audit=audit, policy=policy, governance=governance,
            lineage=LineageGraph(), models=ModelRegistry(),
            compliance=ComplianceMonitor(
                [audit_chain_rule(), unapproved_models_rule(), stale_proposals_rule()]),
            explainer=Explainer(store, policy, "entities"), search=search, memory=memory,
            rag=GraphRAG(store, search, memory),
            learning=LearningEngine(store, ontology, governance, audit),
            state=state,
        )
        governance._on_onto = plat.record_ontology
        if state and not saved:
            plat.record_ontology()
        return plat

    # --- ontology version snapshots (durable when a state store is configured) ----------
    def record_ontology(self) -> str:
        """Snapshot the live ontology as `v<version>` and mark it as the live one."""
        label = f"v{self.ontology.version}"
        st = self.ontology.to_state()
        self.snapshots[label] = st
        if self.state:
            self.state.save_ontology(label, st, live=True)
        return label

    def record_induction(self, ont: Ontology) -> str:
        n = 1 + sum(1 for k in self.ontology_snapshots() if k.startswith("induced-"))
        label = f"induced-{n}"
        st = ont.to_state()
        self.snapshots[label] = st
        if self.state:
            self.state.save_ontology(label, st)
        return label

    def ontology_snapshots(self) -> list[str]:
        labels = list(self.state.ontology_labels()) if self.state else []
        return labels + [k for k in self.snapshots if k not in labels]

    def snapshot_ontology(self, label: str) -> Ontology | None:
        st = self.snapshots.get(label) or (self.state.load_ontology(label) if self.state else None)
        return Ontology.from_state(st) if st else None

    # --- operations shared by the API and the MCP server ---------------------------
    # `subject` is the verified caller. When given, entities whose `access` attributes the
    # subject may not read are hidden (or, for single-entity reads, PermissionError is raised).
    def can_see(self, subject: Subject | None, entity: Entity) -> bool:
        if subject is None:
            return True
        res = Resource("entities", entity.properties.get("access", {}))
        return self.policy.decide(subject, res, "read", audit=False).allowed

    def search_knowledge(self, query: str, limit: int = 5, type: str | None = None,
                         subject: Subject | None = None) -> list[dict]:
        hits = self.search.search(query, limit=limit if subject is None else limit * 4,
                                  type=type)
        return [{"id": e.id, "type": e.type, "name": e.name, "score": round(s, 4)}
                for e, s in hits if self.can_see(subject, e)][:limit]

    def entity_as_of(self, entity_id: str, as_of: datetime | None = None,
                     subject: Subject | None = None) -> dict | None:
        ent = self.store.get_entity(entity_id)
        if ent is None:
            return None
        if subject is not None:
            res = Resource("entities", ent.properties.get("access", {}))
            self.policy.check(subject, res, "read")
        return {"entity": ent.model_dump(mode="json"),
                "facts": [f.model_dump(mode="json")
                          for f in self.visible_facts(entity_id, as_of, subject)]}

    def visible_facts(self, entity_id: str, as_of: datetime | None = None,
                      subject: Subject | None = None) -> list:
        """Facts of an entity; empty if the entity is hidden, and relations to hidden ones."""
        ent = self.store.get_entity(entity_id)
        if subject is not None and ent is not None and not self.can_see(subject, ent):
            return []
        out = []
        for f in self.store.facts(entity_id, as_of):
            if f.is_relation and subject is not None:
                other = self.store.get_entity(str(f.object))
                if other is not None and not self.can_see(subject, other):
                    continue
            out.append(f)
        return out

    def _visible_to(self, subject: Subject | None):
        return None if subject is None else (lambda e: self.can_see(subject, e))

    def validate_ontology(self, subject: Subject | None = None) -> dict:
        v = validate_graph(self.store, self.ontology, self._visible_to(subject))
        return {"valid": not v, "violations": v}

    def induce_ontology(self, subject: Subject | None = None) -> dict:
        ind = induce(self.store, self._visible_to(subject))
        return {**ind.to_dict(), "snapshot": self.record_induction(ind.ontology)}

    def semantic_model(self, subject: Subject | None = None) -> dict:
        return build_semantic_model(self.ontology, self.store, self._visible_to(subject))

    def layout_graph(self, engine: str = "layered", type: str | None = None, limit: int = 100,
                     subject: Subject | None = None) -> dict:
        return layout_graph(self.store, self.ontology, engine, type, limit,  # type: ignore[arg-type]
                            self._visible_to(subject))

    def layout_schema(self) -> dict:
        return layout_schema(self.ontology)

    def describe_ontology(self) -> dict:
        o = self.ontology
        return {
            "version": o.version, "pack": o.pack, "namespace": o.namespace,
            "entity_types": {t.name: {"parent": t.parent, "description": t.description,
                                      "properties": sorted(o.all_properties(t.name))}
                             for t in o.entity_types.values() if not t.deprecated},
            "relation_types": {r.name: {"domain": r.domain, "range": r.range,
                                        "cardinality": r.cardinality, "inverse": r.inverse}
                               for r in o.relation_types.values() if not r.deprecated},
            "knowledge_domains": o.knowledge_domains,
            "available_packs": self.ontology_packs.names(),
            "snapshots": self.ontology_snapshots(),
        }

    def apply_ontology(self, new: Ontology) -> int:
        """Replace the live ontology in place so services holding a reference see it.

        Rejects the change when it would introduce violations the graph does not have today."""
        old = self.ontology
        before = {(v["code"], v["ref"]) for v in validate_graph(self.store, old)}
        new_v = [v for v in validate_graph(self.store, new)
                 if (v["code"], v["ref"]) not in before]
        if new_v:
            raise OntologyIncompatible(new_v)
        version = old.version + 1
        history = [*old.history]
        old.entity_types, old.relation_types = new.entity_types, new.relation_types
        old.knowledge_domains, old.namespace, old.pack = (new.knowledge_domains, new.namespace,
                                                          new.pack)
        old.version = version
        old.history = history
        old.history.append(VersionRecord(version, "compose", new.pack, "ontology"))
        self.record_ontology()
        return version

    def find_path(self, src: str, dst: str, as_of: datetime | None = None,
                  subject: Subject | None = None) -> list[str] | None:
        path = self.store.path(src, dst, as_of)
        if path and subject is not None:
            for eid in path:
                ent = self.store.get_entity(eid)
                if ent is not None and not self.can_see(subject, ent):
                    return None
        return path

    def graph_rag(self, query: str, k: int = 3, hops: int = 1,
                  as_of: datetime | None = None, subject: Subject | None = None) -> dict:
        ctx = self.rag.retrieve(query, k=k, hops=hops, as_of=as_of,
                                visible=lambda e: self.can_see(subject, e))
        return {"query": query, "context": ctx.render(),
                "seeds": [e.id for e in ctx.seeds],
                "neighbourhood": [e.id for e in ctx.neighbourhood]}

    def record_outcome(self, outcome: Outcome, actor: str) -> dict:
        return self.record_outcomes([outcome], actor)

    def record_outcomes(self, outcomes: list[Outcome], actor: str) -> dict:
        """Run one learning cycle. Caller-supplied relations become proposals, not writes."""
        proposed, clean = [], []
        for o in outcomes:
            self.audit.append(actor, "record_outcome", o.id, {"success": o.success})
            for s, pred, obj in o.relations:
                proposed.append(self.propose(
                    "relation", {"subject": s, "predicate": pred, "object": obj}, actor)["id"])
            clean.append(o.model_copy(update={"relations": []}))
        report = self.learning.run_cycle(clean).model_dump(mode="json")
        report["relation_proposals"] = proposed
        return report

    def propose(self, kind: str, payload: dict, proposer: str, domain: str = "general") -> dict:
        return self.governance.submit(kind, payload, proposer, domain).model_dump(mode="json")

    def lessons(self, project: str | None = None, limit: int = 20,
                subject: Subject | None = None) -> list[dict]:
        out = []
        for e in self.store.list_entities("LessonsLearned"):
            if not self.can_see(subject, e):
                continue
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
