"""Zone 2 Tier B derived projection persistence, recomputation, clearance, and expiry (4.6)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from sis.config import Settings
from sis.impact.propagate import propagate_projection
from sis.models import EngineAssessmentDocument, ImpactProjectionDocument, utc_now


class ProjectionService:
    """Manages Zone 2 Tier B derived customer/site impact projections."""

    def __init__(self, db: AsyncDatabase[dict[str, Any]], settings: Settings) -> None:
        self._db = db
        self._settings = settings

    async def derive_and_save(
        self,
        assessment: EngineAssessmentDocument,
        *,
        at_version: int | None = None,
        expires_in_seconds: int | None = None,
    ) -> ImpactProjectionDocument:
        """Compute and persist a derived projection for an engine assessment."""
        projection = await propagate_projection(
            self._db,
            self._settings,
            assessment,
            at_version=at_version,
            expires_in_seconds=expires_in_seconds,
        )
        await self._db["impact_projections"].insert_one(projection.model_dump(by_alias=True))
        return projection

    async def get_projection(self, projection_id: str) -> ImpactProjectionDocument | None:
        doc = await self._db["impact_projections"].find_one({"_id": projection_id})
        if doc is None:
            return None
        return ImpactProjectionDocument.model_validate(doc)

    async def recompute_active_projections(
        self,
        new_version: int,
    ) -> dict[str, ImpactProjectionDocument]:
        """Recompute all active projections at new_version and supersede prior records.

        Returns mapping of {old_projection_id: new_projection}.
        """
        superseded_map: dict[str, ImpactProjectionDocument] = {}
        active_docs = [
            ImpactProjectionDocument.model_validate(d)
            async for d in self._db["impact_projections"].find(
                {"status": "active", "inventory_version": {"$lt": new_version}}
            )
        ]

        for old_proj in active_docs:
            asm_doc = await self._db["engine_assessments"].find_one(
                {"_id": old_proj.assessment_ref}
            )
            if asm_doc is None:
                continue
            asm = EngineAssessmentDocument.model_validate(asm_doc)
            if asm.status != "active":
                continue

            new_proj = await self.derive_and_save(asm, at_version=new_version)
            await self._db["impact_projections"].update_one(
                {"_id": old_proj.id},
                {"$set": {"status": "superseded", "superseded_by": new_proj.id}},
            )
            superseded_map[old_proj.id] = new_proj

        return superseded_map

    async def clear_projections_for_assessment(
        self,
        assessment_id: str,
        *,
        cleared_at: datetime | None = None,
    ) -> int:
        ts = cleared_at or utc_now()
        res = await self._db["impact_projections"].update_many(
            {"assessment_ref": assessment_id, "status": "active"},
            {"$set": {"status": "cleared", "cleared_at": ts}},
        )
        return res.modified_count

    async def expire_due_records(self, *, now: datetime | None = None) -> tuple[int, int]:
        """Independently expire active assessments and projections whose expires_at elapsed."""
        ts = now or utc_now()
        asm_res = await self._db["engine_assessments"].update_many(
            {"status": "active", "expires_at": {"$ne": None, "$lte": ts}},
            {"$set": {"status": "expired"}},
        )
        prj_res = await self._db["impact_projections"].update_many(
            {"status": "active", "expires_at": {"$ne": None, "$lte": ts}},
            {"$set": {"status": "expired"}},
        )
        return asm_res.modified_count, prj_res.modified_count
