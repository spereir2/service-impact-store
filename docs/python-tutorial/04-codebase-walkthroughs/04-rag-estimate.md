# Walkthrough: RAG estimate

This tour follows estimate computation for one outage, from the API trigger to a stored `estimate_history` document. The same estimator runs after assessment intake, ticket linking, and worker recomputation.

## 1. Who calls the estimator

Examples:

- `post_sia_assessment` in `src/sis/api/app.py` after an outage is opened or updated.
- `link_ticket` after an explicit ticket link.
- `ChangeStreamWorker.handle_meta_version_advance` and `handle_itsm_change`.

All of them call `RagEstimator.compute_and_store_estimates(outage_id)`.

## 2. Guard rails

`src/sis/rag/estimate.py` — `compute_and_store_estimates` (lines 327–380).

1. Load the envelope. Missing id raises `KeyError`.
2. If the outage is frozen, return `None` without writing. Frozen snapshots keep their estimates.
3. Assess outage freshness. Stale inputs do not block estimation; they downgrade confidence.

## 3. Build query text

`_build_outage_query_text` (lines 87–98) starts from the outage summary and appends short description, description, and work notes from linked ITSM tickets. That text is what gets embedded.

## 4. Duration estimate

`estimate_duration` (lines 100–237):

1. Embed the query text.
2. `$vectorSearch` on `outages` filtered to the same `kind` and lifecycle `resolved` or `closed`.
3. Skip the outage itself, scores below `similarity_threshold`, misaligned neighbours, and windows that cannot yield a positive duration.
4. Collect durations, similarities, and cited neighbours, up to `vector_limit`.
5. If too few neighbours remain, return `basis="insufficient_history"` with low confidence.
6. Otherwise compute weighted P25/P50/P75, derive confidence, maybe downgrade for staleness.
7. Planned outages with a planned window switch basis to `planned_window_plus_overrun`.
8. If the outage has started and not ended, compute `remaining_s`.

## 5. Time-to-fix estimate

`estimate_time_to_fix` runs only for `kind == "unplanned"`. It searches `itsm_records` with `record_type: "problem"`, keeps neighbours that have a resolution and a positive `fix_duration_s`, and applies the same quantile and confidence logic.

## 6. Persist

The estimator:

1. Stamps the estimate with the minimum projection pointer version, or with freshness versions if there are no pointers.
2. Inserts an `EstimateRecordDocument` into `estimate_history`.
3. `$set`s `current_estimates` on the outage only while `freeze_state` is `unfrozen`.

## 7. Reading estimates back

`GET /outages/{id}/estimates` loads history newest first, assesses estimate freshness (frozen if the parent outage is frozen), and returns `current` plus `history`, each with a freshness block.

## Files touched, in order

| Step | File | Function |
|---|---|---|
| Trigger | `src/sis/api/app.py` or `src/sis/worker/main.py` | various callers |
| Orchestrate | `src/sis/rag/estimate.py` | `compute_and_store_estimates` |
| Query text | `src/sis/rag/estimate.py` | `_build_outage_query_text` |
| Embed | `src/sis/rag/embed.py` | `Embedder.embed_one` |
| Search | MongoDB `$vectorSearch` via PyMongo `aggregate` | |
| Freshness | `src/sis/freshness/assess.py` | `assess_outage_freshness` |
| Quantiles | `src/sis/rag/estimate.py` | `weighted_quantiles` |
| Read API | `src/sis/api/app.py` | `get_outage_estimates` |

Retrieval for agents, which searches but does not estimate, is `AgentRetriever.retrieve` in `src/sis/rag/retrieve.py`, exposed as `POST /agent/retrieve` and MCP tool `agent_retrieve`.

## Try this

Read `weighted_quantiles` and `_base_confidence`. If five neighbours have high similarity but a wide spread of durations, which confidence inputs pull the result toward `"medium"` rather than `"high"`?

Back to [walkthroughs](README.md).
