"""Hybrid keyword + embedding search."""
from __future__ import annotations

import hashlib
import math
import re
from typing import Protocol

from .models import Entity
from .store import GraphStore


class Embedder(Protocol):
    def embed(self, text: str) -> list[float]: ...


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


class HashEmbedder:
    """Deterministic bag-of-words hashing embedder, for tests and offline use."""

    def __init__(self, dim: int = 128) -> None:
        self.dim = dim

    def embed(self, text: str) -> list[float]:
        v = [0.0] * self.dim
        for t in _tokens(text):
            h = int(hashlib.md5(t.encode()).hexdigest(), 16)
            v[h % self.dim] += 1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def entity_text(e: Entity) -> str:
    return f"{e.name} {e.type} {' '.join(map(str, e.properties.values()))}"


class HybridSearch:
    def __init__(self, store: GraphStore, embedder: Embedder | None = None, alpha: float = 0.5):
        self.store = store
        self.embedder = embedder or HashEmbedder()
        self.alpha = alpha  # weight of the vector score

    def search(self, query: str, limit: int = 10, type: str | None = None) -> list[tuple[Entity, float]]:
        q_terms = set(_tokens(query))
        q_vec = self.embedder.embed(query)
        scored = []
        for e in self.store.list_entities(type):
            text = entity_text(e)
            terms = set(_tokens(text))
            kw = len(q_terms & terms) / len(q_terms) if q_terms else 0.0
            vec = max(cosine(q_vec, self.embedder.embed(text)), 0.0)
            score = (1 - self.alpha) * kw + self.alpha * vec
            if score > 0:
                scored.append((e, score))
        scored.sort(key=lambda x: -x[1])
        return scored[:limit]
