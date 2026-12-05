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
