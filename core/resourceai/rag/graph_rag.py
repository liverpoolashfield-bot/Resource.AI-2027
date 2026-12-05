"""Graph RAG: vector/keyword hits expanded by k-hop neighbourhood."""
from __future__ import annotations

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
    ) -> RagContext:
        ctx = RagContext(seeds=[e for e, _ in self.search.search(query, limit=k)])
        seen = {e.id for e in ctx.seeds}
        frontier = list(seen)
        for _ in range(hops):
            nxt = []
            for eid in frontier:
                for n in self.store.neighbors(eid, as_of):
                    if n not in seen:
                        seen.add(n)
                        nxt.append(n)
                        ent = self.store.get_entity(n)
                        if ent:
                            ctx.neighbourhood.append(ent)
            frontier = nxt
        for eid in seen:
            ctx.facts.extend(self.store.facts(eid, as_of))
        if self.memory and scopes:
            ctx.memories = self.memory.recall(query, scopes)
        return ctx
