# Service Impact Store — Architecture Description

## 1. Architectural Thesis

The **Service Impact Store (SIS)** is a read-optimised, version-stamped MongoDB assurance and correlation store (cache) for telecom operations and AI agents. It answers *"what happened, who felt it, why, and for how long?"* while explicitly avoiding becoming a domain-truth generator.

The solution is organised around **three kinds of data** and **three separated operational tiers**:

1. **Three Kinds of Data**
   - **Resource + Service Inventory (Zone 1):** Infrastructure assets, sites/locations, physical/logical topology, service catalogue types, service instances, and CMDB CIs (NetBox and ServiceNow CMDB in this prototype).
   - **Incidents / Change Request Tickets (Zone 1):** Read-only ITSM ticket records — incidents, problems (with resolutions and fix durations), and change requests (ServiceNow in this prototype).
   - **Service Impacts (Zone 2):** Structured JSON Service Impact Analysis (SIA) assertions from one or more external engines, plus derived customer/site blast-radius projections.
2. **Three Separated Operational Tiers**
   - **Event lifecycle state (`Zone 3 — outages`):** A first-class **Outage Event Envelope** holding identity, explicit `kind` (`planned` | `unplanned`), `lifecycle_state`, `freeze_state`, operational window, `0..N` `ticket_links`, explicit `linked_outages`, attributed `root_cause`, and pointers (`assessment_refs`, `projection_refs`) — never locally computed blast radius.
   - **Engine-asserted impact (`Zone 2 Tier A — engine_assessments`):** Raw + normalised SIA assertions keyed by `(engine_id, assessment_id)`, evolving, clearing, or expiring independently per engine.
   - **Derived customer/site rows (`Zone 2 Tier B — impact_projections`):** Upward-BFS customer/site impact rows, paths, informational exposure, and health scores stamped with `inventory_version`, superseding or expiring independently on their own tier.

This separation aligns with TM Forum Open Digital Architecture / Open APIs (`TMF638`/`TMF639` Inventory, `TMF656` Service Problem, `TMF621` Trouble Ticket) and ServiceNow `cmdb_ci_outage` semantics.

---

## 2. Components and Connectors

The runtime consists of three Python 3.12 application processes (`api`, `worker`, and `mcp`) backed by a single MongoDB Atlas Local replica set with Atlas Vector Search (`mongot`), consuming read-only upstream sources and serving downstream consumers through a single mandatory freshness serialisation boundary.

```mermaid
flowchart LR
    subgraph Sources["Upstream Systems (Read-Only Sources)"]
        NB["NetBox Inventory (Example)\nREST API and Event Webhooks"]
        SN["ServiceNow CMDB / ITSM (Example)\nTable API and Business Rules"]
        SIA["External SIA Engines\nOptical, IP, NetBox Trace / Path Plugins"]
    end

    subgraph Runtime["Service Impact Store Runtime"]
        API["FastAPI Service (sis.api)\nREST API + Mandatory Freshness Serialiser"]
        WRK["Change-Stream Worker (sis.worker)\nRecompute, Failover Retype, Intake, TTL Sweep"]
        MCP["MCP 2.x Server (sis.mcp / sis-mcp)\n5 Tools via stdio or Streamable HTTP :8003"]
    end

    subgraph Mongo["MongoDB Atlas Local (Replica Set + Vector Search)"]
        Z1["Zone 1: Foundational Store\nmeta, entities, entity_history, itsm_records, ingestion_runs"]
        Z2A["Zone 2 Tier A: Engine Assertions\nengine_assessments"]
        Z2B["Zone 2 Tier B: Derived Projections\nimpact_projections (customer_site_rows)"]
        Z3["Zone 3: Correlation Envelope and RAG\noutages, estimate_history"]
        VS["Atlas Vector Search (mongot)\nentities, outages, itsm_records (1024-d)"]
    end

    subgraph Consumers["Downstream Consumers"]
        OSS["Business / OSS / BSS Consumers"]
        AGT["AI Agents and RAG Pipelines"]
        MON["Prometheus / Observability"]
    end

    API -- "HTTP GET only (ReadOnlyHttpClient)" --> NB
    API -- "HTTP GET only (ReadOnlyHttpClient)" --> SN
    NB -- "HMAC Webhooks (POST /webhooks/netbox)" --> API
    SN -- "HMAC Webhooks (POST /webhooks/servicenow)" --> API
    SIA -- "Structured JSON (POST /sia/assessments)" --> API

    API -- "Atomic Transactions (commit_run)" --> Z1
    API -- "Write Assessments & Projections" --> Z2A
    API -- "Derive / Read Projections" --> Z2B
    API -- "Read / Link / Freeze Envelopes" --> Z3
    API -- "$vectorSearch" --> VS

    Z1 -- "Change Streams (meta, entities, itsm_records)" --> WRK
    WRK -- "Failover Edge Retype (commit_run)" --> Z1
    WRK -- "Recompute / Supersede / Expire" --> Z2B
    WRK -- "Option A Correlation / Pointer Updates / Estimates" --> Z3
    WRK -- "TTL Expiry" --> Z2A

    MCP -- "Reuses Freshness Serialisers" --> Z2A
    MCP -- "Reuses Freshness Serialisers" --> Z2B
    MCP -- "Reuses Freshness Serialisers" --> Z3
    MCP -- "$vectorSearch" --> VS

    OSS -- "REST + Mandatory FreshnessBlock" --> API
    AGT -- "POST /agent/retrieve + Staleness Notices" --> API
    AGT -- "MCP Tool Calls (stdio / Streamable HTTP)" --> MCP
    MON -- "GET /metrics & GET /freshness" --> API
```

### Key Connectors & Guarantees

- **Read-Only Source Connector (`ReadOnlyHttpClient`):** Intercepts every outbound request to configured source hosts and raises `ReadOnlyViolationError` on any non-`GET` method (`POST`, `PUT`, `PATCH`, `DELETE`).
- **Webhook Connector (`WebhookDebouncer`):** Validates HMAC-SHA256 signatures against `SIS_NETBOX_WEBHOOK_SECRET` and `SIS_SERVICENOW_WEBHOOK_SECRET` with a constant-time check, enforces idempotency via the TTL-backed `webhook_idempotency` collection, and coalesces bursts into a single 2-second debounced micro-run. The FastAPI process requires both secrets at startup.
- **Transactional Write Connector (`commit_run`):** Increments `meta.inventory.version`, archives prior entity snapshots into `entity_history`, stamps changed documents, and closes `ingestion_runs` inside one MongoDB multi-document transaction.
- **Change-Stream Connector (`ChangeStreamWorker`):** Watches `meta`, `entities`, and `itsm_records` with resume tokens stored in `stream_offsets`, automatically recovering from invalidated tokens and strictly skipping `frozen` outages.
- **Mandatory Freshness Boundary (`sis.freshness.assess`):** Every Zone 2 and Zone 3 API, RAG, and MCP response passes through uncached live version checks against `meta.inventory.version`.
- **MCP Server Connector (`sis.mcp.server` / `sis-mcp`):** Runnable `mcp` 2.x `MCPServer` supporting `stdio` and Streamable HTTP (`:8003/mcp`), exposing `agent_retrieve`, `list_outages`, `get_outage`, `list_projections`, and `list_assessments` with mandatory freshness blocks and inline staleness/frozen notices.
- **API Key Authentication:** The FastAPI process requires `SIS_API_KEY` at startup. Protected routes compare the `X-API-Key` header to that value with a constant-time check and return `401` when the header is missing or wrong.

---

## 3. Module Relationships (`src/sis/`)

The codebase is structured as a modular Python package under `src/sis/` with clear unidirectional dependencies from runtime entrypoints (`api`, `worker`, `mcp`) down to domain modules (`ingestion`, `graph`, `impact`, `outages`, `freshness`, `rag`) and shared foundations (`models`, `versioning`, `db`, `config`).

```mermaid
flowchart TD
    subgraph Entrypoints["Entrypoints and Interfaces"]
        API["sis.api\napp.py, schemas.py"]
        WORKER["sis.worker\nmain.py"]
        MCP["sis.mcp\nserver.py"]
    end

    subgraph Zone3["Zone 3 and Cross-Cutting"]
        OUT["sis.outages\nenvelope.py, intake.py, lifecycle.py, freeze.py"]
        FRESH["sis.freshness\nassess.py, metrics.py"]
        RAG["sis.rag\nembed.py, estimate.py, retrieve.py"]
    end

    subgraph Zone2["Zone 2: Service Impacts"]
        IMP["sis.impact\nparsers.py, assessments.py, propagate.py, score.py, projections.py"]
    end

    subgraph Zone1["Zone 1: Inventory and Graph"]
        ING["sis.ingestion\nadapters/, normalise.py, reconcile.py, runner.py, webhooks.py"]
        GRAPH["sis.graph\nrepo.py, snapshot.py, edges.py"]
    end

    subgraph Core["Shared Foundations"]
        VER["sis.versioning\ncommit_run, get_live_inventory_version"]
        DB["sis.db\nAsyncMongoClient, indexes, vector indexes"]
        MOD["sis.models\ncommon, entity, impact, outage, estimate, freshness"]
        CFG["sis.config\nSettings, CI-class map, weights, TTLs"]
    end

    API --> ING
    API --> GRAPH
    API --> IMP
    API --> OUT
    API --> FRESH
    API --> RAG

    WORKER --> GRAPH
    WORKER --> IMP
    WORKER --> OUT
    WORKER --> RAG

    MCP --> OUT
    MCP --> FRESH
    MCP --> RAG
    MCP --> DB
    MCP --> MOD
    MCP --> CFG

    OUT --> IMP
    OUT --> RAG
    RAG --> OUT
    RAG --> FRESH
    FRESH --> VER
    IMP --> GRAPH
    IMP --> VER
    ING --> RAG
    ING --> VER
    GRAPH --> VER
    GRAPH --> RAG

    ING --> MOD
    GRAPH --> MOD
    IMP --> MOD
    OUT --> MOD
    FRESH --> MOD
    RAG --> MOD
    VER --> MOD

    API --> DB
    WORKER --> DB
    DB --> CFG
    ING --> CFG
    IMP --> CFG
    OUT --> CFG
    RAG --> CFG
```

### Module Responsibilities

| Package | Responsibility |
|---|---|
| `sis.config` | Environment-driven `Settings` (`SIS_*`), severity weights, similarity thresholds, TTLs, correlation keys, and source-type/CI-class level mapping table. |
| `sis.models` | Strict Pydantic v2 schemas for all three data kinds and operational tiers (enforcing four hierarchy levels, typed edges, no upward impacting edges, and `extra="forbid"` on `OutageEnvelopeDocument`). |
| `sis.db` | `AsyncMongoClient` factory and idempotent creation of all 11 collections, B-tree/partial/TTL indexes, and 3 Atlas Vector Search indexes. |
| `sis.versioning` | Atomic `commit_run()` transactions advancing `meta.inventory.version` and retaining `entity_history`. |
| `sis.ingestion` | Pluggable `SourceAdapter` protocol, `ReadOnlyHttpClient` guard, `NetBoxAdapter`, `ServiceNowAdapter`, `Normaliser`, `Reconciler`, `IngestionRunner`, and `WebhookDebouncer`. |
| `sis.graph` | `GraphRepository` (`IXSCAN` reverse dependants, pre-filtered `$vectorSearch`), point-in-time `snapshot.py`, and failover edge re-typing (`edges.py`). |
| `sis.impact` | Multi-format `SiaPayloadParser` (`graph`, `path_tree`, `netbox_trace`, `flat`), Tier A `AssessmentService`, fixed-point upward BFS `propagate.py`, group-aware `score.py`, and Tier B `ProjectionService`. |
| `sis.outages` | Zone 3 `OutageEnvelopeStore`, Option A `OutageIntakeService`, `lifecycle.py` (pointer carry-through), and `freeze.py` (immutable snapshot locking). |
| `sis.freshness` | Uncached 3-tier + frozen freshness evaluation (`assess.py`), inline agent warning formatter, and JSON/Prometheus `metrics.py`. |
| `sis.rag` | `Embedder` protocol (`VoyageEmbedder`, `LocalEmbedder`, `HashEmbedder`), hash-gated summaries, similarity-weighted quantile `RagEstimator`, and unified `AgentRetriever`. |
| `sis.api`, `sis.worker`, `sis.mcp` | FastAPI REST surface, MongoDB change-stream worker, and runnable MCP 2.x server (`sis-mcp`) over `stdio` / Streamable HTTP. |

---

## 4. Data Model (MongoDB Collections & Relationships)

All three zones reside in one MongoDB database with strict collection boundaries and explicit version-stamped references connecting tiers.

```mermaid
erDiagram
    META {
        string _id PK "singleton: inventory"
        int version "monotonic Zone 1 counter"
        datetime updated_at
    }

    INGESTION_RUNS {
        string _id PK "run:source:uid"
        string source
        string mode "poll | webhook"
        string status "succeeded | partial | failed"
        int inventory_version FK
        int objects_changed
    }

    ENTITIES {
        string _id PK "ent:type:id"
        string level "resource | network_service | customer_service | customer_topology"
        string kind
        string name
        string site
        string customer_id
        string service_type_id FK
        json edges "typed: impacting | informational"
        json state "oper_status, role, alarms"
        int record_version
        int inventory_version FK
        vector embedding "1024-d cosine vector"
    }

    ENTITY_HISTORY {
        string _id PK "hist:entity_id:vN"
        string entity_id FK
        int record_version
        int inventory_version FK
        json document "immutable snapshot"
    }

    ITSM_RECORDS {
        string _id PK "itsm:system:ticket_id"
        string record_type "incident | problem | change_request"
        string ticket_id UK
        string state
        string resolution
        float fix_duration_s
        array ci_ids FK
        int inventory_version FK
        vector embedding "1024-d cosine vector"
    }

    ENGINE_ASSESSMENTS {
        string _id PK "asm:engine_id:assessment_id"
        string engine_id UK
        string assessment_id UK
        string format "graph | path_tree | netbox_trace | flat"
        json raw_payload
        array originating_resources FK
        array unresolved
        int inventory_version FK
        string status "active | superseded | cleared | expired"
        datetime expires_at
    }

    IMPACT_PROJECTIONS {
        string _id PK "prj:engine:asm:vN:uid"
        string assessment_ref FK
        string engine_id
        int inventory_version FK
        json entities "level, health, paths"
        json customer_site_rows "customer_id, service, topology, site, health"
        json informational_exposure
        string status "active | superseded | cleared | expired"
        string superseded_by FK
        datetime expires_at
    }

    OUTAGES {
        string _id PK "out:uid"
        string kind "planned | unplanned"
        string lifecycle_state "scheduled | active | mitigated | resolved | cancelled | closed"
        string freeze_state "unfrozen | frozen"
        datetime frozen_at
        json window "started_at, ended_at, planned_start, planned_end"
        json ticket_links "0..N ITSM ticket refs with roles"
        json linked_outages "explicit multi-outage refs"
        json assessment_refs "per-engine pointers to Zone 2 Tier A"
        json projection_refs "per-engine pointers to Zone 2 Tier B"
        json root_cause "engine + ticket attributed"
        json timeline "append-only audit log"
        vector embedding "1024-d cosine vector"
    }

    ESTIMATE_HISTORY {
        string _id PK "est:outage_id:uid"
        string outage_id FK
        int inventory_version FK
        json engine_versions
        string embedding_model
        json duration "P25/P50/P75, confidence, inputs_stale"
        json time_to_fix "P25/P50/P75, cited resolutions"
    }

    STREAM_OFFSETS {
        string _id PK "resume:col | hwm:source"
        json resume_token
        datetime high_water_mark
    }

    WEBHOOK_IDEMPOTENCY {
        string _id PK "sha256 delivery key"
        string system
        datetime expires_at "TTL index"
    }

    META ||--o{ INGESTION_RUNS : "stamps version"
    META ||--o{ ENTITIES : "stamps inventory_version"
    ENTITIES ||--o{ ENTITY_HISTORY : "archives prior record versions"
    ENTITIES }o--o{ ENTITIES : "typed edges (dependent -> dependency)"
    ITSM_RECORDS }o--o{ ENTITIES : "references ci_ids"
    ENGINE_ASSESSMENTS }o--o{ ENTITIES : "asserts originating_resources"
    ENGINE_ASSESSMENTS ||--o{ IMPACT_PROJECTIONS : "derives via assessment_ref"
    IMPACT_PROJECTIONS |o--o| IMPACT_PROJECTIONS : "superseded_by chain"
    OUTAGES }o--o{ ENGINE_ASSESSMENTS : "points via assessment_refs"
    OUTAGES }o--o{ IMPACT_PROJECTIONS : "points via projection_refs"
    OUTAGES }o--o{ ITSM_RECORDS : "links via ticket_links (0..N)"
    OUTAGES }o--o{ OUTAGES : "links via linked_outages"
    OUTAGES ||--o{ ESTIMATE_HISTORY : "retains recomputed estimates"
```

---

## 5. End-to-End Operational Lifecycle & Freshness Flow

The sequence below illustrates how an impact-window-first outage opens before tickets settle, attaches multiple engines and tickets without mutating explicit `kind`, reflects staleness immediately when inventory advances, catches up automatically via the change-stream worker, and locks its historical snapshot on freeze.

```mermaid
sequenceDiagram
    participant SIA as External SIA Engines
    participant ITSM as ServiceNow / Webhooks
    participant API as FastAPI API (sis.api)
    participant Z1 as MongoDB Zone 1 (meta, entities)
    participant Z2 as MongoDB Zone 2 (assessments, projections)
    participant Z3 as MongoDB Zone 3 (outages, estimates)
    participant WRK as Change-Stream Worker

    SIA->>API: POST /sia/assessments (engine-optical, graph/trace JSON)
    API->>Z1: Read live inventory_version (v1) & entities
    API->>Z2: Store engine_assessment (v1) & derive impact_projection (v1)
    API->>Z3: Open impact-first outage envelope (kind=unplanned, ticket_links=[], pending)
    API-->>SIA: AssessmentResponse (freshness.status=current, live=1)

    ITSM->>API: Attach INC001 (primary) & CHG-EMERG (remediation)
    API->>Z3: Append ticket_links[] (kind remains unplanned) & recompute RAG estimate

    ITSM->>API: POST /webhooks/netbox (failover: standby role=active)
    API->>Z1: Debounced commit_run() advances inventory_version v1 -> v2
    Note over API,Z3: Immediate reads before worker catch-up report freshness.status=stale (is_current=false)

    Z1-->>WRK: Change stream: entities (role=active) & meta (v2 -> v3)
    WRK->>Z1: Retype redundancy edges (standby -> impacting) at v3
    WRK->>Z2: Recompute active impact_projections at v3 (old -> superseded)
    WRK->>Z3: Update unfrozen outage projection_refs to v3 & recompute estimate
    Note over API,Z3: Reads return freshness.status=current (live=3)

    API->>Z3: POST /outages/{id}/freeze (freeze_state=frozen, snapshot=v3)
    ITSM->>API: Later inventory update advances live to v4
    Z1-->>WRK: Change stream: meta v4 (worker strictly skips frozen outage)
    Note over API,Z3: Reads return is_frozen=true, is_current=false, snapshot_version=3, live_version=4
```

---

## 6. Further Documentation

- [Data Model](data-model.md) — Data kinds, collection boundaries, and schema invariants
- [Zone 1 Ingestion](ingestion.md) — Read-only adapters, CI-class mapping, reconciliation, webhooks
- [Assurance Graph](assurance-graph.md) — Four-level hierarchy, edge direction, failover re-typing, snapshots
- [Zone 2 Impact Propagation](impact.md) — Multi-format SIA parsers, fixed-point BFS, health scoring, TTL expiry
- [Zone 3 Outage Envelopes](outages.md) — Option A intake, explicit `planned`/`unplanned`, freeze contract
- [Freshness & Freeze](freshness.md) — Status resolution order, agent warning notices, Prometheus gauges
- [RAG Estimation](rag-estimation.md) — Similarity-weighted quantiles, staleness confidence rules, MCP tools
- [Benchmarks](benchmarks.md) — Measured recompute latency, 100k `$vectorSearch` latency, and MAE baseline
