# Design

## Context

This is a greenfield repository with no existing code or specs. See `proposal.md` (Why) for the motivation and `specs/*/spec.md` for the behaviour contract. The design is constrained by four facts:

- **MongoDB is mandatory.** Change streams and multi-document transactions need a replica set, and `$vectorSearch` needs Atlas Search. Both are available on MongoDB Atlas and on the `mongodb/mongodb-atlas-local` Docker image, which is used for local development and CI.
- **The sources are read-only.** NetBox has a REST API (`/api/dcim/`, `/api/circuits/`, `/api/ipam/` and the `netbox-plugin` services or the `ipam/services` endpoint) and supports webhooks through Event Rules. ServiceNow has the Table API (`cmdb_ci*`, `cmdb_rel_ci`, `incident`, `problem`, `change_request`, `task_ci`) and can push changes through outbound REST messages from Business Rules.
- **SIA is external.** SIA results arrive as a flat list of impacted resources, and the store never computes root SIA itself.
- **No live NetBox or ServiceNow instance is assumed** for the prototype. Development and tests run against recorded fixtures and mock servers.

## Goals / Non-Goals

**Goals:**
- A single deployable service with clear internal modules for Zones 1, 2 and 3.
- One read path through which every Zone 2 and Zone 3 response passes, so freshness checks cannot be bypassed.
- Deterministic, testable propagation and scoring.
- A local stack that runs end to end with one `docker compose up`, using the mock sources.

**Non-Goals:**
- High availability, sharding and multi-tenant isolation.
- Fine-grained authorisation (one static API key per client is enough).
- A user interface. The service exposes REST endpoints and an agent tool interface only.
- Tuning the estimation models beyond similarity-weighted quantiles.

## Decisions

### D1. Language and runtime: Python 3.12, FastAPI and the PyMongo async API
Python has mature clients for NetBox (`pynetbox`) and ServiceNow (plain HTTP via `httpx` is enough), the official PyMongo async driver (`AsyncMongoClient`, which replaces Motor), first-class embedding SDKs, and fits the RAG and agent ecosystem. FastAPI provides typed request and response models (Pydantic v2), which also serve as the document schemas.
*Alternatives:* TypeScript/Node, which has a good MongoDB driver but a weaker ecosystem for data and embeddings; and Go, which is fast but adds friction for RAG experiments. Prototype speed outweighs raw performance here.

### D2. Collections

| Collection | Zone | Contents |
|---|---|---|
| `meta` | 1 | The singleton `{_id: "inventory", version: N, updated_at}` counter |
| `ingestion_runs` | 1 | One document per run: source, mode (`poll` or `webhook`), status (`succeeded`, `partial` or `failed`), high-water marks, errors, and the `inventory_version` it produced |
| `entities` | 1 | One denormalised document per assurance-graph entity (shape below) |
| `entity_history` | 1 | Immutable copies of earlier record versions, keyed `(entity_id, record_version)` |
| `itsm_records` | 1 | Incidents, problems and change requests, each a versioned document with linked CI identifiers and an embedding (problems carry `resolution` and `fix_duration_s`) |
| `sia_results` | 2 | Raw SIA input, the `unresolved` list and the processing status |
| `impacts` | 2 | Computed impact results: impacted entities with level, health, paths, `informational_exposure`, `inventory_version`, `status` (`open`, `cleared` or `superseded`) and `superseded_by` |
| `events` | 3 | Outage events: type, status, affected customer services, root cause, timeline, `impact_ref`, `inventory_version`, current estimates, summary text and embedding |
| `estimate_history` | 3 | Every recomputed estimate, with the event identifier, version stamp and model identifier |
| `stream_offsets` | — | Change-stream resume tokens and source high-water marks |

Entity document shape:
```json
{
  "_id": "ent:device:nb-123",
  "level": "resource", "kind": "device", "name": "man-core-r1",
  "sources": [{"system": "netbox", "type": "dcim.device", "id": 123},
              {"system": "servicenow", "type": "cmdb_ci_ip_router", "id": "a1b2..."}],
  "attrs": {"site": "MAN1", "role": "core", "serial": "..."},
  "edges": [{"target": "ent:circuit:nb-77", "rel": "depends_on",
             "type": "impacting", "group": null, "source": "netbox.cable:991"}],
  "state": {"oper_status": "up", "role": "active", "alarms": [], "updated_at": "..."},
  "record_version": 7, "inventory_version": 42,
  "summary": "Core router man-core-r1 at MAN1 …", "embedding": [/* 1024 floats */],
  "embedding_model": "voyage-3.5"
}
```
Edges point from the dependent entity to its dependency. Impact therefore flows against the edge direction, which means upward. The `group` field identifies a redundancy group (for example, `active/active` or `active/standby`) and is used by scoring and failover re-typing.

*Alternative considered:* a separate `edges` collection, which is normalised and graph-friendly. It was rejected because the requirements call for one denormalised record per entity, and it would also break the single-lookup entity view.

### D3. Indexes
- `entities`: `{"edges.target": 1, "edges.type": 1}`, a multikey index that powers the reverse-dependency lookup; `{level: 1, kind: 1}`; `{"sources.system": 1, "sources.id": 1}`, unique, for reconciliation.
- `entity_history`: `{entity_id: 1, inventory_version: -1}`, for point-in-time reads.
- `impacts`: `{status: 1, inventory_version: 1}` and `{"entities.id": 1}`.
- `events`: `{status: 1, type: 1}`, `{"affected.customer_id": 1}` and `{impact_ref: 1}`.
- Atlas Vector Search indexes on `entities.embedding`, `events.embedding` and `itsm_records.embedding`, with cosine similarity and 1024 dimensions. Their filter fields are `level`, `kind` and `sources.system` (entities); `type` and `status` (events); and `record_type` (ITSM records).

### D4. Inventory versioning and transactions
Each ingestion run stages its normalised changes, then commits them in one multi-document transaction. The transaction does four things: increments `meta.inventory.version` with `$inc`, writes the changed `entities` and `itsm_records` with the new `inventory_version`, copies the previous documents into `entity_history`, and closes the `ingestion_runs` document. Because the counter is incremented inside the transaction, concurrent runs receive distinct versions, and an aborted run never consumes one. A run with no changes skips the transaction, so the version does not advance.

Each webhook delivery is a micro-run. Deliveries are debounced into a 2-second batch, so that a burst of NetBox events advances the version once, not dozens of times. Idempotency comes from a delivery key (`system`, `object`, `action`, `timestamp`) held in a TTL collection.

Run-time state that arrives through ingestion (alarms, oper status, role) also goes through a run, so it advances the version too. **Decision:** the inventory version covers *all* Zone 1 change, not just topology. Any Zone 1 change can alter the blast radius (a failover is a run-time state change), so a narrower version would let impact be served as current when it is not. The resulting noise from unrelated changes is reduced by the `footprint_changed` indicator (see the freshness spec) and by fast recomputation (D7).
*Alternative:* separate topology and state versions. This was rejected as harder to reason about, and it leaves a gap in the guarantee that misaligned data is never served as current.

### D5. Point-in-time graph reads
A propagation walk at version N reads current `entities` documents. For any document whose `inventory_version` is greater than N, it substitutes the latest `entity_history` document with an `inventory_version` of N or lower. A walk therefore sees one consistent snapshot without needing a long-running snapshot transaction, which would hit the 60-second transaction limit and pin storage history.

### D6. Traversal: application-side BFS, not `$graphLookup`
Propagation is an upward BFS. Each hop issues one batched query, `find({"edges": {$elemMatch: {target: {$in: frontier}, type: "impacting"}}})`, served by the multikey index, then applies the version substitution from D5. A visited set guarantees termination on cycles. Informational matches are collected into `informational_exposure` but never added to the frontier.
*Alternative:* `$graphLookup`. It cannot restrict the walk to array *elements* whose `type` is `impacting` (`restrictSearchWithMatch` filters whole documents), it cannot do point-in-time substitution, and it does not return paths. Application-side BFS costs a round trip per level, but the assurance hierarchy is shallow (four levels, plus a small number of same-level hops).

### D7. Change streams drive recomputation
A single worker process consumes three change streams, persisting a resume token for each:
1. `meta` (version advance): recompute every `open` impact against the new version, as in D5 and D6, mark the earlier result `superseded`, then update the linked events and their estimates.
2. `entities` (updates to `state.role` or `state.oper_status`): re-type edges in the affected redundancy group (failover). The re-typing is written back as part of a follow-on run, so it advances the version.
3. `itsm_records` (state changes on incidents and changes): create or correlate events, update their lifecycle and status, and trigger an estimate recompute.

Steady-state staleness is bounded by the recompute latency, which is measured in tasks.

### D8. Health score
Each dependency is assigned a health value from its severity: `critical` is 0, `major` 40, `minor` 75, `warning` 90, and not impacted is 100. Impacting dependencies are grouped by `edge.group`, and a dependency with no group forms a group of its own. A group's health is the mean of its members' health for `active/active` groups, and the active member's health for `active/standby` groups. An entity's health is the minimum across its groups. This rule is deterministic, satisfies the redundancy scenarios, and is simple to explain. The weights are configuration.

### D9. Freshness: one mandatory read path
Every Zone 2 and Zone 3 response model includes a `freshness` field, which is populated by a single `assess_freshness(item)` function in the response serialiser. Repository methods return internal models that cannot be serialised without it, which is enforced by type and by a test that walks all routes. The live version is read from `meta` for each request (a single `_id` lookup) and is not cached, so that a version advance is seen immediately.

The status is resolved in this order. The item is `misaligned` if its chain stamps differ (the event stamp is not equal to the impact stamp, or the estimate stamp is not equal to the event stamp) or if its stamp is higher than the live version. Otherwise it is `stale` if its stamp is lower than the live version. Otherwise it is `current`. `footprint_changed` is computed by checking whether any footprint entity has `inventory_version > stamped`. For agent and RAG output, the formatter prepends a plain-text staleness notice to the retrieved text.

### D10. Embeddings
An `Embedder` protocol has three implementations:
- `VoyageEmbedder`: `voyage-3.5` at 1024 dimensions. This is the default; Voyage is MongoDB's own embedding provider.
- `LocalEmbedder`: sentence-transformers, for offline development.
- `HashEmbedder`: deterministic, for tests.

The summary text is generated from a template for each document kind, and is stored alongside the vector. An embedding is regenerated only when the summary text changes, which is detected by hashing it. The model identifier is stored with every vector, so that a model change can be detected and the vectors backfilled.

### D11. RAG estimation
- **Duration:** the store runs `$vectorSearch` over `events` (filtered to `status: resolved` or `status: closed` and the same `type`), with `numCandidates: 150` and `limit: 10`, and keeps the hits above the similarity threshold (default 0.75). It computes similarity-weighted P25, P50 and P75 of the actual durations. For planned events, it reports the change window plus the P50 overrun observed among similar changes.
- **Time-to-fix:** the store runs `$vectorSearch` over `itsm_records` (filtered to `record_type: problem` with a non-null resolution), using a query built from the root cause, the resource kind and the incident description. It reports the weighted quantiles of `fix_duration_s` and returns the top resolution summaries.
- **Confidence:** the base confidence is `high` when there are at least 5 neighbours, the mean similarity is at least 0.85 and the interquartile range divided by P50 is at most 0.5. It is `medium` when there are at least 3 neighbours, and `low` otherwise. If the event is not `current`, the confidence is lowered by one level and `inputs_stale` is set. A neighbour that is itself `misaligned` is excluded and counted.
- **Triggers:** the change-stream events in D7, plus the event's own version-stamp changes.

### D12. Ingestion adapters
`NetBoxAdapter` and `ServiceNowAdapter` implement `poll(since) -> Iterable[SourceObject]` and `parse_webhook(payload) -> Iterable[SourceObject]`. They use HTTP GET only, and an outbound-request guard in the HTTP client rejects any other method. A test asserts this guard. A `Normaliser` maps source objects to entity and ITSM documents, and assigns the level and kind from a configurable mapping table (for example, `dcim.device` → `resource/device`; ServiceNow `cmdb_ci_service_business` → `customer_service`; a customer's site group → `customer_topology`). A `Reconciler` merges NetBox and ServiceNow records on a configurable correlation key, which defaults to serial number and then normalised hostname.

### D13. API surface
- `GET /entities/{id}` (`?at_version=`), `GET /entities/{id}/dependants?type=` and `POST /entities/search` (vector search).
- `POST /sia/results`, `GET /impacts/{id}` and `GET /impacts?status=open`.
- `GET /events` (filters: `type`, `status`, `customer`, `from`, `to`, `require_current`), `GET /events/{id}`, `POST /events/search` and `GET /events/{id}/estimates`.
- `POST /agent/retrieve`: unified semantic memory retrieval over entities, events and problems.
- `GET /freshness` (JSON) and `GET /metrics` (Prometheus).
- `POST /webhooks/netbox` and `POST /webhooks/servicenow`, each verified with an HMAC secret.
- An optional thin MCP server that wraps `/agent/retrieve`, `/events` and `/impacts` as agent tools, reusing the same serialisers so the freshness notice is preserved.

### D14. Layout and tooling
```
src/sis/
  config.py  db.py  models/  versioning.py
  ingestion/  (adapters/, normalise.py, reconcile.py, runner.py, webhooks.py)
  graph/      (repo.py, snapshot.py, edges.py)
  impact/     (intake.py, propagate.py, score.py)
  events/     (correlate.py, lifecycle.py, summarise.py)
  freshness/  (assess.py, metrics.py)
  rag/        (embed.py, retrieve.py, estimate.py)
  api/  worker/  mcp/
tests/  fixtures/  mocks/  (netbox_mock.py, servicenow_mock.py)  bench/
```
The tooling is `uv`, `pytest`, `testcontainers` (the `mongodb-atlas-local` image), `ruff` and `mypy`. The fixture topology is a fictional UK ISP, which matches the naming in the shared corpus (`NexFibre UK`).

## Risks / Trade-offs

- [Global version churn makes everything stale often] → Webhook debouncing (D4), automatic recomputation (D7), the `footprint_changed` indicator, and per-zone lag metrics. The recompute latency is measured and reported.
- [Vector search on Atlas Local behaves differently from Atlas] → Pin the image version, and keep index definitions as code. Run the latency benchmark on both if Atlas is available.
- [Application-side BFS is slow for wide fan-out (one resource feeding thousands of services)] → Batched `$in` queries per hop; benchmark at fixture scale; record the fan-out limit as a known gap.
- [Recording `entity_history` on every state change grows storage quickly] → A TTL on history older than the retention window (default 30 days), with exemptions for versions that are still referenced by open impacts or events.
- [Correlation keys between NetBox and ServiceNow are unreliable in real data] → The key is configurable, single-source entities are flagged, and a reconciliation report lists them.
- [Mock sources diverge from real API shapes] → Fixtures are recorded from the published NetBox and ServiceNow API schemas. Adapters are contract-tested against those schemas.
- [Embedding provider outage blocks ingestion] → Embedding is asynchronous to the ingestion commit. A record without an embedding is marked `embedding_pending` and is backfilled later.

## Migration Plan

Not applicable. This is a greenfield prototype. Deployment is `docker compose up` (Atlas Local, the API, the worker and the mocks). Index creation is idempotent at start-up. Rollback is to drop the database.

## Open Questions

- Which correlation key works best for reconciliation against the target NetBox and ServiceNow data? The default is serial number and then hostname; this is configuration, not a design change.
- The exact mapping from ServiceNow CI classes to the four levels for the target CMDB. The mapping table is configuration.
- Severity weights and the similarity threshold. Defaults are set here and tuned against historical data later.
