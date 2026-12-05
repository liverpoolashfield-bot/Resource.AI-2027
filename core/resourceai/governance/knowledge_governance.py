"""Proposal, review, approve workflow with stewardship and rollback."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from pydantic import BaseModel, Field, ValidationError

from ..graph.models import Entity, now
from ..graph.store import GraphStore
from ..ontology.registry import Ontology
from .audit import AuditLog


class KProposal(BaseModel):
    id: str
    kind: str  # entity | relation | ontology_entity_type | ontology_relation_type
    payload: dict
    proposer: str
    domain: str = "general"
    status: str = "pending"  # pending | approved | rejected | rolled_back
    reviewer: str = ""
    reason: str = ""
    created_at: datetime = Field(default_factory=now)


class KnowledgeGovernance:
    def __init__(self, store: GraphStore, ontology: Ontology, audit: AuditLog | None = None,
                 state=None, on_ontology_change: Callable[[], None] | None = None):
        self.store, self.ontology = store, ontology
        self.audit = audit or AuditLog()
        self._state, self._on_onto = state, on_ontology_change
        self.proposals: dict[str, KProposal] = {}
        self.stewards: dict[str, set[str]] = {}
        if state:
            self.proposals = {d["id"]: KProposal.model_validate(d)
                              for d in state.load_proposals()}
            self.stewards = {k: set(v) for k, v in state.load_stewards().items()}
        self._undo: dict[str, Callable[[], None]] = {}

    def _save(self, p: KProposal) -> None:
        if self._state:
            self._state.save_proposal(p.id, p.model_dump(mode="json"))

    def _onto_changed(self) -> None:
        if self._on_onto:
            self._on_onto()

    def assign_steward(self, domain: str, person: str) -> None:
        self.stewards.setdefault(domain, set()).add(person)
        if self._state:
            self._state.save_stewards({k: sorted(v) for k, v in self.stewards.items()})
        self.audit.append(person, "steward_assigned", domain)

    def submit(self, kind: str, payload: dict, proposer: str, domain: str = "general") -> KProposal:
        p = KProposal(id=f"prop-{len(self.proposals) + 1}", kind=kind, payload=payload,
                      proposer=proposer, domain=domain)
        self.proposals[p.id] = p
        self._save(p)
        self.audit.append(proposer, "proposal_submitted", p.id, {"kind": kind})
        return p

    def pending(self) -> list[KProposal]:
        return [p for p in self.proposals.values() if p.status == "pending"]

    def _check_reviewer(self, p: KProposal, reviewer: str) -> None:
        if reviewer == p.proposer:
            raise PermissionError("reviewer must differ from proposer")
        stewards = self.stewards.get(p.domain)
        if stewards and reviewer not in stewards:
            raise PermissionError(f"{reviewer} is not a steward of {p.domain}")

    def approve(self, pid: str, reviewer: str, reason: str = "") -> KProposal:
        p = self.proposals[pid]
        if p.status != "pending":
            raise ValueError(f"proposal is {p.status}")
        self._check_reviewer(p, reviewer)
        try:
            self._undo[pid] = self._apply(p)
        except (KeyError, TypeError, ValidationError) as e:
            raise ValueError(f"invalid proposal payload: {e!r}") from e
        p.status, p.reviewer, p.reason = "approved", reviewer, reason
        self._save(p)
        if p.kind.startswith("ontology_"):
            self._onto_changed()
        self.audit.append(reviewer, "proposal_approved", pid, {"kind": p.kind})
        return p

    def reject(self, pid: str, reviewer: str, reason: str = "") -> KProposal:
        """Reject a proposal. If it was already applied, its changes are rolled back."""
        p = self.proposals[pid]
        if p.status == "approved":
            self._check_reviewer(p, reviewer)
            self.rollback(pid, reviewer, reason)
            p.status = "rejected"
            self._save(p)
            return p
        if p.status != "pending":
            raise ValueError(f"proposal is {p.status}")
        self._check_reviewer(p, reviewer)
        p.status, p.reviewer, p.reason = "rejected", reviewer, reason
        self._save(p)
        self.audit.append(reviewer, "proposal_rejected", pid)
        return p

    def rollback(self, pid: str, actor: str, reason: str = "") -> KProposal:
        p = self.proposals[pid]
        if p.status != "approved" or pid not in self._undo:
            raise ValueError("only applied proposals can be rolled back")
        self._undo.pop(pid)()
        p.status, p.reason = "rolled_back", reason or p.reason
        self._save(p)
        if p.kind.startswith("ontology_"):
            self._onto_changed()
        self.audit.append(actor, "proposal_rolled_back", pid, {"kind": p.kind})
        return p

    # --- appliers: each returns an undo callable -------------------------------
    def _apply(self, p: KProposal) -> Callable[[], None]:
        pl = p.payload
        if p.kind == "entity":
            if not self.ontology.is_entity_type(pl["type"]):
                raise ValueError(f"unknown entity type {pl['type']}")
            prev = self.store.get_entity(pl["id"])
            self.store.upsert_entity(Entity(**pl))

            def undo_entity() -> None:
                if prev is None:
                    self.store.delete_entity(pl["id"])
                else:
                    self.store.upsert_entity(prev)
            return undo_entity
        if p.kind == "relation":
            s, o = self.store.get_entity(pl["subject"]), self.store.get_entity(str(pl["object"]))
            if not (s and o and self.ontology.check_relation(pl["predicate"], s.type, o.type)):
                raise ValueError("relation violates the ontology or entities are unknown")
            fact = self.store.add_fact(pl["subject"], pl["predicate"], pl["object"],
                                       is_relation=True)
            return lambda: self.store.close_fact(fact.id)
        if p.kind == "ontology_entity_type":
            self.ontology.add_entity_type(pl["name"], pl.get("description", ""))
            return lambda: self.ontology.deprecate(pl["name"])
        if p.kind == "ontology_relation_type":
            self.ontology.add_relation_type(pl["name"], pl["domain"], pl["range"])
            return lambda: self.ontology.deprecate(pl["name"])
        raise ValueError(f"unknown proposal kind {p.kind}")
