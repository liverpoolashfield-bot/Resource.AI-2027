"""Plain-string exporters for JSON-LD and OWL (Turtle). Deprecated terms are omitted."""
from __future__ import annotations

import re

from .registry import Ontology

XSD = {"string": "xsd:string", "number": "xsd:decimal", "boolean": "xsd:boolean",
       "date": "xsd:dateTime"}


def _local(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_\-]", "_", name)


def _prop_local(cls: str, prop: str) -> str:
    return f"{_local(cls)}_{_local(prop)}"


def _live(o: Ontology) -> tuple[list, list]:
    return ([t for t in o.entity_types.values() if not t.deprecated],
            [r for r in o.relation_types.values() if not r.deprecated])


def to_jsonld(o: Ontology) -> dict:
    types, rels = _live(o)
    graph: list[dict] = []
    for t in types:
        node: dict = {"@id": _local(t.name), "@type": "owl:Class", "rdfs:label": t.name}
        if t.description:
            node["rdfs:comment"] = t.description
        if t.parent and not o.entity_types[t.parent].deprecated:
            node["rdfs:subClassOf"] = {"@id": _local(t.parent)}
        graph.append(node)
        for p in t.properties.values():
            pnode: dict = {"@id": _prop_local(t.name, p.name), "rdfs:label": p.name,
                           "rdfs:domain": {"@id": _local(t.name)}}
            if p.datatype == "ref":
                pnode["@type"] = "owl:ObjectProperty"
            else:
                pnode["@type"] = "owl:DatatypeProperty"
                pnode["rdfs:range"] = {"@id": XSD[p.datatype]}
            graph.append(pnode)
    live = {r.name for r in rels}
    for r in rels:
        node = {"@id": _local(r.name), "@type": "owl:ObjectProperty", "rdfs:label": r.name,
                "rdfs:domain": [{"@id": _local(d)} for d in r.domain],
                "rdfs:range": [{"@id": _local(x)} for x in r.range]}
        if r.cardinality == "one":
            node["@type"] = ["owl:ObjectProperty", "owl:FunctionalProperty"]
        if r.inverse and r.inverse in live:
            node["owl:inverseOf"] = {"@id": _local(r.inverse)}
        graph.append(node)
    return {
        "@context": {"@vocab": o.namespace, "owl": "http://www.w3.org/2002/07/owl#",
                     "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
                     "xsd": "http://www.w3.org/2001/XMLSchema#"},
        "@id": o.namespace.rstrip("/#"),
        "@type": "owl:Ontology",
        "owl:versionInfo": str(o.version),
        "@graph": graph,
    }


def _lit(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def _union(names: list[str]) -> str:
    if len(names) == 1:
        return f":{_local(names[0])}"
    return "[ a owl:Class ; owl:unionOf ( " + " ".join(f":{_local(n)}" for n in names) + " ) ]"


def to_turtle(o: Ontology) -> str:
    types, rels = _live(o)
    lines = [
        f"@prefix : <{o.namespace}> .",
        "@prefix owl: <http://www.w3.org/2002/07/owl#> .",
        "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .",
        "@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .",
        "",
        f"<{o.namespace.rstrip('/#')}> a owl:Ontology ; owl:versionInfo {_lit(str(o.version))} .",
        "",
    ]
    for t in types:
        parts = ["a owl:Class", f"rdfs:label {_lit(t.name)}"]
        if t.description:
            parts.append(f"rdfs:comment {_lit(t.description)}")
        if t.parent and not o.entity_types[t.parent].deprecated:
            parts.append(f"rdfs:subClassOf :{_local(t.parent)}")
        lines.append(f":{_local(t.name)} " + " ;\n    ".join(parts) + " .")
        for p in t.properties.values():
            kind = "owl:ObjectProperty" if p.datatype == "ref" else "owl:DatatypeProperty"
            pp = [f"a {kind}", f"rdfs:label {_lit(p.name)}", f"rdfs:domain :{_local(t.name)}"]
            if p.datatype != "ref":
                pp.append(f"rdfs:range {XSD[p.datatype]}")
            lines.append(f":{_prop_local(t.name, p.name)} " + " ;\n    ".join(pp) + " .")
    live = {r.name for r in rels}
    for r in rels:
        kinds = "owl:ObjectProperty" + (", owl:FunctionalProperty" if r.cardinality == "one"
                                        else "")
        parts = [f"a {kinds}", f"rdfs:label {_lit(r.name)}",
                 f"rdfs:domain {_union(r.domain)}", f"rdfs:range {_union(r.range)}"]
        if r.inverse and r.inverse in live:
            parts.append(f"owl:inverseOf :{_local(r.inverse)}")
        lines.append(f":{_local(r.name)} " + " ;\n    ".join(parts) + " .")
    return "\n".join(lines) + "\n"
