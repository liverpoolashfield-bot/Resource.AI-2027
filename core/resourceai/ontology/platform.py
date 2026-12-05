"""Ontology platform: pack registry, composition, diff, induction from a graph and validation."""
from __future__ import annotations

import copy
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import yaml

from ..graph.models import Entity
from ..graph.store import GraphStore
from .registry import (
    DEFAULT_PATH,
    EntityType,
    Ontology,
    OntologyError,
    Property,
    RelationType,
)

PACK_DIR = Path(__file__).with_name("packs")
Visible = Callable[[Entity], bool]


class OntologyConflict(OntologyError):
    def __init__(self, conflicts: list[str]) -> None:
        super().__init__("; ".join(conflicts))
        self.conflicts = conflicts


def _load_fragment(path: Path, name: str | None = None) -> Ontology:
    with open(path, encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if name:
        data.setdefault("pack", name)
    return Ontology.from_dict(data, validate=False)


def load_overlay(source: str | Path | dict) -> Ontology:
    """Load an organization overlay from a YAML path or a dict. It may refer to base types."""
    if isinstance(source, dict):
        return Ontology.from_dict(source, validate=False)
    return _load_fragment(Path(source))


class PackRegistry:
    """Industry packs shipped in ontology/packs plus the `core` ontology (enterprise.yaml)."""

    def __init__(self, pack_dir: Path = PACK_DIR) -> None:
        self.pack_dir = pack_dir
        self._extra: dict[str, Ontology] = {}

    def names(self) -> list[str]:
        found = {p.stem for p in self.pack_dir.glob("*.yaml")}
        return sorted({"core", *found, *self._extra})

    def get(self, name: str) -> Ontology:
        if name in self._extra:
            return copy.deepcopy(self._extra[name])
        if name == "core":
            return _load_fragment(DEFAULT_PATH, "core")
        path = self.pack_dir / f"{name}.yaml"
        if "/" in name or "\\" in name or not path.is_file():
            raise OntologyError(f"unknown pack {name}")
        return _load_fragment(path, name)

    def register(self, name: str, ontology: Ontology) -> None:
        self._extra[name] = copy.deepcopy(ontology)

    def describe(self) -> list[dict]:
        out = []
        for n in self.names():
            o = self.get(n)
            out.append({"name": n, "namespace": o.namespace,
                        "entity_types": len(o.entity_types),
                        "relation_types": len(o.relation_types)})
        return out

    def compose_names(self, names: list[str], *overlays: Ontology) -> Ontology:
        if not names:
            raise OntologyError("at least one pack is required")
        return compose(self.get(names[0]), *[self.get(n) for n in names[1:]], *overlays)


def _prop_conflicts(owner: str, a: Property, b: Property) -> list[str]:
    out = []
    if a.datatype != b.datatype:
        out.append(f"property {owner}.{a.name} datatype {a.datatype} vs {b.datatype}")
    if a.required != b.required:
        out.append(f"property {owner}.{a.name} required {a.required} vs {b.required}")
    if (a.enum or None) != (b.enum or None):
        out.append(f"property {owner}.{a.name} enum differs")
    return out


def compose(base: Ontology, *overlays: Ontology) -> Ontology:
    """Merge overlays onto base. Identical redefinitions are fine; contradictions raise
    OntologyConflict listing every one. The result is validated."""
    out = copy.deepcopy(base)
    packs = [base.pack]
    conflicts: list[str] = []
    for ov in overlays:
        packs.append(ov.pack)
        for name, et in ov.entity_types.items():
            cur = out.entity_types.get(name)
            if cur is None:
                out.entity_types[name] = copy.deepcopy(et)
                continue
            if cur.parent != et.parent:
                conflicts.append(f"type {name} parent {cur.parent} vs {et.parent} ({ov.pack})")
            for pname, prop in et.properties.items():
                if pname in cur.properties:
                    conflicts += _prop_conflicts(name, cur.properties[pname], prop)
                else:
                    cur.properties[pname] = copy.deepcopy(prop)
            cur.deprecated = cur.deprecated or et.deprecated
            cur.description = cur.description or et.description
        for name, rel in ov.relation_types.items():
            rcur = out.relation_types.get(name)
            if rcur is None:
                out.relation_types[name] = copy.deepcopy(rel)
                continue
            if set(rcur.domain) != set(rel.domain) or set(rcur.range) != set(rel.range):
                conflicts.append(f"relation {name} domain/range differs ({ov.pack})")
            if rcur.cardinality != rel.cardinality:
                conflicts.append(
                    f"relation {name} cardinality {rcur.cardinality} vs {rel.cardinality}")
            if rcur.inverse != rel.inverse:
                conflicts.append(f"relation {name} inverse {rcur.inverse} vs {rel.inverse}")
            rcur.deprecated = rcur.deprecated or rel.deprecated
        for d in ov.knowledge_domains:
            if d not in out.knowledge_domains:
                out.knowledge_domains.append(d)
        out.namespace = ov.namespace
    if conflicts:
        raise OntologyConflict(conflicts)
    out.pack = "+".join(packs)
    out.validate()
    return out


def _terms(o: Ontology) -> dict[str, tuple[str, bool]]:
    terms = {f"entity:{n}": ("entity", t.deprecated) for n, t in o.entity_types.items()}
    terms.update({f"relation:{n}": ("relation", r.deprecated)
                  for n, r in o.relation_types.items()})
    return terms


def _signature(o: Ontology, key: str) -> object:
    kind, name = key.split(":", 1)
    if kind == "entity":
        t = o.entity_types[name]
        return (t.parent, sorted((p.name, p.datatype, p.required, tuple(p.enum or ()))
                                 for p in t.properties.values()))
    r = o.relation_types[name]
    return (sorted(r.domain), sorted(r.range), r.cardinality, r.inverse)


def diff(a: Ontology, b: Ontology) -> dict:
    """Terms added, removed, newly deprecated or changed going from `a` to `b`."""
    ta, tb = _terms(a), _terms(b)
    return {
        "added": sorted(k for k in tb if k not in ta),
        "removed": sorted(k for k in ta if k not in tb),
        "deprecated": sorted(k for k in tb if k in ta and tb[k][1] and not ta[k][1]),
        "changed": sorted(k for k in tb if k in ta and _signature(a, k) != _signature(b, k)),
    }


# --- induction ------------------------------------------------------------------------
def infer_datatype(value: object) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if (isinstance(value, str) and len(value) >= 10 and value[4] == "-"
            and _datatype_ok("date", value)):
        return "date"
    return "string"


@dataclass
class Induction:
    ontology: Ontology
    parent_suggestions: list[dict] = field(default_factory=list)
    entity_counts: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict:
        o = self.ontology
        return {
            "entity_types": {
                n: {"count": self.entity_counts.get(n, 0),
                    "properties": {p.name: {"datatype": p.datatype, "required": p.required}
                                   for p in t.properties.values()}}
                for n, t in o.entity_types.items()},
            "relation_types": {n: {"domain": r.domain, "range": r.range,
                                   "cardinality": r.cardinality}
                               for n, r in o.relation_types.items()},
            "parent_suggestions": self.parent_suggestions,
        }


def _values(store: GraphStore, e: Entity) -> dict[str, object]:
    vals = {k: v for k, v in e.properties.items() if k != "access"}
    for f in store.facts(e.id):
        if not f.is_relation and f.valid_to is None:
            vals[f.predicate] = f.object
    return vals


def induce(store: GraphStore, visible: Visible | None = None) -> Induction:
    """Infer types, properties, relation domain/range/cardinality and parent suggestions."""
    ents = [e for e in store.list_entities() if visible is None or visible(e)]
    by_type: dict[str, list[Entity]] = defaultdict(list)
    for e in ents:
        by_type[e.type].append(e)
    types: dict[str, EntityType] = {}
    for tname, group in sorted(by_type.items()):
        seen: dict[str, list[object]] = defaultdict(list)
        counts: dict[str, int] = defaultdict(int)
        for e in group:
            for k, v in _values(store, e).items():
                seen[k].append(v)
                counts[k] += 1
        props = {}
        for k, vs in sorted(seen.items()):
            kinds = {infer_datatype(v) for v in vs}
            dt = kinds.pop() if len(kinds) == 1 else "string"
            props[k] = Property(k, dt, counts[k] == len(group))
        types[tname] = EntityType(tname, f"Induced from {len(group)} entities", properties=props)
    dom: dict[str, set[str]] = defaultdict(set)
    rng: dict[str, set[str]] = defaultdict(set)
    per_subject: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    ids = {e.id: e for e in ents}
    for e in ents:
        for f in store.facts(e.id):
            if not f.is_relation or f.valid_to is not None:
                continue
            other = ids.get(str(f.object))
            if other is None:
                continue
            dom[f.predicate].add(e.type)
            rng[f.predicate].add(other.type)
            per_subject[f.predicate][e.id] += 1
    rels = {}
    for pred in sorted(dom):
        card = "one" if max(per_subject[pred].values()) == 1 else "many"
        rels[pred] = RelationType(pred, sorted(dom[pred]), sorted(rng[pred]), cardinality=card)
    onto = Ontology(entity_types=types, relation_types=rels, pack="induced")
    if types:
        onto.validate()
    return Induction(onto, _suggest_parents(types), {t: len(g) for t, g in by_type.items()})


def _suggest_parents(types: dict[str, EntityType]) -> list[dict]:
    """A type whose properties strictly include another type's is a subclass candidate."""
    out = []
    for child, ct in types.items():
        cp = set(ct.properties)
        best: tuple[int, str] | None = None
        for parent, pt in types.items():
            pp = set(pt.properties)
            if parent != child and pp and pp < cp and (best is None or len(pp) > best[0]):
                best = (len(pp), parent)
        if best:
            out.append({"child": child, "parent": best[1],
                        "reason": "child properties are a strict superset of parent properties"})
    return out


# --- validation -----------------------------------------------------------------------
def _datatype_ok(dt: str, v: object) -> bool:
    if dt == "number":
        return isinstance(v, int | float) and not isinstance(v, bool)
    if dt == "boolean":
        return isinstance(v, bool)
    if dt in ("string", "ref"):
        return isinstance(v, str)
    if dt == "date":
        if not isinstance(v, str):
            return False
        try:
            datetime.fromisoformat(v)
            return True
        except ValueError:
            return False
    return False


def _violation(code: str, ref: str, message: str) -> dict:
    return {"code": code, "ref": ref, "message": message}


def validate_graph(store: GraphStore, ontology: Ontology,
                   visible: Visible | None = None) -> list[dict]:
    """Check entities and relation facts against the ontology."""
    out: list[dict] = []
    ents = {e.id: e for e in store.list_entities() if visible is None or visible(e)}
    for e in ents.values():
        et = ontology.entity_types.get(e.type)
        if et is None:
            out.append(_violation("unknown_type", e.id, f"unknown entity type {e.type}"))
            continue
        if et.deprecated:
            out.append(_violation("deprecated_type", e.id, f"type {e.type} is deprecated"))
        vals = _values(store, e)
        for pname, prop in ontology.all_properties(e.type).items():
            if pname not in vals:
                if prop.required:
                    out.append(_violation("missing_required", e.id,
                                          f"{e.type}.{pname} is required"))
                continue
            v = vals[pname]
            if not _datatype_ok(prop.datatype, v):
                out.append(_violation("bad_datatype", e.id,
                                      f"{e.type}.{pname} expects {prop.datatype}"))
            elif prop.datatype == "ref" and v not in ents:
                out.append(_violation("dangling_ref", e.id, f"{e.type}.{pname} -> {v}"))
            elif prop.enum and v not in prop.enum:
                out.append(_violation("bad_enum", e.id,
                                      f"{e.type}.{pname} must be one of {prop.enum}"))
    for e in ents.values():
        counts: dict[str, int] = defaultdict(int)
        for f in store.facts(e.id):
            if not f.is_relation or f.valid_to is not None:
                continue
            other = ents.get(str(f.object))
            rel = ontology.relation_types.get(f.predicate)
            if rel is None or rel.deprecated:
                out.append(_violation("unknown_relation", f.id, f"unknown relation {f.predicate}"))
                continue
            if other is None:
                continue
            if not ontology.check_relation(f.predicate, e.type, other.type):
                out.append(_violation(
                    "relation_domain_range", f.id,
                    f"{f.predicate} does not allow {e.type} -> {other.type}"))
            counts[f.predicate] += 1
        for pred, n in counts.items():
            rel = ontology.relation_types[pred]
            if rel.cardinality == "one" and n > 1:
                out.append(_violation("cardinality", e.id,
                                      f"{pred} allows one target, found {n}"))
    return out
