# Walkthrough: freshness-stamped API read

Every Zone 2 and Zone 3 read compares stamped versions with the live Zone 1 inventory version. This tour follows `GET /outages/{outage_id}`.

## 1. HTTP entry

`src/sis/api/app.py` — `get_outage` (lines 551–573).

The handler loads the envelope, assesses freshness, and optionally joins projections. The response model `OutageResponse` requires `freshness: FreshnessBlock`. Embeddings are stripped with `model_copy(update={"embedding": None})` so clients do not receive 1024 floats by default.

## 2. Load the envelope

`src/sis/outages/envelope.py` — `OutageEnvelopeStore.get_envelope` (lines 82–86).

`find_one({"_id": outage_id})`, then `OutageEnvelopeDocument.model_validate`. Missing documents become HTTP 404 in the handler.

## 3. Assess outage freshness

`src/sis/freshness/assess.py` — `assess_outage_freshness` (lines 153–293).

1. Read `live_version` via `get_live_inventory_version`.
2. Collect stamped versions from `projection_refs`, or from `assessment_refs` if there are no projection pointers.
3. If `freeze_state == "frozen"`, return status `frozen` with `snapshot_version` and `is_current=False`. Frozen reads stay locked even if live inventory has moved on.
4. For each engine pointer, load the projection. Missing projections or mismatched pointer versions are `misaligned`.
5. Otherwise reuse `assess_projection_freshness`. The worst engine status wins: `misaligned` beats `stale` beats `current`.
6. Estimate stamps that run ahead of projection pointers also mark the outage `misaligned`.
7. If the minimum stamp lags live inventory, the outage is `stale`.

Projection freshness itself (`assess_projection_freshness`, lines 91–150) compares the projection stamp with live inventory and with the parent assessment stamp, and checks whether footprint entities changed after the stamp.

## 4. Optional join

If `include_projections` is true (the default on this route), `resolve_view` loads referenced assessments and projections and concatenates `customer_site_rows`. The envelope document itself still does not store those rows.

## 5. What the client sees

A current read looks like:

```json
"freshness": {
  "status": "current",
  "is_current": true,
  "is_frozen": false,
  "stamped_version": 4,
  "live_version": 4,
  "version_lag": 0
}
```

A stale read sets `status` to `"stale"`, `is_current` to false, and fills `warning`. Agent-facing text can prepend a notice with `format_agent_context_text` (lines 352–371). MCP tools always include that `rendered_text`.

## 6. Related reads

| Route | Freshness function |
|---|---|
| `GET /assessments/{id}` | `assess_assessment_freshness` |
| `GET /projections/{id}` | `assess_projection_freshness` |
| `GET /outages/{id}` | `assess_outage_freshness` |
| `GET /outages/{id}/estimates` | `assess_estimate_freshness` plus outage freshness |
| `GET /freshness` | `compute_freshness_metrics` over open items |

`require_current=true` on list routes drops non-current items and increments `excluded_count`.

## Files touched, in order

| Step | File | Function |
|---|---|---|
| HTTP | `src/sis/api/app.py` | `get_outage` |
| Load | `src/sis/outages/envelope.py` | `get_envelope`, `resolve_view` |
| Live version | `src/sis/versioning.py` | `get_live_inventory_version` |
| Assess | `src/sis/freshness/assess.py` | `assess_outage_freshness` |
| Schema | `src/sis/models/freshness.py` | `FreshnessBlock` |

## Try this

Read demo step 6 in `scripts/demo_e2e.py`. After freeze, inventory advances again. Which freshness fields stay constant, and which live version is allowed to change?

Back to [walkthroughs](README.md).
