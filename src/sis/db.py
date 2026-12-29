"""MongoDB AsyncMongoClient factory and idempotent collection/index setup (D2, D3)."""

from __future__ import annotations

import contextlib
from typing import Any

from pymongo import ASCENDING, DESCENDING, AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import CollectionInvalid, OperationFailure
from pymongo.operations import IndexModel, SearchIndexModel

from sis.config import Settings

ALL_COLLECTIONS: tuple[str, ...] = (
    "meta",
    "ingestion_runs",
    "entities",
    "entity_history",
    "itsm_records",
    "engine_assessments",
    "impact_projections",
    "outages",
    "estimate_history",
    "stream_offsets",
    "webhook_idempotency",
)

VECTOR_INDEX_NAMES: dict[str, str] = {
    "entities": "entities_vector_idx",
    "outages": "outages_vector_idx",
    "itsm_records": "itsm_records_vector_idx",
}


def create_mongo_client(settings: Settings) -> AsyncMongoClient[dict[str, Any]]:
    """Create a PyMongo AsyncMongoClient from Settings."""
    return AsyncMongoClient(settings.mongo_uri, tz_aware=True)


def get_database(
    client: AsyncMongoClient[dict[str, Any]],
    settings: Settings,
) -> AsyncDatabase[dict[str, Any]]:
    """Return the configured MongoDB database."""
    return client[settings.mongo_db]


def _vector_search_models(dims: int) -> dict[str, SearchIndexModel]:
    return {
        "entities": SearchIndexModel(
            definition={
                "fields": [
                    {
                        "type": "vector",
                        "path": "embedding",
                        "numDimensions": dims,
                        "similarity": "cosine",
                    },
                    {"type": "filter", "path": "level"},
                    {"type": "filter", "path": "kind"},
                    {"type": "filter", "path": "site"},
                    {"type": "filter", "path": "sources.system"},
                ]
            },
            name=VECTOR_INDEX_NAMES["entities"],
            type="vectorSearch",
        ),
        "outages": SearchIndexModel(
            definition={
                "fields": [
                    {
                        "type": "vector",
                        "path": "embedding",
                        "numDimensions": dims,
                        "similarity": "cosine",
                    },
                    {"type": "filter", "path": "kind"},
                    {"type": "filter", "path": "lifecycle_state"},
                    {"type": "filter", "path": "freeze_state"},
                ]
            },
            name=VECTOR_INDEX_NAMES["outages"],
            type="vectorSearch",
        ),
        "itsm_records": SearchIndexModel(
            definition={
                "fields": [
                    {
                        "type": "vector",
                        "path": "embedding",
                        "numDimensions": dims,
                        "similarity": "cosine",
                    },
                    {"type": "filter", "path": "record_type"},
                ]
            },
            name=VECTOR_INDEX_NAMES["itsm_records"],
            type="vectorSearch",
        ),
    }


async def ensure_collections_and_indexes(
    db: AsyncDatabase[dict[str, Any]],
    settings: Settings,
) -> None:
    """Idempotently create collections, B-tree/partial/TTL indexes, and vector search indexes."""
    existing = set(await db.list_collection_names())
    for name in ALL_COLLECTIONS:
        if name not in existing:
            with contextlib.suppress(CollectionInvalid):
                await db.create_collection(name)

    await db["entities"].create_indexes(
        [
            IndexModel(
                [("edges.target", ASCENDING), ("edges.type", ASCENDING)],
                name="edges_target_type",
            ),
            IndexModel(
                [("level", ASCENDING), ("kind", ASCENDING)],
                name="level_kind",
            ),
            IndexModel([("site", ASCENDING)], name="site"),
            IndexModel([("customer_id", ASCENDING)], name="customer_id"),
            IndexModel(
                [("sources.system", ASCENDING), ("sources.id", ASCENDING)],
                name="sources_unique",
                unique=True,
                partialFilterExpression={"sources.0": {"$exists": True}},
            ),
        ]
    )

    await db["entity_history"].create_indexes(
        [
            IndexModel(
                [("entity_id", ASCENDING), ("inventory_version", DESCENDING)],
                name="entity_inventory_version",
            ),
            IndexModel(
                [("entity_id", ASCENDING), ("record_version", DESCENDING)],
                name="entity_record_version",
                unique=True,
            ),
        ]
    )

    await db["itsm_records"].create_indexes(
        [
            IndexModel(
                [("record_type", ASCENDING), ("ticket_id", ASCENDING)],
                name="record_type_ticket",
                unique=True,
            ),
            IndexModel([("ci_ids", ASCENDING)], name="ci_ids"),
        ]
    )

    await db["engine_assessments"].create_indexes(
        [
            IndexModel(
                [("engine_id", ASCENDING), ("assessment_id", ASCENDING)],
                name="engine_assessment_unique",
                unique=True,
            ),
            IndexModel(
                [("status", ASCENDING), ("inventory_version", ASCENDING)],
                name="status_version",
            ),
            IndexModel(
                [("expires_at", ASCENDING)],
                name="active_expires_at",
                partialFilterExpression={"status": "active"},
            ),
        ]
    )

    await db["impact_projections"].create_indexes(
        [
            IndexModel(
                [("assessment_ref", ASCENDING), ("inventory_version", DESCENDING)],
                name="assessment_version",
            ),
            IndexModel(
                [("status", ASCENDING), ("inventory_version", ASCENDING)],
                name="status_version",
            ),
            IndexModel(
                [("customer_site_rows.customer_id", ASCENDING)],
                name="customer_id",
            ),
            IndexModel(
                [("customer_site_rows.site", ASCENDING)],
                name="site",
            ),
            IndexModel([("entities.entity_id", ASCENDING)], name="entities_id"),
            IndexModel([("expires_at", ASCENDING)], name="expires_at"),
        ]
    )

    await db["outages"].create_indexes(
        [
            IndexModel(
                [
                    ("kind", ASCENDING),
                    ("lifecycle_state", ASCENDING),
                    ("freeze_state", ASCENDING),
                ],
                name="kind_lifecycle_freeze",
            ),
            IndexModel([("ticket_links.ticket_id", ASCENDING)], name="ticket_links"),
            IndexModel([("linked_outages.outage_id", ASCENDING)], name="linked_outages"),
            IndexModel([("window.started_at", DESCENDING)], name="window_started_at"),
        ]
    )

    await db["estimate_history"].create_indexes(
        [
            IndexModel(
                [("outage_id", ASCENDING), ("computed_at", DESCENDING)],
                name="outage_computed_at",
            )
        ]
    )

    await db["webhook_idempotency"].create_indexes(
        [
            IndexModel(
                [("expires_at", ASCENDING)],
                name="expires_at_ttl",
                expireAfterSeconds=0,
            )
        ]
    )

    # Atlas Vector Search indexes (idempotent: check existing before creating)
    for col_name, search_model in _vector_search_models(settings.embedding_dims).items():
        col = db[col_name]
        existing_search = [idx.get("name") async for idx in await col.list_search_indexes()]
        if search_model.document["name"] not in existing_search:
            try:
                await col.create_search_index(search_model)
            except OperationFailure as exc:
                # Ignore "Index already exists" race (code 68 / IndexAlreadyExists)
                if exc.code != 68:
                    raise
