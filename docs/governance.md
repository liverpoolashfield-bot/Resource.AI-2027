# Governance

- **Audit**: `AuditLog` is append-only and hash-chained. `GET /audit` reports `intact` and the
  first broken record. Authorization decisions, entity and fact writes, queries, learning cycles
  and MCP tool calls are recorded with the acting subject.
- **Access control**: deny by default. Roles map to resource types and actions in
  `resourceai/platform.py` (`DEFAULT_ROLE_PERMISSIONS`). Attribute rules cover clearance, project
  membership and data region. POST query routes (`/graphrag`, `/explain`) need `write` because the
  middleware maps POST to write.
- **Proposals**: agents and the learning loop submit changes; a reviewer other than the proposer
  approves. Stewards can be assigned per domain. Rejecting an applied proposal rolls it back.
- **Lineage**: `/lineage/{node}` shows sources and transforms behind a fact or entity.
- **Sovereignty**: model calls are blocked when the model region is not allowed for the data region.
- **Model registry**: versions need passing evaluation metrics and approval. The compliance monitor
  flags models in use without approval.
- **Compliance**: `GET /compliance` runs audit chain, approved-model and review backlog rules.
- **Explainability**: `POST /explain` returns evidence, path, policy decisions, redactions and
  confidence for an answer.

## Review follow-up (security hardening)

- **Approval is its own permission.** `proposals:write` submits; only `proposals:approve`
  (steward, admin) may approve or reject. Per-domain stewards, when assigned, narrow this
  further. With no stewards assigned for a domain the role gate alone applies.
- **Learning is not a write path for relations.** Relations in outcomes become `relation`
  proposals (ids returned as `relation_proposals`). Lessons are still written directly and
  need `learning:write`; MCP `record_outcome` needs it too (the default `agent` role lacks it).
- **ABAC covers every read.** Search, Graph RAG, facts, paths, lineage, lessons and MCP tools
  hide entities the caller's `access` attributes forbid. Bulk filters do not write one audit
  event per entity.
- **MCP** runs as one service identity with roles from `RESOURCEAI_MCP_ROLES` (default
  `agent`) and refuses to start over HTTP without `RESOURCEAI_MCP_TOKEN`.
- **Service HMAC** uses the `service` role (read-only plus graphrag/explain POST), signs
  `path?query`, and rejects replays through an in-process cache (one per worker).
- `SovereigntyPolicy(strict=True)` denies data that has no region label.

### Known limitations (not fixed)

- Audit log, proposals, stewards and ontology versions persist to SQLite when
  `RESOURCEAI_STATE_DB` is set (default: in memory). Lineage and learning state are still in
  memory. SQLite is a single-writer store, so run one worker. Rollback closures are not
  persisted, so a proposal approved before a restart cannot be rolled back afterwards.
  Tampering with stored audit rows is detected by `/audit` (`intact: false`), not prevented.
- The Open WebUI valve `API_TOKEN` is shared, so every Open WebUI user acts as that identity.
  Issue it a low-privilege token. Per-user token forwarding needs Open WebUI session support.
- Utopia entity/fact write endpoints are unverified (see `utopia-assumption.md`).
- Compose image tags (`OPENWEBUI_IMAGE`, `OLLAMA_IMAGE`) are pinned but were not pulled here.
