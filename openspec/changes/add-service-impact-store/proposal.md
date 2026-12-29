# Proposal

## Why

Operations teams and AI agents cannot answer "what happened, who felt it, why, and for how long?" from one place today. Inventory lives in NetBox (in this example), ITSM state lives in ServiceNow (in this example), and Service Impact Analysis (SIA) produces a JSON representation of impacted resources with no customer context. Nothing records which topology version an impact result was computed against, so a blast radius computed on an outdated topology can be presented as current. A prototype Service Impact Store will join these three kinds of data — **resource + service inventory**, **service impacts**, and **incidents / change request tickets** — into a versioned, read-optimised MongoDB assurance and correlation store (cache) without becoming a domain-truth generator. Its records will be optimised for RAG and agent retrieval, and every derived answer will carry a freshness guarantee.

## What Changes

- **Explicit three kinds of data across a read-only integration boundary:**
  1. **Resource + Service Inventory** (Zone 1): devices, cables, circuits, IP addresses, sites/locations, service types, service instances, and CMDB CIs/relations (from NetBox and ServiceNow CMDB in this example).
  2. **Incidents / Change Request Tickets** (Zone 1): read-only ITSM ticket records — incidents, problems, and change requests (from ServiceNow in this example) — kept as source-of-truth references rather than owning outage identity.
  3. **Service Impacts** (Zone 2): external SIA engine assertions and the derived customer/site impact projections computed from them.
- **New Zone 1 foundational store:** Read-only ingestion (polling and webhooks) of Resource + Service Inventory and ITSM tickets through pluggable source adapters (NetBox and ServiceNow in this example). Each ingestion run that changes Zone 1 advances a monotonically increasing Zone 1 inventory version. Writing back to any source system is out of scope.
- **New entity data model and four-level assurance graph:** One denormalised, versioned document per entity spanning Resource → Network Service → Customer Service → Customer Topology, carrying site and customer metadata, a stable design-time dependency skeleton of typed edges (`impacting` or `informational`), volatile run-time state updated through change streams, and a vector embedding for MongoDB Vector Search.
- **New Zone 2 service impact tiers — separating engine-asserted impact from derived customer/site rows:**
  - **Per-engine impact assessments:** Consumes structured JSON SIA outputs from one or more SIA engines (`engine_id`) — supporting graph (`nodes`/`edges`), nested path/tree structures (including NetBox cable/circuit trace segments and path/service-mapping plugin JSON), and flat lists as a normalised subset. Each assessment preserves the engine's assertion, raw JSON, unresolved IDs, and `inventory_version` stamp, and evolves, supersedes, clears, or expires independently per engine.
  - **Derived customer/site impact projections:** Walks the Zone 1 assurance graph upward along `impacting` edges only (recording `informational` exposure without raising impact) to derive customer-service, customer-topology, and affected-site rows with impact paths and health scores, stamped with the Zone 1 inventory version. Planned-window topology impact assessments also execute on Zone 2 so blast-radius calculation never lives in Zone 3. Projections evolve, supersede, clear, or expire independently on their own tier.
- **New Zone 3 outage record as a first-class correlation abstraction (event envelope):**
  - **Event envelope, not impact calculator:** Each outage record in `outages` carries stable identity, explicit `kind` (`planned` vs. `unplanned`, independent of ticket-type conventions), operational time window, **event lifecycle state** (`scheduled`, `active`, `mitigated`, `resolved`, `cancelled`, `closed`), **freeze state** (`unfrozen` | `frozen`), `0..N` **ticket links**, explicit **linked-outage references**, root-cause attribution, and **pointers to current per-engine assessments and derived customer/site projections** — never locally computed blast radius.
  - **Separates _what happened_ from _who felt it_:** Keeps the outage envelope stable as the operational anchor while per-engine assessments and derived customer/site projections evolve, supersede, or expire on their own tiers.
  - **Impact-window-first intake and explicit multi-ticket linking:** An outage envelope can open at the network/service impact window before any ticket exists or settles, attaching matching tickets into `ticket_links[]` as they arrive. Tickets with no matching open envelope open their own ticket-initiated envelope; if separate envelopes are later correlated, they are joined via explicit `linked_outages[]` rather than silently mutating event ownership.
- **New freshness enforcement across all three tiers:** Every read of an engine assessment, derived customer/site projection, outage envelope, or estimate compares stamped versions against the live Zone 1 version and checks derivation-chain alignment across referenced engines, flagging mismatches as `stale` or `misaligned`, while distinguishing `frozen` historical snapshots from live stale data. Per-zone freshness metrics are exposed.
- **New RAG estimation:** Estimates outage duration (from similar past outages) and time-to-fix (from past problem resolutions) over MongoDB Vector Search. Estimates recompute as linked tickets, assessments, or projection stamps progress on unfrozen outages, and lower confidence when inputs are stale.
- **New read API and agent-facing retrieval endpoints** over all three zones (`/entities`, `/sia/assessments`, `/projections`, `/outages`, `/agent/retrieve`, `/freshness`, `/metrics`).

## Capabilities

### New Capabilities
- `ingestion`: Read-only polling and webhook ingestion of Resource + Service Inventory (including sites/locations) and ITSM tickets via pluggable source adapters (NetBox and ServiceNow in this example), normalisation into versioned documents, run-time state updates through change streams, and Zone 1 inventory version advancement.
- `assurance-graph`: The four-level entity hierarchy with customer and site metadata, typed edges (`impacting` and `informational`), the denormalised entity document shape, point-in-time reads, and vector embeddings for graph-aware retrieval.
- `impact-propagation`: Structured multi-engine JSON SIA assessment intake (graph, path/tree including NetBox trace/path-plugin shapes, and flat lists), separation of engine-asserted impact from derived customer/site impact projections, upward traversal along impacting edges, health scoring, planned-window Zone 2 assessment, version stamping, and independent supersession/expiry.
- `outage-events`: Zone 3 outage records as first-class event envelopes carrying explicit `planned`/`unplanned` semantics, event lifecycle and freeze state, impact-window-first creation, explicit multi-ticket and multi-outage linking without silent ownership mutation, root-cause attribution, and pointers to Zone 2 assessments and projections without local blast-radius calculation.
- `freshness`: Read-time version and chain comparison across engine assessments, derived customer/site projections, outage envelopes (including frozen snapshot handling), and estimates, plus `stale`/`misaligned` flags and per-zone freshness metrics.
- `rag-estimation`: Vector retrieval of similar past outages and problem resolutions to estimate outage duration and time-to-fix, with recomputation on unfrozen outage progress and staleness-adjusted confidence.

### Modified Capabilities
- None. This is a greenfield project with no existing specs.

## Impact

- **New codebase:** A greenfield service in this repository. Its language and framework are chosen in `design.md`.
- **Data store:** MongoDB is mandatory. Change streams and transactions require a replica set, and vector search requires Atlas Vector Search, so the prototype runs Atlas or `mongodb-atlas-local`.
- **External systems (reference examples):** Pluggable read-only adapters for NetBox (REST, trace/path endpoints, webhooks) and ServiceNow (Table API and outbound REST messages or Business Rules) with read-only credentials, plus structured JSON SIA inputs from one or more external SIA engines (including NetBox path/trace/plugin JSON or external domain SIA engines).
- **Embedding provider:** A configurable embedding model is needed to generate vectors.
- **Consumers:** Downstream business systems and AI agents read through the new API (`/outages`, `/projections`, `/assessments`, `/agent/retrieve`). Every response carries a freshness indicator (and freeze state where applicable) that consumers must respect.
- **Out of scope:** Turning the store into a domain-truth generator, writing back to NetBox, ServiceNow, or SIA engines, running root SIA itself, and production hardening (high availability, multi-tenancy, authorisation beyond an API key).
