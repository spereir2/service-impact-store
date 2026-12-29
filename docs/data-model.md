# Data Model

The Service Impact Store organises **three kinds of data** across **three MongoDB zones** so the store remains a read-optimised, version-stamped correlation cache rather than a domain-truth generator.

## Three Data Kinds & Three Zones

| Data Kind | Zone | Collections | Purpose |
|---|---|---|---|
| **1. Resource + Service Inventory** | Zone 1 | `entities`, `entity_history` | Denormalised four-level assurance graph (`resource` → `network_service` → `customer_service` → `customer_topology`) with customer/site metadata, typed edges (`impacting` \| `informational`), volatile run-time state, history snapshots, and vector embeddings. |
| **3. Incidents / Change Request Tickets** | Zone 1 | `itsm_records` | Read-only ITSM tickets (incidents, problems with resolutions/fix durations, change requests) with CI references and vector embeddings. |
| **Control** | Zone 1 / System | `meta`, `ingestion_runs`, `stream_offsets`, `webhook_idempotency` | Global monotonic inventory version counter, ingestion run audit logs, change-stream resume tokens, and webhook deduplication TTL keys. |
| **2. Service Impacts — Tier A (Engine-Asserted)** | Zone 2 | `engine_assessments` | Raw + normalised structured JSON SIA assertions per `(engine_id, assessment_id)` supporting `graph`, `path_tree`, `netbox_trace`, and `flat` formats, with independent `active`/`superseded`/`cleared`/`expired` status and TTL expiry. |
| **2. Service Impacts — Tier B (Derived Customer/Site Rows)** | Zone 2 | `impact_projections` | Derived upward-BFS blast radius (`entities`, `customer_site_rows`, `informational_exposure`) linked by `assessment_ref`, stamped with `inventory_version`, evolving/superseding/expiring independently of both engine assessments and outage envelopes. |
| **Outage Event Envelope & RAG Memory** | Zone 3 | `outages`, `estimate_history` | First-class correlation envelope (`kind`, `lifecycle_state`, `freeze_state`, `window`, `ticket_links[]`, `linked_outages[]`, `assessment_refs`, `projection_refs`, `root_cause`, `timeline`, `current_estimates`, `embedding`). Never persists locally computed blast-radius rows (`extra="forbid"`). |

## Key Invariants

1. **Four-level hierarchy & edge direction:** `level` ∈ {`resource`, `network_service`, `customer_service`, `customer_topology`}. `edge.type` ∈ {`impacting`, `informational`}. Impacting edges point downward or within the same level, never upward.
2. **One denormalised lookup per entity:** A single `find_one({"_id": ...})` on `entities` returns identity, site/customer metadata, attributes, run-time state, all edges, version stamps, and embedding.
3. **Atomic inventory versioning:** `commit_run()` increments `meta.inventory.version`, archives previous `entities` documents to `entity_history`, stamps all changed records, and closes `ingestion_runs` inside one multi-document transaction. Empty runs do not advance the version.
4. **Envelope isolation:** `OutageEnvelopeDocument` rejects local blast-radius fields (such as `customer_site_rows` or `affected_services`) at validation time. Consumers obtain "who felt it" by resolving the Zone 2 `projection_refs`.
