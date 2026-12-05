"""Layout of the knowledge graph and of the ontology schema."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from typing import Literal

from ..graph.models import Entity
from ..graph.store import GraphStore
from ..ontology.registry import Ontology
from .engines import force_layout, layered_layout

Visible = Callable[[Entity], bool]
MAX_LIMIT = 500


def layout_graph(store: GraphStore, ontology: Ontology, engine: Literal["layered", "force"],
                 type: str | None = None, limit: int = 100,
                 visible: Visible | None = None) -> dict:
    """Entities hidden by `visible` are removed before any position is computed."""
    limit = max(1, min(limit, MAX_LIMIT))
    ents = [e for e in sorted(store.list_entities(type), key=lambda e: e.id)
            if visible is None or visible(e)][:limit]
    ids = {e.id for e in ents}
    edges = sorted({(f.subject, str(f.object), f.predicate)
                    for e in ents for f in store.facts(e.id)
                    if f.is_relation and str(f.object) in ids})
    pairs = [(a, b) for a, b, _ in edges]
    groups = {e.id: e.type for e in ents}
    if engine == "force":
        pos = force_layout(sorted(ids), pairs, groups)
        layers: dict[str, int] = {}
    else:
        pos, layers = layered_layout(sorted(ids), pairs)
    nodes = []
    for e in ents:
        node = {"id": e.id, "name": e.name, "type": e.type, "group": e.type,
                "x": pos[e.id][0], "y": pos[e.id][1]}
        if engine == "layered":
            node["layer"] = layers[e.id]
        nodes.append(node)
    return {"engine": engine, "nodes": nodes,
            "edges": [{"source": a, "target": b, "predicate": p} for a, b, p in edges],
            "groups": sorted({e.type for e in ents})}


def layout_schema(ontology: Ontology) -> dict:
    """Classes as nodes (parents above children), relations as edges domain -> range."""
    classes = sorted(t.name for t in ontology.entity_types.values() if not t.deprecated)
    known = set(classes)
    hier = [(t.parent, t.name) for t in ontology.entity_types.values()
            if not t.deprecated and t.parent in known]
    pos, layers = layered_layout(classes, hier)
    edges = [{"source": p, "target": c, "predicate": "subClassOf", "kind": "hierarchy"}
             for p, c in sorted(hier)]
    rel = defaultdict(list)
    for r in sorted(ontology.relation_types.values(), key=lambda r: r.name):
        if r.deprecated:
            continue
        for d in sorted(r.domain):
            for g in sorted(r.range):
                if d in known and g in known:
                    rel[r.name].append((d, g))
    for name in sorted(rel):
        edges += [{"source": d, "target": g, "predicate": name, "kind": "relation"}
                  for d, g in rel[name]]
    return {"engine": "layered",
            "nodes": [{"id": c, "name": c, "type": "Class", "group": ontology.entity_types[c].parent or c,
                       "layer": layers[c], "x": pos[c][0], "y": pos[c][1]} for c in classes],
            "edges": edges}
