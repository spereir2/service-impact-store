# Spec Delta

## Purpose

Estimates how long an outage will last, and how long it will take to fix, by retrieving similar past outages and past problem resolutions from MongoDB vector search. Estimates are recomputed as the incident or change progresses, and their confidence is adjusted when inputs are stale.

## ADDED Requirements

### Requirement: Outage duration estimate
For each open outage event, the system SHALL estimate the remaining and total outage duration. It retrieves the most similar resolved past outage events by vector similarity, filtered by event type, and derives the estimate from their actual durations. The estimate MUST cite the past events that were used.

#### Scenario: Estimate from similar past outages
- **WHEN** an unplanned event about a fibre cut is opened, and at least 3 resolved past events have similarity above the configured threshold
- **THEN** the event carries a duration estimate with a point value, a range (for example, P25–P75), and the identifiers and similarity scores of the past events used

#### Scenario: Insufficient history
- **WHEN** fewer than the configured minimum number of similar past events are found
- **THEN** the estimate is returned with `confidence: low` and `basis: insufficient_history`, and states how many neighbours were found

#### Scenario: Planned outage uses the change window
- **WHEN** a planned event has a change request with a planned end time
- **THEN** the duration estimate reports both the planned window and the retrieval-based estimate of overrun

### Requirement: Time-to-fix estimate
For each unplanned outage event, the system SHALL estimate the time-to-fix. It retrieves similar past ServiceNow problems and their resolutions, matching on the root cause, the affected resource kind and the incident description, and returns the candidate resolutions it used with their recorded fix times.

#### Scenario: Resolution retrieved
- **WHEN** an event's root cause is a line-card failure on a router, and past problems with line-card resolutions exist
- **THEN** the time-to-fix estimate cites those problems, their resolution summaries and their fix durations

### Requirement: Recompute on lifecycle progress
The system MUST recompute both estimates when the linked incident or change changes state or assignment group, when a new SIA result changes the event's affected set or root cause, and when the event's version stamp changes. Each recompute MUST be kept in the event's estimate history.

#### Scenario: Incident progresses
- **WHEN** the linked incident moves from `New` to `In Progress`, with work notes identifying the cause
- **THEN** new estimates are computed, using the updated description in the retrieval query
- **AND** the previous estimates remain in the estimate history with their timestamps

### Requirement: Staleness-aware confidence
Every estimate MUST carry a confidence level (`high`, `medium` or `low`) and the freshness status of its inputs. When the event, or any retrieved neighbour that is used as current context, is `stale` or `misaligned`, the system MUST lower the confidence by at least one level and set `inputs_stale: true`, with an explanation.

#### Scenario: Stale event lowers confidence
- **WHEN** an estimate that would otherwise be `high` is computed for an event whose freshness status is `stale`
- **THEN** the estimate has a confidence of `medium` or lower, `inputs_stale: true`, and a reason that names the version lag

#### Scenario: Current inputs keep confidence
- **WHEN** an estimate is computed for an event whose freshness status is `current`
- **THEN** `inputs_stale` is `false`, and the confidence is determined only by the quality of retrieval

### Requirement: Estimate versioning
Each estimate MUST record the inventory version of the event it was computed for, the time it was computed, and the identifier of the embedding model. When an estimate is read, its freshness is evaluated in the same way as the freshness of its event.

#### Scenario: Estimate read after a version advance
- **WHEN** an estimate computed at version 42 is read while the live version is 43
- **THEN** the estimate's freshness status is `stale`

### Requirement: Long-term memory retrieval for agents
The system SHALL expose an agent-facing retrieval interface. The interface returns past outages, problem resolutions and entity records by semantic query with structured filters. Each hit includes its freshness block and its source identifiers.

#### Scenario: Agent recalls prior resolutions
- **WHEN** an agent queries "how was the last BGP flap on the core ring fixed" with a filter of `kind=problem`
- **THEN** the results are ranked past problems, each with its resolution summary, its ServiceNow identifier and its freshness block

### Requirement: Retrieval latency budget
For a prototype-scale corpus (up to 100,000 embedded records), a vector retrieval used for estimation or agent memory MUST complete in under 500 ms at the 95th percentile, measured server-side and excluding the time spent generating the embedding.

#### Scenario: Latency benchmark
- **WHEN** the retrieval benchmark runs 200 queries against a corpus of 100,000 records
- **THEN** the p95 server-side retrieval latency is below 500 ms, and the measured p50, p95 and p99 values are reported
