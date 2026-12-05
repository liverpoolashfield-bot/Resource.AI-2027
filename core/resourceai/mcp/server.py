"""MCP server exposing Resource.AI tools over stdio or streamable HTTP.

Run: `python -m resourceai.mcp.server --transport stdio|streamable-http`.
Streamable HTTP binds to 127.0.0.1 unless RESOURCEAI_MCP_HOST says otherwise, and requires
the bearer token in RESOURCEAI_MCP_TOKEN when set (put it behind the TLS reverse proxy).
"""
from __future__ import annotations

import argparse
import hmac
import os
from datetime import datetime

from mcp.server.fastmcp import FastMCP

from ..learning.engine import Outcome
from ..platform import Platform


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def create_mcp_server(platform: Platform | None = None, actor: str = "mcp-agent") -> FastMCP:
    p = platform or Platform.create()
    host = os.environ.get("RESOURCEAI_MCP_HOST", "127.0.0.1")
    port = int(os.environ.get("RESOURCEAI_MCP_PORT", "8765"))
    mcp = FastMCP("resourceai", host=host, port=port)

    def audited(tool: str, detail: dict | None = None) -> None:
        p.audit.append(actor, f"mcp:{tool}", tool, detail)

    @mcp.tool()
    def search_knowledge(query: str, limit: int = 5, type: str | None = None) -> list[dict]:
        """Hybrid keyword + semantic search over the enterprise knowledge graph."""
        audited("search_knowledge", {"query": query})
        return p.search_knowledge(query, limit, type)

    @mcp.tool()
    def get_entity_as_of(entity_id: str, as_of: str | None = None) -> dict:
        """Entity with the facts valid at an ISO-8601 timestamp (default: now)."""
        audited("get_entity_as_of", {"entity_id": entity_id})
        return p.entity_as_of(entity_id, _dt(as_of)) or {"error": "entity not found"}

    @mcp.tool()
    def find_path(src: str, dst: str, as_of: str | None = None) -> dict:
        """Shortest relationship path between two entity ids."""
        audited("find_path", {"src": src, "dst": dst})
        return {"path": p.find_path(src, dst, _dt(as_of))}

    @mcp.tool()
    def graph_rag_answer(query: str, k: int = 3, hops: int = 1, as_of: str | None = None) -> dict:
        """Graph RAG retrieval: seed hits plus k-hop neighbourhood, rendered as context."""
        audited("graph_rag_answer", {"query": query})
        return p.graph_rag(query, k, hops, _dt(as_of))

    @mcp.tool()
    def record_outcome(
        id: str, project: str, summary: str, success: bool,
        lessons: list[str] | None = None, risks: list[str] | None = None,
        defects: list[str] | None = None, recommendation_id: str | None = None,
        accepted: bool | None = None, accepted_rank: int | None = None,
    ) -> dict:
        """Record a project or decision outcome (and recommendation feedback) for learning."""
        outcome = Outcome(
            id=id, project=project, summary=summary, success=success, lessons=lessons or [],
            risks=risks or [], defects=defects or [], recommendation_id=recommendation_id,
            accepted=accepted, accepted_rank=accepted_rank)
        return p.record_outcome(outcome, actor)

    @mcp.tool()
    def propose_fact(kind: str, payload: dict, domain: str = "general") -> dict:
        """Propose a graph change (entity, relation, ontology term). It needs human approval."""
        return p.propose(kind, payload, actor, domain)

    @mcp.tool()
    def list_lessons(project: str | None = None, limit: int = 20) -> list[dict]:
        """Lessons learned, optionally for one project."""
        audited("list_lessons", {"project": project})
        return p.lessons(project, limit)

    @mcp.tool()
    def risk_forecast(project: str | None = None) -> dict:
        """Emerging risk signals and decision-support scores from recorded outcomes."""
        audited("risk_forecast", {"project": project})
        return p.risk_forecast(project)

    return mcp


class BearerAuth:
    """ASGI wrapper that rejects requests without the expected bearer token."""

    def __init__(self, app, token: str) -> None:
        self.app, self.token = app, token

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope["headers"])
            got = headers.get(b"authorization", b"").decode()
            if not hmac.compare_digest(got, f"Bearer {self.token}"):
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"text/plain")]})
                await send({"type": "http.response.body", "body": b"unauthorized"})
                return
        await self.app(scope, receive, send)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Resource.AI MCP server")
    ap.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    args = ap.parse_args(argv)
    server = create_mcp_server()
    if args.transport == "stdio":
        server.run("stdio")
        return
    import uvicorn

    app = server.streamable_http_app()
    token = os.environ.get("RESOURCEAI_MCP_TOKEN")
    if token:
        app = BearerAuth(app, token)
    uvicorn.run(app, host=server.settings.host, port=server.settings.port)


if __name__ == "__main__":
    main()
