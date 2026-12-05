# Resource.AI Enterprise Intelligence Platform

Python FastAPI core service (`core/`) composed with upstream Open WebUI and Utopia containers (neither is forked).
The core holds the enterprise ontology, a bitemporal graph port (in-memory and Utopia adapters), hybrid search, Graph RAG, ingestion connectors and entity discovery.

    make install && make test && make lint
