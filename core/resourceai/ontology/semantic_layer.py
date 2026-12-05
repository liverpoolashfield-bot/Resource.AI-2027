"""Semantic layer: a typed, read-only model of the ontology joined with the live graph.

Used by the UI and by agents to learn what exists (classes, properties, relations, how many
entities, examples) without reading the graph itself.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable

from ..graph.models import Entity
from ..graph.store import GraphStore
from .registry import Ontology

Visible = Callable[[Entity], bool]
EXAMPLES = 3


def build_semantic_model(ontology: Ontology, store: GraphStore,
                         visible: Visible | None = None) -> dict:
    ents = [e for e in sorted(store.list_entities(), key=lambda e: e.id)
            if visible is None or visible(e)]
    by_id = {e.id: e for e in ents}
    direct = Counter(e.type for e in ents)
    members: dict[str, list[Entity]] = {}
    for e in ents:
        for t in [e.type, *ontology.ancestors(e.type)]:
            members.setdefault(t, []).append(e)
    usage: Counter[str] = Counter()
    for e in ents:
        for f in store.facts(e.id):
            if f.is_relation and str(f.object) in by_id:
                usage[f.predicate] += 1

    classes = []
    for t in sorted(ontology.entity_types.values(), key=lambda t: t.name):
        if t.deprecated:
            continue
        props = ontology.all_properties(t.name)
        classes.append({
            "name": t.name, "description": t.description, "parent": t.parent,
            "children": sorted(c.name for c in ontology.entity_types.values()
                               if c.parent == t.name and not c.deprecated),
            "properties": [{"name": p.name, "datatype": p.datatype, "required": p.required,
                            "enum": p.enum, "inherited": p.name not in t.properties}
                           for p in sorted(props.values(), key=lambda p: p.name)],
            "count": direct.get(t.name, 0),
            "count_with_subclasses": len(members.get(t.name, [])),
            "examples": [{"id": e.id, "name": e.name}
                         for e in members.get(t.name, [])[:EXAMPLES]],
        })
    relations = [{"name": r.name, "domain": r.domain, "range": r.range,
                  "cardinality": r.cardinality, "inverse": r.inverse,
                  "usage": usage.get(r.name, 0)}
                 for r in sorted(ontology.relation_types.values(), key=lambda r: r.name)
                 if not r.deprecated]
    known = {c["name"] for c in classes}
    return {
        "ontology": {"version": ontology.version, "pack": ontology.pack,
                     "namespace": ontology.namespace},
        "classes": classes,
        "relations": relations,
        "knowledge_domains": list(ontology.knowledge_domains),
        "totals": {"entities": len(ents), "classes": len(classes),
                   "relations": len(relations), "relation_facts": sum(usage.values())},
        "unmodeled_types": sorted(t for t in direct if t not in known),
        "unmodeled_relations": sorted(p for p in usage if p not in
                                      {r["name"] for r in relations}),
    }
