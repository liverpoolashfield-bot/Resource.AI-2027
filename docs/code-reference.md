# Code reference

Reference for `core/resourceai`, verified against the code at commit `b3a43ff` (2026-12-06). Paths are relative to `core/resourceai/` unless stated. For the analysis of strengths, weaknesses and improvements see [analysis.md](analysis.md).

## 1. Wiring status

`Platform.create()` (`platform.py:101-128`) is the composition root. REST (`api/app.py`) and MCP (`mcp/server.py`) both call into one `Platform`.

| Package | Wired into Platform | Reachable from REST | Reachable from MCP | Notes |
|---|---|---|---|---|
| `graph` | yes | yes | yes | store, models, hybrid search |
| `ontology` | yes | yes | yes | registry, packs, validation, export, semantic layer |
| `governance` (audit, rbac_abac, knowledge_governance, lineage, compliance, explain) | yes | yes | partly | MCP uses policy, audit and proposals only |
| `governance/model_registry.py` | created, empty | `/compliance` only | no | nothing registers a model |
| `governance/sovereignty.py` | no | no | no | only used by `llm.ModelRouter` |
| `rag`, `memory` | yes | `/graphrag/query` | `graph_rag_answer` | memory is never written or recalled (see 3.6) |
| `learning` | yes | `/learning/cycle` | `record_outcome`, `risk_forecast`, `list_lessons` | |
| `layout` | yes | `/layout/*` | no | |
| `storage` | optional | n/a | n/a | SQLite when `RESOURCEAI_STATE_DB` is set |
| `security` | API only | middleware on every route except `/health` | no (static bearer token instead) | |
| `integrations` | no | no | no | library only, every `fetch()` raises `NotImplementedError` |
| `discovery` | no | no | no | library only, nothing converts `Proposal` to `KProposal` |
| `agents` | no | no | no | library only |
| `llm` | no | no | no | library only |
| `mcp/clients.py` | no | no | no | library only, reads `deploy/mcp.json` |

## 2. REST API

Defined in `api/app.py`. 27 operations, matching `core/openapi.json`. The resource type is the first path segment (`security/zerotrust.py`, `ZeroTrustMiddleware.dispatch`). The action is derived from the HTTP method: GET and HEAD are `read`, POST, PUT and PATCH are `write`, DELETE is `delete`. POST to `/proposals/{pid}/approve` or `/reject` is `approve`. Roles come from `DEFAULT_ROLE_PERMISSIONS` (`platform.py:44-59`).

Roles that pass the middleware check, by role: `admin` (everything), `steward` (read of all read types, plus write on entities, facts, ontology, learning, graphrag, explain; approve and write on proposals; read on audit and compliance), `analyst` (read of all read types, plus graphrag, explain and proposals write), `service` (read of all read types, plus graphrag and explain write), `agent` (read on search and entities, write on graphrag and proposals).

| Method | Path | operation_id | Resource:action | Roles allowed | What it does |
|---|---|---|---|---|---|
| GET | `/health` | `health` | public | anyone | Status and ontology version. Skips authn. |
| GET | `/ontology` | `get_ontology` | ontology:read | admin, steward, analyst, service | Live ontology: entity types, relation domain/range, knowledge domains, history, snapshot labels. |
| GET | `/ontology/packs` | `list_ontology_packs` | ontology:read | same | Lists `core` plus packs in `ontology/packs/`. |
| POST | `/ontology/compose` | `compose_ontology` | ontology:write | admin, steward | Composes packs and an optional overlay. `apply=true` additionally requires the `admin` role and rejects changes that add validation violations (409). Otherwise returns a diff. |
| POST | `/ontology/induce` | `induce_ontology` | ontology:write | admin, steward | Infers types, properties and parent suggestions from visible entities, stores an `induced-N` snapshot. |
| GET | `/ontology/validate` | `validate_graph` | ontology:read | admin, steward, analyst, service | Checks visible entities and relations against the ontology. |
| GET | `/ontology/diff` | `diff_ontology` | ontology:read | same | Diff of two specs (`current`, a snapshot label, or comma separated pack names). |
| GET | `/ontology/export` | `export_ontology` | ontology:read | same | JSON-LD or Turtle export. |
| GET | `/layout/graph` | `layout_graph` | layout:read | admin, steward, analyst, service | Deterministic layered or force layout of visible entities (limit clamped). |
| GET | `/layout/schema` | `layout_schema` | layout:read | same | Layout of the ontology class and relation schema. |
| GET | `/semantic/model` | `get_semantic_model` | semantic:read | same | Classes, properties, relations, counts, examples joined with the live graph. |
| GET | `/entities` | `list_entities` | entities:read | admin, steward, analyst, service, agent | Lists entities, filtered by ABAC. |
| GET | `/entities/{entity_id}` | `get_entity` | entities:read | same | Entity and its facts, optionally `as_of`. 403 if hidden. |
| POST | `/entities` | `upsert_entity` | entities:write | admin, steward | Upsert after checking the type exists and the payload's `access` attributes. Merges properties into an existing entity. |
| GET | `/facts` | `list_facts` | facts:read | admin, steward, analyst, service | Facts for `subject`, optionally `as_of`, hiding relations to hidden entities. |
| POST | `/facts` | `add_fact` | facts:write | admin, steward | Adds a fact. Relations are checked against domain and range. |
| GET | `/search` | `search_knowledge` | search:read | admin, steward, analyst, service, agent | Hybrid keyword and hash-embedding search, ABAC post-filtered. |
| POST | `/graphrag/query` | `graphrag_query` | graphrag:write | admin, steward, analyst, service, agent | Seed hits plus k-hop neighbourhood rendered as text context. |
| POST | `/learning/cycle` | `run_learning_cycle` | learning:write | admin, steward | Runs one learning cycle over supplied outcomes. Relations in outcomes become proposals. |
| GET | `/proposals` | `list_proposals` | proposals:read | admin, steward, analyst, service | Lists all proposals with payloads, optional `status`. Not ABAC filtered (see analysis.md, D3). |
| POST | `/proposals` | `submit_proposal` | proposals:write | admin, steward, analyst, agent | Submits a `KProposal`. |
| POST | `/proposals/{pid}/approve` | `approve_proposal` | proposals:approve | admin, steward | Applies the proposal. 403 if reviewer is proposer or not a steward of the domain. |
| POST | `/proposals/{pid}/reject` | `reject_proposal` | proposals:approve | admin, steward | Rejects, or rolls back an applied proposal. |
| GET | `/audit` | `get_audit` | audit:read | admin, steward | Chain verification result plus the last `limit` events. |
| GET | `/lineage/{node_id}` | `get_lineage` | lineage:read | admin, steward, analyst, service | Upstream, downstream and sources of a lineage node, hiding entities the caller cannot read. |
| GET | `/compliance` | `get_compliance` | compliance:read | admin, steward | Runs the three compliance rules. |
| POST | `/explain` | `explain_answer` | explain:write | admin, steward, analyst, service | Evidence, policy decisions, optional path and heuristic confidence for a caller-supplied answer. |

Authentication: `Authorization: Bearer <JWT>` (claims `sub`, `iss`, `aud`, `exp` required; optional `roles`, `clearance`, `projects`, `regions`), or HMAC headers `X-Service-Timestamp` and `X-Service-Signature` when `RESOURCEAI_SERVICE_SECRET` is set (subject `service`, role `service`).

## 3. Package reference

### 3.1 `platform.py`

`Platform` dataclass holding store, ontology, audit, policy, governance, lineage, models, compliance, explainer, search, memory, rag, learning, plus `models_in_use`, `ontology_packs`, `state`, `snapshots`. Key methods: `create`, `record_ontology`, `apply_ontology` (raises `OntologyIncompatible`), `search_knowledge`, `entity_as_of`, `visible_facts`, `find_path`, `graph_rag`, `record_outcomes`, `propose`, `lessons`, `risk_forecast`, `validate_ontology`, `induce_ontology`, `semantic_model`, `layout_graph`, `describe_ontology`, `compliance_context`. `can_see(subject, entity)` is the ABAC filter used everywhere. `build_store()` picks the store from `RESOURCEAI_STORE`; `build_state()` picks SQLite from `RESOURCEAI_STATE_DB`.

### 3.2 `graph`

| File | Contents |
|---|---|
| `models.py` | `Entity`, `Fact`, `ChangeEvent` (see section 5). |
| `store.py` | `GraphStore` Protocol (12 methods), `InMemoryGraphStore` (dict of entities, list of facts, change feed), `UtopiaGraphStore` (HTTP adapter, see `docs/utopia-assumption.md`). `path` is an undirected BFS, default `max_depth=6`. `neighbors` ignores relation direction. |
| `search.py` | `HashEmbedder` (md5 bag of words, 128 dims), `HybridSearch.search` (score = 0.5 keyword overlap + 0.5 cosine), `entity_text`. Embeds every candidate entity on every query. |

State held: in-memory store keeps everything in process memory.

### 3.3 `ontology`

| File | Contents |
|---|---|
| `registry.py` | `Ontology`, `EntityType`, `RelationType`, `Property`, `VersionRecord`. Subclassing via `parent`, `check_relation` (domain and range with subclass inheritance), versioned `add_entity_type`, `add_relation_type`, `deprecate`, `to_state` and `from_state`. |
| `enterprise.yaml` | Core ontology: 19 entity types, 15 relations, 9 knowledge domains. No properties, parents, cardinalities or inverses are declared. |
| `packs/*.yaml` | `construction`, `financial_services`, `manufacturing` (5 types, 3 relations each) and `organization_example` (2 types, 1 relation). Packs declare properties, enums, required flags, cardinality. |
| `platform.py` | `PackRegistry`, `compose` (conflict detection), `load_overlay`, `diff`, `induce` (schema induction from data), `validate_graph` (unknown or deprecated type, required, datatype, enum, dangling ref, relation domain and range, cardinality). |
| `export.py` | `to_jsonld`, `to_turtle`. |
| `semantic_layer.py` | `build_semantic_model`. |

### 3.4 `governance`

| File | Contents |
|---|---|
| `rbac_abac.py` | `Subject`, `Resource`, `PolicyEngine`. Default deny. After a role grants the action, ABAC checks `classification` against `clearance` (public, internal, confidential, secret), `project` against `projects`, `region` against `regions`. Every `decide()` appends an audit event unless `audit=False`. |
| `audit.py` | `AuditLog`, `AuditEvent`. SHA-256 hash chain, `verify`, `first_invalid`. Write-through to `StatePort` when configured. |
| `knowledge_governance.py` | `KnowledgeGovernance`, `KProposal`. Kinds: `entity`, `relation`, `ontology_entity_type`, `ontology_relation_type`. `approve`, `reject` (rolls back applied proposals), `rollback`, `assign_steward`. Undo closures are in memory only. |
| `lineage.py` | `LineageGraph`: `record`, `upstream`, `downstream`, `sources`. In memory. |
| `compliance.py` | `ComplianceMonitor` with `audit_chain_intact` (critical), `approved_models_only` (high), `review_backlog` (medium, limit 20). |
| `explain.py` | `Explainer.explain`: evidence per entity with a policy decision, optional path, confidence heuristic. |
| `model_registry.py` | `ModelRegistry`: register, record_eval, approve, reject, retire. Library only in practice. |
| `sovereignty.py` | `SovereigntyPolicy`: region allow-lists for model calls. Library only. |

### 3.5 `learning/engine.py`

`LearningEngine.run_cycle(outcomes)` runs ten stages: capture, extract_lessons, update_relationships, propose_ontology_refinements, refresh_embeddings, retrain_policy, score_quality, detect_signals, record_feedback, decision_scores. Outputs a `LearningCycleReport`. `Outcome` is the input model (section 5). `RetrainJobSpec.status` is always `spec_only`. State held in memory: `outcomes`, `feedback`, `embeddings`, `cycles`, cursor and counters. `Platform.record_outcomes` wraps it: relations supplied in outcomes are turned into proposals first, then the cycle runs with those relations stripped.

### 3.6 `rag` and `memory`

`GraphRAG.retrieve` takes `k*4` search hits, filters by `visible`, keeps `k` seeds, expands `hops` through `store.neighbors`, then gathers facts among shown entities. `HierarchicalMemory` (tiers session, project, team, org) has `remember` and `recall`, but no production code calls `remember`, and `Platform.graph_rag` never passes `scopes`, so memory is not used.

### 3.7 `layout`

`layered_layout` and `force_layout` (`engines.py`) are deterministic. `layout_graph` and `layout_schema` (`service.py`) apply ABAC visibility and a limit clamp.

### 3.8 `security`

`TokenVerifier` (JWT, requires `exp`, `iss`, `aud`, `sub`, rejects `none`), `sign_request` and `verify_service_request` (HMAC over method, path with query, timestamp, body hash; 300 s skew), `ReplayCache` (in process), `ZeroTrustMiddleware`, `secret_from_env`.

### 3.9 `storage`

`StatePort` Protocol and `SqliteState` (tables `audit`, `proposals`, `kv`, `ontology`). Persists audit, proposals, stewards and ontology versions. Does not persist the graph, lineage, learning state, or undo closures.

### 3.10 Library-only packages

| Package | Contents |
|---|---|
| `integrations/base.py` | `Connector` ABC and seven stubs (ERP, CRM, Email, ProjectMgmt, BIM, IoT, Document). `normalize()` maps a record to entities and relations; `fetch()` raises `NotImplementedError`. |
| `discovery/extractor.py` | `RuleExtractor` (regex), `LLMProposalExtractor` (wraps an `LLMExtractor`), `Proposal` model. |
| `agents/` | `Orchestrator`, `RoleAgent`, `ToolRegistry`, `Tool`. Sequential role workflow with tool calls. |
| `llm/providers.py` | `OpenAICompatProvider`, presets (`gpt`, `claude`, `gemini`, `deepseek`, `llama-ollama`), `FakeProvider`, `ModelRouter` with sovereignty check. |
| `mcp/clients.py` | `McpRegistry.load` over `deploy/mcp.json`, resolving `${VAR}` from the environment. |

## 4. MCP tools

Defined in `mcp/server.py` (`create_mcp_server`). All tools run as one identity (`mcp-agent`, roles from `RESOURCEAI_MCP_ROLES`, default `agent`) with no ABAC attributes. Each call is authorised by the policy engine, then audited as `mcp:<tool>`. 11 tools.

| Tool | Arguments | Resource:action | Allowed for default `agent` role | Calls |
|---|---|---|---|---|
| `search_knowledge` | `query`, `limit=5`, `type` | search:read | yes | `Platform.search_knowledge` |
| `get_entity_as_of` | `entity_id`, `as_of` | entities:read | yes | `Platform.entity_as_of` |
| `find_path` | `src`, `dst`, `as_of` | entities:read | yes | `Platform.find_path` |
| `graph_rag_answer` | `query`, `k=3`, `hops=1`, `as_of` | graphrag:write | yes | `Platform.graph_rag` |
| `record_outcome` | `id`, `project`, `summary`, `success`, `lessons`, `risks`, `defects`, `recommendation_id`, `accepted`, `accepted_rank` | learning:write | no (steward, admin) | `Platform.record_outcome` |
| `propose_fact` | `kind`, `payload`, `domain` | proposals:write | yes | `Platform.propose` |
| `list_lessons` | `project`, `limit=20` | entities:read | yes | `Platform.lessons` |
| `risk_forecast` | `project` | entities:read | yes | `Platform.risk_forecast` |
| `describe_ontology` | none | ontology:read | no | `Platform.describe_ontology` |
| `validate_graph` | none | ontology:read | no | `Platform.validate_ontology` |
| `get_semantic_model` | none | semantic:read | no | `Platform.semantic_model` |

Transports: `stdio` (default) or `streamable-http`, the latter wrapped by `BearerAuth` (constant-time compare against `RESOURCEAI_MCP_TOKEN`; refuses to start without it).

## 5. Data model

| Model | Defined in | Fields |
|---|---|---|
| `Entity` | `graph/models.py` | `id`, `type`, `name`, `properties: dict`. ABAC attributes live in `properties["access"]` (`classification`, `project`, `region`). |
| `Fact` | `graph/models.py` | `id`, `subject`, `predicate`, `object`, `is_relation`, `valid_from`, `valid_to`, `recorded_at`. Queries use valid time only. |
| `ChangeEvent` | `graph/models.py` | `seq`, `kind` (`entity_upserted`, `fact_added`, `fact_closed`, `entity_deleted`), `ref`, `at`. |
| `Ontology` | `ontology/registry.py` | `version`, `entity_types`, `relation_types`, `knowledge_domains`, `history`, `namespace`, `pack`. |
| `Outcome` | `learning/engine.py` | `id`, `project`, `summary`, `success`, `lessons`, `risks`, `defects`, `relations`, `observed_types`, `recommendation_id`, `accepted`, `accepted_rank`. |
| `KProposal` | `governance/knowledge_governance.py` | `id` (`prop-N`), `kind`, `payload`, `proposer`, `domain`, `status` (`pending`, `approved`, `rejected`, `rolled_back`), `reviewer`, `reason`, `created_at`. |
| `AuditEvent` | `governance/audit.py` | `seq`, `ts`, `actor`, `action`, `resource`, `detail`, `prev_hash`, `hash`. |

## 6. Configuration

| Variable | Read in | Default | Purpose |
|---|---|---|---|
| `RESOURCEAI_STORE` | `platform.py:63` | `memory` | `utopia` selects `UtopiaGraphStore`. |
| `RESOURCEAI_STATE_DB` | `platform.py:70` | unset (no persistence) | SQLite path for audit, proposals, stewards, ontology versions. Single writer. |
| `RESOURCEAI_JWT_SECRET` | `api/app.py:67` via `secret_from_env` | required | HS256 shared secret. App fails to start if missing. |
| `RESOURCEAI_JWT_ISSUER` | `api/app.py:68` | `resourceai` | Expected `iss`. |
| `RESOURCEAI_JWT_AUDIENCE` | `api/app.py:69` | `resourceai-core` | Expected `aud`. |
| `RESOURCEAI_JWT_ALG` | `api/app.py:70` | `HS256` | Single algorithm. The value of `RESOURCEAI_JWT_SECRET` is always used as the verification key, so for RS256 it would have to hold the PEM public key. |
| `RESOURCEAI_SERVICE_SECRET` | `api/app.py:78` | unset (HMAC disabled) | Service-to-service HMAC. |
| `RESOURCEAI_MCP_ROLES` | `mcp/server.py:35` | `agent` | Roles of the MCP identity. |
| `RESOURCEAI_MCP_HOST` | `mcp/server.py:38` | `127.0.0.1` | Bind host. |
| `RESOURCEAI_MCP_PORT` | `mcp/server.py:39` | `8765` | Bind port. |
| `RESOURCEAI_MCP_TOKEN` | `mcp/server.py:158` | required for streamable-http | Bearer token. |
| `UTOPIA_URL` | `graph/store.py:166` | `http://utopia:1516` | Utopia base URL. |
| `UTOPIA_TOKEN` | `graph/store.py:167` | empty | Utopia access token. |
| `UTOPIA_KB` | `graph/store.py:168` | `default` | Utopia knowledge base. |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `DEEPSEEK_API_KEY` | `llm/providers.py:41` (named by `PRESETS`) | empty | Provider keys, only used by the unwired `llm` package. |
| `RESOURCEAI_DATA_REGION`, `RESOURCEAI_MODEL_REGION` | set in `deploy/helm/resourceai/templates/deployment.yaml:26`, `deploy/hybrid/*.yml` | n/a | Set by deployment files but not read anywhere in `core/`. |
| `WEBUI_SECRET_KEY`, `OPENAI_API_BASE_URL`, `OLLAMA_BASE_URL`, `UTOPIA_IMAGE`, `UTOPIA_DB_PASSWORD`, `UTOPIA_DATABASE_URL`, `UTOPIA_BIND_ADDR`, `UTOPIA_WEB_DIST`, `UTOPIA_DATA_DIR` | `deploy/docker-compose.yml` | n/a | Consumed by the Open WebUI and Utopia containers, not by core. |

`deploy/docker-compose.yml` sets `RESOURCEAI_STATE_DB` to empty for the MCP container, so MCP runs its own in-memory ontology, audit log and proposals, separate from core. `mcp/clients.py` also reads the whole process environment to resolve `${VAR}` placeholders in `deploy/mcp.json`.

## 7. How it fits together

### 7.1 Request path

```mermaid
flowchart LR
    C[Client or Open WebUI] -->|Bearer JWT or HMAC| M[ZeroTrustMiddleware]
    M -->|401| X1[reject]
    M -->|PolicyEngine.decide: role then ABAC on resource type| P{allowed}
    P -->|no, 403 plus authz audit| X2[reject]
    P -->|yes, authz audit| R[Route in api/app.py]
    R --> PL[Platform]
    PL --> ST[(GraphStore)]
    PL --> ON[Ontology]
    PL --> GV[KnowledgeGovernance]
    PL --> AU[AuditLog hash chain]
    GV --> ST
    GV --> ON
    AU --> DB[(SQLite state, optional)]
    R --> AU
    MCP[MCP client] -->|bearer token| MS[mcp/server.py tool]
    MS -->|policy.check plus audit| PL
```

Entity-level ABAC is applied inside `Platform` (`can_see`) on top of the route-level role check.

### 7.2 Learning cycle

```mermaid
sequenceDiagram
    participant U as Caller (steward or admin)
    participant A as API or MCP
    participant PL as Platform.record_outcomes
    participant G as KnowledgeGovernance
    participant L as LearningEngine
    participant S as GraphStore
    U->>A: outcomes
    A->>PL: record_outcomes
    PL->>G: submit relation proposals (pending)
    PL->>L: run_cycle(outcomes without relations)
    L->>S: write LessonsLearned entities
    L->>S: add References facts (checked against ontology)
    L->>G: submit ontology_entity_type proposals
    L-->>PL: report (signals, decision_scores, spec-only retrain jobs)
    PL-->>A: report plus relation_proposals
```

### 7.3 Proposal approval

```mermaid
sequenceDiagram
    participant P as Proposer
    participant R as Reviewer
    participant G as KnowledgeGovernance
    participant S as Store or Ontology
    participant AU as AuditLog
    P->>G: submit(kind, payload, domain)
    G->>AU: proposal_submitted
    R->>G: approve(pid)
    G->>G: reviewer != proposer, and in stewards[domain] if any are set
    G->>S: _apply(payload), keep undo closure
    G->>AU: proposal_approved
    R->>G: reject(pid) on approved proposal
    G->>S: undo closure (rollback)
    G->>AU: proposal_rolled_back
```
