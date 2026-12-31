# Prometheus metrics

Prometheus scrapes a text exposition format. SIS builds that text on demand in `src/sis/freshness/metrics.py` and serves it at `GET /metrics`. The JSON sibling is `GET /freshness`.

## Computing the JSON metrics

```50:53:src/sis/freshness/metrics.py
async def compute_freshness_metrics(db: AsyncDatabase[dict[str, Any]]) -> dict[str, Any]:
    """Compute per-zone and per-tier freshness metrics directly from MongoDB."""
    now = utc_now()
    live_version = await get_live_inventory_version(db)
```

The function walks active assessments, active projections, and open unfrozen outages, calling the same freshness assessors as the API. It also aggregates the latest successful ingestion run per source. `_summarise_tier` counts `current` / `stale` / `misaligned`, and computes max lag, mean lag, and the age of the oldest non-current item.

## Rendering Prometheus text

```130:138:src/sis/freshness/metrics.py
def render_prometheus_metrics(metrics: dict[str, Any]) -> str:
    """Render per-zone/tier freshness metrics in Prometheus text exposition format."""
    registry = CollectorRegistry()

    g_live = Gauge(
        "sis_inventory_live_version",
        "Current Zone 1 global inventory version",
        registry=registry,
    )
```

A dedicated `CollectorRegistry` is created per scrape. That avoids global process state and keeps tests isolated.

Gauges with labels:

```139:144:src/sis/freshness/metrics.py
    g_stale = Gauge(
        "sis_stale_items",
        "Count of open items with freshness status stale",
        ["zone", "tier"],
        registry=registry,
    )
```

`["zone", "tier"]` means each sample is identified by those labels, for example `zone="zone2", tier="assessments"`.

```177:181:src/sis/freshness/metrics.py
    for zone, tier, data in tiers:
        g_stale.labels(zone=zone, tier=tier).set(float(data["counts"]["stale"]))
        g_misaligned.labels(zone=zone, tier=tier).set(float(data["counts"]["misaligned"]))
        g_max_lag.labels(zone=zone, tier=tier).set(float(data["max_version_lag"]))
        g_mean_lag.labels(zone=zone, tier=tier).set(float(data["mean_version_lag"]))
```

`.labels(...).set(...)` writes the current value. `generate_latest(registry)` produces the text format, which the API returns as `text/plain`.

`/metrics` is intentionally unauthenticated in this prototype so a scraper can reach it. `/freshness` uses the API-key dependency, so a JSON metrics call needs `X-API-Key`.

## Try this

Set `SIS_API_KEY` and both webhook HMAC secrets, start Compose, then `curl -s http://localhost:8000/metrics`. Match each metric name in the output to a `Gauge(...)` call in `render_prometheus_metrics`. To read the JSON sibling, add the header: `curl -s -H "X-API-Key: $SIS_API_KEY" http://localhost:8000/freshness`.

Hints: [../exercises.md](../exercises.md#03-advanced09-prometheus-metrics).

## Further reading

- [Prometheus Python client](https://prometheus.github.io/client_python/)
- [Exposition formats](https://prometheus.io/docs/instrumenting/exposition_formats/)
- Existing notes: [../freshness.md](../../freshness.md)
- Next: [Packaging and tooling](10-packaging-and-tooling.md)
