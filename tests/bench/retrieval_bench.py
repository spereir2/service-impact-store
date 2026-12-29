"""MongoDB Atlas Vector Search retrieval latency benchmark at 100,000 records (task 7.7).

Seeds 100,000 embedded documents (50k entities, 25k outages, 25k problems) at 1024 dims
using HashEmbedder, waits for vector indexes to become READY, executes 200 mixed server-side
$vectorSearch queries (excluding embedding-generation time), asserts p95 < 500 ms, and
prints p50, p95, and p99 latencies.
"""

from __future__ import annotations

import asyncio
import os
import statistics
import time
from typing import Any

from pymongo import AsyncMongoClient

from sis.config import Settings
from sis.db import VECTOR_INDEX_NAMES, ensure_collections_and_indexes
from sis.rag.embed import HashEmbedder


async def _wait_search_indexes_ready(db: Any, timeout_s: float = 180.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        all_ready = True
        for col_name, idx_name in VECTOR_INDEX_NAMES.items():
            idxs = [i async for i in await db[col_name].list_search_indexes(name=idx_name)]
            if not idxs or idxs[0].get("status") != "READY" or not idxs[0].get("queryable", False):
                all_ready = False
                break
        if all_ready:
            return
        await asyncio.sleep(2.0)
    raise TimeoutError("Vector search indexes did not become READY in time")


async def run_benchmark(
    mongo_uri: str,
    *,
    total_records: int = 100_000,
    num_queries: int = 200,
) -> dict[str, float]:
    db_name = "sis_bench_100k"
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        mongo_uri=mongo_uri,
        mongo_db=db_name,
        embedder="hash",
        embedding_dims=1024,
    )
    embedder = HashEmbedder(dims=1024)
    client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(mongo_uri, tz_aware=True)
    db = client[db_name]

    try:
        await client.drop_database(db_name)
        await ensure_collections_and_indexes(db, settings)

        # Pre-compute 64 distinct deterministic template vectors so seeding 100k docs is fast
        templates = [
            f"telecom fibre cut enterprise vpn core router site MAN{i % 5} cluster {i}"
            for i in range(64)
        ]
        template_vecs = embedder.embed(templates)

        n_entities = total_records // 2
        n_outages = total_records // 4
        n_problems = total_records - n_entities - n_outages
        batch_size = 2000

        levels = ("resource", "network_service", "customer_service", "customer_topology")
        sites = ("MAN1", "LON1", "BHM1", "LDS1", "EDI1")

        # Insert entities
        for start in range(0, n_entities, batch_size):
            end = min(start + batch_size, n_entities)
            docs = [
                {
                    "_id": f"bench:ent:{i}",
                    "level": levels[i % 4],
                    "kind": "device" if i % 4 == 0 else "service",
                    "name": f"bench-entity-{i}",
                    "site": sites[i % 5],
                    "sources": [{"system": "netbox", "type": "dcim.device", "id": f"b-{i}"}],
                    "embedding": template_vecs[i % 64],
                }
                for i in range(start, end)
            ]
            await db["entities"].insert_many(docs, ordered=False)

        # Insert outages
        for start in range(0, n_outages, batch_size):
            end = min(start + batch_size, n_outages)
            docs = [
                {
                    "_id": f"bench:out:{i}",
                    "kind": "planned" if i % 3 == 0 else "unplanned",
                    "lifecycle_state": "resolved",
                    "freeze_state": "frozen",
                    "embedding": template_vecs[i % 64],
                }
                for i in range(start, end)
            ]
            await db["outages"].insert_many(docs, ordered=False)

        # Insert problems
        for start in range(0, n_problems, batch_size):
            end = min(start + batch_size, n_problems)
            docs = [
                {
                    "_id": f"bench:prb:{i}",
                    "record_type": "problem",
                    "ticket_id": f"PRB-B-{i}",
                    "embedding": template_vecs[i % 64],
                }
                for i in range(start, end)
            ]
            await db["itsm_records"].insert_many(docs, ordered=False)

        await _wait_search_indexes_ready(db)

        # Wait until mongot has indexed documents across all 3 collections
        for _ in range(60):
            c_ent = len(
                [
                    d
                    async for d in await db["entities"].aggregate(
                        [
                            {
                                "$vectorSearch": {
                                    "index": VECTOR_INDEX_NAMES["entities"],
                                    "path": "embedding",
                                    "queryVector": template_vecs[0],
                                    "numCandidates": 100,
                                    "limit": 5,
                                }
                            }
                        ]
                    )
                ]
            )
            c_out = len(
                [
                    d
                    async for d in await db["outages"].aggregate(
                        [
                            {
                                "$vectorSearch": {
                                    "index": VECTOR_INDEX_NAMES["outages"],
                                    "path": "embedding",
                                    "queryVector": template_vecs[0],
                                    "numCandidates": 100,
                                    "limit": 5,
                                }
                            }
                        ]
                    )
                ]
            )
            c_prb = len(
                [
                    d
                    async for d in await db["itsm_records"].aggregate(
                        [
                            {
                                "$vectorSearch": {
                                    "index": VECTOR_INDEX_NAMES["itsm_records"],
                                    "path": "embedding",
                                    "queryVector": template_vecs[0],
                                    "numCandidates": 100,
                                    "limit": 5,
                                }
                            }
                        ]
                    )
                ]
            )
            if c_ent == 5 and c_out == 5 and c_prb == 5:
                break
            await asyncio.sleep(1.0)

        # Pre-generate 200 query vectors (excluded from measured retrieval latency per spec)
        query_vecs = [template_vecs[i % 64] for i in range(num_queries)]
        latencies_ms: list[float] = []

        for i, qvec in enumerate(query_vecs):
            mode = i % 6
            if mode == 0:
                col, idx, filt = "entities", VECTOR_INDEX_NAMES["entities"], None
            elif mode == 1:
                col, idx, filt = (
                    "entities",
                    VECTOR_INDEX_NAMES["entities"],
                    {"level": "customer_service", "site": "MAN1"},
                )
            elif mode == 2:
                col, idx, filt = "outages", VECTOR_INDEX_NAMES["outages"], None
            elif mode == 3:
                col, idx, filt = (
                    "outages",
                    VECTOR_INDEX_NAMES["outages"],
                    {"kind": "unplanned", "lifecycle_state": "resolved"},
                )
            elif mode == 4:
                col, idx, filt = "itsm_records", VECTOR_INDEX_NAMES["itsm_records"], None
            else:
                col, idx, filt = (
                    "itsm_records",
                    VECTOR_INDEX_NAMES["itsm_records"],
                    {"record_type": "problem"},
                )

            vs_stage: dict[str, Any] = {
                "index": idx,
                "path": "embedding",
                "queryVector": qvec,
                "numCandidates": 150,
                "limit": 10,
            }
            if filt:
                vs_stage["filter"] = filt

            t0 = time.perf_counter()
            cursor = await db[col].aggregate(
                [{"$vectorSearch": vs_stage}, {"$project": {"_id": 1}}]
            )
            hits = [doc async for doc in cursor]
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            assert len(hits) > 0, f"Query {i} ({col}) returned 0 hits"
            latencies_ms.append(elapsed_ms)

        latencies_ms.sort()
        p50 = round(statistics.median(latencies_ms), 2)
        p95 = round(latencies_ms[int(0.95 * len(latencies_ms)) - 1], 2)
        p99 = round(latencies_ms[int(0.99 * len(latencies_ms)) - 1], 2)
        assert p95 < 500.0, f"p95 latency {p95} ms exceeded 500 ms budget"
        return {"p50_ms": p50, "p95_ms": p95, "p99_ms": p99, "records": float(total_records)}
    finally:
        await client.drop_database(db_name)
        await client.close()


def main() -> None:
    uri = os.environ.get("SIS_MONGO_URI", "mongodb://localhost:27017/?directConnection=true")
    result = asyncio.run(run_benchmark(uri))
    print(
        f"BENCHMARK_100K p50={result['p50_ms']}ms p95={result['p95_ms']}ms p99={result['p99_ms']}ms"
    )


if __name__ == "__main__":
    main()
