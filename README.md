# Service Impact Store

Prototype telecom Service Impact Store built on MongoDB Atlas Local (`mongodb/mongodb-atlas-local:8.0`), FastAPI, and PyMongo async (`AsyncMongoClient`).

Joins **three kinds of data** — **Resource + Service Inventory** (NetBox + ServiceNow CMDB in this example), **Service Impacts** (structured JSON from one or more external SIA engines), and **Incidents / Change Request Tickets** (ServiceNow ITSM in this example) — into a version-stamped, read-optimised MongoDB assurance and correlation store (cache) without becoming a domain-truth generator.

## Architecture

| Zone | Tier / Collections | Role |
|---|---|---|
| **Zone 1** | `entities`, `entity_history`, `itsm_records`, `meta`, `ingestion_runs` | Read-only ingestion of Resource + Service Inventory (four-level assurance graph: `resource → network_service → customer_service → customer_topology` with site/customer metadata and typed `impacting`/`informational` edges) and read-only ITSM tickets, advancing a monotonic global `inventory_version`. |
| **Zone 2 — Tier A** | `engine_assessments` | Per-engine SIA assertions keyed by `(engine_id, assessment_id)` supporting `graph`, `path_tree`, `netbox_trace` (3-tuple segments), and `flat` JSON formats, with independent clearance and TTL expiry. |
| **Zone 2 — Tier B** | `impact_projections` | Derived upward-BFS blast radius (`entities`, `customer_site_rows`, `informational_exposure`, redundancy-aware health scores, impact paths), stamped with `inventory_version` and superseding independently on topology/failover changes. |
| **Zone 3** | `outages`, `estimate_history` | First-class **Outage Event Envelope** (`kind: planned\|unplanned`, `lifecycle_state`, `freeze_state`, `ticket_links[]`, `linked_outages[]`, `assessment_refs`, `projection_refs`, attributed `root_cause`, `timeline`) — never persists locally computed blast-radius rows. Includes RAG duration and time-to-fix estimation with staleness-aware confidence. |

Every Zone 2 and Zone 3 response carries a mandatory `freshness` block (`current`, `stale`, `misaligned`, or `frozen` snapshot) evaluated against the live Zone 1 inventory version at read time.

## Quick Start (Docker Compose)

Prerequisites: Docker (with Compose v2) and [`uv`](https://docs.astral.sh/uv/) (Python 3.12).

```bash
git clone https://github.com/<your-user>/service-impact-store.git
cd service-impact-store

# The API requires SIS_API_KEY and both webhook HMAC secrets; there are no built-in defaults.
export SIS_API_KEY="$(openssl rand -hex 32)"
export SIS_NETBOX_WEBHOOK_SECRET="$(openssl rand -hex 32)"
export SIS_SERVICENOW_WEBHOOK_SECRET="$(openssl rand -hex 32)"

# Start MongoDB Atlas Local, mock NetBox & ServiceNow servers, FastAPI API, and worker
docker compose up -d --build --wait

# Install local Python dependencies and run the end-to-end demo scenario
uv sync
uv run python scripts/demo_e2e.py http://localhost:8000
```

Services exposed locally:
- **Service Impact Store API:** `http://localhost:8000` (OpenAPI docs at `/docs`). Protected routes require the `X-API-Key` header matching `SIS_API_KEY`.
- **MCP Server (Streamable HTTP):** `http://localhost:8003/mcp` (or local stdio via `uv run sis-mcp --transport stdio`)
- **NetBox Mock (`NexFibre UK`):** `http://localhost:8001`
- **ServiceNow Mock:** `http://localhost:8002`
- **MongoDB Atlas Local:** `mongodb://localhost:27017/?directConnection=true`

## Authentication

Set a non-empty `SIS_API_KEY` before starting the API process (`uvicorn sis.api.app:app` or the Compose `api` service). Startup fails if the key is missing. Protected routes reject requests that omit `X-API-Key` or send a value that does not match the configured key (`401`). `/health`, `/metrics`, and HMAC-authenticated webhooks do not use this header. Copy `.env.example` to `.env` for local runs.

## Webhook HMAC secrets

Set non-empty `SIS_NETBOX_WEBHOOK_SECRET` and `SIS_SERVICENOW_WEBHOOK_SECRET` before starting the API process. Startup fails if either secret is missing. Both webhook routes are always served, so neither integration is optional. `POST /webhooks/netbox` and `POST /webhooks/servicenow` reject a missing, empty, or wrong `X-Hook-Signature` with `401`. Signatures are compared with a constant-time check against the configured secret. The worker and MCP processes do not serve these routes and do not require the webhook secrets.

## Key API Endpoints

- **Zone 1:** `GET /entities/{id}?at_version=`, `GET /entities/{id}/dependants?type=`, `POST /entities/search`, `POST /ingestion/poll`, `POST /webhooks/netbox`, `POST /webhooks/servicenow`
- **Zone 2:** `POST /sia/assessments`, `GET /assessments`, `GET /assessments/{id}`, `GET /projections`, `GET /projections/{id}`
- **Zone 3:** `GET /outages`, `GET /outages/{id}?include_projections=true`, `POST /outages/{id}/tickets`, `POST /outages/{id}/link`, `POST /outages/{id}/freeze`, `POST /outages/search`, `GET /outages/{id}/estimates`
- **Agent & Observability:** `POST /agent/retrieve`, `GET /freshness`, `GET /metrics` (Prometheus)
- **MCP Tools (`sis.mcp.server` / `sis-mcp`):** `agent_retrieve`, `list_outages`, `get_outage`, `list_projections`, `list_assessments` (each preserving `freshness` blocks and inline staleness/frozen notices over `stdio` or `streamable-http`)

## Tests, Static Checks & Benchmarks

```bash
# Lint and strict type check
uv run ruff check
uv run mypy src

# Full test suite (starts an Atlas Local container via testcontainers, or reuse Compose MongoDB)
SIS_TEST_MONGO_URI="mongodb://localhost:27017/?directConnection=true" uv run pytest

# 100,000-record Atlas Vector Search latency benchmark (target: p95 < 500 ms)
uv run python tests/bench/retrieval_bench.py
```

Latest measured prototype baselines (see `docs/benchmarks.md`):
- **Zone 2 recompute latency:** `p50 = 56.80 ms`, `p95 = 65.43 ms`
- **100k-record `$vectorSearch` latency:** `p50 = 10.03 ms`, `p95 = 72.18 ms`, `p99 = 124.87 ms`
- **Synthetic RAG MAE baseline:** Duration `600.0 s`, Time-to-Fix `570.0 s`

## Documentation & Specifications

- **Main OpenSpec specifications:** `openspec/specs/` (`ingestion`, `assurance-graph`, `impact-propagation`, `outage-events`, `freshness`, `rag-estimation`) — validate with `openspec validate --specs --strict`.
- **Archived change & goal assessment:** `openspec/changes/archive/2026-12-30-add-service-impact-store/` (including `proposal.md`, `design.md`, `tasks.md`, and `assessment.md`).
- **Architecture & component docs:** `docs/architecture.md` (components & connectors, module relationships, data model, and lifecycle Mermaid diagrams), `docs/data-model.md`, `docs/ingestion.md`, `docs/assurance-graph.md`, `docs/impact.md`, `docs/outages.md`, `docs/freshness.md`, `docs/rag-estimation.md`, `docs/benchmarks.md`.
