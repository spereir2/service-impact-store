# Tasks

## 1. Data model and foundations

- [ ] 1.1 Scaffold the `uv` project and the `src/sis/` package layout from design D14, with `ruff`, `mypy` and `pytest` configured; verify that `uv run pytest` and `uv run ruff check` pass on the empty skeleton
- [ ] 1.2 Add `docker-compose.yml` with a pinned `mongodb/mongodb-atlas-local` image, the API, the worker and the mock-source services; verify with `docker compose up` that the replica set reports `PRIMARY` and that `$vectorSearch` is available
- [ ] 1.3 Implement `config.py` (env-driven settings: Mongo URI, source URLs and tokens, embedder choice, severity weights, similarity thresholds, CI-class-to-level mapping table); verify with unit tests for defaults and env overrides
- [ ] 1.4 Define the Pydantic v2 models for entity, edge, run-time state, ITSM record, ingestion run, SIA result, impact result, outage event, estimate and freshness block (design D2). Enforce `level` ∈ the four levels, `edge.type` ∈ {`impacting`, `informational`}, and the rule that impacting edges never point upward; verify with unit tests that reject an unknown level, an untyped edge and an upward impacting edge (assurance-graph specs)
- [ ] 1.5 Implement `db.py`: an `AsyncMongoClient` factory, plus idempotent creation of every collection, the B-tree indexes and the three Atlas Vector Search index definitions (design D3); verify with a testcontainers test that runs creation twice and asserts that all indexes exist
- [ ] 1.6 Implement `versioning.py`: the `meta.inventory` counter, and a `commit_run()` transaction that increments the version, writes the documents with the new stamp, copies the previous versions into `entity_history` and closes the run (design D4); verify with tests that a run with changes advances N to N+1, an empty run keeps N, an aborted transaction does not consume a version, and two concurrent runs receive distinct versions
- [ ] 1.7 Implement the `Embedder` protocol with `HashEmbedder`, `LocalEmbedder` and `VoyageEmbedder`, plus summary-text templates and regeneration keyed on the summary hash (design D10); verify with unit tests that the summary is deterministic, that an unchanged summary skips re-embedding, and that `embedding_model` is recorded
- [ ] 1.8 Verify the data model: an integration test writes one entity of each level and reads back the full denormalised view in a single `find_one` (spec: one denormalised record per entity); document the collection and document shapes in `docs/data-model.md`

## 2. Ingestion (Zone 1)

- [ ] 2.1 Build the NetBox and ServiceNow mock servers and recorded fixtures, using a fictional UK ISP topology: about 50 devices, cables, circuits, IPs and services, plus CIs, CI relations, incidents, problems (with resolutions and fix durations) and change requests; verify that the mocks serve paginated responses that match the published API schemas
- [ ] 2.2 Implement a GET-only HTTP client guard that raises on any non-GET method to a configured source host (design D12); verify with a test that a POST, PUT, PATCH or DELETE raises, and that the request log contains GETs only (spec: read-only source access)
- [ ] 2.3 Implement `NetBoxAdapter.poll(since)` for devices, interfaces, cables, circuits, IP addresses and services, with incremental `last_updated` filtering; verify against the mock that every object type is returned and that a second poll requests only objects changed since the high-water mark
- [ ] 2.4 Implement `ServiceNowAdapter.poll(since)` for `cmdb_ci*`, `cmdb_rel_ci`, `incident`, `problem`, `change_request` and `task_ci`, using `sys_updated_on` filtering; verify against the mock that CIs keep their class and that ITSM records are linked to their CIs
- [ ] 2.5 Implement the `Normaliser`, which maps source objects to entity and ITSM documents using the level and kind mapping table, turns cables into topology edges, separates service types from instances, and assigns edge types; verify with unit tests for the cable-to-edge, service-instance-to-type and NetBox-device-to-`resource/device` scenarios
- [ ] 2.6 Implement the `Reconciler`, which matches on the configured correlation key (serial number, then hostname), merges records, and flags single-source entities; verify with tests for the "device present in both systems" and "unmatched entity is kept" scenarios
- [ ] 2.7 Implement the ingestion `runner`: poll → normalise → reconcile → diff against the current records → `commit_run()`, with per-object error isolation and `partial` status; verify with tests that a malformed object yields `partial`, that the other objects are ingested, and that the version advances once per run with changes
- [ ] 2.8 Implement the webhook endpoints with HMAC verification, a TTL idempotency-key collection and 2-second debounced micro-runs (design D4); verify that a duplicate delivery changes the record at most once, and that a burst of 20 events produces a single version advance
- [ ] 2.9 Implement run-time state application (alarms, oper status, role), which writes the `state` fields without touching `edges` and emits change events through the `entities` change stream; verify with a test that an alarm update leaves `edges` unchanged and that a change-stream event is observed within 5 seconds
- [ ] 2.10 Verify the ingestion end to end: a full poll of both mocks, followed by a webhook update, produces the expected entity counts, the retained history (record versions 1–3 retrievable), the expected inventory versions, and zero non-GET requests; document the configuration and the mapping table in `docs/ingestion.md`

## 3. Assurance graph

- [ ] 3.1 Implement `graph/repo.py` with get-entity, reverse-dependants-by-edge-type and semantic search filtered by level, kind and source; verify that the reverse lookup's `explain()` shows an `IXSCAN` on `edges.target` and `edges.type`, and that a filtered vector search returns only the requested level
- [ ] 3.2 Implement `graph/snapshot.py`, which reads an entity at inventory version N by substituting from `entity_history` (design D5); verify with a test that an entity changed after N returns its version-N form, and add the `GET /entities/{id}?at_version=` route
- [ ] 3.3 Implement `graph/edges.py`, which re-types failover edges within a redundancy group and commits the result as a follow-on run that increments the record version (design D7.2); verify with the "failover re-types edges" scenario test
- [ ] 3.4 Load the fixture topology into a four-level graph that includes an active/standby protected service, an active/active group and a same-level cycle; verify with a fixture sanity test that every customer topology reaches at least one resource through impacting edges
- [ ] 3.5 Verify the graph: run tests for traversal termination on the cyclic fixture, the single-lookup entity view, and embedding regeneration when an entity's edges change; document the edge semantics and the level rules in `docs/assurance-graph.md`

## 4. Impact propagation (Zone 2)

- [ ] 4.1 Implement SIA intake (`POST /sia/results`): validation, resolution of resource identifiers to entities, the `unresolved` list, and idempotency by result identifier; verify with tests for the valid-result, unknown-identifier and duplicate-result scenarios
- [ ] 4.2 Implement `impact/propagate.py`, an upward BFS along impacting edges with a visited set, path recording and `informational_exposure` collection, reading the version-N snapshot (design D6); verify with tests for "impact reaches the customer topology", "healthy backup path does not raise impact", "informational edge recorded" and "path is returned"
- [ ] 4.3 Implement `impact/score.py` with the group-aware health rule (design D8); verify with tests for "single critical dependency fails" (score 0) and "one of two redundant impacting dependencies fails" (0 < score < 100)
- [ ] 4.4 Stamp every impact result and health score with the version of the snapshot it was walked against; verify with the "version advances mid-walk" test, which injects a version advance during the BFS and asserts that the result is stamped with the starting version
- [ ] 4.5 Implement the worker consumer for the `meta` change stream, which recomputes open impacts at the new version, marks earlier results `superseded_by`, and persists a resume token; verify with the "failover triggers recompute" test and a worker-restart resume test
- [ ] 4.6 Implement impact clearance when a later SIA result for the same scope drops the originating resources; verify with the "resource recovers" test
- [ ] 4.7 Verify the Zone 1 → Zone 2 version-stamp alignment: after a sequence of 5 ingestion runs and 3 SIA results, assert that every open impact's `inventory_version` equals the live version, once the worker has caught up, and that every superseded impact's stamp is lower than its successor's; record the recompute latency (version advance → restamped impact) at p50 and p95; document propagation and scoring in `docs/impact.md`

## 5. Outage events (Zone 3)

- [ ] 5.1 Implement incident correlation, which intersects the incident's CI and `task_ci` set with the impact footprint inside a time window, and creates `unplanned` events with `correlation_status: pending` when no incident matches; verify with the "fault creates an unplanned event" and "impact without an incident" tests
- [ ] 5.2 Implement planned events from scheduled change requests, computing the affected services with the propagation engine at the current version; verify with the "maintenance change creates a planned event" test (3 services, planned window carried)
- [ ] 5.3 Implement root-cause assembly, with attribution to `sia` and `servicenow`, for both unplanned and planned events; verify with the "unplanned root cause" and "planned root cause" tests
- [ ] 5.4 Implement the event lifecycle and status model (`scheduled`, `active`, `resolved`, `cancelled`, `closed`), driven by the `itsm_records` change stream and by new SIA results, with an append-only timeline; verify with the tests for blast-radius widening, incident resolution, change cancellation and activation at window start
- [ ] 5.5 Carry the Zone 2 stamp and `impact_ref` through to events, and update both when the impact result is superseded; verify with the "event stamp matches its impact result" and "recomputed impact updates the event stamp" tests
- [ ] 5.6 Generate the event summary text and embedding, and implement `GET /events` with filters plus `POST /events/search`; verify with the "filter events by affected customer" and "retrieve similar events by meaning" tests
- [ ] 5.7 Verify the Zone 2 → Zone 3 version-stamp alignment: across the scenario run from task 4.7, plus incident and change lifecycle transitions, assert that every open event's stamp equals its `impact_ref` stamp after the worker has caught up; document the event schema and lifecycle in `docs/events.md` for downstream consumers

## 6. Freshness

- [ ] 6.1 Implement `freshness/assess.py` with the `current`, `misaligned` and `stale` resolution order, `version_lag`, `footprint_changed`, `is_current` and the warning text (design D9); verify with unit tests for the "current item", "stale item after the inventory moves", "misaligned chain", "unrelated change" and "footprint changed" scenarios
- [ ] 6.2 Make `freshness` a required field on every Zone 2 and Zone 3 response model, populated in the serialiser; verify with a route-walking test that calls every impact, event, estimate, search and agent route and asserts that each item carries a `freshness` block whose `live_version` comes from `meta`
- [ ] 6.3 Implement the agent and RAG text formatter, which prepends a staleness notice to non-current hits, and the `require_current=true` filter with an excluded count; verify with the "stale context flagged for an agent" and "consumer filter for current-only data" tests
- [ ] 6.4 Implement `GET /freshness` (JSON, per zone) and `GET /metrics` (Prometheus gauges labelled by zone); verify with the "metrics endpoint", "metrics reflect a version advance" and "metrics in scrape format" tests
- [ ] 6.5 Verify the stale flag when the inventory version moves: pause the worker, read an open impact, an event and an estimate (all `current`), advance the inventory with one ingestion run, then read all three again through the REST API, `/agent/retrieve` and `/events/search`; assert `stale`, `is_current: false` and the warning on every channel. Resume the worker, and assert a return to `current` after recompute
- [ ] 6.6 Verify version-stamp alignment across all three zones: in a seeded end-to-end scenario, assert that the impact stamp, event stamp and estimate stamp are equal to one another and to the live version after the worker catches up; then corrupt one event stamp in the test database and assert that reads report `misaligned`; document the freshness contract for API consumers in `docs/freshness.md`

## 7. RAG estimation

- [ ] 7.1 Seed historical data: resolved past outage events with actual durations, and past problems with resolutions and `fix_duration_s` (generated from the fixtures, at least 200 of each), embedded with the configured embedder; verify the seeded counts and that every record has an embedding
- [ ] 7.2 Implement the duration estimator: filtered `$vectorSearch`, a similarity threshold, weighted P25, P50 and P75, cited neighbours, the `insufficient_history` basis, and planned-window overrun (design D11); verify with the "estimate from similar past outages", "insufficient history" and "planned outage uses the change window" tests
- [ ] 7.3 Implement the time-to-fix estimator over problems, citing resolutions; verify with the "resolution retrieved" test
- [ ] 7.4 Implement base confidence plus the staleness downgrade, the `inputs_stale` reason, and exclusion of misaligned neighbours; verify with the "stale event lowers confidence" and "current inputs keep confidence" tests
- [ ] 7.5 Wire the recompute triggers (incident or change state or assignment-group change, affected-set or root-cause change, stamp change) and write every estimate to `estimate_history` with its stamp and model identifier; verify with the "incident progresses" and "estimate read after a version advance" tests
- [ ] 7.6 Implement `POST /agent/retrieve`, unified memory retrieval over entities, events and problems with a freshness block on every hit, and an optional MCP wrapper that reuses the serialisers; verify with the "agent recalls prior resolutions" test, and an MCP tool call whose returned text includes the staleness notice for a stale hit
- [ ] 7.7 Verify MongoDB RAG and memory retrieval latency: build `tests/bench/retrieval_bench.py`, which seeds 100,000 embedded records with the `HashEmbedder` at 1024 dimensions and runs 200 mixed queries (entity, event and problem; filtered and unfiltered) measuring server-side `$vectorSearch` time; assert p95 < 500 ms and write p50, p95 and p99 to `docs/benchmarks.md`
- [ ] 7.8 Verify the estimation quality baseline: on a held-out 20% of the seeded history, report the median absolute error of the duration and time-to-fix estimates in `docs/benchmarks.md`; document the estimation method and the confidence rules in `docs/rag-estimation.md`

## 8. End-to-end integration

- [ ] 8.1 Run the full scenario script `scripts/demo_e2e.py` against `docker compose up`: ingest → fibre-cut SIA result → unplanned event with root cause and estimates → failover webhook (version advance, stale flag, then recompute to current) → incident resolved → event resolved. Assert each step's freshness status, and that zero non-GET requests were sent to the sources
- [ ] 8.2 Update `assessment.md` with the measured results (the recompute latency from 4.7, the retrieval latency from 7.7 and the estimation error from 7.8) and set each goal's final status

## Workflow follow-up

- Review `assessment.md` gaps before archiving.
- Archive the change with `/opsx:archive` once review is complete, then verify that the main specs were created under `openspec/specs/`.
