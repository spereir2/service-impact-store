"""Change-stream worker driving failover re-typing, recomputation, correlation, and expiry (D7)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any

from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import OperationFailure

from sis.config import Settings, get_settings
from sis.db import create_mongo_client, ensure_collections_and_indexes, get_database
from sis.graph.edges import retype_failover_edges
from sis.impact.projections import ProjectionService
from sis.models import EntityDocument, ItsmRecordDocument, utc_now
from sis.outages.intake import OutageIntakeService
from sis.outages.lifecycle import propagate_projection_supersession
from sis.rag.embed import Embedder, build_embedder
from sis.rag.estimate import RagEstimator

logger = logging.getLogger(__name__)


class ChangeStreamWorker:
    """Consumes MongoDB change streams with persisted resume tokens and runs TTL expiry."""

    def __init__(
        self,
        client: AsyncMongoClient[dict[str, Any]],
        db: AsyncDatabase[dict[str, Any]],
        settings: Settings,
        embedder: Embedder,
    ) -> None:
        self._client = client
        self._db = db
        self._settings = settings
        self._embedder = embedder
        self._projections = ProjectionService(db, settings)
        self._intake = OutageIntakeService(db, settings, embedder)
        self._estimator = RagEstimator(db, settings, embedder)

    async def load_resume_token(self, stream_name: str) -> dict[str, Any] | None:
        doc = await self._db["stream_offsets"].find_one({"_id": f"resume:{stream_name}"})
        if doc is not None and isinstance(doc.get("resume_token"), dict):
            return dict(doc["resume_token"])
        return None

    async def save_resume_token(self, stream_name: str, token: dict[str, Any]) -> None:
        await self._db["stream_offsets"].replace_one(
            {"_id": f"resume:{stream_name}"},
            {"_id": f"resume:{stream_name}", "resume_token": token, "updated_at": utc_now()},
            upsert=True,
        )

    async def handle_meta_version_advance(self, new_version: int) -> list[str]:
        """Recompute active projections at new_version and update unfrozen outage pointers."""
        superseded = await self._projections.recompute_active_projections(new_version)
        updated_outage_ids = await propagate_projection_supersession(
            self._db,
            self._settings,
            self._embedder,
            superseded,
        )
        for oid in updated_outage_ids:
            await self._estimator.compute_and_store_estimates(oid)
        return updated_outage_ids

    async def handle_entity_change(self, full_doc: dict[str, Any]) -> None:
        """Re-type redundancy-group edges when a standby entity transitions to active."""
        ent = EntityDocument.model_validate(full_doc)
        if ent.state.role == "active":
            await retype_failover_edges(self._client, self._db, self._embedder, ent.id)

    async def handle_itsm_change(self, full_doc: dict[str, Any]) -> None:
        """Correlate ITSM ticket updates into unfrozen outages and recompute estimates."""
        ticket = ItsmRecordDocument.model_validate(full_doc)
        outage = await self._intake.on_itsm_ticket(ticket)
        if outage is not None and outage.freeze_state == "unfrozen":
            await self._estimator.compute_and_store_estimates(outage.id)

    async def _watch_collection(
        self,
        collection_name: str,
        pipeline: list[dict[str, Any]] | None,
        handler: Any,
        stop_event: asyncio.Event,
    ) -> None:
        """Watch a collection with persisted resume tokens and automatic stale-token recovery."""
        while not stop_event.is_set():
            token = await self.load_resume_token(collection_name)
            kwargs: dict[str, Any] = {"full_document": "updateLookup"}
            if token is not None:
                kwargs["resume_after"] = token

            try:
                stream_cm = await self._db[collection_name].watch(pipeline or [], **kwargs)
            except OperationFailure as exc:
                if exc.code in (260, 280, 286) and token is not None:
                    logger.warning(
                        "Clearing invalid resume token for %s (code=%s)",
                        collection_name,
                        exc.code,
                    )
                    await self._db["stream_offsets"].delete_one(
                        {"_id": f"resume:{collection_name}"}
                    )
                    continue
                raise

            async with stream_cm as stream:
                while not stop_event.is_set():
                    change = await stream.try_next()
                    if change is None:
                        await asyncio.sleep(0.1)
                        continue
                    if change.get("operationType") == "invalidate":
                        await self._db["stream_offsets"].delete_one(
                            {"_id": f"resume:{collection_name}"}
                        )
                        break
                    full = change.get("fullDocument")
                    if isinstance(full, dict):
                        await handler(full)
                    if stream.resume_token:
                        await self.save_resume_token(collection_name, dict(stream.resume_token))

    async def watch_meta_stream(self, stop_event: asyncio.Event) -> None:
        async def _on_meta(full: dict[str, Any]) -> None:
            if "version" in full:
                await self.handle_meta_version_advance(int(full["version"]))

        await self._watch_collection(
            "meta",
            [{"$match": {"documentKey._id": "inventory"}}],
            _on_meta,
            stop_event,
        )

    async def watch_entities_stream(self, stop_event: asyncio.Event) -> None:
        await self._watch_collection("entities", None, self.handle_entity_change, stop_event)

    async def watch_itsm_stream(self, stop_event: asyncio.Event) -> None:
        await self._watch_collection("itsm_records", None, self.handle_itsm_change, stop_event)

    async def expiry_sweep_loop(
        self,
        stop_event: asyncio.Event,
        interval_seconds: float = 30.0,
    ) -> None:
        while not stop_event.is_set():
            await self._projections.expire_due_records()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)

    async def run(self, stop_event: asyncio.Event | None = None) -> None:
        stop = stop_event or asyncio.Event()
        logger.info("Starting Service Impact Store change-stream worker")
        await asyncio.gather(
            self.watch_meta_stream(stop),
            self.watch_entities_stream(stop),
            self.watch_itsm_stream(stop),
            self.expiry_sweep_loop(stop),
        )


async def run_worker() -> None:
    settings = get_settings()
    client = create_mongo_client(settings)
    db = get_database(client, settings)
    await ensure_collections_and_indexes(db, settings)
    worker = ChangeStreamWorker(client, db, settings, build_embedder(settings))
    try:
        await worker.run()
    finally:
        await client.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
