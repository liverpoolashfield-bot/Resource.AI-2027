# Open WebUI integration

Resource.AI extends Open WebUI through its supported extension points (Tools, Functions,
OpenAPI tool servers, MCP). Open WebUI is not forked or rebranded.

## 1. Import the Tool and Filter

1. Admin Panel > Functions > New Function: paste `resourceai_filter.py`, save, enable it
   (globally or per model). Open its Valves and set `CORE_URL` and `API_TOKEN`.
2. Workspace > Tools > New Tool: paste `resourceai_tool.py`, save, then set the same Valves.

`API_TOKEN` is a JWT signed with `RESOURCEAI_JWT_SECRET` (issuer `resourceai`, audience
`resourceai-core`) carrying `roles: ["analyst"]`. Use the `steward` role only for people who
approve proposals. Never use `admin` for chat tools.

The filter injects Graph RAG context on every prompt (inlet) and, when a message carries a
thumbs rating (`annotation.rating`), posts it to `/learning/cycle` as recommendation feedback
(outlet). The rating field depends on the Open WebUI version, so check it on upgrades. The
Tool's `record_outcome` method is the explicit alternative.

## 2. Register the core as an OpenAPI tool server

Admin Settings > External Tools > Add Server (type OpenAPI):

- URL: `http://resourceai-core:8000` (the OpenAPI spec is at `/openapi.json`; a checked-in
  copy is `core/openapi.json`)
- Auth: Bearer, with the JWT described above.

## 3. Register MCP servers

Open WebUI supports MCP over streamable HTTP (Admin Settings > External Tools > Add Server,
type MCP). Add:

| Name | URL | Auth |
|---|---|---|
| Resource.AI | `http://resourceai-mcp:8765/mcp` | Bearer `RESOURCEAI_MCP_TOKEN` |
| Utopia KB | `http://utopia:1516/api/v1/kbs/<kb_id>/mcp` | Bearer Utopia personal access token (`utp_pat_...`) |

`deploy/mcp.json` lists these and the optional ERP, CRM, email, project management, BIM and
IoT servers in the standard `mcpServers` format.
