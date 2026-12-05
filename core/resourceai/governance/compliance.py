"""Compliance rule monitor producing findings."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ..graph.models import now


@dataclass
class Finding:
    rule: str
    severity: str
    message: str
    at: object = None


@dataclass
class ComplianceRule:
    name: str
    severity: str
    check: Callable[[dict], list[str]]  # context -> violation messages


class ComplianceMonitor:
    def __init__(self, rules: list[ComplianceRule] | None = None) -> None:
        self.rules = list(rules or [])

    def add_rule(self, rule: ComplianceRule) -> None:
        self.rules.append(rule)

    def run(self, context: dict) -> list[Finding]:
        t = now()
        return [Finding(r.name, r.severity, m, t) for r in self.rules for m in r.check(context)]


def audit_chain_rule() -> ComplianceRule:
    def check(ctx: dict) -> list[str]:
        audit = ctx["audit"]
        bad = audit.first_invalid()
        return [] if bad is None else [f"audit chain broken at record {bad}"]
    return ComplianceRule("audit_chain_intact", "critical", check)


def unapproved_models_rule() -> ComplianceRule:
    def check(ctx: dict) -> list[str]:
        reg = ctx["model_registry"]
        return [f"model {m} is in use but not approved" for m in ctx.get("models_in_use", [])
                if reg.get_approved(m) is None]
    return ComplianceRule("approved_models_only", "high", check)


def stale_proposals_rule(max_pending: int = 20) -> ComplianceRule:
    def check(ctx: dict) -> list[str]:
        n = len(ctx["governance"].pending())
        return [f"{n} proposals awaiting review (limit {max_pending})"] if n > max_pending else []
    return ComplianceRule("review_backlog", "medium", check)
