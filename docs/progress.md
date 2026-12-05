# Progress log

## 2026-12-05

- Scaffolded the core package, enterprise ontology, graph port with in-memory and Utopia adapters,
  hybrid search, Graph RAG, hierarchical memory, connectors and extraction.
- Added the recursive learning engine, agents and LLM providers, governance modules and the
  zero-trust middleware.
- Added the REST API with RBAC/ABAC and audit, the MCP server (8 tools), Open WebUI tool and
  filter, Docker Compose, Helm skeleton, hybrid overlays and docs.
- Verified Utopia's real REST prefix and MCP endpoint against upstream and corrected the adapter.

## 2026-12-06

- Added deterministic layout engines (layered, grouped force), schema layout, the semantic layer
  model, `/layout/*` and `/semantic/model` routes, MCP tool `get_semantic_model` and
  `docs/ontology-platform.md`.

- Added durable governance state: a `StatePort` with a stdlib SQLite adapter, selected by
  `RESOURCEAI_STATE_DB`. The hash-chained audit log, proposals, stewards and ontology versions
  survive restarts. Ontology snapshots (`v<N>`, `induced-<N>`) are usable in `/ontology/diff`.

- Added [code-reference.md](code-reference.md) and [analysis.md](analysis.md): module, REST, MCP and
  configuration reference, plus a review of strengths, weaknesses, prioritised improvements and
  three confirmed defects (outcome ids with `:`, entity overwrite via `POST /entities`,
  `GET /proposals` payload exposure). No product code changed.
