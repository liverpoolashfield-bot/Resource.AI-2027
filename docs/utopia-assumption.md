# Utopia assumption

"Utopia" in this project means [deeplethe/utopia](https://github.com/deeplethe/utopia)
(Apache-2.0, Rust, bitemporal knowledge graph on Postgres with pgvector, per-KB MCP server).
This was an assumption, since the request named only "Utopia".

## What was verified against upstream

- Container image `ghcr.io/deeplethe/utopia`, port 1516, Postgres with pgvector, env vars
  `UTOPIA_DATABASE_URL`, `UTOPIA_BIND_ADDR`, `UTOPIA_DATA_DIR`, `UTOPIA_WEB_DIST`.
- REST prefix `/api/v1/kbs/{kb_id}/...` (entities, search, export, audit, MCP).
- MCP endpoint `POST /api/v1/kbs/{kb_id}/mcp`, JSON-RPC 2.0, bearer personal access token
  (`utp_pat_...`). Tools include `search_chunks`, `find_entities`, `entity_facts`, `neighbors`,
  `paths_between`, `changes`, `remember`.

## What is still assumed

`UtopiaGraphStore` writes entities and facts with `PUT /entities/{id}` and `POST /facts`, and
reads `facts`, `path`, `changes` and `neighbors` under the same prefix. Upstream builds its graph
from documents and a review queue and, as far as inspected, has no generic entity or fact write
endpoint. For production, replace these write calls with document ingestion plus review, or the
MCP `remember` tool. Only `InMemoryGraphStore` is exercised against real behavior in tests; the
Utopia adapter is tested with a mock transport.

## How to swap Utopia

Implement the `GraphStore` protocol in `resourceai/graph/store.py` (for example for Neo4j or
Postgres), then return it from `build_store()` in `resourceai/platform.py` under a new
`RESOURCEAI_STORE` value. Nothing else depends on Utopia. Update the compose `utopia` service and
`deploy/mcp.json`.
