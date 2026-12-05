"""Hash-chained, append-only audit trail."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime

from pydantic import BaseModel, Field

from ..graph.models import now

GENESIS = "0" * 64


class AuditEvent(BaseModel):
    seq: int
    ts: datetime = Field(default_factory=now)
    actor: str
    action: str
    resource: str
    detail: dict = Field(default_factory=dict)
    prev_hash: str
    hash: str = ""

    def compute_hash(self) -> str:
        body = self.model_dump(mode="json", exclude={"hash"})
        raw = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(raw.encode()).hexdigest()


class AuditLog:
    def __init__(self, store=None) -> None:
        """`store` is an optional StatePort; events are written through and reloaded as-is
        (no validation on load, so tampering shows up in `verify`)."""
        self._store = store
        self._events: list[AuditEvent] = (
            [AuditEvent.model_validate(r) for r in store.load_audit()] if store else [])

    @property
    def events(self) -> list[AuditEvent]:
        return self._events

    def append(self, actor: str, action: str, resource: str, detail: dict | None = None):
        prev = self._events[-1].hash if self._events else GENESIS
        ev = AuditEvent(
            seq=len(self._events) + 1, actor=actor, action=action, resource=resource,
            detail=detail or {}, prev_hash=prev,
        )
        ev.hash = ev.compute_hash()
        if self._store:  # persist first so a failed write leaves memory and disk in step
            self._store.save_audit(ev.seq, ev.model_dump(mode="json"))
        self._events.append(ev)
        return ev

    def first_invalid(self) -> int | None:
        """Return the seq of the first broken record, or None when the chain is intact."""
        prev = GENESIS
        for i, ev in enumerate(self._events, start=1):
            if ev.seq != i or ev.prev_hash != prev or ev.hash != ev.compute_hash():
                return i
            prev = ev.hash
        return None

    def verify(self) -> bool:
        return self.first_invalid() is None
