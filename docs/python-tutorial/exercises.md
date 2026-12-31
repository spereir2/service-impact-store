# Exercises: hints and answers

Each chapter ends with a short "Try this". Use this page after you have attempted the task.

## 01-basics/01-modules-packages-and-imports

**Hint.** In `runner.py`, look only at lines that start with `from sis`. Ignore standard-library and third-party imports.

**Answer.** The runner imports `sis.config`, `sis.ingestion.adapters.base`, `sis.ingestion.normalise`, `sis.ingestion.reconcile`, `sis.models`, `sis.rag.embed`, and `sis.versioning`. `src/sis/api/app.py` imports those plus graph, impact, freshness, outages, MCP is not imported there, and RAG retrieve/estimate. The API module is the composition root for HTTP.

## 01-basics/02-functions

**Hint.** `score.py` has three top-level functions.

**Answer.**

- `severity_to_health(severity, weights) -> float` — positional-or-keyword.
- `health_to_severity(health) -> Severity` — one argument.
- `compute_entity_health(entity, dependency_health, *, direct_health=None) -> float` — `direct_health` is keyword-only because of the bare `*`.

## 01-basics/03-data-types-and-collections

**Hint.** Look at `ReconciledBatch`, `merged_by_id`, `seen_edges`, and the sort key tuple.

**Answer.**

- `list`: `final_entities` grows as entities are finished.
- `dict`: `merged_by_id` looks up the canonical entity by id; `id_remap` maps secondary ids to canonical ids.
- `set`: `seen_edges` and `cand_systems` / `ent_systems` test membership and compare system sets.
- `tuple`: the sort key `(0 or 1, e.id)` and edge signatures such as `(e.target, e.rel, e.type, e.group)`.

## 01-basics/04-control-flow

**Answer.** Lines 102–129 loop `for obj in objects`. `continue` skips relationship and ticket-link objects after stashing them. `try` / `except Exception` records an `IngestionError` and continues with the next object.

## 01-basics/05-comprehensions

**Answer.**

```python
source_ids = [f"{s.system}:{s.id}" for s in ent.sources]
```

That matches `src/sis/rag/retrieve.py` line 89.

## 01-basics/06-f-strings

**Answer.** `render_entity_summary` interpolates level, kind, name, site, customer, service type, attribute pairs, and edge strings. `sorted(...)` on attributes and edges makes the summary, and therefore the embedding hash, independent of dict or list insertion order.

## 01-basics/07-exceptions

**Answer.** The test expects `ReadOnlyViolationError`. `pytest.raises` is the test-side counterpart of `raise`: the block must throw that exception, and `match=method` checks the message contains the HTTP method.

## 01-basics/08-type-hints-basics

**Answer.** Parameters: `db`, `assessment`, and optional keyword-only `live_version`. Return type: `FreshnessBlock`. If `live_version` is omitted, the function awaits `get_live_inventory_version(db)`.

## 02-intermediate/01-classes

**Answer.** `AppContext` stores client, db, settings, embedder, `owns_client`, `runner`, `debouncer`, `graph`, `assessments`, `projections`, `outages`, `intake`, `estimator`, and `retriever`. Nested helpers include `IngestionRunner` constructing `Normaliser` and `Reconciler`; `AssessmentService` constructing `SiaPayloadParser` and `ProjectionService`; `OutageIntakeService` constructing `OutageEnvelopeStore` and `AssessmentService`; `WebhookDebouncer` holding the runner.

## 02-intermediate/02-dataclasses

**Answer.** `created` tells the API whether this POST inserted a new assessment or replayed an identical payload. Clients can distinguish first submission from an idempotent retry.

## 02-intermediate/03-pydantic-models

**Answer.** Construction raises `ValidationError` wrapping `ValueError`: impacting edge from `resource` cannot point upward to `customer_service`. The after-validator `validate_impacting_edge_direction` ran.

## 02-intermediate/04-pydantic-settings

**Answer.** The command prints `tutorial` because `SIS_MONGO_DB` overrides the default. Each assertion in `test_settings_defaults` corresponds to a `Settings` field or to `map_source_type`.

## 02-intermediate/05-typing

**Answer.** Return type is `Embedder`. The three classes match the protocol structurally, so the function can return any of them.

## 02-intermediate/06-context-managers

**Answer.** `_seed` opens two `ReadOnlyHttpClient`s. The test body opens `app.router.lifespan_context(app)` and an `httpx.AsyncClient`. Skipping close would leak HTTP connections and leave the FastAPI lifespan unfinished.

## 02-intermediate/07-decorators

**Answer.** `@asynccontextmanager` from `contextlib` wraps the lifespan. `@mcp.tool()` registers each tool. There is no `@property` in that file.

## 02-intermediate/08-iterators-and-generators

**Answer.** `ALL_COLLECTIONS` is an in-memory tuple, so a normal `for` is enough. `list_search_indexes()` is an async MongoDB cursor, so it needs `async for` (after awaiting the call that returns the cursor).

## 02-intermediate/09-logging

**Answer.** One WARNING when a resume token is invalid and is cleared. One INFO when the worker starts. The warning implies the worker will reopen the stream from "now" rather than from the lost token.

## 02-intermediate/10-pymongo

**Answer.** Find entities that have at least one edge whose `target` is in `target_ids`, and optionally whose `type` matches. The `edges_target_type` index on `entities` is the supporting index.

## 02-intermediate/11-httpx

**Answer.** NetBox: first page uses `params`, later pages GET the absolute `next` URL. ServiceNow: every page GETs `/api/now/table/{table}` with `sysparm_limit` and `sysparm_offset`, stopping when a page is shorter than the limit.

## 02-intermediate/12-pytest

**Answer.**

- Single critical dependency → health 0: ungrouped impacting edge uses `min`.
- Active/active 0 and 100 → 50: mean of the group.
- Informational edge to a failed backup → 100: informational edges are excluded from `impacting_edges`.

## 03-advanced/01-async-await

**Answer.** Four tasks: meta watch, entities watch, ITSM watch, expiry sweep. Each watch loop awaits `try_next`, `sleep`, handlers, and token saves. The sweep awaits `expire_due_records` and `wait_for`.

## 03-advanced/02-fastapi

**Answer.** `use_hwm: bool = Query(default=True)` reads the query string. Two `ReadOnlyHttpClient`s are opened with `async with`. The handler copies `run_id`, `inventory_version`, `version_advanced`, `entities_written`, `itsm_written`, and `status` from `CommitResult`, plus `all_requests_get_only`.

## 03-advanced/03-change-streams-and-worker

**Answer.** Only the inventory counter should trigger a full projection recompute. Other `meta` documents, if added later, would be noise. Matching `documentKey._id` keeps the worker idle for unrelated meta writes. Entity changes are watched separately because failover retyping is about `state.role`, not about the global version.

## 03-advanced/04-transactions-and-versioning

**Answer.** The second commit archives the first document into `entity_history` with the previous `record_version`, then writes the live entity with `record_version` incremented by one and a new `inventory_version`.

## 03-advanced/05-graph-traversal-and-scoring

**Answer.** Active/active mean of 0 and 100 is 50. Informational edges are filtered out before grouping, so a failed backup on an informational edge does not enter `member_scores`.

## 03-advanced/06-embeddings-vector-search-rag

**Answer.** After L2 normalisation, cosine similarity depends on direction only. Without it, longer texts could dominate scores even when the token mix is similar. Atlas index similarity is configured as `cosine`.

## 03-advanced/07-mcp-server

**Answer.** Both call `assess_outage_freshness`. The MCP tool adds `rendered_text` from `format_agent_context_text` and dumps models with `mode="json"`.

## 03-advanced/08-hmac-webhooks-and-idempotency

**Answer.** Bad signature → HTTP 401. Duplicate → HTTP 200 with `accepted: false` and `duplicate: true`. Accepted → `accepted: true` and `duplicate: false`.

## 03-advanced/09-prometheus-metrics

**Answer.** Names: `sis_inventory_live_version`, `sis_stale_items`, `sis_misaligned_items`, `sis_version_lag_max`, `sis_version_lag_mean`, `sis_frozen_outages`.

## 03-advanced/10-packaging-and-tooling

**Answer.** `mypy_path = "src"` lets mypy find the `sis` package under `src/`. `packages = ["sis"]` tells mypy to check that package. Together they match the src layout without installing a second copy.

## 03-advanced/11-docker-and-compose

**Answer.** Published ports: MongoDB 27017, NetBox mock 8001, ServiceNow mock 8002, API 8000, MCP 8003. The worker only consumes MongoDB change streams; nothing needs to call it over HTTP.

Back to the [tutorial home](README.md).
