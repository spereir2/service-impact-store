"""Point-in-time graph snapshot reads via entity_history substitution (task 3.2, D5)."""

from __future__ import annotations

from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from sis.models import EntityDocument


async def get_entity_at_version(
    db: AsyncDatabase[dict[str, Any]],
    entity_id: str,
    at_version: int,
) -> EntityDocument | None:
    """Return the version of entity_id that was current at inventory version `at_version`."""
    current = await db["entities"].find_one({"_id": entity_id})
    if current is not None and int(current.get("inventory_version", 0)) <= at_version:
        return EntityDocument.model_validate(current)

    hist = await db["entity_history"].find_one(
        {"entity_id": entity_id, "inventory_version": {"$lte": at_version}},
        sort=[("inventory_version", -1), ("record_version", -1)],
    )
    if hist is not None and isinstance(hist.get("document"), dict):
        return EntityDocument.model_validate(hist["document"])
    return None


async def get_entities_at_version(
    db: AsyncDatabase[dict[str, Any]],
    entity_ids: list[str],
    at_version: int,
) -> dict[str, EntityDocument]:
    """Batch-read multiple entities at inventory version `at_version`."""
    if not entity_ids:
        return {}
    unique_ids = list(dict.fromkeys(entity_ids))
    result: dict[str, EntityDocument] = {}
    need_history: list[str] = []

    async for doc in db["entities"].find({"_id": {"$in": unique_ids}}):
        ent_id = str(doc["_id"])
        if int(doc.get("inventory_version", 0)) <= at_version:
            result[ent_id] = EntityDocument.model_validate(doc)
        else:
            need_history.append(ent_id)

    for missing_id in unique_ids:
        if missing_id not in result and missing_id not in need_history:
            need_history.append(missing_id)

    for ent_id in need_history:
        hist = await db["entity_history"].find_one(
            {"entity_id": ent_id, "inventory_version": {"$lte": at_version}},
            sort=[("inventory_version", -1), ("record_version", -1)],
        )
        if hist is not None and isinstance(hist.get("document"), dict):
            result[ent_id] = EntityDocument.model_validate(hist["document"])

    return result
