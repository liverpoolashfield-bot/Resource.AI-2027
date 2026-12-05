"""Entity and relationship discovery producing proposals (never direct writes)."""
from __future__ import annotations

import re
from typing import Protocol

from pydantic import BaseModel

from ..ontology.registry import Ontology


class Proposal(BaseModel):
    kind: str  # entity | relation
    entity_type: str | None = None
    name: str | None = None
    subject: str | None = None
    predicate: str | None = None
    object: str | None = None
    confidence: float = 0.5
    source: str = "rule"
    status: str = "pending"


class Extractor(Protocol):
    def extract(self, text: str) -> list[Proposal]: ...


class LLMExtractor(Protocol):
    """Pluggable LLM interface: returns raw dicts matching Proposal fields."""

    def complete(self, text: str) -> list[dict]: ...


_PATTERNS = [
    (re.compile(r"\b(?:Project|Proj)\s+([A-Z][\w-]+)"), "Projects"),
    (re.compile(r"\b(?:Supplier|Vendor)\s+([A-Z][\w-]+)"), "Suppliers"),
    (re.compile(r"\b(?:Contractor)\s+([A-Z][\w-]+)"), "Contractors"),
    (re.compile(r"\bRisk\s+(R-?\d+)"), "Risks"),
    (re.compile(r"\bDefect\s+(D-?\d+)"), "Defects"),
]
_REL = re.compile(r"(\b[A-Z][\w-]+) (manages|owns|delivers|mitigates|resolves) ([A-Z][\w-]+)")


class RuleExtractor:
    def __init__(self, ontology: Ontology) -> None:
        self.ontology = ontology

    def extract(self, text: str) -> list[Proposal]:
        out = []
        for pat, typ in _PATTERNS:
            if not self.ontology.is_entity_type(typ):
                continue
            for m in pat.finditer(text):
                out.append(Proposal(kind="entity", entity_type=typ, name=m.group(1), confidence=0.6))
        for m in _REL.finditer(text):
            pred = m.group(2).capitalize()
            if pred in self.ontology.relation_types:
                out.append(Proposal(kind="relation", subject=m.group(1), predicate=pred,
                                    object=m.group(3), confidence=0.4))
        return out


class LLMProposalExtractor:
    def __init__(self, llm: LLMExtractor, ontology: Ontology) -> None:
        self.llm, self.ontology = llm, ontology

    def extract(self, text: str) -> list[Proposal]:
        out = []
        for raw in self.llm.complete(text):
            p = Proposal(**{**raw, "source": "llm"})
            if p.kind == "entity" and not (p.entity_type and self.ontology.is_entity_type(p.entity_type)):
                continue
            if p.kind == "relation" and p.predicate not in self.ontology.relation_types:
                continue
            out.append(p)
        return out
