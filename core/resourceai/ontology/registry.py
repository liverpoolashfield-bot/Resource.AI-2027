"""Ontology loader, validator and versioned extension API."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

DEFAULT_PATH = Path(__file__).with_name("enterprise.yaml")


class OntologyError(ValueError):
    pass


@dataclass
class RelationType:
    name: str
    domain: list[str]
    range: list[str]
    deprecated: bool = False


@dataclass
class EntityType:
    name: str
    description: str = ""
    deprecated: bool = False


@dataclass
class VersionRecord:
    version: int
    change: str
    term: str
    kind: str


@dataclass
class Ontology:
    version: int = 1
    entity_types: dict[str, EntityType] = field(default_factory=dict)
    relation_types: dict[str, RelationType] = field(default_factory=dict)
    knowledge_domains: list[str] = field(default_factory=list)
    history: list[VersionRecord] = field(default_factory=list)

    # --- loading / validation -------------------------------------------------
    @classmethod
    def from_dict(cls, data: dict) -> Ontology:
        onto = cls(version=int(data.get("version", 1)))
        for name, spec in (data.get("entity_types") or {}).items():
            onto.entity_types[name] = EntityType(name, (spec or {}).get("description", ""))
        for name, spec in (data.get("relation_types") or {}).items():
            spec = spec or {}
            onto.relation_types[name] = RelationType(
                name, list(spec.get("domain", [])), list(spec.get("range", []))
            )
        onto.knowledge_domains = list(data.get("knowledge_domains") or [])
        onto.validate()
        return onto

    @classmethod
    def load(cls, path: str | Path = DEFAULT_PATH) -> Ontology:
        with open(path, encoding="utf-8") as fh:
            return cls.from_dict(yaml.safe_load(fh))

    def validate(self) -> None:
        if not self.entity_types:
            raise OntologyError("ontology has no entity types")
        for rel in self.relation_types.values():
            if not rel.domain or not rel.range:
                raise OntologyError(f"relation {rel.name} needs domain and range")
            for t in rel.domain + rel.range:
                if t not in self.entity_types:
                    raise OntologyError(f"relation {rel.name} references unknown type {t}")

    # --- queries ---------------------------------------------------------------
    def is_entity_type(self, name: str) -> bool:
        t = self.entity_types.get(name)
        return t is not None and not t.deprecated

    def check_relation(self, relation: str, subject_type: str, object_type: str) -> bool:
        rel = self.relation_types.get(relation)
        if rel is None or rel.deprecated:
            return False
        return subject_type in rel.domain and object_type in rel.range

    # --- versioned extension API ----------------------------------------------
    def _bump(self, change: str, term: str, kind: str) -> int:
        self.version += 1
        self.history.append(VersionRecord(self.version, change, term, kind))
        return self.version

    def add_entity_type(self, name: str, description: str = "") -> int:
        if name in self.entity_types:
            raise OntologyError(f"entity type {name} exists")
        self.entity_types[name] = EntityType(name, description)
        return self._bump("add", name, "entity")

    def add_relation_type(self, name: str, domain: list[str], range: list[str]) -> int:
        if name in self.relation_types:
            raise OntologyError(f"relation type {name} exists")
        rel = RelationType(name, list(domain), list(range))
        for t in rel.domain + rel.range:
            if t not in self.entity_types:
                raise OntologyError(f"unknown type {t}")
        if not rel.domain or not rel.range:
            raise OntologyError("domain and range required")
        self.relation_types[name] = rel
        return self._bump("add", name, "relation")

    def deprecate(self, name: str) -> int:
        if name in self.entity_types:
            self.entity_types[name].deprecated = True
            return self._bump("deprecate", name, "entity")
        if name in self.relation_types:
            self.relation_types[name].deprecated = True
            return self._bump("deprecate", name, "relation")
        raise OntologyError(f"unknown term {name}")
