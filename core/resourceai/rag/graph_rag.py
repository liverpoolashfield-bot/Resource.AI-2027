"""Graph RAG: vector/keyword hits expanded by k-hop neighbourhood."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from ..graph.models import Entity, Fact
from ..graph.search import HybridSearch
from ..graph.store import GraphStore
from ..memory.hierarchy import HierarchicalMemory, MemoryItem


@dataclass
class RagContext:
    seeds: list[Entity] = field(default_factory=list)
    neighbourhood: list[Entity] = field(default_factory=list)
    facts: list[Fact] = field(default_factory=list)
    memories: list[MemoryItem] = field(default_factory=list)

    def render(self) -> str:
        lines = [f"[{e.type}] {e.name} ({e.id})" for e in self.seeds + self.neighbourhood]
        lines += [f"{f.subject} -{f.predicate}-> {f.object}" for f in self.facts if f.is_relation]
        lines += [f"memory/{m.tier}: {m.text}" for m in self.memories]
        return "\n".join(lines)


class GraphRAG:
    def __init__(
        self, store: GraphStore, search: HybridSearch | None = None,
        memory: HierarchicalMemory | None = None,
    ) -> None:
        self.store = store
        self.search = search or HybridSearch(store)
        self.memory = memory

    def retrieve(
        self, query: str, k: int = 3, hops: int = 1, as_of: datetime | None = None,
        scopes: dict[str, str] | None = None,
        visible: Callable[[Entity], bool] | None = None,
    ) -> RagContext:
        """`visible` (entity -> bool) hides entities the caller may not read, with their facts."""
        visible = visible or (lambda _e: True)
        ctx = RagContext(seeds=[e for e, _ in self.search.search(query, limit=k * 4)
                                if visible(e)][:k])
        seen = {e.id for e in ctx.seeds}
        frontier = list(seen)
        for _ in range(hops):
            nxt = []
            for eid in frontier:
                for n in self.store.neighbors(eid, as_of):
                    if n not in seen:
                        seen.add(n)
                        ent = self.store.get_entity(n)
                        if ent and visible(ent):  # hidden nodes are not expanded either
                            nxt.append(n)
                            ctx.neighbourhood.append(ent)
            frontier = nxt
        shown = {e.id for e in ctx.seeds + ctx.neighbourhood}
        for eid in shown:
            ctx.facts.extend(f for f in self.store.facts(eid, as_of)
                             if not f.is_relation or str(f.object) in shown)
        if self.memory and scopes:
            ctx.memories = self.memory.recall(query, scopes)
        return ctx
