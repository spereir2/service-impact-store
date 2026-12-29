# impact-propagation Specification

## Purpose

Ingests structured JSON Service Impact Analysis (SIA) assessments from one or more engines as engine-asserted impact, and separately derives version-stamped customer/site impact projections by walking the Zone 1 assurance graph along impacting edges.

## Requirements

### Requirement: Structured multi-engine SIA assessment intake
The system SHALL accept JSON SIA assessments keyed by `engine_id` and `assessment_id` in graph (`nodes`/`edges`), nested path/tree (including NetBox cable/circuit trace segments and path-plugin JSON), or flat resource-list form. Each assessment MUST preserve the raw payload, normalise impacted resources with severity and optional cause, and report unresolved identifiers without aborting.

#### Scenario: Graph-structured SIA assessment accepted
- **WHEN** an SIA engine submits a JSON graph payload containing `originating_resources`, `nodes`, and `edges`
- **THEN** the system stores an engine assessment record with its `engine_id`, `assessment_id`, raw payload, and normalised resource nodes
- **AND** triggers derivation of a customer/site impact projection

#### Scenario: NetBox trace or path-tree payload accepted
- **WHEN** an assessment payload arrives as a NetBox interface/circuit trace segment array or a nested service-path tree
- **THEN** the parser extracts the impacted resource identifiers and path segments into the canonical engine assessment record without requiring pre-flattening

#### Scenario: Unknown resource identifier reported
- **WHEN** an SIA assessment includes a resource identifier that has no Zone 1 entity
- **THEN** the stored assessment lists that identifier under `unresolved`
- **AND** projection derivation continues for the identifiers that did resolve

#### Scenario: Duplicate assessment is idempotent
- **WHEN** an SIA assessment with an already-processed `(engine_id, assessment_id)` and an identical payload is submitted again
- **THEN** no duplicate assessment or projection record is created

### Requirement: Separation of engine-asserted impact and derived customer/site projections
The system MUST store engine-asserted impact (`engine_assessments`) and derived customer/site rows (`impact_projections`) as separate Zone 2 tiers linked by `assessment_ref`. Each tier MUST evolve, supersede, clear, or expire independently without mutating the other tier or Zone 3 outage envelopes.

#### Scenario: Two engines assert independent assessments
- **WHEN** `engine-optical` and `engine-ip` each submit an assessment affecting overlapping resources
- **THEN** each engine has its own independent `engine_assessments` record and derived `impact_projections` record
- **AND** updating `engine-optical` does not overwrite `engine-ip`'s assessment or projection

#### Scenario: Projection carries customer and site rows
- **WHEN** propagation derives customer impact from an engine assessment
- **THEN** the resulting projection stores explicit `customer_site_rows` containing customer identifier, customer service, customer topology, affected site, severity, health score, and impact paths

### Requirement: Upward propagation along impacting edges only
Starting from the impacted resources asserted by an engine assessment, the system MUST walk to every entity that depends on them through an `impacting` edge, level by level, until reaching the customer-topology level. An `informational` edge MUST NOT raise impact on its holder.

#### Scenario: Impact reaches the customer topology
- **WHEN** resource R is impacted, network service N has an impacting edge to R, customer service C has an impacting edge to N, and customer topology T has an impacting edge to C
- **THEN** the derived projection includes R, N, C and T, each tagged with its level, and populates customer/site rows for C and T

#### Scenario: Healthy backup path does not raise impact
- **WHEN** resource R is impacted and customer service C's only edge to R's network service is `informational`
- **THEN** C is not marked impacted in the derived projection

#### Scenario: Informational edge recorded
- **WHEN** propagation finds an informational edge from an entity to an impacted entity
- **THEN** the derived projection lists that entity under `informational_exposure` with the edge's relation name
- **AND** the entity's health score is unchanged by that edge

### Requirement: Impact path explanation
Each impacted entity and customer/site row in a derived Zone 2 projection MUST include at least one impact path: the ordered list of entity identifiers and edge relations from an originating engine-asserted resource to that entity.

#### Scenario: Path is returned
- **WHEN** customer service C is impacted through network service N from resource R
- **THEN** C's projection entry and customer/site row include the path `[R, N, C]` with the edge relation at each hop

### Requirement: Health scoring
The system SHALL compute a health score from 0 (down) to 100 (healthy) for every impacted entity in a derived projection, using the severities of its impacting dependencies. A deterministic rule SHALL account for redundancy so an entity with a surviving redundant impacting dependency scores above 0.

#### Scenario: Single critical dependency fails
- **WHEN** an entity's only impacting dependency is impacted at severity `critical`
- **THEN** the entity's health score is 0

#### Scenario: One of two redundant impacting dependencies fails
- **WHEN** an entity has two impacting dependencies in an active/active group and only one is impacted at `critical`
- **THEN** the entity's health score is greater than 0 and less than 100

### Requirement: Planned maintenance impact assessment
Planned-window impact assessments (such as a planned-change topology assessment targeting scheduled maintenance CIs) MUST execute on Zone 2 as an engine assessment (for example, `engine_id: planned-change`) and produce a Zone 2 derived customer/site projection, never inside Zone 3.

#### Scenario: Planned maintenance targets a router
- **WHEN** a planned maintenance assessment targets a router with three dependent customer services across two sites
- **THEN** Zone 2 records an engine assessment and a derived projection listing those customer/site rows stamped with the current inventory version

### Requirement: Inventory version stamping of Zone 2
Every Zone 2 engine assessment and derived customer/site projection MUST be stamped with the Zone 1 inventory version against which resolution and graph traversal ran. A projection walk MUST read one consistent graph snapshot at that version.

#### Scenario: Projection carries its computation version
- **WHEN** propagation runs while the current inventory version is 42
- **THEN** the derived projection and every health score and customer/site row in it carry `inventory_version: 42`

#### Scenario: Version advances mid-walk
- **WHEN** the inventory version advances from 42 to 43 while a projection walk is in progress
- **THEN** the projection is computed entirely from the graph at version 42, and is stamped 42

### Requirement: Recompute on topology or state change
When the Zone 1 inventory version advances, the system SHALL recompute every active (not cleared or expired) Zone 2 derived projection against the new version and store the new projection with the new stamp. The superseded projection MUST be retained as history.

#### Scenario: Failover triggers projection recompute
- **WHEN** an active derived projection is stamped 42 and a failover advances inventory to 43
- **THEN** a new projection stamped 43 is derived from the same engine assessment
- **AND** the version-42 projection is retained with status `superseded` and `superseded_by` pointing to the new projection

### Requirement: Independent clearance and expiry
The system SHALL mark an engine assessment and its active projection `cleared` when a later assessment from the same engine for the same scope clears its originating resources, and SHALL transition assessments or projections whose `expires_at` TTL elapses to `expired` independently.

#### Scenario: Resource recovers
- **WHEN** a later assessment from the same engine clears resource R, which originated active assessment A
- **THEN** assessment A and its active projection are marked `cleared` with a clearance timestamp

#### Scenario: Assessment or projection TTL expires
- **WHEN** an active assessment or projection passes its configured `expires_at` timestamp without renewal
- **THEN** its status becomes `expired` on its own tier while historical records remain readable
