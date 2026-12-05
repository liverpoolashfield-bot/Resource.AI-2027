# Resource.AI Enterprise Intelligence Platform

Python FastAPI core service (`core/`) composed with upstream Open WebUI and Utopia containers (neither is forked).
The core holds the enterprise ontology, a bitemporal graph port (in-memory and Utopia adapters), hybrid search, Graph RAG, ingestion connectors and entity discovery.

    make install && make test && make lint

## Docs

- [docs/code-reference.md](docs/code-reference.md): package, REST, MCP, data model and configuration reference.
- [docs/analysis.md](docs/analysis.md): strengths, weaknesses, prioritised improvements and defects for ontology-driven decision support and automation.
- Also: [architecture](docs/architecture.md), [governance](docs/governance.md), [ontology platform](docs/ontology-platform.md), [roadmap](docs/roadmap.md), [progress](docs/progress.md).
