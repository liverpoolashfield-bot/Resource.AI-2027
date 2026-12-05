# Ontology platform

The platform builds a semantic layer from an organization's knowledge graph. An ontology is a
set of classes (entity types with a parent and typed properties) and relations (domain, range,
cardinality, inverse). All code is under `core/resourceai/ontology` and `core/resourceai/layout`.

## Packs and overlays

A pack is a YAML fragment (`ontology/packs/`) for one industry, for example construction. A core
ontology (`enterprise.yaml`) plus industry packs plus an organization overlay are composed with
`compose`. Composition fails with `OntologyConflict` when two sources define the same term
differently (for example a property with another datatype). The composed ontology is validated as
a whole, so a pack may refer to classes defined elsewhere.

- `GET /ontology/packs` lists packs. `POST /ontology/compose` composes packs and an optional
  overlay. With `apply` (admin role only, since it bypasses proposals and rollback) it replaces the live
  ontology and bumps its version. It is rejected with 409 and a `violations` list when the new
  ontology would invalidate existing entities.
- `GET /ontology/diff?a=&b=` compares two specs (`current` or comma separated pack names).

## Induction

`POST /ontology/induce` infers classes, property datatypes, required properties and relations
from the entities and facts the caller may see, and suggests parent classes. It returns a
proposal and never changes the live ontology.

## Validation

`GET /ontology/validate` (MCP `validate_graph`) lists violations: unknown types, missing
required properties, wrong datatypes, values outside an enum, relations that break domain, range
or cardinality. Only entities visible to the caller are checked.

## Export

`GET /ontology/export?format=jsonld|turtle&packs=` produces JSON-LD or Turtle using the
ontology namespace.

## Semantic layer

`GET /semantic/model` (MCP `get_semantic_model`) returns a typed model for the UI and agents:
classes with parent, children, inherited and own properties, entity counts (direct and with
subclasses) and up to three example entities; relations with usage counts; knowledge domains;
and the types and predicates found in the graph that the ontology does not model.

## Layout

All engines are pure Python and deterministic. Inputs are sorted internally and the force engine
uses a seeded integer generator, so the same graph always yields the same coordinates.

- `GET /layout/graph?engine=layered|force&type=&limit=`. `layered` places sources above targets
  using longest-path layers and ignores edges that close a cycle. `force` is a grouped
  force-directed layout: each ontology class has a fixed anchor on a ring, members are pulled to
  it, repel each other and are joined by springs along relations. A final pass guarantees a
  minimum distance between nodes. `limit` is clamped to 1..500.
- `GET /layout/schema` lays out the ontology itself: classes are nodes (parents above children),
  and edges are `subClassOf` links plus one edge per relation domain and range pair.

## Access control and audit

Layout and semantic routes need read permission on the `layout` or `semantic` resource (analyst,
steward, service, admin). Entities hidden by ABAC are removed before layout, counts or examples
are computed, so they cannot be inferred from the output. Each request writes the middleware's
single authz audit event, not one per entity.

## Assumptions

- "Semantic layout" means both the semantic layer and a deterministic visualization layout.
- Layouts are computed on request and not cached. `limit` caps the cost; the force engine is
  O(n^2) per iteration and suits up to a few hundred nodes.
- Relation edges are taken from currently valid facts (no `as_of` yet).
- Entities are ordered by id before `limit` is applied, so the subset is stable but not ranked.

## Versions and persistence

Each applied or governed ontology change is snapshotted as `v<N>`, and each induction as
`induced-<N>`. Pass these labels to `/ontology/diff` (`a`, `b`) or `/ontology/export?packs=`.
Set `RESOURCEAI_STATE_DB=/path/state.db` to keep them, with audit and proposals, across restarts.

The MCP container runs without `RESOURCEAI_STATE_DB` (SQLite is single-writer), so it keeps its own
in-memory ontology and audit chain. It does not see ontologies applied in core, and its audit
events are not in core's durable chain. Use the REST API for governed or audited work. The audit
chain has no external anchor: someone with write access to the DB file can rewrite it consistently.
