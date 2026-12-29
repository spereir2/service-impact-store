# Assessment: Service Impact Store prototype

This file maps each project goal to the spec requirements that deliver it, the tasks that verify it, its current status and its known gaps. Status values: **Planned** (specified, not built), **In progress**, **Met**, **Partially met**, **Not met**. Every goal is **Planned** until `/opsx-apply` runs. Task 8.2 updates this file with measured results.

## Goal 1: Read-only ingestion of Resource + Service Inventory and ITSM Tickets (Zone 1)

| Spec requirement | Spec | Verifying tasks |
|---|---|---|
| Read-only source access | ingestion | 2.2, 2.10, 8.1 |
| NetBox entity coverage | ingestion | 2.3, 2.5 |
| ServiceNow entity and ticket coverage | ingestion | 2.4 |
| Service type and instance ingestion | ingestion | 2.5 |
| Cross-source entity reconciliation | ingestion | 2.6 |
| Polling and webhook ingestion modes | ingestion | 2.3, 2.4, 2.8 |
| Zone 1 inventory version advancement | ingestion | 1.6, 2.7, 2.10 |
| Per-entity record versioning | ingestion | 1.6, 2.10 |
| Run-time state updates | ingestion | 2.9 |
| Ingestion error isolation | ingestion | 2.7 |

**Status:** Planned

**Known gaps:**
- NetBox and ServiceNow are reference example adapters verified against mock servers and recorded fixtures only; no live instance is assumed.
- The correlation key (serial number, then hostname) and CI-class-to-level mapping are defaults requiring tuning for real data.
- NetBox "services" coverage depends on whether the target instance uses core `ipam/services`, Custom Objects, or a service-modelling plugin.
- No ServiceNow event-management (`em_event`) alarm ingestion; alarms arrive as run-time state through inventory/CI updates only.

## Goal 2: Three-zone and three-tier separation (without becoming a domain-truth generator)

| Spec requirement | Spec | Verifying tasks |
|---|---|---|
| Four-level hierarchy | assurance-graph | 1.4, 3.4 |
| One denormalised record per entity | assurance-graph | 1.8, 3.5 |
| Typed dependency edges | assurance-graph | 1.4 |
| Point-in-time graph read | assurance-graph | 3.2 |
| Separation of engine-asserted impact and derived customer/site projections | impact-propagation | 1.4, 4.2, 4.3, 4.6 |
| Inventory version stamping of Zone 2 | impact-propagation | 4.5, 4.7 |
| Outage record as event envelope | outage-events | 1.4, 5.1, 5.5 |
| Version pointer carry-through | outage-events | 5.4, 5.6 |
| Estimate versioning | rag-estimation | 7.5 |

Data kinds and tiers are separated by collection (design D2): Zone 1 holds Resource + Service Inventory (`entities`, `entity_history`) and read-only ITSM Tickets (`itsm_records`) plus `meta` and `ingestion_runs`; Zone 2 holds Service Impacts split into Engine-Asserted Impact (`engine_assessments`) and Derived Customer/Site Projections (`impact_projections`); Zone 3 holds the Outage Event Envelope (`outages`) and `estimate_history`. Tiers are linked only by explicit references and version stamps.

**Status:** Planned

**Known gaps:**
- All three zones share one MongoDB database and one service process (with a separate worker). Physical isolation (separate databases or per-zone DB roles) is out of scope.
- A single global inventory version covers all Zone 1 changes (design D4); `footprint_changed` mitigates unrelated churn noise without eliminating it.
- Read-time joining of `outages` with referenced `impact_projections` adds bounded lookups per read (acceptable at prototype scale).

## Goal 3: Structured multi-engine SIA intake and customer/site projection

| Spec requirement | Spec | Verifying tasks |
|---|---|---|
| Structured multi-engine SIA assessment intake | impact-propagation | 4.1, 4.2 |
| Separation of engine-asserted impact and derived customer/site projections | impact-propagation | 4.2, 4.3 |
| Upward propagation along impacting edges only | impact-propagation | 4.3 |
| Impact path explanation | impact-propagation | 4.3 |
| Health scoring | impact-propagation | 4.4 |
| Planned maintenance impact assessment | impact-propagation | 4.6, 5.2 |
| Recompute on topology or state change | impact-propagation | 4.6, 4.7 |
| Independent clearance and expiry | impact-propagation | 4.6 |
| Edge type follows run-time role | assurance-graph | 3.3 |
| Level-consistent edge direction | assurance-graph | 1.4 |
| Reverse dependency lookup | assurance-graph | 3.1 |
| Cycle tolerance | assurance-graph | 3.5 |

**Status:** Planned

**Known gaps:**
- NetBox core has no native SIA engine; NetBox impact JSON fixtures model published NetBox `/trace/` 3-tuples, path/service-mapping plugin outputs, and generic external SIA graph/flat JSON payloads.
- Application-side BFS is benchmarked at fixture scale only; very wide fan-out (one resource feeding thousands of customer services) is not performance-tested.
- Health-score weights are heuristic defaults, not calibrated against live operational data.
- External SIA accuracy is out of scope; multi-engine disagreements are surfaced side by side rather than merged via consensus voting.

## Goal 4: Outage event envelopes with RAG estimates

| Spec requirement | Spec | Verifying tasks |
|---|---|---|
| Outage record as event envelope | outage-events | 5.1, 5.5 |
| Impact-window-first outage creation | outage-events | 5.2, 8.1 |
| Explicit planned vs. unplanned semantics | outage-events | 5.2, 8.1 |
| Explicit ticket-to-outage intake and multi-ticket linking | outage-events | 5.2, 5.5, 8.1 |
| Root cause attribution | outage-events | 5.3 |
| Event lifecycle and freeze state | outage-events | 5.4, 5.6, 8.1 |
| Consumer and RAG-ready outage shape | outage-events | 5.5 |
| Outage duration estimate | rag-estimation | 7.2 |
| Time-to-fix estimate | rag-estimation | 7.3 |
| Recompute on lifecycle progress | rag-estimation | 7.5 |
| Staleness-aware confidence | rag-estimation | 7.4 |
| Long-term memory retrieval for agents | rag-estimation | 7.6 |
| Retrieval latency budget | rag-estimation | 7.7 |
| Entity embeddings | assurance-graph | 1.7, 3.1, 3.5 |

**Status:** Planned

**Known gaps:**
- Historical outages and problems are synthetic seed data, so estimation accuracy (task 7.8) is a baseline, not a real-world measure.
- Ticket correlation uses CI/footprint overlap within a time window; it does not perform alarm-pattern or causal-graph clustering.
- Retrieval latency target (p95 < 500 ms at 100,000 records) excludes embedding-generation time and is measured on Atlas Local, which may differ from Atlas.

## Goal 5: Freshness and freeze guarantees across tiers

| Spec requirement | Spec | Verifying tasks |
|---|---|---|
| Read-time version comparison across tiers | freshness | 6.1, 6.2 |
| Freshness status values and frozen snapshots | freshness | 6.1, 6.6 |
| Non-current data is never served as current | freshness | 6.2, 6.3, 6.5 |
| Footprint change indication | freshness | 6.1 |
| Per-zone freshness metrics | freshness | 6.4 |

**Cross-zone verification:** Zone 1 → Zone 2 alignment across multiple engines (task 4.7), Zone 2 → Zone 3 pointer alignment and frozen snapshot isolation (task 5.6), 3-tier chain alignment and misalignment detection (task 6.6), stale-flag behaviour on version advance (task 6.5), and end-to-end flow (task 8.1).

**Status:** Planned

**Known gaps:**
- Freshness and freeze guarantees cover reads through this service only; downstream consumers that cache responses must honour `is_current` and `is_frozen` themselves.
- Staleness is version-based, not semantic; a `stale` projection with `footprint_changed: false` may still match current reality, yet is flagged.
- Prometheus gauges are exposed per zone/tier, but alerting rules are out of scope.
