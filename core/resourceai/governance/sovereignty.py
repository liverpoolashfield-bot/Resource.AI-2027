"""Data residency controls: block cross-region model calls."""
from __future__ import annotations

from .audit import AuditLog


class SovereigntyViolation(PermissionError):
    pass


class SovereigntyPolicy:
    """allowed maps a data region to the set of regions where it may be processed."""

    def __init__(self, allowed: dict[str, set[str]] | None = None,
                 audit: AuditLog | None = None, strict: bool = False) -> None:
        self.allowed = allowed or {}
        self.audit = audit
        self.strict = strict  # strict: data without a region label is denied

    def permits(self, data_region: str | None, target_region: str | None) -> bool:
        if data_region is None:
            return not self.strict
        return target_region is not None and target_region in (
            self.allowed.get(data_region, {data_region}) | {data_region}
        )

    def check_model_call(self, data_region: str | None, model_region: str | None,
                         actor: str = "system", model: str = "") -> None:
        ok = self.permits(data_region, model_region)
        if self.audit:
            self.audit.append(actor, "sovereignty_check", model,
                              {"data_region": data_region, "model_region": model_region,
                               "allowed": ok})
        if not ok:
            raise SovereigntyViolation(
                f"data from {data_region} may not be sent to a model in {model_region}"
            )
