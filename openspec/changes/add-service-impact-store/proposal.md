# Proposal

## Why

Operations teams and AI agents cannot answer "which customers are affected, why, and for how long?" from one place today. Inventory lives in NetBox, ITSM state lives in ServiceNow, and Service Impact Analysis (SIA) produces a flat list of impacted resources with no customer context. Nothing records which topology version an impact result was computed against, so a blast radius computed on an outdated topology can be presented as current. A prototype Service Impact Store will join these sources into one versioned, MongoDB-backed assurance graph. Its records will be optimised for RAG and agent retrieval, and every derived answer will carry a freshness guarantee.

## What Changes

- New read-only ingestion of NetBox and ServiceNow data, by polling and webhooks, into a MongoDB "Zone 1" foundational store. Each ingestion run advances a monotonically increasing Zone 1 inventory version. Writing back to either source system is out of scope.
- New entity data model: one denormalised, versioned document per entity. Each document holds its stable design-time dependency skeleton as an array of typed edges (`impacting` or `informational`), its volatile run-time state (operational status, active/standby role, alarms) as fields updated through change streams, and a vector embedding for MongoDB Vector Search.
- New four-level assurance graph: Resource → Network Service → Customer Service → Customer Topology.
- New "Zone 2" impact propagation. It consumes flattened SIA results and walks the graph upward along impacting edges only. Informational edges are recorded but never raise impact. Each impact result and health score is stamped with the Zone 1 inventory version it was computed against.
- New "Zone 3" outage events. Planned outages are driven by change requests and unplanned outages by incidents. Each event lists the affected customer services and states its root cause. Events are updated as SIA results arrive and as incidents or changes move through their lifecycle, and they carry the Zone 2 version stamp.
- New freshness enforcement. Every read of impact or event data compares the stamped version with the live Zone 1 version and flags mismatches as `stale` or `misaligned`. A per-zone freshness metric (age and version lag) is exposed.
- New RAG estimation of outage duration (from similar past outages) and time-to-fix (from past problem resolutions). Estimates are recomputed as the incident or change progresses, and their confidence is lowered when inputs are stale.
- A read API and agent-facing retrieval endpoints over all three zones.

## Capabilities

### New Capabilities
- `ingestion`: Read-only polling and webhook consumption from NetBox and ServiceNow, normalisation into versioned entity documents, run-time state updates through change streams, and advancement of the Zone 1 inventory version.
- `assurance-graph`: The four-level entity hierarchy, typed edges (impacting and informational), the denormalised entity document shape, and the vector embeddings used for graph-aware retrieval.
- `impact-propagation`: Consumption of flattened SIA results, upward traversal along impacting edges, health scoring, and Zone 2 impact records stamped with the inventory version.
- `outage-events`: Creation and lifecycle updates of planned and unplanned Zone 3 outage events, with root cause, affected customer services and version stamp carried through from Zone 2.
- `freshness`: Read-time version comparison, the `stale` and `misaligned` flags, and per-zone freshness metrics.
- `rag-estimation`: Vector retrieval of similar past outages and problem resolutions to estimate outage duration and time-to-fix, with recomputation on lifecycle progress and confidence adjusted for staleness.

### Modified Capabilities
- None. This is a greenfield project with no existing specs.

## Impact

- **New codebase:** a greenfield service in this repository. Its language and framework are chosen in `design.md`.
- **Data store:** MongoDB is mandatory. Change streams require a replica set, and vector search requires Atlas Vector Search, so the prototype will run Atlas or the `mongodb-atlas-local` image.
- **External systems:** read-only API access to NetBox (REST and webhooks) and ServiceNow (Table API and outbound REST messages or Business Rules). Credentials need read scope only.
- **Embedding provider:** a configurable embedding model is needed to generate vectors.
- **Consumers:** downstream business systems and AI agents read through the new API. Every response carries a freshness indicator that consumers must respect.
- **Out of scope:** writing back to NetBox or ServiceNow, production hardening (high availability, multi-tenancy, authorisation beyond an API key), and running SIA itself. SIA results are consumed as input.
