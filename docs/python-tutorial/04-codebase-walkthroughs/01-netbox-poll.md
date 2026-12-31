# Walkthrough: NetBox poll to version advance

This tour follows `POST /ingestion/poll` from the HTTP handler to a new Zone 1 inventory version. The same path runs for ServiceNow in the same request; NetBox is the clearer first read.

## 1. HTTP entry

`src/sis/api/app.py` — `trigger_poll` (lines 647–670).

The route requires a matching `X-API-Key`. Query parameter `use_hwm` defaults to true. The handler opens two `ReadOnlyHttpClient`s, wraps them in `NetBoxAdapter` and `ServiceNowAdapter`, and calls `ctx.runner.run_poll`.

After the poll it checks `request_log` so the response can report `all_requests_get_only`.

## 2. High-water marks and adapter poll

`src/sis/ingestion/runner.py` — `IngestionRunner.run_poll` (lines 104–142).

For each adapter:

1. `get_high_water_mark(adapter.system)` reads `stream_offsets` document `_id: "hwm:netbox"` unless `use_hwm` is false.
2. `await adapter.poll(since=since)` fetches objects.
3. Failures become `IngestionError`s with `object_type="adapter.poll"` rather than aborting the other adapter.
4. The latest `updated_at` per source is remembered.

`src/sis/ingestion/adapters/netbox.py` — `NetBoxAdapter.poll` (lines 39–72).

The adapter loops `NETBOX_ENDPOINTS`, pages with `limit`/`offset`, optionally sets `last_updated__gte`, follows `body["next"]`, and wraps each item in a `SourceObject`.

## 3. Normalise

`IngestionRunner.ingest_source_objects` (lines 144–156) calls `Normaliser.normalise`.

`src/sis/ingestion/normalise.py` — `Normaliser.normalise` (lines 90–181).

Pass 1 builds entities and ITSM tickets, stashing cables, CMDB relationships, and `task_ci` rows. Pass 2 applies cable edges, CMDB relationship edges, and ticket CI links. Per-object exceptions become `IngestionError`s.

`_normalise_entity` maps `object_type` through `Settings.map_source_type`, builds `ent:{type}:{prefix}-{id}`, copies attributes, and creates dependency edges from `depends_on`.

## 4. Reconcile

`src/sis/ingestion/reconcile.py` — `Reconciler.reconcile` (lines 59–151).

Entities are sorted so NetBox records are considered first. Correlation keys (`serial`, `hostname` by default) merge records from different systems at the same level. Edge targets and ticket `ci_ids` are remapped through `id_remap`.

## 5. Diff, embed, commit

Back in `ingest_source_objects`:

1. Load existing entities whose ids are in the reconciled batch.
2. Preserve edges/sources on partial webhook batches when needed.
3. Skip candidates whose material fingerprint matches the stored document (`_entity_material_fingerprint`).
4. For changed or new entities, `render_entity_summary` and `ensure_embedding`.
5. Repeat a similar diff for ITSM records.
6. Call `commit_run`.

`src/sis/versioning.py` — `commit_run` (lines 63–238).

If nothing changed, write an ingestion run at the current version. Otherwise open a transaction, `$inc` the inventory version, archive previous entity documents, stamp and replace entities and tickets, write the run, and commit. Transient conflicts retry.

## 6. Persist high-water marks

`run_poll` then `set_high_water_mark` for each source that produced timestamps.

## 7. What happens next

The `meta.inventory` update is visible to the worker's change stream. `handle_meta_version_advance` recomputes active projections. That continuation is the subject of [03-advanced/03-change-streams-and-worker.md](../03-advanced/03-change-streams-and-worker.md).

Webhook deliveries take a side door: HMAC verify against the configured webhook secret, `WebhookDebouncer.enqueue`, then the same `ingest_source_objects` with `mode="webhook"`. See [03-advanced/08-hmac-webhooks-and-idempotency.md](../03-advanced/08-hmac-webhooks-and-idempotency.md).

## Files touched, in order

| Step | File | Function |
|---|---|---|
| HTTP | `src/sis/api/app.py` | `trigger_poll` |
| HTTP client | `src/sis/ingestion/adapters/base.py` | `ReadOnlyHttpClient.get` |
| Poll | `src/sis/ingestion/adapters/netbox.py` | `NetBoxAdapter.poll` |
| Orchestrate | `src/sis/ingestion/runner.py` | `run_poll`, `ingest_source_objects` |
| Normalise | `src/sis/ingestion/normalise.py` | `Normaliser.normalise` |
| Reconcile | `src/sis/ingestion/reconcile.py` | `Reconciler.reconcile` |
| Embed | `src/sis/rag/embed.py` | `ensure_embedding` |
| Commit | `src/sis/versioning.py` | `commit_run` |

## Try this

Set `SIS_API_KEY` and `SIS_NETBOX_WEBHOOK_SECRET`, run the demo poll step, or read `scripts/demo_e2e.py` lines 43–47. Which response fields prove the version advanced and that sources were read-only?

Back to [walkthroughs](README.md).
