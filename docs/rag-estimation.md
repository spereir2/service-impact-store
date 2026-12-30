# RAG Estimation & Agent Memory

## Duration Estimation (`RagEstimator.estimate_duration`)

1. Builds a semantic query from the outage envelope summary and linked tickets (`ticket_links[]`).
2. Runs `$vectorSearch` over `outages` (`outages_vector_idx`) pre-filtered to `kind == outage.kind` and `lifecycle_state ∈ {"resolved", "closed"}`.
3. Keeps neighbours above `SIS_SIMILARITY_THRESHOLD` (default `0.75`), excluding any neighbour with freshness `misaligned` (reported in `excluded_misaligned_count`).
4. Computes similarity-weighted **P25, P50, P75** actual durations. For `planned` outages, reports both `planned_window_s` and similarity-weighted P50 `expected_overrun_s`.
5. Returns `basis: "insufficient_history"` and `confidence: "low"` when fewer than `SIS_MIN_SIMILAR_NEIGHBOURS` (default `3`) matches exist.

## Time-to-Fix Estimation (`RagEstimator.estimate_time_to_fix`)

1. Runs `$vectorSearch` over `itsm_records` (`itsm_records_vector_idx`) pre-filtered to `record_type == "problem"` with non-null `resolution` and `fix_duration_s`.
2. Returns similarity-weighted P25/P50/P75 fix durations and cites the retrieved problem IDs, resolution summaries, and recorded fix times.

## Confidence & Staleness Rules

- **Base confidence:** `high` (≥ 5 neighbours, mean similarity ≥ 0.85, IQR/P50 ≤ 0.50); `medium` (≥ 3 neighbours); `low` otherwise.
- **Staleness downgrade:** If the outage's referenced Zone 2 projections are `stale` or `misaligned`, confidence is lowered by one tier (`high → medium`, `medium → low`) with `inputs_stale: true` and an explanation naming the version lag.
- **Freeze rule:** Recomputations run on unfrozen outages only and append to `estimate_history` with projection version stamps and `embedding_model`. Frozen outages keep their locked estimates.

## Agent Memory & MCP Server (`sis-mcp`)

`POST /agent/retrieve` and the runnable MCP 2.x server (`sis.mcp.server` / `sis-mcp`, supporting `--transport stdio` and `--transport streamable-http` on port `8003/mcp`) expose 5 agent tools — `agent_retrieve`, `list_outages`, `get_outage`, `list_projections`, and `list_assessments` — reusing the mandatory `FreshnessBlock` serialisers and prepending plain-text `[STALE DATA WARNING: ...]` or `[FROZEN SNAPSHOT: ...]` notices directly to non-current text.
