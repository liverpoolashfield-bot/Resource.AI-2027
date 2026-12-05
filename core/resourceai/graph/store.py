"""Graph port and adapters (in-memory, Utopia REST)."""
from __future__ import annotations

import os
from collections import deque
from datetime import datetime
from typing import Protocol

import httpx

from .models import ChangeEvent, Entity, Fact, now


class GraphStore(Protocol):
    def upsert_entity(self, entity: Entity) -> Entity: ...
    def get_entity(self, entity_id: str) -> Entity | None: ...
    def list_entities(self, type: str | None = None) -> list[Entity]: ...
    def add_fact(
        self,
        subject: str,
        predicate: str,
        object: str | float | bool,
        valid_from: datetime | None = None,
        is_relation: bool = False,
        exclusive: bool = False,
    ) -> Fact: ...
    def facts(self, subject: str, as_of: datetime | None = None) -> list[Fact]: ...
    def neighbors(self, entity_id: str, as_of: datetime | None = None) -> list[str]: ...
    def path(
        self, src: str, dst: str, as_of: datetime | None = None, max_depth: int = 6
    ) -> list[str] | None: ...
    def search(self, query: str, limit: int = 10) -> list[Entity]: ...
    def changes(self, since: int = 0) -> list[ChangeEvent]: ...
    def close_fact(self, fact_id: str, at: datetime | None = None) -> None: ...
    def delete_entity(self, entity_id: str) -> None: ...


def _active(f: Fact, t: datetime | None) -> bool:
    if t is None:
        return f.valid_to is None
    return f.valid_from <= t and (f.valid_to is None or t < f.valid_to)


class InMemoryGraphStore:
    def __init__(self) -> None:
        self._entities: dict[str, Entity] = {}
        self._facts: list[Fact] = []
        self._feed: list[ChangeEvent] = []

    def _emit(self, kind: str, ref: str) -> None:
        self._feed.append(ChangeEvent(seq=len(self._feed) + 1, kind=kind, ref=ref))

    def upsert_entity(self, entity: Entity) -> Entity:
        existing = self._entities.get(entity.id)
        if existing:
            entity = entity.model_copy(
                update={"properties": {**existing.properties, **entity.properties}}
            )
        self._entities[entity.id] = entity
        self._emit("entity_upserted", entity.id)
        return entity

    def get_entity(self, entity_id: str) -> Entity | None:
        return self._entities.get(entity_id)

    def list_entities(self, type: str | None = None) -> list[Entity]:
        return [e for e in self._entities.values() if type in (None, e.type)]

    def add_fact(
        self,
        subject: str,
        predicate: str,
        object: str | float | bool,
        valid_from: datetime | None = None,
        is_relation: bool = False,
        exclusive: bool = False,
    ) -> Fact:
        valid_from = valid_from or now()
        if exclusive:
            for f in self._facts:
                if f.subject == subject and f.predicate == predicate and f.valid_to is None:
                    f.valid_to = valid_from
                    self._emit("fact_closed", f.id)
        fact = Fact(
            id=f"f{len(self._facts) + 1}",
            subject=subject,
            predicate=predicate,
            object=object,
            is_relation=is_relation,
            valid_from=valid_from,
        )
        self._facts.append(fact)
        self._emit("fact_added", fact.id)
        return fact

    def facts(self, subject: str, as_of: datetime | None = None) -> list[Fact]:
        return [f for f in self._facts if f.subject == subject and _active(f, as_of)]

    def neighbors(self, entity_id: str, as_of: datetime | None = None) -> list[str]:
        out: list[str] = []
        for f in self._facts:
            if not (f.is_relation and _active(f, as_of)):
                continue
            if f.subject == entity_id:
                out.append(str(f.object))
            elif f.object == entity_id:
                out.append(f.subject)
        return list(dict.fromkeys(out))

    def path(
        self, src: str, dst: str, as_of: datetime | None = None, max_depth: int = 6
    ) -> list[str] | None:
        queue = deque([[src]])
        seen = {src}
        while queue:
            p = queue.popleft()
            if p[-1] == dst:
                return p
            if len(p) > max_depth:
                continue
            for n in self.neighbors(p[-1], as_of):
                if n not in seen:
                    seen.add(n)
                    queue.append([*p, n])
        return None

    def search(self, query: str, limit: int = 10) -> list[Entity]:
        terms = query.lower().split()
        scored = []
        for e in self._entities.values():
            text = f"{e.name} {e.type} {' '.join(map(str, e.properties.values()))}".lower()
            score = sum(text.count(t) for t in terms)
            if score:
                scored.append((score, e))
        scored.sort(key=lambda x: -x[0])
        return [e for _, e in scored[:limit]]

    def changes(self, since: int = 0) -> list[ChangeEvent]:
        return [c for c in self._feed if c.seq > since]

    def close_fact(self, fact_id: str, at: datetime | None = None) -> None:
        for f in self._facts:
            if f.id == fact_id and f.valid_to is None:
                f.valid_to = max(at or now(), f.valid_from)
                self._emit("fact_closed", f.id)

    def delete_entity(self, entity_id: str) -> None:
        if self._entities.pop(entity_id, None) is not None:
            self._emit("entity_deleted", entity_id)


class UtopiaGraphStore:
    """Adapter over the Utopia REST API. Inject `client` in tests.

    The prefix /api/v1/kbs/{kb} is verified upstream. Entity and fact write paths are assumed
    (see docs/utopia-assumption.md).
    """

    def __init__(
        self,
        base_url: str | None = None,
        token: str | None = None,
        kb: str | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        base_url = base_url or os.environ.get("UTOPIA_URL", "http://utopia:1516")
        token = token or os.environ.get("UTOPIA_TOKEN", "")
        self.kb = kb or os.environ.get("UTOPIA_KB", "default")
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._c = client or httpx.Client(base_url=base_url, headers=headers, timeout=30)

    def _p(self, suffix: str) -> str:
        return f"/api/v1/kbs/{self.kb}/{suffix}"

    def _get(self, suffix: str, **params):
        r = self._c.get(self._p(suffix), params={k: v for k, v in params.items() if v is not None})
        r.raise_for_status()
        return r.json()

    def upsert_entity(self, entity: Entity) -> Entity:
        r = self._c.put(self._p(f"entities/{entity.id}"), json=entity.model_dump(mode="json"))
        r.raise_for_status()
        return Entity(**r.json())

    def get_entity(self, entity_id: str) -> Entity | None:
        r = self._c.get(self._p(f"entities/{entity_id}"))
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return Entity(**r.json())

    def list_entities(self, type: str | None = None) -> list[Entity]:
        return [Entity(**e) for e in self._get("entities", type=type)]

    def add_fact(
        self,
        subject: str,
        predicate: str,
        object: str | float | bool,
        valid_from: datetime | None = None,
        is_relation: bool = False,
        exclusive: bool = False,
    ) -> Fact:
        body = {
            "subject": subject,
            "predicate": predicate,
            "object": object,
            "is_relation": is_relation,
            "exclusive": exclusive,
            "valid_from": (valid_from or now()).isoformat(),
        }
        r = self._c.post(self._p("facts"), json=body)
        r.raise_for_status()
        return Fact(**r.json())

    def facts(self, subject: str, as_of: datetime | None = None) -> list[Fact]:
        data = self._get("facts", subject=subject, as_of=as_of.isoformat() if as_of else None)
        return [Fact(**f) for f in data]

    def neighbors(self, entity_id: str, as_of: datetime | None = None) -> list[str]:
        return list(
            self._get(
                f"entities/{entity_id}/neighbors", as_of=as_of.isoformat() if as_of else None
            )
        )

    def path(
        self, src: str, dst: str, as_of: datetime | None = None, max_depth: int = 6
    ) -> list[str] | None:
        return self._get(
            "path",
            src=src,
            dst=dst,
            max_depth=max_depth,
            as_of=as_of.isoformat() if as_of else None,
        )

    def search(self, query: str, limit: int = 10) -> list[Entity]:
        return [Entity(**e) for e in self._get("search", q=query, limit=limit)]

    def changes(self, since: int = 0) -> list[ChangeEvent]:
        return [ChangeEvent(**c) for c in self._get("changes", since=since)]

    def close_fact(self, fact_id: str, at: datetime | None = None) -> None:
        r = self._c.post(self._p(f"facts/{fact_id}/close"), json={"at": (at or now()).isoformat()})
        r.raise_for_status()

    def delete_entity(self, entity_id: str) -> None:
        r = self._c.delete(self._p(f"entities/{entity_id}"))
        if r.status_code != 404:
            r.raise_for_status()
