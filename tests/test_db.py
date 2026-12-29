"""Integration tests for idempotent MongoDB collection and index creation (task 1.5)."""

from __future__ import annotations

import uuid
from typing import Any

from pymongo import AsyncMongoClient

from sis.config import Settings
from sis.db import ALL_COLLECTIONS, VECTOR_INDEX_NAMES, ensure_collections_and_indexes


async def test_ensure_collections_and_indexes_idempotent(mongo_uri: str) -> None:
    db_name = f"sis_idx_{uuid.uuid4().hex[:10]}"
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        mongo_uri=mongo_uri,
        mongo_db=db_name,
        embedder="hash",
    )
    client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(mongo_uri, tz_aware=True)
    db = client[db_name]
    try:
        # Run creation twice to assert idempotency
        await ensure_collections_and_indexes(db, settings)
        await ensure_collections_and_indexes(db, settings)

        collections = set(await db.list_collection_names())
        for expected in ALL_COLLECTIONS:
            assert expected in collections

        entity_indexes = await db["entities"].index_information()
        assert {
            "edges_target_type",
            "level_kind",
            "site",
            "customer_id",
            "sources_unique",
        }.issubset(entity_indexes)

        history_indexes = await db["entity_history"].index_information()
        assert {"entity_inventory_version", "entity_record_version"}.issubset(history_indexes)

        itsm_indexes = await db["itsm_records"].index_information()
        assert {"record_type_ticket", "ci_ids"}.issubset(itsm_indexes)

        assessment_indexes = await db["engine_assessments"].index_information()
        assert {"engine_assessment_unique", "status_version", "active_expires_at"}.issubset(
            assessment_indexes
        )

        projection_indexes = await db["impact_projections"].index_information()
        assert {
            "assessment_version",
            "status_version",
            "customer_id",
            "site",
            "entities_id",
            "expires_at",
        }.issubset(projection_indexes)

        outage_indexes = await db["outages"].index_information()
        assert {
            "kind_lifecycle_freeze",
            "ticket_links",
            "linked_outages",
            "window_started_at",
        }.issubset(outage_indexes)

        for col_name, idx_name in VECTOR_INDEX_NAMES.items():
            search_indexes = [
                idx.get("name") async for idx in await db[col_name].list_search_indexes()
            ]
            assert idx_name in search_indexes
    finally:
        await client.drop_database(db_name)
        await client.close()
