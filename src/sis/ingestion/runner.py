"""Zone 1 ingestion runner: poll -> normalise -> reconcile -> diff -> commit_run (2.7, 2.9)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from sis.config import Settings
from sis.ingestion.adapters.base import SourceAdapter, SourceObject
from sis.ingestion.normalise import Normaliser
from sis.ingestion.reconcile import Reconciler
from sis.models import (
    Alarm,
    EntityDocument,
    IngestionError,
    ItsmRecordDocument,
    RuntimeRole,
    utc_now,
)
from sis.rag.embed import (
    Embedder,
    ensure_embedding,
    render_entity_summary,
    render_itsm_summary,
)
from sis.versioning import CommitResult, commit_run


def _entity_material_fingerprint(ent: EntityDocument) -> dict[str, Any]:
    """Compare material entity fields (excluding version stamps & timestamps)."""
    return {
        "level": ent.level,
        "kind": ent.kind,
        "name": ent.name,
        "site": ent.site,
        "customer_id": ent.customer_id,
        "service_type_id": ent.service_type_id,
        "single_source": ent.single_source,
        "sources": [s.model_dump() for s in ent.sources],
        "attrs": ent.attrs,
        "edges": [e.model_dump() for e in ent.edges],
        "oper_status": ent.state.oper_status,
        "role": ent.state.role,
        "alarms": [a.model_dump(mode="json") for a in ent.state.alarms],
    }


def _itsm_material_fingerprint(rec: ItsmRecordDocument) -> dict[str, Any]:
    return {
        "record_type": rec.record_type,
        "ticket_id": rec.ticket_id,
        "state": rec.state,
        "short_description": rec.short_description,
        "description": rec.description,
        "assignment_group": rec.assignment_group,
        "cause_code": rec.cause_code,
        "change_type": rec.change_type,
        "justification": rec.justification,
        "planned_start": rec.planned_start.isoformat() if rec.planned_start else None,
        "planned_end": rec.planned_end.isoformat() if rec.planned_end else None,
        "resolved_at": rec.resolved_at.isoformat() if rec.resolved_at else None,
        "resolution": rec.resolution,
        "fix_duration_s": rec.fix_duration_s,
        "work_notes": rec.work_notes,
        "ci_ids": sorted(rec.ci_ids),
    }


class IngestionRunner:
    """Orchestrates read-only ingestion runs and run-time state updates into Zone 1."""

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
        self._normaliser = Normaliser(settings)
        self._reconciler = Reconciler(settings)

    async def get_high_water_mark(self, source: str) -> datetime | None:
        doc = await self._db["stream_offsets"].find_one({"_id": f"hwm:{source}"})
        if doc is not None:
            hwm = doc.get("high_water_mark")
            if isinstance(hwm, datetime):
                return hwm
        return None

    async def set_high_water_mark(self, source: str, ts: datetime) -> None:
        await self._db["stream_offsets"].replace_one(
            {"_id": f"hwm:{source}"},
            {"_id": f"hwm:{source}", "high_water_mark": ts, "updated_at": utc_now()},
            upsert=True,
        )

    async def run_poll(
        self,
        adapters: list[SourceAdapter],
        *,
        use_hwm: bool = True,
    ) -> CommitResult:
        """Poll one or more adapters, normalise, reconcile, diff, embed, and commit."""
        all_objects: list[SourceObject] = []
        errors: list[IngestionError] = []
        max_ts_by_source: dict[str, datetime] = {}

        for adapter in adapters:
            since = await self.get_high_water_mark(adapter.system) if use_hwm else None
            try:
                polled = await adapter.poll(since=since)
                all_objects.extend(polled)
                timestamps = [o.updated_at for o in polled if o.updated_at is not None]
                if timestamps:
                    max_ts_by_source[adapter.system] = max(timestamps)
            except Exception as exc:
                errors.append(
                    IngestionError(
                        object_id=adapter.system,
                        object_type="adapter.poll",
                        error=str(exc),
                    )
                )

        source_label = "+".join(a.system for a in adapters) if adapters else "empty"
        result = await self.ingest_source_objects(
            source=source_label,
            objects=all_objects,
            mode="poll",
            extra_errors=errors,
            high_water_mark=max(max_ts_by_source.values()) if max_ts_by_source else None,
        )
        for src, ts in max_ts_by_source.items():
            await self.set_high_water_mark(src, ts)
        return result

    async def ingest_source_objects(
        self,
        *,
        source: str,
        objects: list[SourceObject],
        mode: str = "webhook",
        extra_errors: list[IngestionError] | None = None,
        high_water_mark: datetime | None = None,
    ) -> CommitResult:
        """Normalise, reconcile, diff against Zone 1, embed, and commit staged changes."""
        batch = self._normaliser.normalise(objects)
        all_errors = [*(extra_errors or []), *batch.errors]
        reconciled = self._reconciler.reconcile(batch.entities, batch.itsm_records)

        is_partial_batch = mode == "webhook" or (high_water_mark is not None and len(objects) < 20)

        # Load existing entities for diffing & cross-run source merging
        existing_entities: dict[str, EntityDocument] = {}
        if reconciled.entities:
            cursor = self._db["entities"].find(
                {"_id": {"$in": [e.id for e in reconciled.entities]}}
            )
            async for doc in cursor:
                ent = EntityDocument.model_validate(doc)
                existing_entities[ent.id] = ent

        changed_entities: list[EntityDocument] = []
        for candidate in reconciled.entities:
            existing = existing_entities.get(candidate.id)
            if existing is not None:
                merged = candidate
                if is_partial_batch and not candidate.edges and existing.edges:
                    merged = merged.model_copy(update={"edges": existing.edges})
                if is_partial_batch and len(existing.sources) > len(merged.sources):
                    merged = merged.model_copy(
                        update={
                            "sources": existing.sources,
                            "single_source": existing.single_source,
                        }
                    )
                if _entity_material_fingerprint(merged) == _entity_material_fingerprint(existing):
                    continue
                summary = render_entity_summary(merged)
                s_hash, vec, model_id, _ = ensure_embedding(
                    summary,
                    existing.summary_hash,
                    existing.embedding,
                    existing.embedding_model,
                    self._embedder,
                )
                changed_entities.append(
                    merged.model_copy(
                        update={
                            "summary": summary,
                            "summary_hash": s_hash,
                            "embedding": vec,
                            "embedding_model": model_id,
                            "embedding_pending": False,
                        }
                    )
                )
            else:
                summary = render_entity_summary(candidate)
                s_hash, vec, model_id, _ = ensure_embedding(summary, "", None, None, self._embedder)
                changed_entities.append(
                    candidate.model_copy(
                        update={
                            "summary": summary,
                            "summary_hash": s_hash,
                            "embedding": vec,
                            "embedding_model": model_id,
                            "embedding_pending": False,
                        }
                    )
                )

        unresolved_ci_refs = {
            cid for t in reconciled.itsm_records for cid in t.ci_ids if not cid.startswith("ent:")
        }
        db_source_remap: dict[str, str] = {}
        if unresolved_ci_refs:
            async for doc in self._db["entities"].find(
                {
                    "sources": {
                        "$elemMatch": {
                            "system": "servicenow",
                            "id": {"$in": list(unresolved_ci_refs)},
                        }
                    }
                },
                projection={"_id": 1, "sources": 1},
            ):
                for src in doc.get("sources", []):
                    if src.get("system") == "servicenow":
                        db_source_remap[str(src["id"])] = str(doc["_id"])

        existing_itsm: dict[str, ItsmRecordDocument] = {}
        if reconciled.itsm_records:
            cursor = self._db["itsm_records"].find(
                {"_id": {"$in": [t.id for t in reconciled.itsm_records]}}
            )
            async for doc in cursor:
                rec = ItsmRecordDocument.model_validate(doc)
                existing_itsm[rec.id] = rec

        changed_itsm: list[ItsmRecordDocument] = []
        for ticket in reconciled.itsm_records:
            if db_source_remap:
                resolved_cis = list(dict.fromkeys(db_source_remap.get(c, c) for c in ticket.ci_ids))
                ticket = ticket.model_copy(update={"ci_ids": resolved_cis})
            existing_t = existing_itsm.get(ticket.id)
            if existing_t is not None and (
                _itsm_material_fingerprint(ticket) == _itsm_material_fingerprint(existing_t)
            ):
                continue
            summary = render_itsm_summary(ticket)
            s_hash, vec, model_id, _ = ensure_embedding(
                summary,
                existing_t.summary_hash if existing_t else "",
                existing_t.embedding if existing_t else None,
                existing_t.embedding_model if existing_t else None,
                self._embedder,
            )
            changed_itsm.append(
                ticket.model_copy(
                    update={
                        "summary": summary,
                        "summary_hash": s_hash,
                        "embedding": vec,
                        "embedding_model": model_id,
                    }
                )
            )

        return await commit_run(
            self._client,
            self._db,
            source=source,
            mode=mode,
            entity_upserts=changed_entities,
            itsm_upserts=changed_itsm,
            errors=all_errors,
            objects_processed=len(objects) + len(extra_errors or []),
            high_water_mark=high_water_mark,
        )

    async def apply_runtime_state(
        self,
        entity_id: str,
        *,
        oper_status: str | None = None,
        role: RuntimeRole | None = None,
        alarms: list[Alarm] | None = None,
        append_alarm: Alarm | None = None,
        source: str = "runtime_state",
    ) -> CommitResult:
        """Apply volatile run-time state updates without modifying the entity's edge skeleton."""
        doc = await self._db["entities"].find_one({"_id": entity_id})
        if doc is None:
            raise KeyError(f"Entity not found: {entity_id}")
        entity = EntityDocument.model_validate(doc)

        new_alarms = list(entity.state.alarms)
        if alarms is not None:
            new_alarms = list(alarms)
        if append_alarm is not None:
            new_alarms = [a for a in new_alarms if a.alarm_id != append_alarm.alarm_id]
            new_alarms.append(append_alarm)

        new_state = entity.state.model_copy(
            update={
                "oper_status": oper_status if oper_status is not None else entity.state.oper_status,
                "role": role if role is not None else entity.state.role,
                "alarms": new_alarms,
                "updated_at": utc_now(),
            }
        )
        updated_entity = entity.model_copy(update={"state": new_state})
        return await commit_run(
            self._client,
            self._db,
            source=source,
            mode="webhook",
            entity_upserts=[updated_entity],
            objects_processed=1,
        )
