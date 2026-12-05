"""Hierarchical memory tiers: org > team > project > session."""
from __future__ import annotations

from dataclasses import dataclass

from ..graph.search import Embedder, HashEmbedder, _tokens, cosine

TIERS = ("session", "project", "team", "org")  # narrowest first


@dataclass
class MemoryItem:
    tier: str
    scope: str
    text: str


class HierarchicalMemory:
    def __init__(self, embedder: Embedder | None = None) -> None:
        self.embedder = embedder or HashEmbedder()
        self._items: list[MemoryItem] = []

    def remember(self, tier: str, scope: str, text: str) -> MemoryItem:
        if tier not in TIERS:
            raise ValueError(f"unknown tier {tier}")
        item = MemoryItem(tier, scope, text)
        self._items.append(item)
        return item

    def recall(self, query: str, scopes: dict[str, str], limit: int = 5) -> list[MemoryItem]:
        """scopes maps tier -> scope id the caller belongs to (org implied by 'org' key)."""
        q = self.embedder.embed(query)
        qt = set(_tokens(query))
        scored = []
        for it in self._items:
            if scopes.get(it.tier) != it.scope:
                continue
            rel = cosine(q, self.embedder.embed(it.text)) + len(qt & set(_tokens(it.text)))
            # narrower tiers get a small boost
            scored.append((rel + 0.01 * (len(TIERS) - TIERS.index(it.tier)), it))
        scored.sort(key=lambda x: -x[0])
        return [it for s, it in scored[:limit] if s > 0.05]
