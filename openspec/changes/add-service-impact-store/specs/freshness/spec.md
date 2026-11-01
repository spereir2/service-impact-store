# Spec Delta

## Purpose

Guarantees that no impact result, health score or outage event is presented as current when it was computed against an outdated Zone 1 topology. Every read compares version stamps against the live inventory version, and per-zone freshness metrics are exposed.

## ADDED Requirements

### Requirement: Read-time version comparison
On every read of a Zone 2 impact result, a health score or a Zone 3 outage event, through any channel (REST API, agent tool or RAG retrieval), the system MUST compare the item's stamped inventory version with the live Zone 1 inventory version as it stands at the time of the read.

#### Scenario: Comparison happens on API read
- **WHEN** a client reads impact result I through the REST API
- **THEN** the response includes `freshness.stamped_version`, `freshness.live_version` and `freshness.status`

#### Scenario: Comparison happens on RAG retrieval
- **WHEN** an outage event is returned as a RAG retrieval hit
- **THEN** that hit carries the same `freshness` block that an API read would return

### Requirement: Freshness status values
The system MUST give each read item exactly one freshness status:
- `current`: the stamped version equals the live version, and the chain is aligned.
- `stale`: the stamped version is lower than the live version.
- `misaligned`: the version stamps in one item's derivation chain disagree, or the stamped version is higher than the live version.

#### Scenario: Current item
- **WHEN** an impact result stamped 42 is read while the live version is 42
- **THEN** its freshness status is `current`

#### Scenario: Stale item after the inventory moves
- **WHEN** an impact result stamped 42 is read after an ingestion run has advanced the live version to 43
- **THEN** its freshness status is `stale`, with `version_lag: 1`

#### Scenario: Misaligned chain
- **WHEN** an outage event stamped 43 references an impact result stamped 42
- **THEN** the event's freshness status is `misaligned`, and the response names both stamps

### Requirement: Non-current data is never served as current
When the freshness status is `stale` or `misaligned`, the response MUST set `freshness.is_current: false` and include a human-readable warning. Every channel MUST NOT present that item's blast radius or health score as current. Agent and RAG outputs MUST carry the warning in the retrieved text itself, not only in metadata.

#### Scenario: Stale blast radius flagged in the API
- **WHEN** a client reads an outage event whose stamp is 2 versions behind live
- **THEN** the response has `is_current: false` and a warning that the affected-services list was computed against inventory version N-2

#### Scenario: Stale context flagged for an agent
- **WHEN** an agent retrieval tool returns a stale outage event as context
- **THEN** the returned text begins with a staleness notice that states the stamped and live versions

#### Scenario: Consumer filter for current-only data
- **WHEN** a client requests events with `require_current=true`
- **THEN** events whose freshness status is not `current` are excluded from the results, and the response reports how many were excluded

### Requirement: Footprint change indication
For a `stale` item, the system SHALL report whether any entity in the item's impact footprint (the entities on its impact paths, plus its informational exposure) has changed since the stamped version.

#### Scenario: Unrelated change
- **WHEN** an impact result stamped 42 is read at live version 43, and no entity in its footprint changed at version 43
- **THEN** the status is `stale` with `footprint_changed: false`

#### Scenario: Footprint changed
- **WHEN** an entity on the result's impact path changed at version 43
- **THEN** the status is `stale` with `footprint_changed: true`

### Requirement: Per-zone freshness metrics
The system SHALL expose a freshness metric for each zone:
- Zone 1: the live version and the time since the last successful ingestion run, per source.
- Zones 2 and 3: the count of open items by freshness status, the maximum and mean version lag, and the age of the oldest non-current open item.

#### Scenario: Metrics endpoint
- **WHEN** a client requests the freshness metrics
- **THEN** the response contains a `zone1`, a `zone2` and a `zone3` section with the fields above, and the time at which the metrics were computed

#### Scenario: Metrics reflect a version advance
- **WHEN** the live version advances while two open impact results are still stamped at the previous version
- **THEN** the Zone 2 metrics report at least 2 items as `stale`, with a maximum version lag of at least 1, until the results are recomputed

#### Scenario: Metrics in scrape format
- **WHEN** a monitoring system scrapes the metrics endpoint in Prometheus text format
- **THEN** it receives gauges for version lag and stale-item count, labelled by zone
