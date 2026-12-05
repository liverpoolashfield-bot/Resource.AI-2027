# Hybrid cloud deployment

The base `deploy/docker-compose.yml` runs everywhere. Two overlays set where models run.

| Overlay | Models | Data | Use when |
|---|---|---|---|
| `docker-compose.onprem.yml` | Ollama on the same host (`--profile ollama`) | Local Utopia and Postgres | Regulated or sovereign data |
| `docker-compose.cloud.yml` | Remote models through `EDGE_GATEWAY_URL` | Utopia and Postgres in `DATA_REGION` | Elastic capacity, approved regions |

## Data residency

`RESOURCEAI_DATA_REGION` and `RESOURCEAI_MODEL_REGION` describe where data lives and where
models run. `resourceai.governance.sovereignty.SovereigntyPolicy` blocks a model call when the
model region is not allowed for the data region, and records every check in the audit log.
Subjects also carry a `regions` claim that the ABAC engine checks against resource regions.

## Edge model gateway

Run one OpenAI-compatible gateway per region (for example LiteLLM or an Ollama proxy). Point
`EDGE_GATEWAY_URL` at the gateway in the data's region so prompts never cross a region border.
Small domain models can run on the on-prem side and be selected by `ModelRouter`.

## Split deployments

A common split is on-prem Utopia, Postgres and core, with Open WebUI in the cloud reaching the
core over the TLS proxy (`--profile tls`). Use `RESOURCEAI_SERVICE_SECRET` HMAC signing for
service-to-service calls across the boundary and keep the JWT secret per environment.

## Kubernetes

`deploy/helm/resourceai` is a chart skeleton for the core service. Utopia, Open WebUI and
Postgres are installed from their own upstream charts or manifests.
