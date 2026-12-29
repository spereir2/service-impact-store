# outage-events Specification

## Purpose

Establishes Zone 3 outage records (`outages`) as first-class correlation envelopes separating event lifecycle state, multi-ticket links, and explicit planned/unplanned semantics from Zone 2 engine assessments and derived customer/site projections.

## Requirements

### Requirement: Outage record as event envelope
Each Zone 3 outage record MUST act strictly as an event envelope and correlation anchor, never an impact calculator. It MUST hold stable identity, explicit `kind`, operational window, `lifecycle_state`, `freeze_state`, `ticket_links`, `linked_outages`, root-cause attribution, and pointers (`assessment_refs`, `projection_refs`) to Zone 2 — never locally computed blast radius or authoritative customer/site rows.

#### Scenario: Envelope holds pointers rather than local blast radius
- **WHEN** an outage record is stored in Zone 3 for an active network impact
- **THEN** the stored outage document contains `assessment_refs` and `projection_refs` pointing to Zone 2 records
- **AND** does not store locally computed customer/site rows as domain truth inside the envelope

#### Scenario: Read view joins derived customer/site rows cleanly
- **WHEN** a client reads an outage via the API requesting resolved customer/site impact
- **THEN** the response clearly separates the outage envelope metadata, the referenced per-engine assessments, and the derived `customer_site_rows` resolved from `projection_refs`

### Requirement: Impact-window-first outage creation
The system SHALL allow an outage envelope to open as soon as a network/service impact window begins (triggered by a Zone 2 engine assessment), before any ITSM ticket exists or settles, and attach correlating tickets as they arrive.

#### Scenario: Impact opens an outage before a ticket exists
- **WHEN** an active Zone 2 engine assessment impacts customer services and no correlating ticket exists yet
- **THEN** an outage envelope is created with `kind: unplanned`, `lifecycle_state: active`, `window.started_at` set to the impact timestamp, `ticket_links: []`, and `correlation_status: pending`
- **AND** a correlating ticket ingested later is appended to `ticket_links` without changing the outage identifier

### Requirement: Explicit planned vs. unplanned semantics
Each outage envelope MUST carry an explicit `kind` of `planned` or `unplanned` set independently of ticket-type conventions. Linking a change request MUST NOT force an unplanned outage to become planned, and linking an incident MUST NOT force a planned outage to become unplanned.

#### Scenario: Emergency change linked to an unplanned outage
- **WHEN** an emergency change request CHG099 is linked to an existing `unplanned` outage for remediation
- **THEN** CHG099 is recorded in `ticket_links` with role `remediation`
- **AND** the outage `kind` remains `unplanned`

#### Scenario: Incident linked to an overrunning planned outage
- **WHEN** an incident INC042 is raised during a `planned` maintenance outage
- **THEN** INC042 is recorded in `ticket_links` with role `related`
- **AND** the outage `kind` remains `planned` unless explicitly transitioned by an operator action recorded in the timeline

### Requirement: Explicit ticket-to-outage intake and multi-ticket linking
An outage envelope MUST support `0..N` `ticket_links` (each recording system, ticket type, ticket identifier, role, and link timestamp). Under the documented intake rule, a ticket matching an open unfrozen envelope attaches to its `ticket_links`; a ticket with no matching envelope opens its own ticket-initiated envelope; if two envelopes are later correlated, they MUST be connected via explicit `linked_outages` references without silently mutating or deleting event ownership.

#### Scenario: Multiple tickets attach to one outage envelope
- **WHEN** incident INC001 and follow-on incident INC002 both correlate with the same open outage envelope
- **THEN** the outage's `ticket_links` contains both INC001 and INC002 with their respective roles and timestamps
- **AND** both link additions are recorded in the append-only timeline

#### Scenario: Separate ticket-initiated envelopes are explicitly linked
- **WHEN** two existing outage envelopes OUT-1 and OUT-2 are correlated after creation
- **THEN** OUT-1 and OUT-2 record explicit `linked_outages` references to one another
- **AND** neither envelope's identity or original ownership is silently overwritten or deleted

### Requirement: Root cause attribution
Every outage envelope MUST include a root-cause section that attributes originating resources and engine-reported causes to each referenced SIA engine (`engine_id`) and ticket-reported descriptions, cause codes, or change justifications to the ITSM source (`servicenow`).

#### Scenario: Unplanned outage root cause
- **WHEN** an unplanned outage references SIA engine `engine-optical` (fibre cut on circuit X) and linked ticket INC001
- **THEN** the outage root cause lists circuit X attributed to `engine-optical` and INC001's short description and cause code attributed to `servicenow`

#### Scenario: Planned outage root cause
- **WHEN** a planned outage links change request CHG001 and a Zone 2 planned-change assessment
- **THEN** the outage root cause states the change's justification and target CIs attributed to `servicenow` alongside the referenced planned assessment

### Requirement: Event lifecycle and freeze state
An outage envelope MUST carry a `lifecycle_state` (`scheduled`, `active`, `mitigated`, `resolved`, `cancelled`, or `closed`) and an independent `freeze_state` (`unfrozen` or `frozen`) with an append-only timeline. Once an outage is `frozen` (on closure or explicit freeze), its `assessment_refs` and `projection_refs` MUST be locked against further pointer updates from subsequent Zone 2 supersession or expiry.

#### Scenario: Lifecycle transitions append to timeline
- **WHEN** a planned outage moves from `scheduled` to `active` at window start, and later to `resolved`
- **THEN** each transition updates `lifecycle_state` and appends a timestamped entry to the timeline

#### Scenario: Frozen outage preserves snapshot pointers
- **WHEN** a resolved outage is transitioned to `freeze_state: frozen` referencing projection P1 at version 42, and inventory later advances to 43 superseding P1
- **THEN** the frozen outage continues pointing to P1 at version 42 with `frozen_at` recorded
- **AND** no automated worker mutates its pointers or estimates

### Requirement: Version pointer carry-through
Every unfrozen outage envelope MUST keep its `assessment_refs` and `projection_refs` aligned with the active Zone 2 assessments and derived projections for its referenced engines, recording pointer updates and their inventory version stamps in the timeline.

#### Scenario: Superseded projection updates unfrozen outage pointer
- **WHEN** projection P1 (version 42) referenced by an unfrozen outage is superseded by P2 (version 43)
- **THEN** the outage updates its `projection_refs` entry for that engine to P2 (version 43) and records the pointer update in its timeline

#### Scenario: Multi-engine assessments tracked independently
- **WHEN** `engine-optical` and `engine-ip` both contribute active assessments to the same outage
- **THEN** the outage carries distinct `assessment_refs` and `projection_refs` entries for both engines, each with its own inventory version stamp

### Requirement: Consumer and RAG-ready outage shape
Each outage envelope MUST include a human-readable summary (kind, lifecycle state, root cause, operational window, linked tickets, and summarised scope from referenced projections) and a vector embedding of that summary. Outages MUST be retrievable by structured filters (kind, lifecycle state, freeze state, affected customer, affected site, linked ticket, time range) and by vector similarity.

#### Scenario: Retrieve similar outages by meaning
- **WHEN** an agent runs a vector search for "fibre cut affecting enterprise VPN in the north-west" over outages
- **THEN** the results are ranked by similarity, and each includes its summary, lifecycle state, freeze state, and freshness indicator

#### Scenario: Filter outages by affected customer or site
- **WHEN** a consumer requests active outages affecting customer K or site MAN1
- **THEN** only outages whose referenced Zone 2 projections contain customer K or site MAN1 are returned
