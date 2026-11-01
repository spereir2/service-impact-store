# Spec Delta

## Purpose

Produces Zone 3 business-facing outage events, planned and unplanned. Each event lists the affected customer services and states its root cause, follows the lifecycle of its incident or change request, and carries the Zone 2 inventory version stamp. Events are shaped for downstream consumers and RAG retrieval.

## ADDED Requirements

### Requirement: Unplanned outage events from incidents
The system SHALL create an `unplanned` outage event when a Zone 2 impact result affects at least one customer service and can be correlated with a ServiceNow incident. Correlation is through the incident's affected CIs or its alarm references.

#### Scenario: Fault creates an unplanned event
- **WHEN** an impact result affects customer services C1 and C2, and incident INC001 references a CI in the impact path
- **THEN** an outage event of type `unplanned` exists that links INC001 and lists C1 and C2 as affected customer services

#### Scenario: Impact without an incident
- **WHEN** an impact result affects customer services but no incident correlates with it
- **THEN** an `unplanned` event is created with `incident_ref: null` and `correlation_status: pending`
- **AND** the event is linked to an incident once a correlating incident is ingested

### Requirement: Planned outage events from change requests
The system SHALL create a `planned` outage event for each scheduled ServiceNow change request whose affected CIs map to customer services through impacting edges. The affected services are computed by the same propagation rules that Zone 2 uses.

#### Scenario: Maintenance change creates a planned event
- **WHEN** change request CHG001 is scheduled against a router, and three customer services depend on that router through impacting edges
- **THEN** a `planned` outage event exists that links CHG001, lists those three services, and carries the change's planned start and end times

### Requirement: Root cause statement
Every outage event MUST include a root-cause section. The section states the originating resources from the SIA result, the SIA-reported cause when one is present, and the cause taken from the linked incident, problem or change. Each part is attributed to its source.

#### Scenario: Unplanned root cause
- **WHEN** an unplanned event is created from SIA result S, which originates at a fibre cut on circuit X and is linked to INC001
- **THEN** the event's root cause lists circuit X (source `sia`) and INC001's short description and cause code (source `servicenow`)

#### Scenario: Planned root cause
- **WHEN** a planned event is created from CHG001
- **THEN** the event's root cause states the change's type, justification and target CIs (source `servicenow`)

### Requirement: Event lifecycle updates
The system SHALL update an outage event as new SIA results arrive for its scope, and as the linked incident or change changes state. Each update MUST append to the event's timeline, and MUST keep earlier states.

#### Scenario: New SIA result widens the blast radius
- **WHEN** a new SIA result for an open event adds customer service C3 to the affected set
- **THEN** the event lists C3, and its timeline has an entry recording the addition and the triggering SIA result identifier

#### Scenario: Incident resolved
- **WHEN** the linked incident moves to state `Resolved`
- **THEN** the event status becomes `resolved`, with the resolution time and resolution notes from the incident

#### Scenario: Change cancelled
- **WHEN** the linked change request is cancelled before its planned start
- **THEN** the planned event status becomes `cancelled`

### Requirement: Event status model
An outage event status MUST be one of `scheduled`, `active`, `resolved`, `cancelled` or `closed`. Planned events start in `scheduled`, and unplanned events start in `active`.

#### Scenario: Planned event activates at window start
- **WHEN** the linked change request moves to `Implement`, or its planned start time passes
- **THEN** the planned event status becomes `active`

### Requirement: Version stamp carry-through
Every outage event MUST carry the inventory version of the Zone 2 impact result that its current affected-services list was derived from. An event created directly from a change request is stamped with the inventory version used to compute its affected services.

#### Scenario: Event stamp matches its impact result
- **WHEN** an event is derived from an impact result stamped 42
- **THEN** the event carries `inventory_version: 42` and references that impact result's identifier

#### Scenario: Recomputed impact updates the event stamp
- **WHEN** the event's impact result is recomputed and superseded at version 43
- **THEN** the event's affected services and its stamp are updated to version 43, and the update is recorded in the timeline

### Requirement: Consumer and RAG-ready event shape
Each outage event MUST include a human-readable summary (the affected services, the root cause, the status and the time window) and a vector embedding of that summary. Events MUST be retrievable by structured filters (type, status, affected customer, time range) and by vector similarity.

#### Scenario: Retrieve similar events by meaning
- **WHEN** an agent runs a vector search for "fibre cut affecting enterprise VPN in the north-west" over events
- **THEN** the results are ranked by similarity, and each includes its summary, status and freshness indicator

#### Scenario: Filter events by affected customer
- **WHEN** a consumer requests the active events affecting customer K
- **THEN** only events whose affected services belong to K are returned
