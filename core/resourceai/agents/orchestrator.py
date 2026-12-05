"""Agent protocol, role agents and a sequential multi-agent orchestrator."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Protocol

from ..governance.audit import AuditLog
from ..governance.rbac_abac import PolicyEngine, Resource, Subject
from ..llm.providers import ModelRouter
from .tools import ToolRegistry

ROLES = {
    "Researcher": "Search the knowledge graph and documents and report findings with evidence.",
    "Ontologist": "Review entities and relations and propose ontology refinements.",
    "Risk Analyst": "Identify, rate and relate risks, defects and mitigations.",
    "Procurement": "Evaluate suppliers, contracts and procurement options.",
    "Lessons Curator": "Curate lessons learned and best practices from outcomes.",
}


class Agent(Protocol):
    name: str

    def run(self, task: str, context: dict) -> str: ...


@dataclass
class RoleAgent:
    name: str
    system_prompt: str
    router: ModelRouter
    registry: ToolRegistry
    tool_names: list[str] = field(default_factory=list)
    subject: Subject | None = None
    policy: PolicyEngine | None = None
    audit: AuditLog | None = None
    data_region: str | None = None
    max_steps: int = 5

    def _authorized(self, tool_name: str) -> bool:
        if self.policy is None:
            return True
        tool = self.registry.tools[tool_name]
        subj = self.subject or Subject(self.name)
        return self.policy.decide(subj, Resource(tool.resource_type), tool.action).allowed

    def run(self, task: str, context: dict) -> str:
        messages = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": f"{task}\n\nContext: {json.dumps(context, default=str)}"},
        ]
        schemas = self.registry.schemas(self.tool_names)
        resp = None
        for _ in range(self.max_steps):
            resp = self.router.chat(messages, schemas, task=self.name,
                                    data_region=self.data_region)
            if not resp.tool_calls:
                return resp.content
            messages.append({"role": "assistant", "content": resp.content, "tool_calls": [
                {"id": c.id, "type": "function",
                 "function": {"name": c.name, "arguments": json.dumps(c.arguments)}}
                for c in resp.tool_calls]})
            for c in resp.tool_calls:
                if c.name not in self.tool_names or c.name not in self.registry.tools:
                    result = {"error": f"tool {c.name} not available to {self.name}"}
                elif not self._authorized(c.name):
                    result = {"error": "forbidden by policy"}
                else:
                    result = self.registry.call(c.name, c.arguments)
                if self.audit:
                    self.audit.append(self.name, "tool_call", c.name, {"args": c.arguments})
                messages.append({"role": "tool", "tool_call_id": c.id,
                                 "content": json.dumps(result, default=str)})
        return resp.content if resp else ""


class Orchestrator:
    """Runs a workflow of role agents in order, passing each result in the shared context."""

    def __init__(self, router: ModelRouter, registry: ToolRegistry,
                 policy: PolicyEngine | None = None, audit: AuditLog | None = None) -> None:
        self.router, self.registry, self.policy, self.audit = router, registry, policy, audit
        self.agents: dict[str, Agent] = {}

    def add_role(self, role: str, tool_names: list[str] | None = None,
                 subject: Subject | None = None, data_region: str | None = None) -> RoleAgent:
        if role not in ROLES:
            raise KeyError(f"unknown role {role}")
        agent = RoleAgent(role, ROLES[role], self.router, self.registry, tool_names or [],
                          subject, self.policy, self.audit, data_region)
        self.agents[role] = agent
        return agent

    def run_workflow(self, task: str, roles: list[str]) -> dict[str, str]:
        context: dict = {}
        for role in roles:
            context[role] = self.agents[role].run(task, dict(context))
            if self.audit:
                self.audit.append("orchestrator", "agent_step", role)
        return context
