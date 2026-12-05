from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, Field


def now() -> datetime:
    return datetime.now(UTC)


class Entity(BaseModel):
    id: str
    type: str
    name: str
    properties: dict = Field(default_factory=dict)


class Fact(BaseModel):
    """Bitemporal fact. valid_* is world time, recorded_at is system time."""

    id: str
    subject: str
    predicate: str
    object: str | int | float | bool
    is_relation: bool = False
    valid_from: datetime
    valid_to: datetime | None = None
    recorded_at: datetime = Field(default_factory=now)


class ChangeEvent(BaseModel):
    seq: int
    kind: str  # entity_upserted | fact_added | fact_closed
    ref: str
    at: datetime = Field(default_factory=now)
