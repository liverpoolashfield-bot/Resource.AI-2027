# Analysis: knowledge graph ontologies for business decision and automation

Scope: `core/resourceai` at commit `b3a43ff` (2026-12-06), read module by module, with 72 tests and the shipped ontologies. Findings carry file and line citations. Module descriptions are in [code-reference.md](code-reference.md). Nothing under `core/` was changed for this review.

## Summary

Resource.AI core is a well-structured governance layer around a small knowledge graph: a typed ontology with industry packs, a proposal and approval workflow, hash-chained audit, role plus attribute access control, and a retrieval path (search, Graph RAG) that respects that access control. The governance and security design is the strongest part.

Decision support and automation are thin. The ontology has no decision model and almost no properties. Learning is counting (co-occurrence and word frequency) over caller-supplied outcomes. Nothing executes an action, and ingestion, agents and the model router exist only as unwired library code. Today the system is a trustworthy place to store and retrieve enterprise knowledge and to record lessons. It does not yet recommend decisions or act on them.

Three defects were confirmed by reproduction (section 7). One breaks the learning cycle, two are access-control gaps. The first thing to fix is correctness and trust, then add a decision vocabulary, then automation.

## 1. What the system does for decision-making and automation today

| Capability | Status | Where |
|---|---|---|
| Model the enterprise as typed entities and relations | Works, shallow | `ontology/enterprise.yaml`, `ontology/registry.py` |
| Compose industry packs and tenant overlays, diff, export JSON-LD and Turtle | Works | `ontology/platform.py`, `ontology/export.py` |
| Infer schema from data, validate data against schema | Works, validation is after the fact | `ontology/platform.py` (`induce`, `validate_graph`) |
| Query facts as of a past valid time, shortest path | Works | `graph/store.py` |
| Hybrid search and Graph RAG for LLM context | Works, lexical quality | `graph/search.py`, `rag/graph_rag.py` |
| Capture project outcomes and lessons, derive risk and opportunity signals, score projects | Works for small data, in memory | `learning/engine.py` |
| Change the graph or ontology only through proposal, review, approval, rollback | Works | `governance/knowledge_governance.py` |
| Explain an answer with evidence and policy decisions | Partial, heuristic | `governance/explain.py` |
| Ingest from ERP, CRM, PM, BIM, IoT, email, documents | Not implemented | `integrations/base.py` |
| Extract entities from text into proposals | Library only | `discovery/extractor.py` |
| Run agents or workflows, call actions in other systems | Library only, no actions defined | `agents/` |
| Triggers, rules, schedules, write-back | Absent | none |

### Maturity against a decision-intelligence loop

| Step | Exists? | Honest assessment |
|---|---|---|
| Ingest | No | Connector stubs raise `NotImplementedError` (`integrations/base.py:43-46`). Data enters only through `POST /entities`, `POST /facts`, proposals, or outcomes. |
| Model | Partly | Typed ontology, packs, versioning, validation. No decision, option, criterion, KPI or action vocabulary. Core types have no properties. |
| Reason | Minimal | Graph traversal and retrieval. No rules, constraint checking, aggregation queries, simulation or inference. |
| Recommend | Minimal | `decision_scores` and "signals" (`learning/engine.py:224-275`). These rank projects and words, not options. |
| Act | No | Nothing executes. The only write paths are graph writes and approvals. |
| Learn | Partly | Outcomes become lessons and counted signals. `RetrainJobSpec` is a spec only (`learning/engine.py:38`). Learning state is lost on restart. |

## 2. Strengths

1. **Governed change.** Graph and ontology edits go through `KProposal` with reviewer separation, steward checks, rollback via undo closures, and audit (`governance/knowledge_governance.py:55-117`). The learning engine and caller-supplied relations use the same path rather than writing directly (`platform.py:279-296`).
2. **Access control that reaches retrieval.** One `can_see` filter (`platform.py:160-164`) covers entity reads, facts, search, Graph RAG, path, layout, validation, induction, lineage and the semantic model. Hidden entities are removed from neighbourhoods and relation facts, and an entity read returns 403, not a partial view (`platform.py:173-196`, `rag/graph_rag.py:48-60`). Default deny with role, clearance, project and region checks (`governance/rbac_abac.py:65-82`).
3. **Tamper-evident audit.** SHA-256 chain, verified on `/audit` and by the `audit_chain_intact` compliance rule, persisted before it is appended in memory (`governance/audit.py:43-53`).
4. **Ontology lifecycle.** Versioned extension API, deprecation instead of deletion, pack composition with conflict detection, diff, snapshots, and a compatibility gate that rejects an apply that introduces new violations (`platform.py:237-256`, `ontology/platform.py`). Relations are checked against domain and range with subclass inheritance at write time (`ontology/registry.py:193-199`, `api/app.py:231-234`).
5. **Temporal facts.** Facts carry `valid_from`, `valid_to`, `recorded_at`, and `exclusive` facts close the previous value (`graph/store.py:69-95`). `as_of` works on facts, neighbours, path and Graph RAG.
6. **Clean seams.** `GraphStore` and `StatePort` are Protocols, so the Utopia adapter and SQLite state are swappable. One `Platform` container serves REST and MCP, so policy, audit and behaviour are shared.
7. **Security hygiene.** Secrets come only from the environment and fail closed (`security/zerotrust.py:20-25`), unsigned JWTs are refused, service HMAC covers the query string and has replay protection, MCP over HTTP needs a bearer token compared in constant time (`mcp/server.py:129-144`).
8. **Test coverage of behaviour.** 72 tests cover the API, RBAC and ABAC, persistence, ontology composition, layout and review fixes (`core/tests/`).

## 3. Weaknesses

### 3.1 Ontology and modelling

- **No decision model.** `Decisions` and `Opportunities` exist as bare names in `enterprise.yaml`. There is no vocabulary for options, criteria, KPIs, owners, due dates, status, expected versus actual outcome, or the action taken. Decision support cannot be expressed in the graph.
- **Core types are empty.** The 19 entity types in `enterprise.yaml` declare no properties, parents, cardinalities or inverses, and the 15 relations declare no cardinality or inverse. `validate_graph` therefore has nothing to check for core types (required, enum and datatype rules only exist in the packs). Packs are 5 types and 3 relations each.
- **Writes are not schema-checked.** `POST /entities` only checks that the type exists (`api/app.py:206-209`), and the proposal applier does the same (`governance/knowledge_governance.py:121-123`). Property datatype, required, enum and cardinality are checked only by the after-the-fact `GET /ontology/validate`. Relations are checked at write, but cardinality is not.
- **No axioms.** The model has subclassing, domain and range, and cardinality. It has no rules, disjointness, constraints, units or currency types, and no reasoning or SHACL/OWL validation. Export is one-way.
- **`inverse` is declared but unused.** It is stored and exported, never materialised or used in traversal.

### 3.2 Graph and store

- **Direction is lost.** `neighbors` and `path` treat relations as undirected (`graph/store.py:99-125`). "Who depends on X" and "what does X depend on" are indistinguishable, which matters for impact analysis.
- **Valid time only.** There is no "as known at" query on `recorded_at`, so a past decision cannot be reproduced as it was known then, even though the docs call the store bitemporal.
- **O(N) scans.** The in-memory `facts` and `neighbors` scan the whole fact list (`graph/store.py:96-108`). Fine for tests, not for large graphs.
- **Utopia write path is assumed** (`docs/utopia-assumption.md`) and has no retry, batching or pagination (`graph/store.py:152-251`).
- **No analytics queries.** There is no typed query, aggregation or subgraph API such as "open risk exposure per supplier". Clients get entity, facts, path and search only.
- **Change feed has one reader.** `store.changes` is read only by the learning engine and nothing can subscribe to it.

### 3.3 Search and RAG

- **Not semantic.** `HashEmbedder` is an md5 bag of words (`graph/search.py:21-33`), so "vendor" does not match "supplier". The `alpha=0.5` blend is a lexical score twice.
- **Per-query cost.** `HybridSearch.search` re-embeds every entity on every query (`graph/search.py:55-58`). `LearningEngine.embeddings` is computed (`learning/engine.py:189-196`) but never read.
- **Noisy index text.** `entity_text` joins all property values including the `access` dict.
- **Post-filter ABAC.** Search fetches `limit*4` and filters (`platform.py:168`, `rag/graph_rag.py:44`), so a restricted corpus can return fewer results than exist.
- **Memory is dead.** `HierarchicalMemory.remember` has no caller, and `Platform.graph_rag` never passes `scopes`, so recall never runs.
- **Context is flat text.** `RagContext.render` lists entities and `subject -predicate-> object` lines without ranking, path explanation or provenance.

### 3.4 Learning and decision support

- **Counting, not causality.** Signals are risk and defect co-occurrence (support 2) and word frequency in lessons (support 3) (`learning/engine.py:224-258`). No time window, confidence interval, base rate or control group.
- **`decision_scores` is gameable.** Score = 0.6 success rate + 0.2 min(lessons/5, 1) + 0.2 (1 - min(distinct risks/5, 1)) (`learning/engine.py:264-275`). Writing more lessons raises it, severity, cost and time are ignored, and it saturates at 5 lessons or risks. With one or two outcomes per project it is noise.
- **`risk_forecast` is not a forecast.** `Platform.risk_forecast` returns the current signals and scores (`platform.py:308-316`). It is also not ABAC filtered and does not use its `project` filter on signals.
- **Retraining is a stub.** `RetrainJobSpec.status` is always `spec_only`, and no model is trained or evaluated.
- **State is volatile.** Outcomes, feedback, embeddings, cursor and cycle count live in process memory (`learning/engine.py:91-99`). A restart loses all learning input.
- **No decision tracking.** Outcomes link to a project and optionally a `recommendation_id`, but no recommendation is ever produced by the system, so the acceptance and MRR metrics have nothing to measure.
- **Lessons skip ABAC attributes.** `extract_lessons` writes `LessonsLearned` entities with no `access` property (`learning/engine.py:129-145`), so any reader of the lessons type can see lessons derived from restricted projects.
- **Cycle is not atomic.** A failure part way (see D1) leaves lessons, captured outcomes and an incremented cycle counter behind.

### 3.5 Governance and security

- **Steward assignment is unreachable.** `assign_steward` has no REST route or MCP tool and no caller. With no steward for a domain, `_check_reviewer` only enforces reviewer != proposer (`governance/knowledge_governance.py:66-72`), so any holder of `proposals:approve` can approve any domain.
- **Proposal reads and writes bypass entity ABAC** (D2, D3). Proposal payloads are exposed in full, and approval applies an entity change without checking the existing entity's `access`.
- **Undo is volatile.** Rollback closures are in memory (`governance/knowledge_governance.py:39`). After a restart an approved proposal can no longer be rolled back, and `reject` on it raises. Proposal ids are `prop-{len+1}`.
- **Lineage is shallow.** It records only API upserts and facts (`api/app.py:210-214`, `239-241`), not approvals, learning writes or ingestion, and it is in memory.
- **Explainer gaps.** Confidence is evidence coverage times 0.9 or 0.6, a heuristic. The path returned by `Explainer.explain` is not filtered for hidden entities (`governance/explain.py:43`), so it can reveal ids of entities the subject cannot read. `as_of` is not honoured.
- **Compliance rules are partly inert.** `approved_models_only` reads `models_in_use`, which is always empty (`platform.py:95`), so it never fires. `ModelRegistry` is empty.
- **MCP identity.** All MCP callers share one subject with fixed roles and no ABAC attributes (`mcp/server.py:34-37`). In the compose file the MCP container also runs separate in-memory ontology, audit and proposals, since `RESOURCEAI_STATE_DB` is empty there, so MCP proposals are not visible to core reviewers.
- **Audit volume and anchoring.** Every authorisation decision appends an event, and the chain has no external anchor, so it is tamper-evident for readers, not tamper-proof against someone who rewrites the whole database.
- **Single JWT algorithm and secret.** `verifier_from_env` uses one key from `RESOURCEAI_JWT_SECRET`, with no JWKS or OIDC discovery.

### 3.6 Automation

- **Nothing acts.** No action registry, trigger, rule engine, scheduler, or write-back to ERP, CRM or PM tools.
- **Ingestion is stubbed.** All seven connectors raise `NotImplementedError` from `fetch()`, and no route calls them.
- **Extraction does not reach governance.** `RuleExtractor` and `LLMProposalExtractor` return `Proposal` objects, but nothing converts them to `KProposal`.
- **Agents are unexposed.** `Orchestrator` runs sequential role agents but is not available over REST or MCP and has no graph-action tools. `ModelRouter` and `SovereigntyPolicy` are unused by the service.
- **Human-in-the-loop is minimal.** The only work queue is the proposal list, with no assignment, due dates, notification or escalation.

### 3.7 Operations and scale

- **Single process.** The in-memory store, audit log, replay cache, learning state and SQLite single-writer mean one replica per state. Scaling out is not supported.
- **Docs drift.** `docs/roadmap.md` still lists persistent audit and proposal storage under phase 4 as planned, while `docs/progress.md` records it as done. `docs/progress.md` says 8 MCP tools, the code has 11. Environment variables `RESOURCEAI_DATA_REGION` and `RESOURCEAI_MODEL_REGION` are set in deployment files but not read by the code.
- **No metrics, tracing or rate limits.** Only `/health`. No performance tests, no data volume targets.
- **No graph backup or migration** for the in-memory store, and snapshots cover ontology only.

## 4. Prioritised improvements

Effort: S under 2 days, M under 2 weeks, L more than 2 weeks. Priorities: P0 fix first, P3 later.

| # | Pri | Change | Rationale | Files affected | Effort | Business value |
|---|---|---|---|---|---|---|
| 1 | P0 | Fix outcome id parsing in `update_relationships` (D1) and make the cycle all-or-nothing on error | Any id with `:` aborts learning after partial writes | `learning/engine.py` | S | Reliable learning loop |
| 2 | P0 | Filter `GET /proposals` by entity ABAC and mask payloads the caller cannot read (D3) | Information disclosure | `api/app.py`, `platform.py` | S | Closes a data leak |
| 3 | P0 | Authorise entity upserts against the stored entity's `access`, and make apply of entity proposals do the same (D2) | Restricted entities can be overwritten | `api/app.py`, `governance/knowledge_governance.py` | S | Integrity of restricted data |
| 4 | P0 | Add a steward API (assign, list) and fail closed when a domain has none, or document the default | Approval control is otherwise cosmetic | `api/app.py`, `governance/knowledge_governance.py`, `platform.py` | S | Real four-eyes control |
| 5 | P0 | Strict write-time validation of properties (datatype, required, enum) and relation cardinality, on API and proposals | Bad data currently enters and is found later | `api/app.py`, `ontology/platform.py`, `governance/knowledge_governance.py` | M | Trustworthy inputs to decisions |
| 6 | P0 | Persist learning state, lineage and proposal undo records through `StatePort`, and apply `access` attributes to learning writes | Restart loses learning data and rollback | `learning/engine.py`, `governance/lineage.py`, `governance/knowledge_governance.py`, `storage/` | M | Durable decision history |
| 7 | P1 | Add a `decision` ontology pack: Decision, Option, Criterion, KPI, Recommendation, Action, with properties and enums, and relations linking Outcome and Decision | Without it decisions cannot be modelled or measured | `ontology/packs/decision.yaml`, `ontology/enterprise.yaml` | M | Core of decision intelligence |
| 8 | P1 | Fill the core ontology: properties, parents, cardinality and inverses for the 19 types | Makes validation meaningful | `ontology/enterprise.yaml` | M | Data quality |
| 9 | P1 | Direction-aware traversal and inverse materialisation, with relation filters in `path` and `neighbors` | Impact and dependency analysis | `graph/store.py`, `rag/graph_rag.py`, `ontology/registry.py` | M | Impact analysis |
| 10 | P1 | Transaction-time queries (`as_known_at`) alongside valid time | Reproduce and audit past decisions | `graph/store.py`, `api/app.py`, `mcp/server.py` | M | Decision auditability |
| 11 | P1 | Typed graph queries and aggregations exposed as REST and MCP tools (exposure per supplier, open risks per project, dependency impact) | Business questions need numbers, not text context | new `graph/query.py`, `api/app.py`, `mcp/server.py` | M | Direct decision answers |
| 12 | P1 | Real embeddings behind `Embedder`, a persisted vector index fed by the change feed, and ABAC pre-filtering | Semantic recall at scale | `graph/search.py`, `learning/engine.py`, `platform.py` | M | Better retrieval and RAG |
| 13 | P1 | Filter explainer paths and `risk_forecast` by ABAC | Leaks through derived outputs | `governance/explain.py`, `platform.py` | S | Access consistency |
| 14 | P2 | Rule and trigger layer over `store.changes` that creates proposals or tasks | First step to automation within governance | new `automation/`, `platform.py` | L | Event-driven workflows |
| 15 | P2 | Action registry with dry run, approval gate, idempotency keys and audit, plus a task inbox | Safe execution of decisions | new `automation/actions.py`, `api/app.py`, `governance/` | L | Closes the act step |
| 16 | P2 | Implement one real connector end to end (PM or ERP), then `fetch` to `normalize` to extraction to `KProposal`, with lineage | Data without manual entry | `integrations/`, `discovery/`, `platform.py`, `governance/lineage.py` | L | Live data in the graph |
| 17 | P2 | Scheduler for learning cycles and expose the agent orchestrator behind RBAC, with graph tools | Make existing library code usable | `agents/`, `api/app.py`, `mcp/server.py` | M | Assisted analysis |
| 18 | P2 | Unify MCP and core on one process or one state, and forward per-user identity | MCP proposals invisible to core reviewers, shared identity | `mcp/server.py`, `deploy/docker-compose.yml`, `openwebui/` | M | Consistent governance |
| 19 | P3 | Replace heuristic scores with severity-weighted, time-windowed estimates with uncertainty, and an evaluation harness for recommendation quality | Today's scores are not decision-grade | `learning/engine.py` | L | Credible recommendations |
| 20 | P3 | SHACL or OWL export and reasoning for constraints and inference | Standards interoperability and richer validation | `ontology/export.py`, `ontology/platform.py` | L | Interoperability |
| 21 | P3 | Performance benchmarks at 100k entities, indexed in-memory store, Utopia batching and retries | Know the limits before real data | `graph/store.py`, `core/tests/` | M | Scale confidence |
| 22 | P3 | Metrics and tracing, external audit anchoring, JWKS or OIDC verification | Operations and assurance | `api/app.py`, `governance/audit.py`, `security/zerotrust.py` | M | Operability |
| 23 | P3 | Correct `docs/roadmap.md` and `docs/progress.md` drift and remove or implement unused region variables | Docs match reality | `docs/`, `deploy/` | S | Clarity |

## 5. Suggested sequence

1. Items 1 to 6 (about 3 to 4 weeks): correctness and trust, no new features.
2. Items 7 to 13: a decision vocabulary and the queries that use it, so the first real decision workflow can be modelled and measured.
3. Items 14 to 18: automation, starting with one connector and one governed action.
4. Items 19 to 23: analytics quality and operations once there is real data.

## 6. Verification of the architect's notes

All notes were re-checked against the code. Corrections:

- The core ontology declares no properties at all, not "almost none" (`Ontology.load()` reports 0 properties, 0 parents, 0 cardinalities, 0 inverses).
- `validate_graph` does enforce cardinality, but only when it is run, not at write time.
- The MCP server has 11 tools, not 10. The default `agent` role can call 7 of them.
- Reproduction showed two security defects beyond the learning one (D2 and D3).

## 7. Defects found

### D1. Outcome ids containing `:` abort the learning cycle (confirmed)

`learning/engine.py:160` (inside `update_relationships`) derives the outcome id with `lid.split(":")[1]`, but lesson ids are `lesson:{outcome_id}:{n}` (`learning/engine.py:133`). An outcome id such as `out:2026:1` yields `out` and raises `KeyError`. By then lessons were written, the outcome was captured and the cycle counter was incremented, so the failure leaves partial state, and a retry duplicates the outcome in `LearningEngine.outcomes`.

Reproduction:

```python
from resourceai.platform import Platform
from resourceai.graph.store import InMemoryGraphStore
from resourceai.graph.models import Entity
from resourceai.learning.engine import Outcome

p = Platform.create(store=InMemoryGraphStore())
p.store.upsert_entity(Entity(id="proj-1", type="Projects", name="P1"))
p.record_outcome(Outcome(id="out:2026:1", project="proj-1", summary="s",
                         success=True, lessons=["x"]), "alice")
# KeyError: 'out'
# afterwards: LessonsLearned 'lesson:out:2026:1:1' exists, learning.cycles == 1,
# learning.outcomes has 1 entry
```

Observed on this commit: `KeyError 'out'`, one lesson entity written, `cycles == 1`, one outcome retained. The same call with id `out-1` succeeds.

Suggested fix (not applied): build a `lesson_id -> outcome` map in `extract_lessons` and use it in `update_relationships`, or parse with `lid.removeprefix("lesson:").rsplit(":", 1)[0]`. Also validate outcome ids at the API boundary, and add a regression test with a colon id.

### D2. Restricted entities can be overwritten through `POST /entities` (confirmed)

`upsert_entity` checks write permission against `entity.properties.get("access", {})` from the request body (`api/app.py:206-209`), not against the stored entity. A steward without clearance can post an existing `secret` entity with no `access` attribute. The check passes, the store merges properties (`graph/store.py:53-61`) and the `access` attributes are retained, but name and other properties are overwritten.

Reproduction: store `Entity(id="c1", type="Contracts", name="Secret deal", properties={"access": {"classification": "secret"}, "value": 1})`. As a steward with no clearance, `GET /entities/c1` returns 403, but `POST /entities` with `{"id":"c1","type":"Contracts","name":"hacked","properties":{"value":0}}` returns 201 and the stored name is `hacked`, `value` is `0`.

Suggested fix: when the entity exists, authorise against the stored `access` as well as the payload's. Apply the same check in `KnowledgeGovernance._apply` for `entity` proposals. Add a test.

### D3. `GET /proposals` exposes payloads regardless of entity ABAC (confirmed)

`list_proposals` returns every proposal with its payload (`api/app.py:258-261`). An analyst who cannot read entity `c1` can read the entity name and properties inside a proposal payload, including `access` attributes.

Reproduction: an analyst submits a proposal with payload `{"id":"c1","type":"Contracts","name":"x","properties":{...}}`, then `GET /proposals` as an analyst returns the full payload while `GET /entities` returns `[]` for a hidden entity.

Suggested fix: filter proposals by `can_see` on the target entity or mask `payload` unless the caller is the proposer or may read the target. Add a test.
