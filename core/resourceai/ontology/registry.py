"""Ontology loader, validator and versioned extension API."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

DEFAULT_PATH = Path(__file__).with_name("enterprise.yaml")
DEFAULT_NAMESPACE = "https://resource.ai/ontology/"


class OntologyError(ValueError):
    pass


DATATYPES = ("string", "number", "boolean", "date", "ref")
CARDINALITIES = ("one", "many")


@dataclass
class Property:
    name: str
    datatype: str = "string"
    required: bool = False
    enum: list | None = None


@dataclass
class RelationType:
    name: str
    domain: list[str]
    range: list[str]
    deprecated: bool = False
    cardinality: str | None = None
    inverse: str | None = None


@dataclass
class EntityType:
    name: str
    description: str = ""
    deprecated: bool = False
    parent: str | None = None
    properties: dict[str, Property] = field(default_factory=dict)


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
    namespace: str = DEFAULT_NAMESPACE
    pack: str = "core"

    # --- loading / validation -------------------------------------------------
    @classmethod
    def from_dict(cls, data: dict, validate: bool = True) -> Ontology:
        """Build an ontology. `validate=False` allows fragments (packs, overlays) that refer
        to types defined in another pack; validate the composed result instead."""
        onto = cls(version=int(data.get("version", 1)),
                   namespace=data.get("namespace", DEFAULT_NAMESPACE),
                   pack=data.get("pack", "core"))
        for name, spec in (data.get("entity_types") or {}).items():
            spec = spec or {}
            props: dict[str, Property] = {}
            for pname, pspec in (spec.get("properties") or {}).items():
                if isinstance(pspec, str):
                    pspec = {"datatype": pspec}
                pspec = pspec or {}
                enum = pspec.get("enum")
                props[pname] = Property(pname, pspec.get("datatype", "string"),
                                        bool(pspec.get("required", False)),
                                        list(enum) if enum else None)
            onto.entity_types[name] = EntityType(
                name, spec.get("description", ""), bool(spec.get("deprecated", False)),
                spec.get("parent"), props)
        for name, spec in (data.get("relation_types") or {}).items():
            spec = spec or {}
            onto.relation_types[name] = RelationType(
                name, list(spec.get("domain", [])), list(spec.get("range", [])),
                bool(spec.get("deprecated", False)), spec.get("cardinality"),
                spec.get("inverse"))
        onto.knowledge_domains = list(data.get("knowledge_domains") or [])
        if validate:
            onto.validate()
        return onto

    def to_state(self) -> dict:
        """Full JSON-safe snapshot (including deprecated terms and history) for persistence.
        `from_dict(state, validate=False)` plus `history` restores it."""
        return {
            "version": self.version, "namespace": self.namespace, "pack": self.pack,
            "knowledge_domains": list(self.knowledge_domains),
            "entity_types": {
                n: {"description": t.description, "deprecated": t.deprecated,
                    "parent": t.parent,
                    "properties": {pn: {"datatype": pr.datatype, "required": pr.required,
                                        "enum": pr.enum} for pn, pr in t.properties.items()}}
                for n, t in self.entity_types.items()},
            "relation_types": {
                n: {"domain": list(r.domain), "range": list(r.range),
                    "deprecated": r.deprecated, "cardinality": r.cardinality,
                    "inverse": r.inverse}
                for n, r in self.relation_types.items()},
            "history": [vars(h) for h in self.history],
        }

    @classmethod
    def from_state(cls, state: dict) -> Ontology:
        onto = cls.from_dict(state, validate=False)
        onto.history = [VersionRecord(**h) for h in state.get("history", [])]
        return onto

    def restore(self, other: Ontology) -> None:
        """Replace this ontology's content in place (services hold a reference to it)."""
        self.entity_types, self.relation_types = other.entity_types, other.relation_types
        self.knowledge_domains, self.namespace = other.knowledge_domains, other.namespace
        self.pack, self.version, self.history = other.pack, other.version, other.history

    @classmethod
    def load(cls, path: str | Path = DEFAULT_PATH) -> Ontology:
        with open(path, encoding="utf-8") as fh:
            return cls.from_dict(yaml.safe_load(fh))

    def validate(self) -> None:
        if not self.entity_types:
            raise OntologyError("ontology has no entity types")
        for et in self.entity_types.values():
            if et.parent is not None and et.parent not in self.entity_types:
                raise OntologyError(f"type {et.name} has unknown parent {et.parent}")
            for prop in et.properties.values():
                if prop.datatype not in DATATYPES:
                    raise OntologyError(
                        f"property {et.name}.{prop.name} has bad datatype {prop.datatype}")
        for et in self.entity_types.values():
            self._check_cycle(et.name)
        for rel in self.relation_types.values():
            if not rel.domain or not rel.range:
                raise OntologyError(f"relation {rel.name} needs domain and range")
            for t in rel.domain + rel.range:
                if t not in self.entity_types:
                    raise OntologyError(f"relation {rel.name} references unknown type {t}")
            if rel.cardinality is not None and rel.cardinality not in CARDINALITIES:
                raise OntologyError(f"relation {rel.name} has bad cardinality {rel.cardinality}")
            if rel.inverse is not None and rel.inverse not in self.relation_types:
                raise OntologyError(f"relation {rel.name} has unknown inverse {rel.inverse}")

    def _check_cycle(self, name: str) -> None:
        seen = {name}
        cur = self.entity_types[name].parent
        while cur is not None:
            if cur in seen:
                raise OntologyError(f"subclass cycle through {cur}")
            seen.add(cur)
            cur = self.entity_types[cur].parent if cur in self.entity_types else None

    # --- queries ---------------------------------------------------------------
    def is_entity_type(self, name: str) -> bool:
        t = self.entity_types.get(name)
        return t is not None and not t.deprecated

    def ancestors(self, name: str) -> list[str]:
        """Parents from nearest to farthest (empty for roots and unknown types)."""
        out: list[str] = []
        cur = self.entity_types[name].parent if name in self.entity_types else None
        while cur is not None and cur not in out:
            out.append(cur)
            cur = self.entity_types[cur].parent if cur in self.entity_types else None
        return out

    def is_a(self, name: str, ancestor: str) -> bool:
        return name == ancestor or ancestor in self.ancestors(name)

    def all_properties(self, name: str) -> dict[str, Property]:
        """Own and inherited properties; a subclass declaration overrides its parent's."""
        out: dict[str, Property] = {}
        for t in reversed([name, *self.ancestors(name)]):
            if t in self.entity_types:
                out.update(self.entity_types[t].properties)
        return out

    def check_relation(self, relation: str, subject_type: str, object_type: str) -> bool:
        rel = self.relation_types.get(relation)
        if rel is None or rel.deprecated:
            return False
        return (any(self.is_a(subject_type, d) for d in rel.domain)
                and any(self.is_a(object_type, r) for r in rel.range))

    # --- versioned extension API ----------------------------------------------
    def _bump(self, change: str, term: str, kind: str) -> int:
        self.version += 1
        self.history.append(VersionRecord(self.version, change, term, kind))
        return self.version

    def add_entity_type(self, name: str, description: str = "", parent: str | None = None,
                        properties: list[Property] | None = None) -> int:
        if name in self.entity_types:
            raise OntologyError(f"entity type {name} exists")
        if parent is not None and parent not in self.entity_types:
            raise OntologyError(f"unknown parent {parent}")
        for prop in properties or []:
            if prop.datatype not in DATATYPES:
                raise OntologyError(f"bad datatype {prop.datatype}")
        self.entity_types[name] = EntityType(
            name, description, parent=parent, properties={p.name: p for p in properties or []})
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
