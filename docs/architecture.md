# Architecture

Resource.AI adds an enterprise knowledge layer to two unmodified upstream products:
[Open WebUI](https://github.com/open-webui/open-webui) as the user interface and orchestration
surface, and [Utopia](https://github.com/deeplethe/utopia) as the bitemporal knowledge store.
The `core/` Python service sits between them.

## Layers

| Layer | Package | Role |
|---|---|---|
| Experience | Open WebUI + `openwebui/` | Chat, tools, filter, MCP and OpenAPI tool servers |
| API and MCP | `resourceai.api`, `resourceai.mcp` | REST routes and MCP tools over one `Platform` container |
| Security | `resourceai.security` | JWT verification, per-request RBAC/ABAC, service HMAC |
| Intelligence | `rag`, `memory`, `agents`, `llm`, `learning` | Graph RAG, memory tiers, agents, model routing, recursive learning |
| Knowledge | `ontology`, `graph`, `discovery`, `integrations` | Enterprise ontology, graph port, extraction, connectors |
| Governance | `governance` | Audit chain, lineage, sovereignty, compliance, model registry, proposals, explanations |
| Storage | Utopia + Postgres (pgvector) | Persistent graph, documents, vectors |

## Ontology

`ontology/enterprise.yaml` defines 19 entity types (People, Projects, Risks, Suppliers, ...),
15 relation types with domain and range, and the knowledge domains. `Ontology` adds and
deprecates terms with a version history. Agents and the learning loop can only propose changes.

## Recursive learning loop

`LearningEngine.run_cycle` runs: capture outcomes, extract lessons, update relationships, propose
ontology refinements, refresh embeddings, score recommendation quality (acceptance, MRR), apply the
retrain policy, detect emerging risks and opportunities, record feedback, update decision scores.
Ontology changes are proposals that a steward approves or rejects. Rejection rolls back.

## Security

Every request except `/health` needs a bearer JWT or a service HMAC. The middleware maps the first
path segment to a resource type and the HTTP method to an action (GET read, POST/PUT/PATCH write,
DELETE delete), then asks the `PolicyEngine`, which denies by default. Entity routes add ABAC checks
for clearance, project and region. Authorization decisions and mutations land in the hash-chained
audit log, which `/audit` and `/compliance` verify. Secrets come from environment variables only.

## Data flow

```mermaid
flowchart LR
  U[User] --> W[Open WebUI]
  W -- filter: graph context --> C[Resource.AI core API]
  W -- OpenAPI tool server --> C
  W -- MCP --> M[Resource.AI MCP server]
  W -- MCP --> UM[Utopia MCP]
  M --> P[Platform]
  C --> Z[Zero trust + RBAC/ABAC]
  Z --> P
  P --> A[(Audit chain)]
  P --> G[GraphStore port]
  G --> UA[Utopia adapter]
  UA --> UT[(Utopia + Postgres/pgvector)]
  X[ERP CRM Email PM BIM IoT] --> N[Connectors + extractor]
  N -- proposals --> K[Knowledge governance]
  K -- approved --> G
  W -- thumbs feedback --> L[Learning engine]
  L -- lessons, proposals --> G
```

## Ontology and layout

`ontology/` holds the class hierarchy, packs, composition, induction, validation, export and the
semantic layer. `layout/` holds the layered and grouped force engines. ABAC filters entities
before any layout or count is computed. See [ontology-platform.md](ontology-platform.md).

## Deployment

See `deploy/docker-compose.yml` and `deploy/hybrid/README.md`.
