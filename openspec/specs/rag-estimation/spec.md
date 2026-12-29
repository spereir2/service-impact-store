# rag-estimation Specification

## Purpose

Estimates how long an outage will last and how long it will take to fix by retrieving similar past outages and past problem resolutions via MongoDB Vector Search, recomputing on unfrozen outage progress with staleness-aware confidence.

## Requirements

### Requirement: Outage duration estimate
For each open unfrozen outage envelope, the system SHALL estimate remaining and total outage duration by retrieving the most similar resolved or closed past outages filtered by explicit `kind` (`planned` | `unplanned`) and deriving estimates from their actual durations, citing the past outages used.

#### Scenario: Estimate from similar past outages
- **WHEN** an unplanned outage about a fibre cut is opened, and at least 3 resolved past unplanned outages have similarity above the configured threshold
- **THEN** the outage carries a duration estimate with a point value, a range (for example, P25–P75), and the identifiers and similarity scores of the past outages used

#### Scenario: Insufficient history
- **WHEN** fewer than the configured minimum number of similar past outages are found
- **THEN** the estimate is returned with `confidence: low` and `basis: insufficient_history`, and states how many neighbours were found

#### Scenario: Planned outage uses the change window
- **WHEN** a planned outage has a planned operational window (`planned_end`)
- **THEN** the duration estimate reports both the planned window and the retrieval-based estimate of overrun

### Requirement: Time-to-fix estimate
For each unplanned open outage envelope, the system SHALL estimate time-to-fix by retrieving similar past ServiceNow problems and their resolutions matching root cause, affected resource kind, and linked ticket descriptions, returning the candidate resolutions and recorded fix times.

#### Scenario: Resolution retrieved
- **WHEN** an unplanned outage's root cause is a line-card failure on a router, and past problems with line-card resolutions exist
- **THEN** the time-to-fix estimate cites those problems, their resolution summaries and their fix durations

### Requirement: Recompute on lifecycle progress
For unfrozen outages, the system MUST recompute both estimates when any linked ticket changes state or assignment group, when a ticket is newly linked, when referenced engine assessments or projections change scope or root cause, or when pointer version stamps change. Frozen outages MUST NOT recompute estimates. Every recompute MUST be kept in `estimate_history`.

#### Scenario: Linked incident progresses
- **WHEN** a linked incident moves from `New` to `In Progress` with work notes identifying the cause on an unfrozen outage
- **THEN** new estimates are computed using the updated description in the retrieval query
- **AND** previous estimates remain in `estimate_history` with their timestamps

#### Scenario: Frozen outage does not recompute
- **WHEN** an outage is `frozen` and a linked ticket receives a post-closure note
- **THEN** no new estimate is generated and the frozen estimate snapshot remains unchanged

### Requirement: Staleness-aware confidence
Every estimate MUST carry a confidence level (`high`, `medium` or `low`) and the freshness status of its inputs. When the outage's referenced projections or any retrieved neighbour used as current context is `stale` or `misaligned`, the system MUST lower confidence by at least one level and set `inputs_stale: true` with an explanation.

#### Scenario: Stale outage projection lowers confidence
- **WHEN** an estimate that would otherwise be `high` is computed for an unfrozen outage whose freshness status is `stale`
- **THEN** the estimate has a confidence of `medium` or lower, `inputs_stale: true`, and a reason naming the version lag

#### Scenario: Current inputs keep confidence
- **WHEN** an estimate is computed for an outage whose freshness status is `current`
- **THEN** `inputs_stale` is `false`, and confidence is determined only by retrieval quality

### Requirement: Estimate versioning
Each estimate MUST record the inventory version stamp(s) of the outage's referenced projections it was computed from, the time it was computed, and the embedding model identifier. Reading an estimate evaluates freshness against live inventory just like its outage.

#### Scenario: Estimate read after a version advance
- **WHEN** an estimate computed at version 42 is read for an unfrozen outage while live inventory is 43
- **THEN** the estimate's freshness status is `stale`

### Requirement: Long-term memory retrieval for agents
The system SHALL expose an agent-facing retrieval interface returning past outages, problem resolutions, and inventory entities by semantic query with structured filters. Each hit MUST include its freshness block and source identifiers.

#### Scenario: Agent recalls prior resolutions
- **WHEN** an agent queries "how was the last BGP flap on the core ring fixed" with a filter of `kind=problem`
- **THEN** the results are ranked past problems, each with its resolution summary, ServiceNow identifier, and freshness block

### Requirement: Retrieval latency budget
For a prototype-scale corpus (up to 100,000 embedded records), a vector retrieval used for estimation or agent memory MUST complete in under 500 ms at the 95th percentile, measured server-side excluding embedding-generation time.

#### Scenario: Latency benchmark
- **WHEN** the retrieval benchmark runs 200 queries against a corpus of 100,000 records
- **THEN** the p95 server-side retrieval latency is below 500 ms, and the measured p50, p95 and p99 values are reported
