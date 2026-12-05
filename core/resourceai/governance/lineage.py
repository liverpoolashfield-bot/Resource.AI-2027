"""Data lineage graph: source -> transform -> fact."""
from __future__ import annotations

from collections import defaultdict


class LineageGraph:
    def __init__(self) -> None:
        self._nodes: dict[str, dict] = {}
        self._parents: dict[str, list[str]] = defaultdict(list)

    def add_node(self, node_id: str, kind: str, **meta) -> None:
        self._nodes[node_id] = {"kind": kind, **meta}

    def link(self, parent: str, child: str) -> None:
        for n in (parent, child):
            if n not in self._nodes:
                raise KeyError(f"unknown lineage node {n}")
        if parent not in self._parents[child]:
            self._parents[child].append(parent)

    def record(self, source: str, transform: str, fact: str) -> None:
        """Register source -> transform -> fact, creating nodes as needed."""
        for nid, kind in ((source, "source"), (transform, "transform"), (fact, "fact")):
            self._nodes.setdefault(nid, {"kind": kind})
        self.link(source, transform)
        self.link(transform, fact)

    def upstream(self, node_id: str) -> list[str]:
        out: list[str] = []
        stack = list(self._parents.get(node_id, []))
        while stack:
            n = stack.pop()
            if n not in out:
                out.append(n)
                stack.extend(self._parents.get(n, []))
        return out

    def sources(self, node_id: str) -> list[str]:
        return [n for n in self.upstream(node_id) if self._nodes[n]["kind"] == "source"]

    def downstream(self, node_id: str) -> list[str]:
        return [n for n in self._nodes if node_id in self.upstream(n)]
