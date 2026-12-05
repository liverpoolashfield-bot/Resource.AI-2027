"""Role and attribute based access control with deny-by-default."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from .audit import AuditLog

CLEARANCE = {"public": 0, "internal": 1, "confidential": 2, "secret": 3}


@dataclass
class Subject:
    id: str
    roles: set[str] = field(default_factory=set)
    attributes: dict = field(default_factory=dict)  # clearance, projects, regions


@dataclass
class Resource:
    type: str
    attributes: dict = field(default_factory=dict)  # classification, project, region


@dataclass
class Decision:
    allowed: bool
    reason: str
    rule: str = ""


@dataclass
class DenyRule:
    name: str
    condition: Callable[[Subject, Resource, str], bool]


class PolicyEngine:
    """role_permissions maps role -> {resource_type: {actions}}; '*' is a wildcard."""

    def __init__(self, role_permissions: dict[str, dict[str, set[str]]] | None = None,
                 audit: AuditLog | None = None) -> None:
        self.role_permissions = role_permissions or {}
        self.deny_rules: list[DenyRule] = []
        self.audit = audit

    def _role_allows(self, subject: Subject, resource: Resource, action: str) -> str | None:
        for role in subject.roles:
            perms = self.role_permissions.get(role, {})
            for rtype in (resource.type, "*"):
                acts = perms.get(rtype, set())
                if action in acts or "*" in acts:
                    return role
        return None

    def decide(self, subject: Subject, resource: Resource, action: str,
               audit: bool = True) -> Decision:
        """Decide and (by default) append an audit event. Bulk filters pass audit=False."""
        d = self._decide(subject, resource, action)
        if self.audit and audit:
            self.audit.append(subject.id, f"authz:{action}", resource.type,
                              {"allowed": d.allowed, "reason": d.reason, "rule": d.rule})
        return d

    def _decide(self, subject: Subject, resource: Resource, action: str) -> Decision:
        for rule in self.deny_rules:
            if rule.condition(subject, resource, action):
                return Decision(False, f"denied by rule {rule.name}", rule.name)
        role = self._role_allows(subject, resource, action)
        if role is None:
            return Decision(False, "no role grants this action (default deny)", "default")
        need = CLEARANCE.get(resource.attributes.get("classification", "public"), 99)
        have = CLEARANCE.get(subject.attributes.get("clearance", "public"), 0)
        if have < need:
            return Decision(False, "insufficient clearance", "clearance")
        project = resource.attributes.get("project")
        if project and project not in subject.attributes.get("projects", []):
            return Decision(False, "not a member of the project", "project_membership")
        region = resource.attributes.get("region")
        if region and region not in subject.attributes.get("regions", []):
            return Decision(False, "data region not permitted for subject", "data_region")
        return Decision(True, f"allowed via role {role}", role)

    def check(self, subject: Subject, resource: Resource, action: str) -> None:
        d = self.decide(subject, resource, action)
        if not d.allowed:
            raise PermissionError(d.reason)
