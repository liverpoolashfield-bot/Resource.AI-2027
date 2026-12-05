"""Explainable answers: evidence, path, policy decisions, confidence."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..graph.store import GraphStore
from .rbac_abac import PolicyEngine, Resource, Subject


@dataclass
class Explanation:
    answer: str
    evidence: list[dict] = field(default_factory=list)
    path: list[str] | None = None
    policy_decisions: list[dict] = field(default_factory=list)
    redacted: list[str] = field(default_factory=list)
    confidence: float = 0.0


class Explainer:
    def __init__(self, store: GraphStore, policy: PolicyEngine,
                 resource_type: str | None = None) -> None:
        """`resource_type` overrides the policy resource type (default: the entity's type)."""
        self.store, self.policy, self.resource_type = store, policy, resource_type

    def explain(self, answer: str, subject: Subject, evidence_ids: list[str],
                path_between: tuple[str, str] | None = None) -> Explanation:
        ex = Explanation(answer=answer)
        for eid in evidence_ids:
            ent = self.store.get_entity(eid)
            if ent is None:
                continue
            res = Resource(self.resource_type or ent.type, ent.properties.get("access", {}))
            d = self.policy.decide(subject, res, "read")
            ex.policy_decisions.append(
                {"entity": eid, "allowed": d.allowed, "reason": d.reason})
            if not d.allowed:
                ex.redacted.append(eid)
                continue
            facts = [f.model_dump(mode="json") for f in self.store.facts(eid)]
            ex.evidence.append({"entity": ent.model_dump(mode="json"), "facts": facts})
        if path_between:
            ex.path = self.store.path(*path_between)
        total = len(evidence_ids) or 1
        coverage = len(ex.evidence) / total
        ex.confidence = round(coverage * (0.9 if ex.path or not path_between else 0.6), 3)
        return ex
