# freshness Specification

## Purpose

Guarantees that no Zone 2 engine assessment, derived customer/site projection, Zone 3 outage envelope, or RAG estimate is served as current when computed against an outdated Zone 1 topology, while clearly distinguishing frozen historical snapshots and exposing per-zone freshness metrics.

## Requirements

### Requirement: Read-time version comparison across tiers
On every read of a Zone 2 engine assessment, derived customer/site projection, Zone 3 outage envelope, or estimate through any channel (REST API, agent tool, or RAG retrieval), the system MUST compare stamped inventory versions across the derivation chain against the live Zone 1 inventory version at read time.

#### Scenario: Comparison happens on API read
- **WHEN** a client reads projection P or outage O through the REST API
- **THEN** the response includes `freshness.stamped_version`, `freshness.live_version`, `freshness.status`, and per-engine freshness details when multiple engines are referenced

#### Scenario: Comparison happens on RAG retrieval
- **WHEN** an outage envelope is returned as a RAG retrieval hit
- **THEN** that hit carries the same `freshness` block that an API read would return

### Requirement: Freshness status values and frozen snapshots
The system MUST assign every live read item a freshness status of `current` (stamped equals live and chain aligned), `stale` (stamped below live), or `misaligned` (chain stamps disagree across assessment → projection → outage pointer → estimate, or stamped exceeds live). For `frozen` outage envelopes, the freshness block MUST set `is_frozen: true` and report the locked `snapshot_version` without misrepresenting the snapshot as live current impact.

#### Scenario: Current item
- **WHEN** a projection stamped 42 is read while the live version is 42 and its referenced assessment is aligned
- **THEN** its freshness status is `current` and `is_current` is `true`

#### Scenario: Stale item after the inventory moves
- **WHEN** a projection stamped 42 is read after an ingestion run advances live inventory to 43
- **THEN** its freshness status is `stale`, `is_current` is `false`, and `version_lag` is 1

#### Scenario: Misaligned chain across tiers
- **WHEN** an unfrozen outage envelope points to projection P (stamped 42) while its stored pointer stamp or estimate stamp records 43
- **THEN** the outage's freshness status is `misaligned`, and the response identifies the conflicting stamps

#### Scenario: Frozen outage reports snapshot metadata
- **WHEN** a frozen outage locked at snapshot version 42 is read while live inventory is 50
- **THEN** the freshness block sets `is_frozen: true`, `is_current: false`, `snapshot_version: 42`, and `live_version: 50` with a notice that the record is a frozen historical snapshot

### Requirement: Non-current data is never served as current
When an item is `stale`, `misaligned`, or `frozen`, the response MUST set `freshness.is_current: false` and include a human-readable notice or warning. Every channel MUST NOT present non-current blast radius or health scores as live current state. Agent and RAG outputs MUST prepend the notice to the retrieved text itself.

#### Scenario: Stale projection flagged in the API
- **WHEN** a client reads an unfrozen outage whose referenced projection is 2 versions behind live
- **THEN** the response has `is_current: false` and a warning that the derived customer/site projection was computed against inventory version N-2

#### Scenario: Stale context flagged for an agent
- **WHEN** an agent retrieval tool returns a stale outage as context
- **THEN** the returned text begins with a staleness notice stating the stamped and live versions

#### Scenario: Consumer filter for current-only data
- **WHEN** a client requests outages with `require_current=true`
- **THEN** outages whose freshness status is not `current` (including `stale`, `misaligned`, and `frozen`) are excluded, and the response reports how many were excluded

### Requirement: Footprint change indication
For a `stale` assessment, projection, or unfrozen outage, the system SHALL report whether any entity in its impact footprint (entities on its impact paths plus informational exposure) has changed since the stamped version.

#### Scenario: Unrelated change
- **WHEN** a projection stamped 42 is read at live version 43, and no entity in its footprint changed at version 43
- **THEN** the status is `stale` with `footprint_changed: false`

#### Scenario: Footprint changed
- **WHEN** an entity on the projection's impact path changed at version 43
- **THEN** the status is `stale` with `footprint_changed: true`

### Requirement: Per-zone freshness metrics
The system SHALL expose freshness metrics per zone: Zone 1 (live version and age since last successful ingestion run per source); Zone 2 (counts by freshness status, max and mean version lag, and oldest non-current age for active engine assessments and derived projections); Zone 3 (same metrics for open unfrozen outages, plus frozen count).

#### Scenario: Metrics endpoint
- **WHEN** a client requests the freshness metrics
- **THEN** the response contains `zone1`, `zone2` (covering assessments and projections), and `zone3` (covering unfrozen and frozen outages), plus the computation timestamp

#### Scenario: Metrics reflect a version advance
- **WHEN** the live version advances while two active projections are still stamped at the previous version
- **THEN** the Zone 2 metrics report at least 2 projections as `stale` with a maximum version lag of at least 1 until recomputed

#### Scenario: Metrics in scrape format
- **WHEN** a monitoring system scrapes the metrics endpoint in Prometheus text format
- **THEN** it receives gauges for version lag and stale-item count labelled by zone and tier
