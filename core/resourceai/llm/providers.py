"""LLM provider abstraction over OpenAI-compatible endpoints, plus routing."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from ..governance.sovereignty import SovereigntyPolicy


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class LLMResponse:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)


class LLMProvider(Protocol):
    name: str
    region: str

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> LLMResponse: ...


class OpenAICompatProvider:
    """Any /chat/completions endpoint. API key is read from the named env variable."""

    def __init__(self, name: str, base_url: str, model: str, api_key_env: str | None = None,
                 region: str = "global", client: httpx.Client | None = None) -> None:
        self.name, self.model, self.region = name, model, region
        headers = {}
        key = os.environ.get(api_key_env, "") if api_key_env else ""
        if key:
            headers["Authorization"] = f"Bearer {key}"
        self._c = client or httpx.Client(base_url=base_url, headers=headers, timeout=120)

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> LLMResponse:
        body: dict = {"model": self.model, "messages": messages}
        if tools:
            body["tools"] = tools
        r = self._c.post("/chat/completions", json=body)
        r.raise_for_status()
        msg = r.json()["choices"][0]["message"]
        calls = [
            ToolCall(c["id"], c["function"]["name"], json.loads(c["function"]["arguments"] or "{}"))
            for c in msg.get("tool_calls") or []
        ]
        return LLMResponse(msg.get("content") or "", calls)


# Public OpenAI-compatible endpoints. Claude and Gemini expose compatibility layers.
PRESETS = {
    "gpt": ("https://api.openai.com/v1", "OPENAI_API_KEY"),
    "claude": ("https://api.anthropic.com/v1", "ANTHROPIC_API_KEY"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
    "deepseek": ("https://api.deepseek.com/v1", "DEEPSEEK_API_KEY"),
    "llama-ollama": ("http://ollama:11434/v1", None),
}


def make_provider(preset: str, model: str, region: str = "global",
                  base_url: str | None = None, client: httpx.Client | None = None):
    url, key_env = PRESETS[preset]
    return OpenAICompatProvider(preset, base_url or url, model, key_env, region, client)


class FakeProvider:
    """Scripted provider for tests. `script` items are LLMResponse objects, used in order."""

    def __init__(self, script: list[LLMResponse] | None = None, name: str = "fake",
                 region: str = "global") -> None:
        self.name, self.region = name, region
        self.script = list(script or [])
        self.calls: list[list[dict]] = []

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> LLMResponse:
        self.calls.append(messages)
        if self.script:
            return self.script.pop(0)
        return LLMResponse(content=f"[{self.name}] ok")


class ModelRouter:
    """Routes tasks to a provider; small domain models take precedence for their tasks."""

    def __init__(self, default: LLMProvider, sovereignty: SovereigntyPolicy | None = None) -> None:
        self.default = default
        self.domain_models: dict[str, LLMProvider] = {}
        self.sovereignty = sovereignty

    def register_domain_model(self, task: str, provider: LLMProvider) -> None:
        self.domain_models[task] = provider

    def route(self, task: str | None = None, data_region: str | None = None) -> LLMProvider:
        candidates = []
        if task in self.domain_models:
            candidates.append(self.domain_models[task])
        candidates.append(self.default)
        for p in candidates:
            if self.sovereignty is None or self.sovereignty.permits(data_region, p.region):
                return p
        if self.sovereignty:
            self.sovereignty.check_model_call(data_region, candidates[-1].region,
                                              model=candidates[-1].name)
        return candidates[-1]

    def chat(self, messages: list[dict], tools: list[dict] | None = None,
             task: str | None = None, data_region: str | None = None) -> LLMResponse:
        p = self.route(task, data_region)
        if self.sovereignty:
            self.sovereignty.check_model_call(data_region, p.region, model=p.name)
        return p.chat(messages, tools)
