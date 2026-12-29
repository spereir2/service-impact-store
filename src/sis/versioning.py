"""Zone 1 inventory versioning and atomic transactional run commits (design D4)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from pymongo import AsyncMongoClient, ReturnDocument
from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import OperationFailure, PyMongoError

from sis.models import (
    EntityDocument,
    EntityHistoryDocument,
    IngestionError,
    IngestionRunDocument,
    ItsmRecordDocument,
    utc_now,
)

INVENTORY_META_ID = "inventory"


@dataclass(frozen=True)
class CommitResult:
    """Outcome of a Zone 1 commit_run execution."""

    run_id: str
    inventory_version: int
    version_advanced: bool
    entities_written: int
    itsm_written: int
    status: str


async def get_live_inventory_version(
    db: AsyncDatabase[dict[str, Any]],
    session: AsyncClientSession | None = None,
) -> int:
    """Read the live Zone 1 inventory version directly from meta (uncached)."""
    doc = await db["meta"].find_one({"_id": INVENTORY_META_ID}, session=session)
    if doc is None:
        return 0
    return int(doc.get("version", 0))


async def ensure_inventory_counter(db: AsyncDatabase[dict[str, Any]]) -> int:
    """Ensure the singleton meta.inventory document exists without advancing it."""
    doc = await db["meta"].find_one_and_update(
        {"_id": INVENTORY_META_ID},
        {"$setOnInsert": {"version": 0, "updated_at": utc_now()}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    assert doc is not None
    return int(doc["version"])


async def commit_run(
    client: AsyncMongoClient[dict[str, Any]],
    db: AsyncDatabase[dict[str, Any]],
    *,
    source: str,
    mode: str = "poll",
    entity_upserts: list[EntityDocument] | None = None,
    itsm_upserts: list[ItsmRecordDocument] | None = None,
    errors: list[IngestionError] | None = None,
    objects_processed: int | None = None,
    high_water_mark: Any = None,
    run_id: str | None = None,
    on_before_commit: Callable[[AsyncClientSession, int], Awaitable[None]] | None = None,
    max_retries: int = 8,
) -> CommitResult:
    """Commit staged Zone 1 changes in a single multi-document transaction.

    - If there are no entity or ITSM changes, skips the version-advancing transaction
      so the global inventory version remains unchanged.
    - When changes exist, increments meta.inventory.version inside the transaction,
      archives prior entity records into entity_history, stamps all changed records
      with the new inventory_version, and closes the ingestion_runs record.
    - Retries TransientTransactionError / WriteConflict automatically so concurrent
      runs receive distinct monotonically increasing versions.
    """
    entities = entity_upserts or []
    itsm_records = itsm_upserts or []
    run_errors = errors or []
    rid = run_id or f"run:{source}:{uuid.uuid4().hex[:12]}"
    started_at = utc_now()
    processed = (
        objects_processed
        if objects_processed is not None
        else len(entities) + len(itsm_records) + len(run_errors)
    )
    final_status: Literal["succeeded", "partial"] = "partial" if run_errors else "succeeded"

    await ensure_inventory_counter(db)

    if not entities and not itsm_records:
        current_version = await get_live_inventory_version(db)
        run_doc = IngestionRunDocument(
            _id=rid,
            source=source,
            mode="webhook" if mode == "webhook" else "poll",
            status=final_status,
            started_at=started_at,
            completed_at=utc_now(),
            high_water_mark=high_water_mark,
            inventory_version=current_version,
            objects_processed=processed,
            objects_changed=0,
            errors=run_errors,
        )
        await db["ingestion_runs"].replace_one(
            {"_id": rid},
            run_doc.model_dump(by_alias=True),
            upsert=True,
        )
        return CommitResult(
            run_id=rid,
            inventory_version=current_version,
            version_advanced=False,
            entities_written=0,
            itsm_written=0,
            status=final_status,
        )

    attempt = 0
    while True:
        attempt += 1
        try:
            async with (
                client.start_session() as session,
                await session.start_transaction(),
            ):
                now = utc_now()
                meta_doc = await db["meta"].find_one_and_update(
                    {"_id": INVENTORY_META_ID},
                    {"$inc": {"version": 1}, "$set": {"updated_at": now}},
                    upsert=True,
                    return_document=ReturnDocument.AFTER,
                    session=session,
                )
                assert meta_doc is not None
                new_version = int(meta_doc["version"])

                for entity in entities:
                    existing = await db["entities"].find_one(
                        {"_id": entity.id},
                        session=session,
                    )
                    if existing is not None:
                        prev_rec_ver = int(existing.get("record_version", 1))
                        prev_inv_ver = int(existing.get("inventory_version", 0))
                        history_doc = EntityHistoryDocument(
                            _id=f"hist:{entity.id}:v{prev_rec_ver}",
                            entity_id=entity.id,
                            record_version=prev_rec_ver,
                            inventory_version=prev_inv_ver,
                            recorded_at=now,
                            document=existing,
                        )
                        await db["entity_history"].replace_one(
                            {"_id": history_doc.id},
                            history_doc.model_dump(by_alias=True),
                            upsert=True,
                            session=session,
                        )
                        next_rec_ver = prev_rec_ver + 1
                    else:
                        next_rec_ver = 1

                    stamped_entity = entity.model_copy(
                        update={
                            "record_version": next_rec_ver,
                            "inventory_version": new_version,
                        }
                    )
                    await db["entities"].replace_one(
                        {"_id": stamped_entity.id},
                        stamped_entity.model_dump(by_alias=True),
                        upsert=True,
                        session=session,
                    )

                for ticket in itsm_records:
                    stamped_ticket = ticket.model_copy(
                        update={"inventory_version": new_version, "updated_at": now}
                    )
                    await db["itsm_records"].replace_one(
                        {"_id": stamped_ticket.id},
                        stamped_ticket.model_dump(by_alias=True),
                        upsert=True,
                        session=session,
                    )

                run_doc = IngestionRunDocument(
                    _id=rid,
                    source=source,
                    mode="webhook" if mode == "webhook" else "poll",
                    status=final_status,
                    started_at=started_at,
                    completed_at=now,
                    high_water_mark=high_water_mark,
                    inventory_version=new_version,
                    objects_processed=processed,
                    objects_changed=len(entities) + len(itsm_records),
                    errors=run_errors,
                )
                await db["ingestion_runs"].replace_one(
                    {"_id": rid},
                    run_doc.model_dump(by_alias=True),
                    upsert=True,
                    session=session,
                )

                if on_before_commit is not None:
                    await on_before_commit(session, new_version)

            return CommitResult(
                run_id=rid,
                inventory_version=new_version,
                version_advanced=True,
                entities_written=len(entities),
                itsm_written=len(itsm_records),
                status=final_status,
            )
        except PyMongoError as exc:
            is_transient = exc.has_error_label("TransientTransactionError") or (
                isinstance(exc, OperationFailure) and exc.code == 112
            )
            if is_transient and attempt < max_retries:
                await asyncio.sleep(0.05 * attempt)
                continue
            raise
