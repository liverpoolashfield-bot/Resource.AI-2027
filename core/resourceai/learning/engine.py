"""Recursive learning engine: a 10-stage loop run as pipeline stages."""
from __future__ import annotations

import re
from collections import Counter

from pydantic import BaseModel, Field

from ..governance.audit import AuditLog
from ..governance.knowledge_governance import KnowledgeGovernance
from ..graph.models import Entity
from ..graph.search import Embedder, HashEmbedder, entity_text
from ..graph.store import GraphStore
from ..ontology.registry import Ontology


class Outcome(BaseModel):
    """A project/decision outcome captured for learning."""

    id: str
    project: str
    summary: str
    success: bool
    lessons: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)  # Risks entity ids seen
    defects: list[str] = Field(default_factory=list)  # Defects entity ids seen
    relations: list[tuple[str, str, str]] = Field(default_factory=list)  # subj, pred, obj
    observed_types: list[str] = Field(default_factory=list)  # entity types mentioned
    recommendation_id: str | None = None
    accepted: bool | None = None  # feedback on the recommendation
    accepted_rank: int | None = None  # 1-based rank of the accepted item, None if none


class RetrainJobSpec(BaseModel):
    model: str
    reason: str
    new_examples: int
    status: str = "spec_only"  # no real training is performed


class Signal(BaseModel):
    kind: str  # emerging_risk | opportunity
    description: str
    support: int
    items: list[str] = Field(default_factory=list)


class LearningCycleReport(BaseModel):
    cycle: int
    outcomes_captured: int
    lessons_created: list[str]
    best_practices: list[str]
    relationships_added: int
    ontology_proposals: list[str]
    embeddings_refreshed: int
    retrain_jobs: list[RetrainJobSpec]
    acceptance_rate: float | None
    mrr: float | None
    signals: list[Signal]
    feedback_records: int
    decision_scores: dict[str, float]


_STOP = {"the", "a", "an", "of", "to", "and", "in", "on", "for", "with", "was", "were", "is",
         "by", "at", "it", "this", "that", "from", "due", "late", "not"}


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z]{4,}", text.lower()) if w not in _STOP]


class LearningEngine:
    def __init__(
        self,
        store: GraphStore,
        ontology: Ontology,
        governance: KnowledgeGovernance,
        audit: AuditLog | None = None,
        embedder: Embedder | None = None,
        type_threshold: int = 2,
        retrain_threshold: int = 5,
        min_quality: float = 0.5,
        signal_support: int = 2,
        model_name: str = "domain-recommender",
    ) -> None:
        self.store, self.ontology, self.governance = store, ontology, governance
        self.audit = audit or governance.audit
        self.embedder = embedder or HashEmbedder()
        self.type_threshold, self.retrain_threshold = type_threshold, retrain_threshold
        self.min_quality, self.signal_support = min_quality, signal_support
        self.model_name = model_name
        self.outcomes: list[Outcome] = []
        self.feedback: list[dict] = []
        self.embeddings: dict[str, list[float]] = {}
        self.cycles = 0
        self._cursor = 0
        self._examples_since_retrain = 0
        self._proposed_types: set[str] = set()

    # --- the pipeline ----------------------------------------------------------
    def run_cycle(self, outcomes: list[Outcome]) -> LearningCycleReport:
        self.cycles += 1
        self.capture(outcomes)
        lessons, best = self.extract_lessons(outcomes)
        added = self.update_relationships(outcomes, lessons)
        proposals = self.propose_ontology_refinements(outcomes)
        refreshed = self.refresh_embeddings()
        quality = self.score_quality(outcomes)
        jobs = self.retrain_policy(len(lessons), quality["acceptance_rate"], quality["mrr"])
        signals = self.detect_signals()
        records = self.record_feedback(outcomes)
        scores = self.decision_scores()
        self.audit.append("learning-engine", "learning_cycle", str(self.cycles),
                          {"lessons": len(lessons), "proposals": len(proposals)})
        return LearningCycleReport(
            cycle=self.cycles, outcomes_captured=len(outcomes), lessons_created=lessons,
            best_practices=best, relationships_added=added, ontology_proposals=proposals,
            embeddings_refreshed=refreshed, retrain_jobs=jobs, signals=signals,
            feedback_records=records, decision_scores=scores, **quality,
        )

    # 1
    def capture(self, outcomes: list[Outcome]) -> None:
        self.outcomes.extend(outcomes)
        for o in outcomes:
            self.audit.append("learning-engine", "outcome_captured", o.id, {"success": o.success})

    # 2
    def extract_lessons(self, outcomes: list[Outcome]) -> tuple[list[str], list[str]]:
        ids, best = [], []
        for o in outcomes:
            for i, text in enumerate(o.lessons, start=1):
                lid = f"lesson:{o.id}:{i}"
                self.store.upsert_entity(Entity(
                    id=lid, type="LessonsLearned", name=text[:60],
                    properties={"text": text, "outcome": o.id, "project": o.project,
                                "best_practice": o.success},
                ))
                ids.append(lid)
                if o.success:
                    best.append(lid)
        return ids, best

    # 3
    def update_relationships(self, outcomes: list[Outcome], lessons: list[str]) -> int:
        added = 0

        def rel(s: str, p: str, o: str) -> None:
            nonlocal added
            st, ot = self.store.get_entity(s), self.store.get_entity(o)
            if not (st and ot and self.ontology.check_relation(p, st.type, ot.type)):
                return
            if any(f.predicate == p and f.object == o for f in self.store.facts(s)):
                return
            self.store.add_fact(s, p, o, is_relation=True)
            added += 1

        by_outcome = {o.id: o for o in outcomes}
        for lid in lessons:
            o = by_outcome[lid.split(":")[1]]
            for target in [o.project, *o.risks, *o.defects]:
                rel(lid, "References", target)
        for o in outcomes:
            for s, p, obj in o.relations:
                rel(s, p, obj)
        return added

    # 4
    def propose_ontology_refinements(self, outcomes: list[Outcome]) -> list[str]:
        counts = Counter(t for o in self.outcomes for t in o.observed_types
                         if not self.ontology.is_entity_type(t))
        ids = []
        for term, n in counts.items():
            if n >= self.type_threshold and term not in self._proposed_types:
                p = self.governance.submit(
                    "ontology_entity_type",
                    {"name": term, "description": f"Observed {n} times in outcomes"},
                    proposer="learning-engine", domain="ontology",
                )
                self._proposed_types.add(term)
                ids.append(p.id)
        return ids

    # 5
    def refresh_embeddings(self) -> int:
        events = self.store.changes(self._cursor)
        if events:
            self._cursor = events[-1].seq
        changed = {e.ref for e in events if e.kind == "entity_upserted"}
        n = 0
        for eid in changed:
            ent = self.store.get_entity(eid)
            if ent:
                self.embeddings[eid] = self.embedder.embed(entity_text(ent))
                n += 1
        return n

    # 6
    def retrain_policy(self, new_lessons: int, acceptance: float | None,
                       mrr: float | None) -> list[RetrainJobSpec]:
        self._examples_since_retrain += new_lessons
        reason = None
        if self._examples_since_retrain >= self.retrain_threshold:
            reason = f"{self._examples_since_retrain} new examples since last retrain"
        elif acceptance is not None and acceptance < self.min_quality:
            reason = f"acceptance rate {acceptance:.2f} below {self.min_quality}"
        if reason is None:
            return []
        job = RetrainJobSpec(model=self.model_name, reason=reason,
                             new_examples=self._examples_since_retrain)
        self._examples_since_retrain = 0
        return [job]

    # 7
    def score_quality(self, outcomes: list[Outcome]) -> dict[str, float | None]:
        fb = [o for o in outcomes if o.recommendation_id and o.accepted is not None]
        if not fb:
            return {"acceptance_rate": None, "mrr": None}
        acc = sum(1 for o in fb if o.accepted) / len(fb)
        rr = [1 / o.accepted_rank if o.accepted and o.accepted_rank else 0.0 for o in fb]
        return {"acceptance_rate": round(acc, 3), "mrr": round(sum(rr) / len(rr), 3)}

    # 8
    def detect_signals(self) -> list[Signal]:
        out: list[Signal] = []
        pairs: Counter = Counter()
        for o in self.outcomes:
            for r, d in {(r, d) for r in o.risks for d in o.defects}:
                pairs[(r, d)] += 1
        for (r, d), n in pairs.items():
            if n >= self.signal_support:
                out.append(Signal(kind="emerging_risk", support=n, items=[r, d],
                                  description=f"Risk {r} co-occurs with defect {d} in {n} outcomes"))
        words: Counter = Counter()
        for o in self.outcomes:
            if not o.success:
                words.update({w for t in o.lessons for w in _words(t)})
        for w, n in words.items():
            if n >= self.signal_support + 1:
                out.append(Signal(kind="emerging_risk", support=n, items=[w],
                                  description=f"'{w}' recurs in lessons of failed outcomes ({n})"))
        wins: Counter = Counter()
        for o in self.outcomes:
            if o.success:
                wins.update({w for t in o.lessons for w in _words(t)})
        for w, n in wins.items():
            if n >= self.signal_support + 1:
                out.append(Signal(kind="opportunity", support=n, items=[w],
                                  description=f"'{w}' recurs in lessons of successful outcomes ({n})"))
        return out

    # 9
    def record_feedback(self, outcomes: list[Outcome]) -> int:
        n = 0
        for o in outcomes:
            if o.recommendation_id:
                self.feedback.append({"recommendation": o.recommendation_id, "outcome": o.id,
                                      "accepted": o.accepted, "rank": o.accepted_rank,
                                      "success": o.success})
                n += 1
        return n

    # 10
    def decision_scores(self) -> dict[str, float]:
        """Per-project score in [0, 1]: success rate, lesson volume, and open risk load."""
        per: dict[str, list[Outcome]] = {}
        for o in self.outcomes:
            per.setdefault(o.project, []).append(o)
        scores = {}
        for proj, os_ in per.items():
            success = sum(o.success for o in os_) / len(os_)
            lessons = min(sum(len(o.lessons) for o in os_) / 5, 1.0)
            risk = min(len({r for o in os_ for r in o.risks}) / 5, 1.0)
            scores[proj] = round(0.6 * success + 0.2 * lessons + 0.2 * (1 - risk), 3)
        return scores
