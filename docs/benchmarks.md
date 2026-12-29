# Prototype Benchmarks & Quality Baseline

Measured locally on macOS (Apple Silicon) against `mongodb/mongodb-atlas-local:8.0` via Docker Desktop.

## 1. Zone 2 Recompute Latency (Task 4.7)

3 active multi-engine SIA assessments (`engine-optical`, `engine-ip`, `engine-transport`) recomputed across 10 sequential Zone 1 inventory advances on the `NexFibre UK` fixture graph:

| Metric | Measured |
|---|---|
| **p50 recompute latency** | **56.80 ms** |
| **p95 recompute latency** | **65.43 ms** |

## 2. MongoDB Atlas Vector Search Retrieval Latency at 100,000 Records (Task 7.7)

Corpus: `100,000` embedded documents (`50,000` entities, `25,000` outages, `25,000` problems) using `HashEmbedder` at `1024` dimensions (`cosine`), `numCandidates=150`, `limit=10`. Executed `200` mixed queries (filtered and unfiltered across all three collections), measuring server-side `$vectorSearch` latency excluding embedding-generation time (`tests/bench/retrieval_bench.py`):

| Percentile | Measured | Budget | Result |
|---|---|---|---|
| **p50** | **10.03 ms** | — | — |
| **p95** | **72.18 ms** | < 500 ms | **PASS** |
| **p99** | **124.87 ms** | — | — |

## 3. RAG Estimation Quality Baseline (Task 7.8)

Evaluated on a held-out 20% sample (`n = 44` unplanned outages) against the 220-outage / 220-problem synthetic historical corpus (`tests/fixtures/history_seed.py`):

| Estimator | Median Absolute Error (MAE) |
|---|---|
| **Outage duration (`estimate_duration`)** | **600.0 s** (10.0 min) |
| **Time-to-fix (`estimate_time_to_fix`)** | **570.0 s** (9.5 min) |

*Note: Seeded corpus is synthetic; real-world accuracy requires calibration on historical operational tickets and outages.*
