"""Registry of external MCP integrations, configured from deploy/mcp.json.

Secrets are never stored in the file: a value like "${UTOPIA_TOKEN}" is resolved from the
environment when the config is loaded, and loading fails if the variable is missing.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_CONFIG = Path(__file__).resolve().parents[3] / "deploy" / "mcp.json"
_VAR = re.compile(r"\$\{([A-Z0-9_]+)\}")


@dataclass
class McpIntegration:
    name: str
    kind: str  # knowledge | erp | crm | email | pm | bim | iot
    url: str = ""
    command: list[str] = field(default_factory=list)
    headers: dict[str, str] = field(default_factory=dict)
    enabled: bool = True
    description: str = ""

    @property
    def transport(self) -> str:
        return "streamable-http" if self.url else "stdio"


def _resolve(value: str, env: dict[str, str]) -> str:
    def sub(m: re.Match) -> str:
        if m.group(1) not in env:
            raise KeyError(f"environment variable {m.group(1)} is not set")
        return env[m.group(1)]
    return _VAR.sub(sub, value)


class McpRegistry:
    def __init__(self, integrations: list[McpIntegration] | None = None) -> None:
        self._items = {i.name: i for i in integrations or []}

    @classmethod
    def load(cls, path: str | Path = DEFAULT_CONFIG, env: dict[str, str] | None = None,
             ) -> McpRegistry:
        env = dict(os.environ) if env is None else env
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        items = []
        for name, spec in data.get("mcpServers", {}).items():
            enabled = spec.get("enabled", True)
            if not enabled:
                items.append(McpIntegration(name, spec.get("kind", "other"), enabled=False,
                                            description=spec.get("description", "")))
                continue
            items.append(McpIntegration(
                name=name, kind=spec.get("kind", "other"),
                url=_resolve(spec.get("url", ""), env),
                command=[_resolve(c, env) for c in spec.get("command", [])],
                headers={k: _resolve(v, env) for k, v in spec.get("headers", {}).items()},
                description=spec.get("description", "")))
        return cls(items)

    def get(self, name: str) -> McpIntegration:
        return self._items[name]

    def enabled(self, kind: str | None = None) -> list[McpIntegration]:
        return [i for i in self._items.values() if i.enabled and kind in (None, i.kind)]

    def names(self) -> list[str]:
        return list(self._items)
