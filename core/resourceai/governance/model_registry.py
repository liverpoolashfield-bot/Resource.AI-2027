"""Model governance: versions, approval state, eval metrics, risk tier."""
from __future__ import annotations

from dataclasses import dataclass, field

RISK_TIERS = ("low", "medium", "high")


@dataclass
class ModelVersion:
    name: str
    version: str
    risk_tier: str = "medium"
    region: str = "global"
    state: str = "draft"  # draft | approved | rejected | retired
    metrics: dict[str, float] = field(default_factory=dict)
    registered_by: str = ""
    approved_by: str = ""


class ModelRegistry:
    def __init__(self, min_metrics: dict[str, float] | None = None) -> None:
        self._models: dict[tuple[str, str], ModelVersion] = {}
        self.min_metrics = min_metrics or {"accuracy": 0.8}

    def register(self, name: str, version: str, risk_tier: str = "medium",
                 region: str = "global", registered_by: str = "") -> ModelVersion:
        if risk_tier not in RISK_TIERS:
            raise ValueError(f"risk tier must be one of {RISK_TIERS}")
        if (name, version) in self._models:
            raise ValueError("model version already registered")
        mv = ModelVersion(name, version, risk_tier, region, registered_by=registered_by)
        self._models[(name, version)] = mv
        return mv

    def get(self, name: str, version: str) -> ModelVersion:
        return self._models[(name, version)]

    def record_eval(self, name: str, version: str, metrics: dict[str, float]) -> None:
        self.get(name, version).metrics.update(metrics)

    def approve(self, name: str, version: str, approver: str) -> ModelVersion:
        mv = self.get(name, version)
        if mv.risk_tier != "low":
            if approver == mv.registered_by:
                raise PermissionError("approver must differ from registrant")
            for k, floor in self.min_metrics.items():
                if mv.metrics.get(k, -1.0) < floor:
                    raise ValueError(f"metric {k} below required {floor}")
        mv.state, mv.approved_by = "approved", approver
        return mv

    def reject(self, name: str, version: str) -> None:
        self.get(name, version).state = "rejected"

    def retire(self, name: str, version: str) -> None:
        self.get(name, version).state = "retired"

    def get_approved(self, name: str) -> ModelVersion | None:
        ok = [m for (n, _), m in self._models.items() if n == name and m.state == "approved"]
        return ok[-1] if ok else None
