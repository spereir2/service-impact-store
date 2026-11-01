# Assessment: Service Impact Store prototype

This file maps each project goal to the spec requirements that deliver it, the tasks that verify it, its current status and its known gaps. Status values: **Planned** (specified, not built), **In progress**, **Met**, **Partially met**, **Not met**. Every goal is **Planned** until `/opsx:apply` runs. Task 8.2 updates this file with measured results.

## Goal 1: NetBox and ServiceNow ingestion

| Spec requirement | Spec | Verifying tasks |
|---|---|---|
| Read-only source access | ingestion | 2.2, 2.10, 8.1 |
| NetBox entity coverage | ingestion | 2.3, 2.5 |
| ServiceNow entity coverage | ingestion | 2.4 |
| Service type and instance ingestion | ingestion | 2.5 |
| Cross-source entity reconciliation | ingestion | 2.6 |
| Polling and webhook ingestion modes | ingestion | 2.3, 2.4, 2.8 |
| Zone 1 inventory version advancement | ingestion | 1.6, 2.7, 2.10 |
| Per-entity record versioning | ingestion | 1.6, 2.10 |
| Run-time state updates | ingestion | 2.9 |
| Ingestion error isolation | ingestion | 2.7 |

**Status:** Planned

**Known gaps:**
- Ingestion is verified against mock servers and recorded fixtures only; no live NetBox or ServiceNow instance is assumed.
- The correlation key (serial number, then hostname) and the CI-class-to-level mapping are defaults that need tuning for real data.
- NetBox "services" coverage depends on whether the target instance uses core `ipam/services` or a service-modelling plugin.
- No ServiceNow alarm or event-management (`em_event`) ingestion. Alarms arrive as run-time state through NetBox or ServiceNow CI updates only.

## Goal 2: Three-zone separation

| Spec requirement | Spec | Verifying tasks |
|---|---|---|
| Four-level hierarchy | assurance-graph | 1.4, 3.4 |
| One denormalised record per entity | assurance-graph | 1.8, 3.5 |
| Typed dependency edges | assurance-graph | 1.4 |
| Point-in-time graph read | assurance-graph | 3.2 |
| Inventory version stamping of Zone 2 | impact-propagation | 4.4, 4.7 |
| Version stamp carry-through | outage-events | 5.5, 5.7 |
| Estimate versioning | rag-estimation | 7.5 |

Zones are separated by collection: Zone 1 is `entities`, `entity_history`, `itsm_records` and `meta`; Zone 2 is `sia_results` and `impacts`; Zone 3 is `events` and `estimate_history`. They are linked only by version stamps and references (design D2).

**Status:** Planned

**Known gaps:**
- All three zones share one MongoDB database and one service process (with a separate worker). Physical isolation, such as separate databases or access roles per zone, is not provided.
- A single global inventory version covers all Zone 1 changes (design D4). This is conservative and causes extra staleness from unrelated changes; the `footprint_changed` indicator mitigates it but does not remove it.

## Goal 3: Flattened-SIA topology traversal

| Spec requirement | Spec | Verifying tasks |
|---|---|---|
| Flattened SIA result intake | impact-propagation | 4.1 |
| Upward propagation along impacting edges only | impact-propagation | 4.2 |
| Impact path explanation | impact-propagation | 4.2 |
| Health scoring | impact-propagation | 4.3 |
| Recompute on topology or state change | impact-propagation | 4.5, 4.7 |
| Impact clearance | impact-propagation | 4.6 |
| Edge type follows run-time role | assurance-graph | 3.3 |
| Level-consistent edge direction | assurance-graph | 1.4 |
| Reverse dependency lookup | assurance-graph | 3.1 |
| Cycle tolerance | assurance-graph | 3.5 |

**Status:** Planned

**Known gaps:**
- Application-side BFS is benchmarked at fixture scale only. Very wide fan-out (one resource feeding thousands of services) is not performance-tested.
- The health-score weights are heuristic defaults, not calibrated against operational data.
- SIA itself is out of scope, so input quality is assumed.

## Goal 4: Outage events with RAG estimates

| Spec requirement | Spec | Verifying tasks |
|---|---|---|
| Unplanned outage events from incidents | outage-events | 5.1 |
| Planned outage events from change requests | outage-events | 5.2 |
| Root cause statement | outage-events | 5.3 |
| Event lifecycle updates | outage-events | 5.4 |
| Event status model | outage-events | 5.4 |
| Consumer and RAG-ready event shape | outage-events | 5.6 |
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
- Incident correlation uses CI overlap within a time window. It does not use alarm-pattern or temporal-causal matching.
- The retrieval latency target (p95 < 500 ms at 100,000 records) excludes embedding-generation time, and is measured on Atlas Local, which may differ from Atlas.

## Goal 5: Freshness metrics

| Spec requirement | Spec | Verifying tasks |
|---|---|---|
| Read-time version comparison | freshness | 6.1, 6.2 |
| Freshness status values | freshness | 6.1 |
| Non-current data is never served as current | freshness | 6.2, 6.3, 6.5 |
| Footprint change indication | freshness | 6.1 |
| Per-zone freshness metrics | freshness | 6.4 |

**Cross-zone verification:** version-stamp alignment from Zone 1 to Zone 2 (task 4.7), from Zone 2 to Zone 3 (task 5.7), and across all three zones (task 6.6); stale-flag behaviour when the inventory version moves (task 6.5); end-to-end flow (task 8.1).

**Status:** Planned

**Known gaps:**
- The freshness guarantee covers reads through this service only. Consumers that cache responses must honour `is_current` themselves.
- Staleness is version-based, not semantic. A `stale` item whose footprint is unchanged (`footprint_changed: false`) may still be accurate, but it is flagged anyway.
- There is no alerting on freshness metrics; Prometheus gauges are exposed, but alert rules are out of scope.
