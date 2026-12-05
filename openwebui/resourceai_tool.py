"""
title: Resource.AI Knowledge Tools
author: Resource.AI
version: 0.1.0
description: Query the enterprise knowledge graph, Graph RAG, lessons and risk forecasts.
requirements: requests
license: Apache-2.0
"""

import requests
from pydantic import BaseModel, Field


class Tools:
    class Valves(BaseModel):
        CORE_URL: str = Field("http://resourceai-core:8000", description="Resource.AI core URL")
        API_TOKEN: str = Field("", description="Bearer JWT issued for this tool (role: analyst)")
        TIMEOUT: int = Field(30, description="HTTP timeout in seconds")

    def __init__(self):
        self.valves = self.Valves()

    def _call(self, method: str, path: str, **kw):
        r = requests.request(
            method,
            self.valves.CORE_URL.rstrip("/") + path,
            headers={"Authorization": f"Bearer {self.valves.API_TOKEN}"},
            timeout=self.valves.TIMEOUT,
            **kw,
        )
        if r.status_code >= 400:
            return {"error": r.status_code, "detail": r.text[:500]}
        return r.json()

    def search_knowledge(self, query: str, limit: int = 5) -> str:
        """Search the enterprise knowledge graph (projects, risks, suppliers, lessons...)."""
        return str(self._call("GET", "/search", params={"q": query, "limit": limit}))

    def graph_rag_context(self, query: str, hops: int = 1) -> str:
        """Retrieve graph context (entities, neighbours, relations) relevant to a question."""
        out = self._call("POST", "/graphrag/query", json={"query": query, "hops": hops})
        return out["context"] if isinstance(out, dict) and "context" in out else str(out)

    def entity_as_of(self, entity_id: str, as_of: str = "") -> str:
        """Get an entity and its facts as they were at an ISO-8601 date (default now)."""
        params = {"as_of": as_of} if as_of else {}
        return str(self._call("GET", f"/entities/{entity_id}", params=params))

    def semantic_model(self) -> str:
        """Describe the knowledge graph: classes, properties, relations, counts, examples."""
        return str(self._call("GET", "/semantic/model"))

    def record_outcome(
        self, id: str, project: str, summary: str, success: bool, lessons: str = ""
    ) -> str:
        """Record a project outcome. Lessons are separated by semicolons."""
        outcome = {
            "id": id,
            "project": project,
            "summary": summary,
            "success": success,
            "lessons": [x.strip() for x in lessons.split(";") if x.strip()],
        }
        return str(self._call("POST", "/learning/cycle", json={"outcomes": [outcome]}))
