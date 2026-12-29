# Design

## Context

This is a greenfield repository with no existing application code or main specs. See `proposal.md` (Why) for the motivation and `specs/*/spec.md` for the behaviour contract. The design brings three kinds of data — **resource + service inventory**, **service impacts**, and **incidents / change request tickets** — into a read-optimised MongoDB correlation and projection store (cache) without becoming a domain-truth generator.

It is constrained and shaped by five architectural facts:

- **MongoDB is mandatory.** Change streams and multi-document transactions need a replica set, and `$vectorSearch` needs Atlas Search. Both are available on MongoDB Atlas and on the `mongodb/mongodb-atlas-local` Docker image used for local development and CI.
- **Reference sources are read-only examples behind pluggable adapters.** In this prototype, NetBox represents inventory (`/api/dcim/` including sites, devices, interfaces, cables; `/api/circuits/`; `/api/ipam/`; service plugins/custom objects; webhooks via Event Rules) and ServiceNow represents CMDB/ITSM (`cmdb_ci*`, `cmdb_rel_ci`, `incident`, `problem`, `change_request`, `task_ci`; outbound REST messages via Business Rules).
- **SIA is external and produces structured JSON, not only flat lists.** NetBox core has no native SIA engine; impact-related JSON from the NetBox ecosystem arrives via cable/circuit trace endpoints (`GET /api/dcim/interfaces/{id}/trace/` returning 3-tuple segment arrays `[near_end, cable, far_end]`), path/service-mapping plugins (`netbox-path`, `cesnet-service-path-plugin`, `netbox-topology-views`, Custom Objects returning graph/tree JSON), NetBox Assurance deviations, or external domain SIA engines (optical, IP/MPLS, RAN) emitting graph/tree/flat JSON with no customer context.
- **Three distinct operational layers (aligned with TM Forum TMF656/TMF621/TMF638-639 & ServiceNow `cmdb_ci_outage`):**
  1. **Event lifecycle state** lives on the Zone 3 **Outage Envelope** (`outages`), decoupled from ticketing and never computing blast radius locally.
  2. **Engine-asserted impact** lives on Zone 2 **`engine_assessments`**, keyed per `(engine_id, assessment_id)`.
  3. **Derived customer/site rows** live on Zone 2 **`impact_projections`**, computed from Zone 1 topology + engine assertions, evolving/superseding/expiring independently.
- **No live NetBox or ServiceNow instance is assumed** for the prototype. Development and tests run against recorded fixtures and mock servers.

## Goals / Non-Goals

**Goals:**
- A single deployable service with clear internal modules for Zones 1, 2 and 3 and strict separation between the three operational tiers (envelope, engine assessment, derived customer/site projection).
- One mandatory read path through which every Zone 2 and Zone 3 response passes, so freshness and freeze checks cannot be bypassed.
- Deterministic, testable multi-format SIA parsing, graph propagation, health scoring, and explicit ticket-to-outage intake/linking.
- A local stack that runs end to end with one `docker compose up`, using mock sources and multi-engine SIA fixtures.

**Non-Goals:**
- Turning the store into a domain-truth generator (inventory truth stays in NetBox/CMDB, ticket truth stays in ITSM, root impact assertions stay attributed to external SIA engines).
- High availability, sharding, and multi-tenant isolation.
- Fine-grained authorisation (one static API key per client is enough).
- A user interface. The service exposes REST endpoints and an optional MCP tool wrapper only.
- Tuning estimation models beyond similarity-weighted quantiles.

## Decisions

### D1. Language and runtime: Python 3.12, FastAPI and the PyMongo async API
Python has mature clients for NetBox (`pynetbox`) and ServiceNow (`httpx`), the official PyMongo async driver (`AsyncMongoClient`, replacing Motor), first-class embedding SDKs, and fits the RAG and agent ecosystem. FastAPI provides typed Pydantic v2 models that serve as both API schemas and MongoDB document validators.
*Alternatives:* TypeScript/Node (weaker data/embedding ecosystem) and Go (higher friction for rapid RAG/schema iteration). Prototype speed outweighs raw throughput here.

### D2. Collections (mapped to Data Kinds and Zones)

| Collection | Zone | Data Kind / Tier | Contents |
|---|---|---|---|
| `meta` | 1 | Control | Singleton `{_id: "inventory", version: N, updated_at}` counter |
| `ingestion_runs` | 1 | Control | One doc per run: `source`, `mode` (`poll`/`webhook`), `status` (`succeeded`/`partial`/`failed`), high-water marks, errors, produced `inventory_version` |
| `entities` | 1 | Data Kind 1: Resource + Service Inventory | One denormalised document per assurance-graph entity, with `site` and `customer_id` metadata |
| `entity_history` | 1 | Data Kind 1: Inventory History | Immutable prior entity versions, keyed `(entity_id, record_version)` |
| `itsm_records` | 1 | Data Kind 3: ITSM Tickets | Read-only incidents, problems (`resolution`, `fix_duration_s`), and change requests with linked CI refs and embedding |
| `engine_assessments` | 2 | Data Kind 2 (Tier A): Engine-Asserted Impact | Raw + normalised SIA assertion per `(engine_id, assessment_id)`, `format` (`graph`\|`path_tree`\|`netbox_trace`\|`flat`), `originating_resources`, `impacted_nodes`, `impacted_edges`, `unresolved`, `inventory_version`, `status` (`active`\|`superseded`\|`cleared`\|`expired`), `superseded_by`, `expires_at` |
| `impact_projections` | 2 | Data Kind 2 (Tier B): Derived Customer/Site Rows | Derived blast radius linked via `assessment_ref` and `engine_id`: `inventory_version`, `entities` (with level, health, paths), `customer_site_rows` (`customer_id`, `customer_service_id`, `customer_topology_id`, `site`, `severity`, `health`, `paths`), `informational_exposure`, `status` (`active`\|`superseded`\|`cleared`\|`expired`), `superseded_by`, `expires_at` |
| `outages` | 3 | Outage Event Envelope | First-class correlation anchor: `_id`, explicit `kind` (`planned`\|`unplanned`), `lifecycle_state` (`scheduled`\|`active`\|`mitigated`\|`resolved`\|`cancelled`\|`closed`), `freeze_state` (`unfrozen`\|`frozen`, `frozen_at`), `window` (`started_at`, `ended_at`, `planned_start`, `planned_end`), `correlation_status`, `ticket_links[]`, `linked_outages[]`, `assessment_refs` (per `engine_id`), `projection_refs` (per `engine_id`), `root_cause`, `timeline[]`, `current_estimates`, `summary`, `embedding`. **Never stores locally computed blast-radius rows.** |
| `estimate_history` | 3 | RAG Estimates | Every recomputed duration/time-to-fix estimate with `outage_id`, projection version stamp(s), and `embedding_model` |
| `stream_offsets` | — | Control | Change-stream resume tokens and source high-water marks |

Entity document shape (`entities`):
```json
{
  "_id": "ent:device:nb-123",
  "level": "resource", "kind": "device", "name": "man-core-r1",
  "site": "MAN1", "customer_id": null,
  "sources": [{"system": "netbox", "type": "dcim.device", "id": 123},
              {"system": "servicenow", "type": "cmdb_ci_ip_router", "id": "a1b2..."}],
  "attrs": {"site": "MAN1", "role": "core", "serial": "..."},
  "edges": [{"target": "ent:circuit:nb-77", "rel": "depends_on",
             "type": "impacting", "group": null, "source": "netbox.cable:991"}],
  "state": {"oper_status": "up", "role": "active", "alarms": [], "updated_at": "..."},
  "record_version": 7, "inventory_version": 42,
  "summary": "Core router man-core-r1 at site MAN1 …", "embedding": [/* 1024 floats */],
  "embedding_model": "voyage-3.5"
}
```
Edges point from dependent entity to dependency, so impact flows upward against edge direction. `group` identifies a redundancy group (`active/active` or `active/standby`).

Outage envelope document shape (`outages`):
```json
{
  "_id": "out:2026-00042",
  "kind": "unplanned",
  "lifecycle_state": "active",
  "freeze_state": "unfrozen", "frozen_at": null,
  "window": {"started_at": "...", "ended_at": null, "planned_start": null, "planned_end": null},
  "correlation_status": "correlated",
  "ticket_links": [
    {"system": "servicenow", "ticket_type": "incident", "ticket_id": "INC00123", "role": "primary", "linked_at": "..."},
    {"system": "servicenow", "ticket_type": "change_request", "ticket_id": "CHG00991", "role": "remediation", "linked_at": "..."}
  ],
  "linked_outages": [],
  "assessment_refs": {
    "engine-optical": {"assessment_id": "asm:opt-91", "inventory_version": 42}
  },
  "projection_refs": {
    "engine-optical": {"projection_id": "prj:opt-91:v42", "inventory_version": 42}
  },
  "root_cause": {"engines": [...], "tickets": [...]},
  "timeline": [...],
  "current_estimates": {...},
  "summary": "...", "embedding": [/* 1024 floats */], "embedding_model": "voyage-3.5"
}
```

*Alternative considered:* embedding `customer_site_rows` inside `outages` and merging `engine_assessments` with `impact_projections`. Rejected because it conflates _what happened_ with _who felt it_, prevents per-engine assessments and customer/site projections from superseding or expiring independently, and turns the Zone 3 cache into a local blast-radius calculator.

### D3. Indexes
- `entities`: `{"edges.target": 1, "edges.type": 1}` (multikey reverse-dependency lookup); `{level: 1, kind: 1}`; `{site: 1}`; `{customer_id: 1}`; `{"sources.system": 1, "sources.id": 1}` (unique).
- `entity_history`: `{entity_id: 1, inventory_version: -1}` (point-in-time reads).
- `engine_assessments`: `{engine_id: 1, assessment_id: 1}` (unique); `{status: 1, inventory_version: 1}`; `{expires_at: 1}` (partial filter on `status: "active"`).
- `impact_projections`: `{assessment_ref: 1, inventory_version: -1}`; `{status: 1, inventory_version: 1}`; `{"customer_site_rows.customer_id": 1}`; `{"customer_site_rows.site": 1}`; `{"entities.id": 1}`; `{expires_at: 1}`.
- `outages`: `{kind: 1, lifecycle_state: 1, freeze_state: 1}`; `{"ticket_links.ticket_id": 1}`; `{"linked_outages.outage_id": 1}`; `{"window.started_at": -1}`.
- Atlas Vector Search indexes on `entities.embedding`, `outages.embedding`, and `itsm_records.embedding` (cosine, 1024 dims). Filter fields: `level`, `kind`, `site`, `sources.system` (`entities`); `kind`, `lifecycle_state`, `freeze_state` (`outages`); `record_type` (`itsm_records`).

### D4. Inventory versioning and transactions
Each ingestion run stages normalised changes and commits them in one multi-document transaction: increments `meta.inventory.version` via `$inc`, writes changed `entities` and `itsm_records` with the new `inventory_version`, copies previous `entities` into `entity_history`, and closes `ingestion_runs`. An empty run skips the transaction so the version does not advance.

Webhook deliveries are debounced into 2-second micro-runs, with idempotency keys (`system`, `object`, `action`, `timestamp`) in a TTL collection. Run-time state changes (alarms, oper status, role) also advance the inventory version because failover alters blast radius.

### D5. Point-in-time graph reads
A projection walk at version N reads current `entities` and substitutes the latest `entity_history` version ≤ N whenever `entity.inventory_version > N`. This yields a consistent snapshot without holding a long-running snapshot transaction.

### D6. Multi-format SIA normalisation and application-side BFS
A `SiaPayloadParser` registry normalises incoming JSON into a canonical `EngineAssessment` while preserving `raw_payload`:
1. **`graph`:** `originating_resources` / `root_nodes`, `nodes[]` (resource ref, severity, cause), `edges[]`.
2. **`path_tree`:** Nested target/service trees (`target_object`, `impacted_services`, `impacted_circuits`, `path_dependency`) typical of NetBox path/service-mapping plugins.
3. **`netbox_trace`:** Ordered arrays of 3-tuples `[near_end_termination, cable, far_end_termination]` matching NetBox `GET /api/dcim/interfaces/{id}/trace/` and circuit path outputs.
4. **`flat`:** Legacy flat list of resource identifiers with severity and optional cause.

Each parsed resource identifier resolves against Zone 1 `entities`; unresolved IDs are stored under `unresolved`. From the resolved originating/impacted resources, `impact/propagate.py` runs an upward application-side BFS along `edges` matching `{$elemMatch: {target: {$in: frontier}, type: "impacting"}}` using D5 point-in-time reads and a visited set for cycle safety. Informational matches go into `informational_exposure` without entering the frontier. The walk outputs an `impact_projections` document containing impacted entities and explicit `customer_site_rows` (joining customer identity, customer service, customer topology, and `site`).

Planned maintenance assessments (e.g., triggered for a scheduled change request's target CIs) enter through Zone 2 under `engine_id: "planned-change"` and produce normal `engine_assessments` + `impact_projections` records — Zone 3 never runs BFS or calculates blast radius locally.

*Alternative considered:* `$graphLookup`. Rejected because it cannot restrict hops to array elements with `type: "impacting"`, cannot apply D5 point-in-time history substitution, and does not emit full paths.

### D7. Change streams, ticket intake policy, and expiry sweep
A single worker process consumes four change streams (each with a persisted resume token) plus a periodic expiry sweep:
1. **`meta` (version advance):** Recomputes every `active` `impact_projections` document at the new version, marks the old projection `superseded` (`superseded_by`), and updates `projection_refs` on any **unfrozen** `outages` referencing that projection (frozen outages are skipped).
2. **`entities` (`state.role` / `state.oper_status`):** Re-types failover edges in the redundancy group as a follow-on run, advancing the inventory version.
3. **`engine_assessments` (new / superseded / cleared):** Derives a new `impact_projections` document, then correlates with open unfrozen `outages` by overlapping footprint/window. If an open unfrozen outage matches, updates its `assessment_refs[engine_id]` and `projection_refs[engine_id]`; otherwise opens an impact-window-first `unplanned` outage envelope (`ticket_links: []`, `correlation_status: "pending"`).
4. **`itsm_records` (incident / change / problem updates):** Applies the documented **Option A intake and linking policy**:
   - Computes candidate CI overlap against open unfrozen outages within the correlation window.
   - If a matching open unfrozen outage exists, appends the ticket to `ticket_links[]` (with role `primary`, `related`, or `remediation`) without mutating the outage's `kind` or identity, and appends to `timeline`.
   - If no open outage matches: for an incident, opens a ticket-initiated `unplanned` envelope; for a scheduled change request with planned-window targets, submits a `planned-change` assessment to Zone 2 and opens a `planned` envelope referencing the resulting Zone 2 assessment/projection.
   - If two already-created envelopes are later found to share a footprint or operator correlation, connects them via explicit `linked_outages[]` (e.g., `relation: "related"` or `"parent"`/`"child"`) without silently mutating or deleting either envelope's ownership.
   - Updates `lifecycle_state` on unfrozen outages and triggers estimate recomputation; **never** mutates `frozen` outages.
5. **Expiry sweep:** Transitions any `active` `engine_assessments` or `impact_projections` past `expires_at` to `status: "expired"` independently, without deleting or unfreezing outage envelopes.

### D8. Health score
Severity-to-health defaults: `critical` 0, `major` 40, `minor` 75, `warning` 90, unimpacted 100. Impacting dependencies are grouped by `edge.group` (ungrouped edges form singleton groups). Group health is the mean for `active/active` and the active member's health for `active/standby`. Entity health is the minimum across groups. Weights are configurable.

### D9. Freshness and freeze semantics: one mandatory read path
Every Zone 2 (`engine_assessments`, `impact_projections`) and Zone 3 (`outages`, `estimates`) response model requires a `freshness` field populated by a single `assess_freshness(...)` function in the response serialiser, reading the live version directly from `meta` without caching. Enforced by typing and a route-walking test.

Resolution order:
1. **Frozen outage envelopes (`freeze_state == "frozen"`):** Returns `is_frozen: true`, `is_current: false`, `snapshot_version` (locked version(s)), `live_version`, `status: "frozen"`, and a notice stating the record is a frozen historical snapshot.
2. **Misaligned chain:** Any referenced `assessment_ref` / `projection_ref` / `estimate` version stamp disagrees with the target Zone 2 document's stamp, or any stamp exceeds `live_version` → `status: "misaligned"`, `is_current: false`, detailing conflicting stamps.
3. **Stale:** Any active referenced stamp is lower than `live_version` → `status: "stale"`, `is_current: false`, with `version_lag`, `footprint_changed`, and per-engine freshness breakdown.
4. **Current:** All active referenced stamps equal `live_version` and chains align → `status: "current"`, `is_current: true`.

For agent and RAG outputs, the formatter prepends a plain-text staleness or frozen-snapshot notice directly to the retrieved text.

### D10. Embeddings
An `Embedder` protocol has three implementations: `VoyageEmbedder` (`voyage-3.5`, 1024 dims, default), `LocalEmbedder` (sentence-transformers, offline), and `HashEmbedder` (deterministic, tests). Summary text is template-generated and hashed so embeddings regenerate only on material summary changes, recording `embedding_model`.

### D11. RAG estimation
- **Duration:** `$vectorSearch` over `outages` filtered to `lifecycle_state` in `["resolved", "closed"]` and matching explicit `kind` (`planned` | `unplanned`), `numCandidates: 150`, `limit: 10`, threshold default `0.75`; computes similarity-weighted P25/P50/P75 of actual durations (and overrun relative to `window.planned_end` for `planned` outages).
- **Time-to-fix:** `$vectorSearch` over `itsm_records` (`record_type: "problem"` with non-null resolution) using root cause, resource kind, and linked ticket descriptions.
- **Confidence:** `high` (≥ 5 neighbours, mean similarity ≥ 0.85, IQR/P50 ≤ 0.5), `medium` (≥ 3 neighbours), else `low`. Downgraded by one level with `inputs_stale: true` when the outage's referenced projections or current-context neighbours are `stale` or `misaligned`.
- **Freeze rule:** Recomputes only on `unfrozen` outages; `frozen` outages retain their locked estimates.

### D12. Pluggable ingestion adapters and SIA parsers
`SourceAdapter` defines `poll(since) -> Iterable[SourceObject]` and `parse_webhook(payload) -> Iterable[SourceObject]`. `NetBoxAdapter` (including `dcim.site`, devices, interfaces, cables, circuits, IPs, services) and `ServiceNowAdapter` (`cmdb_ci*`, `cmdb_rel_ci`, `incident`, `problem`, `change_request`, `task_ci`) are the reference prototype implementations behind a GET-only HTTP client guard. `Normaliser` maps source objects to `entities` (with `site` and `customer_id`) and `itsm_records`; `Reconciler` merges on configurable correlation keys (default: serial number, then normalised hostname). `SiaPayloadParser` accepts `graph`, `path_tree`, `netbox_trace`, and `flat` JSON formats.

### D13. API surface
- **Zone 1 (Inventory & Tickets):** `GET /entities/{id}` (`?at_version=`), `GET /entities/{id}/dependants?type=`, `POST /entities/search`.
- **Zone 2 (Engine Assessments & Derived Projections):**
  - `POST /sia/assessments` (multi-engine structured JSON intake)
  - `GET /assessments/{id}`, `GET /assessments?engine_id=&status=`
  - `GET /projections/{id}`, `GET /projections?engine_id=&customer=&site=&status=active`
- **Zone 3 (Outage Envelopes & RAG):**
  - `GET /outages` (filters: `kind`, `lifecycle_state`, `freeze_state`, `customer`, `site`, `ticket_id`, `from`, `to`, `require_current`)
  - `GET /outages/{id}` (`?include_projections=true` returns envelope, per-engine assessments, and derived `customer_site_rows` in distinct top-level fields)
  - `POST /outages/{id}/tickets` (explicit ticket link), `POST /outages/{id}/link` (explicit multi-outage link), `POST /outages/{id}/freeze` (explicit freeze)
  - `POST /outages/search`, `GET /outages/{id}/estimates`
- **Agent & Observability:** `POST /agent/retrieve`, `GET /freshness` (JSON per zone/tier), `GET /metrics` (Prometheus).
- **Webhooks:** `POST /webhooks/netbox`, `POST /webhooks/servicenow` (HMAC-verified).
- **Optional MCP wrapper:** wraps `/agent/retrieve`, `/outages`, `/projections`, and `/assessments`, reusing the same freshness serialisers.

### D14. Layout and tooling
```
src/sis/
  config.py  db.py  models/  versioning.py
  ingestion/  (adapters/, normalise.py, reconcile.py, runner.py, webhooks.py)
  graph/      (repo.py, snapshot.py, edges.py)
  impact/     (parsers.py, assessments.py, propagate.py, score.py, projections.py)
  outages/    (envelope.py, intake.py, lifecycle.py, freeze.py, summarise.py)
  freshness/  (assess.py, metrics.py)
  rag/        (embed.py, retrieve.py, estimate.py)
  api/  worker/  mcp/
tests/  fixtures/  mocks/  (netbox_mock.py, servicenow_mock.py)  bench/
```
Tooling: `uv`, `pytest`, `testcontainers` (`mongodb/mongodb-atlas-local`), `ruff`, `mypy`. Fixture topology: fictional UK ISP (`NexFibre UK`).

## Risks / Trade-offs

- [NetBox has no native SIA engine] → Support NetBox `/trace/` 3-tuple arrays, path-plugin trees, generic graphs, and flat lists via `SiaPayloadParser`, keeping fixtures faithful to published NetBox REST/plugin schemas.
- [Separating `outages`, `engine_assessments`, and `impact_projections` adds read-time joins] → Envelope reads with `include_projections=true` perform bounded `$in` lookups by pointer IDs (typically 1–3 engines per outage), keeping the join sub-millisecond while preserving tier independence.
- [Multi-engine assessments can disagree or expire at different times] → Each engine's assessment and projection carry independent status, TTL, and freshness blocks; the outage envelope surfaces per-engine pointers and worst-case live freshness rather than silently picking one winner.
- [Global version churn makes projections stale often] → Webhook debouncing (D4), fast projection recomputation (D7), `footprint_changed`, and per-zone/tier lag metrics.
- [Vector search on Atlas Local vs. Atlas] → Pin image version, keep index definitions as code, benchmark on Atlas when available.
- [Application-side BFS wide fan-out] → Batched `$in` queries per hop; benchmark at fixture scale and document limits.
- [`entity_history` storage growth] → TTL beyond retention window (default 30 days) with exemptions for versions referenced by active projections or frozen outages.
- [Embedding provider outage blocks ingestion] → Embeddings run asynchronously; records missing vectors are marked `embedding_pending` for backfill.

## Migration Plan

Not applicable. Greenfield prototype deployed via `docker compose up` (Atlas Local, API, worker, mocks). Index creation is idempotent at start-up. Rollback is to drop the database.

## Open Questions

- Which correlation key works best for reconciliation against real target inventory and CMDB data (default: serial number, then normalised hostname)? Configuration, not a design change.
- Exact CI-class-to-level mapping table and SIA engine TTL defaults (`expires_at`). Configuration.
- Severity weights, similarity thresholds, and automatic freeze timing (immediate on `closed` vs. configurable grace period after `resolved`). Configuration.
