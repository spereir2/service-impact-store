# Freshness & Freeze Contract

Every Zone 2 (`engine_assessments`, `impact_projections`) and Zone 3 (`outages`, `estimates`) read passes through a single uncached freshness evaluator (`sis.freshness.assess`) that compares derivation-chain stamps against `meta.inventory.version` at read time.

## Status Resolution Order

1. **`frozen` (`is_frozen: true`, `is_current: false`):** Applied to frozen Zone 3 outage envelopes and their locked estimates. Reports `snapshot_version` and `live_version` with a frozen-snapshot notice so historical records are never misrepresented as live current impact.
2. **`misaligned` (`is_current: false`):** Any derivation-chain stamp disagrees across `engine_assessment` → `impact_projection` → `outage.projection_refs` → `estimate`, or any stamp exceeds `live_version`.
3. **`stale` (`is_current: false`):** Any active referenced stamp is below `live_version`. Reports `version_lag`, `footprint_changed` (whether any entity on impact paths or informational exposure changed since the stamped version), and per-engine details.
4. **`current` (`is_current: true`):** All active referenced stamps equal `live_version` and chains align.

## Consumer Guarantees

- **API responses:** Every Zone 2 and Zone 3 response includes a mandatory `freshness` block.
- **Current-only filtering:** Passing `require_current=true` excludes `stale`, `misaligned`, and `frozen` records and reports `excluded_count`.
- **Agent / RAG text:** `format_agent_context_text()` prepends a plain-text `[STALE DATA WARNING: ...]`, `[MISALIGNED DATA WARNING: ...]`, or `[FROZEN SNAPSHOT: ...]` header directly to retrieved text.
- **Observability:** `GET /freshness` exposes JSON per-zone/tier metrics; `GET /metrics` exposes Prometheus gauges (`sis_inventory_live_version`, `sis_stale_items`, `sis_misaligned_items`, `sis_version_lag_max`, `sis_version_lag_mean`, `sis_frozen_outages`) labelled by `zone` and `tier`.
