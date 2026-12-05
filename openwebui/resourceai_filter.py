"""
title: Resource.AI Graph Context and Feedback
author: Resource.AI
version: 0.1.0
description: Inject Graph RAG context into prompts and send thumbs feedback to the learning loop.
requirements: requests
license: Apache-2.0
"""

import requests
from pydantic import BaseModel, Field


class Filter:
    class Valves(BaseModel):
        priority: int = Field(0, description="Filter order")
        CORE_URL: str = Field("http://resourceai-core:8000", description="Resource.AI core URL")
        API_TOKEN: str = Field("", description="Bearer JWT for the core API")
        HOPS: int = Field(1, description="Graph neighbourhood hops")
        PROJECT: str = Field("general", description="Project id used when logging feedback")
        TIMEOUT: int = Field(15, description="HTTP timeout in seconds")

    def __init__(self):
        self.valves = self.Valves()

    def _post(self, path: str, payload: dict):
        return requests.post(
            self.valves.CORE_URL.rstrip("/") + path,
            json=payload,
            headers={"Authorization": f"Bearer {self.valves.API_TOKEN}"},
            timeout=self.valves.TIMEOUT,
        )

    def inlet(self, body: dict, __user__: dict | None = None) -> dict:
        """Prepend graph context for the last user message as a system message."""
        messages = body.get("messages", [])
        question = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
        if not isinstance(question, str) or not question:
            return body
        try:
            r = self._post("/graphrag/query", {"query": question, "hops": self.valves.HOPS})
            context = r.json().get("context", "") if r.ok else ""
        except requests.RequestException:
            context = ""  # fail open for answers; the core still enforces access control
        if context:
            note = "Enterprise knowledge graph context (cite entity ids):\n" + context
            body["messages"] = [{"role": "system", "content": note}, *messages]
        return body

    def outlet(self, body: dict, __user__: dict | None = None) -> dict:
        """Forward thumbs up/down on the last assistant message to the learning loop.

        Open WebUI stores a rating on a message as `annotation.rating` (1 or -1). When the
        outlet body carries it, it is sent as recommendation feedback; otherwise nothing
        is sent.
        """
        for m in reversed(body.get("messages", [])):
            if m.get("role") != "assistant":
                continue
            rating = (m.get("annotation") or {}).get("rating")
            if rating in (1, -1):
                accepted = rating == 1
                outcome = {
                    "id": f"chat:{body.get('chat_id', m.get('id', 'unknown'))}",
                    "project": self.valves.PROJECT,
                    "summary": "Chat answer feedback",
                    "success": accepted,
                    "recommendation_id": m.get("id", "answer"),
                    "accepted": accepted,
                    "accepted_rank": 1 if accepted else None,
                }
                try:
                    self._post("/learning/cycle", {"outcomes": [outcome]})
                except requests.RequestException:
                    pass
            break
        return body
