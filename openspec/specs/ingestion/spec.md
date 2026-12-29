# ingestion Specification

## Purpose

Brings two foundational data kinds — Resource + Service Inventory (including sites/locations) and ITSM tickets (incidents, problems, change requests) — into the Zone 1 store via read-only source adapters (NetBox and ServiceNow in this example), advancing a global inventory version on each run.

## Requirements

### Requirement: Read-only source access
The system MUST consume configured inventory and ITSM sources (NetBox and ServiceNow in this example) by read operations only, using polling and/or inbound webhooks. It MUST NOT issue any create, update or delete request to any source system.

#### Scenario: Ingestion run issues only reads
- **WHEN** a full ingestion run completes against NetBox and ServiceNow
- **THEN** the outbound request log contains only HTTP GET requests to those systems
- **AND** no POST, PUT, PATCH or DELETE request was sent to either system

### Requirement: NetBox entity coverage
The system SHALL ingest resource and service inventory from NetBox through a pluggable source adapter: sites/locations, services, devices, interfaces, cables, circuits, IP addresses, and the physical and logical topology relations between them.

#### Scenario: NetBox poll ingests all supported object types
- **WHEN** a NetBox poll runs against an instance that contains at least one site, device, cable, circuit, IP address and service
- **THEN** Zone 1 holds one entity record for each of those inventory objects with site metadata attached where applicable
- **AND** each record carries its source system (`netbox`), source object type and source identifier

#### Scenario: Cable becomes a topology edge
- **WHEN** NetBox reports a cable that connects interfaces on device A and device B
- **THEN** Zone 1 holds a topology relation between the two devices that references the cable as its source

### Requirement: ServiceNow entity and ticket coverage
The system SHALL ingest CMDB inventory and ITSM tickets from ServiceNow through a pluggable source adapter: Configuration Items with their CI classes and CI relationships (inventory data kind), and incidents, problems and change requests (ticket data kind).

#### Scenario: ServiceNow poll ingests CIs and ITSM tickets
- **WHEN** a ServiceNow poll runs against an instance that contains CIs, an open incident, a problem and a scheduled change request
- **THEN** Zone 1 holds an entity record for each CI with its CI class
- **AND** Zone 1 holds a read-only ticket record for the incident, the problem and the change request, each linked to the CIs it references

### Requirement: Service type and instance ingestion
The system SHALL hold service types (design-time catalogue definitions) and service instances (run-time realisations that reference their type) as distinct Zone 1 inventory entities.

#### Scenario: Service instance references its type
- **WHEN** a service instance is ingested that belongs to a known service type
- **THEN** the instance record references the service type record's identifier

### Requirement: Cross-source entity reconciliation
The system SHALL reconcile an inventory object from one source (such as NetBox) and a CMDB CI from another source (such as ServiceNow) that represent the same real-world entity into a single entity record keeping both source identifiers.

#### Scenario: Device present in both systems
- **WHEN** a NetBox device and a ServiceNow CI match on the configured correlation key (for example, serial number or hostname)
- **THEN** exactly one Zone 1 entity record exists for that device
- **AND** the record lists both the NetBox identifier and the ServiceNow `sys_id`

#### Scenario: Unmatched entity is kept
- **WHEN** a ServiceNow CI has no matching NetBox object
- **THEN** the CI is stored as its own entity record, with a flag recording that it has only one source

### Requirement: Polling and webhook ingestion modes
The system SHALL support scheduled polling, with incremental fetches based on each source's last-modified timestamp, and inbound webhooks from configured sources. Webhook payloads MUST be idempotent, so that replaying an event does not create a duplicate record or a duplicate version.

#### Scenario: Incremental poll fetches only changes
- **WHEN** a poll runs after an earlier successful poll
- **THEN** the system requests only the source objects modified since the previous poll's high-water mark

#### Scenario: Duplicate webhook is ignored
- **WHEN** the same NetBox webhook event, with the same object, action and timestamp, is delivered twice
- **THEN** the entity record is updated at most once, and the record version is incremented at most once

### Requirement: Zone 1 inventory version advancement
Each ingestion run that changes Zone 1 MUST advance a single global Zone 1 inventory version. The version is a monotonically increasing integer, recorded with the run's completion timestamp. The current version MUST be readable at any time.

#### Scenario: Run with changes advances the version
- **WHEN** the current inventory version is N and an ingestion run changes at least one entity
- **THEN** the inventory version becomes N+1 when the run completes
- **AND** every entity record that the run changed is stamped with version N+1

#### Scenario: Run with no changes does not advance the version
- **WHEN** an ingestion run finds no source changes
- **THEN** the inventory version stays at N

#### Scenario: Version never decreases
- **WHEN** two ingestion runs complete concurrently
- **THEN** each completed run receives a distinct version number, and the current version is the greater of the two

### Requirement: Per-entity record versioning
Each entity record MUST carry its own record version, incremented on every change, and the Zone 1 inventory version at which it was last changed. Earlier record versions MUST be retained as history for point-in-time reads.

#### Scenario: Entity history is retained
- **WHEN** an entity has been changed three times
- **THEN** its current record shows record version 3
- **AND** record versions 1 and 2 can be retrieved from history, each with the inventory version it was written at

### Requirement: Run-time state updates
The system SHALL apply volatile run-time state (operational status, active/standby role, alarm list) to the same entity record, without replacing the entity's design-time edge skeleton. Changes to run-time state MUST be emitted as change events that downstream zones can subscribe to.

#### Scenario: Alarm update preserves the skeleton
- **WHEN** an alarm is raised on an existing device entity
- **THEN** the device record's alarm list contains the new alarm
- **AND** its edge array is unchanged
- **AND** a change event for the device is available to subscribers within 5 seconds

#### Scenario: Standby becomes active
- **WHEN** a standby path's role changes to `active`
- **THEN** the entity record's role field is `active`, and a change event is emitted

### Requirement: Ingestion error isolation
A failure to fetch or parse one source object MUST NOT abort the rest of the run. Failures SHALL be recorded with the run, and a run that has failures MUST still be reported as `partial`, not `succeeded`.

#### Scenario: One malformed object
- **WHEN** one NetBox object in a poll page cannot be parsed
- **THEN** all other objects in the run are ingested
- **AND** the run record has status `partial` and lists the failed object's identifier and error
