# Spec Delta

## Purpose

Turns flattened Service Impact Analysis (SIA) results into Zone 2 computed impact. It walks the assurance graph upward along impacting edges, from resources to customer topologies, and produces health scores. Each score is stamped with the Zone 1 inventory version that it was computed against.

## ADDED Requirements

### Requirement: Flattened SIA result intake
The system SHALL accept SIA results as a flattened list of impacted resource identifiers. Each item has an impact severity, an optional SIA-reported cause, and a result identifier with an analysis timestamp. Resource identifiers that do not resolve to a Zone 1 entity MUST be reported back, not silently dropped.

#### Scenario: Valid SIA result accepted
- **WHEN** an SIA result that lists three known resource identifiers is submitted
- **THEN** the system acknowledges the result and records it in Zone 2 with its result identifier

#### Scenario: Unknown resource identifier reported
- **WHEN** an SIA result includes a resource identifier that has no Zone 1 entity
- **THEN** the stored result lists that identifier under `unresolved`
- **AND** propagation continues for the identifiers that did resolve

#### Scenario: Duplicate SIA result is idempotent
- **WHEN** an SIA result with an already-processed result identifier and an identical payload is submitted again
- **THEN** no new impact records are created

### Requirement: Upward propagation along impacting edges only
Starting from each impacted resource, the system MUST walk to every entity that depends on it through an `impacting` edge, level by level, until it reaches the customer-topology level. An `informational` edge MUST NOT raise impact on its holder.

#### Scenario: Impact reaches the customer topology
- **WHEN** resource R is impacted, network service N has an impacting edge to R, customer service C has an impacting edge to N, and customer topology T has an impacting edge to C
- **THEN** the computed impact includes R, N, C and T, each tagged with its level

#### Scenario: Healthy backup path does not raise impact
- **WHEN** resource R is impacted and customer service C's only edge to R's network service is `informational`
- **THEN** C is not marked impacted by this result

#### Scenario: Informational edge recorded
- **WHEN** propagation finds an informational edge from an entity to an impacted entity
- **THEN** the impact record lists that entity under `informational_exposure` with the edge's relation name
- **AND** the entity's health score is unchanged by that edge

### Requirement: Impact path explanation
Each impacted entity in a Zone 2 result MUST include at least one impact path: the ordered list of entity identifiers and edge relations from an originating SIA resource to that entity.

#### Scenario: Path is returned
- **WHEN** customer service C is impacted through network service N from resource R
- **THEN** C's impact entry includes the path `[R, N, C]` with the edge relation at each hop

### Requirement: Health scoring
The system SHALL compute a health score from 0 (down) to 100 (healthy) for every impacted entity, using the severities of its impacting dependencies. A deterministic rule SHALL take redundancy into account: an entity whose impacting dependencies are all down scores 0, and one with a surviving redundant impacting dependency scores higher than 0.

#### Scenario: Single critical dependency fails
- **WHEN** an entity's only impacting dependency is impacted at severity `critical`
- **THEN** the entity's health score is 0

#### Scenario: One of two redundant impacting dependencies fails
- **WHEN** an entity has two impacting dependencies in an active/active group and only one is impacted at `critical`
- **THEN** the entity's health score is greater than 0 and less than 100

### Requirement: Inventory version stamping of Zone 2
Every Zone 2 impact result and health score MUST be stamped with the Zone 1 inventory version that the graph walk was performed against. The walk MUST read one consistent graph snapshot at that version.

#### Scenario: Result carries its computation version
- **WHEN** propagation runs while the current inventory version is 42
- **THEN** the impact result and every health score in it carry `inventory_version: 42`

#### Scenario: Version advances mid-walk
- **WHEN** the inventory version advances from 42 to 43 while a propagation walk is in progress
- **THEN** the result is computed entirely from the graph at version 42, and is stamped 42

### Requirement: Recompute on topology or state change
When the Zone 1 inventory version advances, the system SHALL recompute every open (not yet cleared) Zone 2 impact result against the new version, and store the recomputed result with the new stamp. The superseded result MUST be kept as history.

#### Scenario: Failover triggers recompute
- **WHEN** an open impact result is stamped 42, and a failover then advances the inventory to 43
- **THEN** a new impact result stamped 43 is produced from the same SIA input
- **AND** the version-42 result is kept, marked `superseded_by` the new result

### Requirement: Impact clearance
The system SHALL mark an impact result `cleared` when a later SIA result for the same scope no longer lists its originating resources.

#### Scenario: Resource recovers
- **WHEN** an SIA result no longer lists resource R, which originated open impact result I
- **THEN** I is marked `cleared` with a clearance timestamp
