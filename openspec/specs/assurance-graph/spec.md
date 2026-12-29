# assurance-graph Specification

## Purpose

Defines the four-level assurance graph (Resource → Network Service → Customer Service → Customer Topology) as denormalised, versioned entity records carrying customer/site metadata, typed dependency edges, and vector embeddings for traversal and semantic retrieval.

## Requirements

### Requirement: Four-level hierarchy
Every assurance-graph entity MUST be assigned exactly one level: `resource`, `network_service`, `customer_service` or `customer_topology`. Each entity also carries a finer-grained `kind` (for example, `device`, `circuit`, `l3vpn` or `site`) and site/customer metadata where applicable.

#### Scenario: Ingested device is a resource
- **WHEN** a NetBox device is ingested
- **THEN** its entity record has level `resource` and kind `device`, with its site identifier recorded in attributes

#### Scenario: Unknown level is rejected
- **WHEN** an entity is written whose level is not one of the four allowed values
- **THEN** the write is rejected with a validation error, and no record is created

### Requirement: One denormalised record per entity
The system SHALL store each entity as a single record holding identity, level, kind, source references, customer/site and design-time attributes, run-time state, edges, version metadata and embedding. A consumer MUST be able to read the full current view of an entity in one lookup.

#### Scenario: Single-read entity view
- **WHEN** a client requests an entity by its identifier
- **THEN** the response includes the entity's attributes, customer/site metadata, current run-time state, all its edges and its version metadata, without the client making any further request

### Requirement: Typed dependency edges
Each entity record MUST hold its design-time dependencies as an array of edges. Each edge states the target entity identifier, a relation name (for example, `depends_on`, `realised_by` or `protects`) and a type of exactly `impacting` or `informational`. An edge without a valid type MUST be rejected.

#### Scenario: Primary path is impacting
- **WHEN** a customer service depends on a network service that carries its traffic
- **THEN** the customer service record holds an edge to that network service with type `impacting`

#### Scenario: Healthy backup path is informational
- **WHEN** a customer service has a standby backup path that is healthy and not carrying traffic
- **THEN** the edge to the backup path has type `informational`

#### Scenario: Untyped edge rejected
- **WHEN** an edge is written with a type of `null` or `unknown`
- **THEN** the write is rejected with a validation error

### Requirement: Edge type follows run-time role
When run-time state changes which path is load-bearing (for example, a failover makes the standby path active), the system SHALL re-type the affected edges: the newly load-bearing edge becomes `impacting` and the newly idle edge becomes `informational`. The change MUST be recorded as a new record version.

#### Scenario: Failover re-types edges
- **WHEN** the primary path of a protected customer service fails and the standby path's role becomes `active`
- **THEN** the edge to the standby path becomes `impacting`
- **AND** the edge to the failed primary becomes `informational`
- **AND** the customer service record version increments

### Requirement: Level-consistent edge direction
Impacting edges MUST point from a higher level to the same level or a lower level (for example, from a customer service down to a network service). This keeps upward propagation well defined.

#### Scenario: Upward impacting edge rejected
- **WHEN** a resource record is written with an impacting edge to a customer service
- **THEN** the write is rejected with a validation error

### Requirement: Reverse dependency lookup
The system SHALL support finding every entity that holds an edge to a given entity, filtered by edge type, without a scan of the whole collection.

#### Scenario: Find dependants of a circuit
- **WHEN** a client asks for the impacting dependants of circuit C
- **THEN** the system returns every entity with an impacting edge to C
- **AND** the query plan uses an index

### Requirement: Cycle tolerance
The system SHALL accept cycles among same-level entities. Any traversal MUST terminate and MUST NOT visit an entity more than once in a single walk.

#### Scenario: Cyclic topology terminates
- **WHEN** a traversal starts at a resource whose network services depend on one another in a cycle
- **THEN** the traversal completes, and each entity appears at most once in its result

### Requirement: Entity embeddings
Each entity record MUST carry a vector embedding generated from a defined textual summary of the entity (its level, kind, name, key attributes including site/customer, and immediate neighbours). The embedding MUST be searchable through vector search, with filters on level, kind and source.

#### Scenario: Semantic lookup filtered by level
- **WHEN** an agent runs a vector search for "Manchester enterprise VPN customers" filtered to level `customer_service`
- **THEN** the results contain only customer-service entities, ranked by vector similarity

#### Scenario: Embedding refreshed on material change
- **WHEN** an entity's name, key attributes or edge set changes
- **THEN** its embedding is regenerated, and the summary text that it was generated from is stored with it

### Requirement: Point-in-time graph read
The system SHALL let clients read the graph as it stood at a given Zone 1 inventory version, using the retained record history.

#### Scenario: Read graph at an earlier version
- **WHEN** a client requests entity E at inventory version N, and E has changed since N
- **THEN** the system returns the record version of E that was current at inventory version N
