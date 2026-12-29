"""Zone 2 Tier A engine assessment intake, resolution, clearance, and planned changes (4.2, 4.6)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from sis.config import Settings
from sis.impact.parsers import SiaPayloadParser
from sis.impact.projections import ProjectionService
from sis.models import (
    EngineAssessmentDocument,
    ImpactedNode,
    ImpactProjectionDocument,
    ItsmRecordDocument,
    SiaFormat,
    Zone2Status,
    utc_now,
)
from sis.versioning import get_live_inventory_version


@dataclass(frozen=True)
class IntakeOutcome:
    """Result of submitting a structured JSON SIA payload."""

    assessment: EngineAssessmentDocument
    projection: ImpactProjectionDocument | None
    created: bool
    cleared_assessment_ids: list[str]


class AssessmentService:
    """Manages Zone 2 Tier A engine-asserted impact assessments."""

    def __init__(self, db: AsyncDatabase[dict[str, Any]], settings: Settings) -> None:
        self._db = db
        self._settings = settings
        self._parser = SiaPayloadParser()
        self._projections = ProjectionService(db, settings)

    async def _resolve_resource_ref(self, ref: str) -> str | None:
        """Resolve a resource reference against Zone 1 entities by _id, name, cid, or source id."""
        by_id = await self._db["entities"].find_one({"_id": ref}, projection={"_id": 1})
        if by_id is not None:
            return str(by_id["_id"])

        by_attr = await self._db["entities"].find_one(
            {
                "$or": [
                    {"name": ref},
                    {"attrs.cid": ref},
                    {"attrs.serial": ref},
                    {"sources.id": ref},
                ]
            },
            projection={"_id": 1},
        )
        if by_attr is not None:
            return str(by_attr["_id"])
        return None

    async def intake_assessment(
        self,
        payload: dict[str, Any] | list[Any],
        *,
        engine_id: str | None = None,
        assessment_id: str | None = None,
        format_hint: SiaFormat | None = None,
        expires_in_seconds: int | None = None,
    ) -> IntakeOutcome:
        """Parse, deduplicate, resolve, persist an engine assessment and derive its projection."""
        parsed = self._parser.parse(
            payload,
            engine_id=engine_id,
            assessment_id=assessment_id,
            format_hint=format_hint,
        )

        # Idempotency check on (engine_id, assessment_id)
        existing_doc = await self._db["engine_assessments"].find_one(
            {"engine_id": parsed.engine_id, "assessment_id": parsed.assessment_id}
        )
        if existing_doc is not None:
            existing_asm = EngineAssessmentDocument.model_validate(existing_doc)
            if existing_asm.payload_hash == parsed.payload_hash:
                proj_doc = await self._db["impact_projections"].find_one(
                    {"assessment_ref": existing_asm.id},
                    sort=[("inventory_version", -1)],
                )
                proj = (
                    ImpactProjectionDocument.model_validate(proj_doc)
                    if proj_doc is not None
                    else None
                )
                return IntakeOutcome(
                    assessment=existing_asm,
                    projection=proj,
                    created=False,
                    cleared_assessment_ids=[],
                )

        live_version = await get_live_inventory_version(self._db)
        resolved_nodes: list[ImpactedNode] = []
        unresolved: list[str] = []
        resolved_originating: list[str] = []

        for node in parsed.impacted_nodes:
            ent_id = await self._resolve_resource_ref(node.resource_ref)
            if ent_id is None:
                if node.resource_ref not in unresolved:
                    unresolved.append(node.resource_ref)
                resolved_nodes.append(node)
            else:
                resolved_nodes.append(node.model_copy(update={"entity_id": ent_id}))
                if node.resource_ref in parsed.originating_resources and (
                    ent_id not in resolved_originating
                ):
                    resolved_originating.append(ent_id)

        if not resolved_originating:
            resolved_originating = [n.entity_id for n in resolved_nodes if n.entity_id is not None]

        # Clear earlier active assessments from the same engine when scope recovers
        cleared_ids: list[str] = []
        now = utc_now()
        if parsed.clear_assessment_id:
            target_doc = await self._db["engine_assessments"].find_one(
                {"engine_id": parsed.engine_id, "assessment_id": parsed.clear_assessment_id}
            )
            if target_doc is not None:
                tid = str(target_doc["_id"])
                await self._db["engine_assessments"].update_one(
                    {"_id": tid},
                    {"$set": {"status": "cleared", "cleared_at": now}},
                )
                await self._projections.clear_projections_for_assessment(tid, cleared_at=now)
                cleared_ids.append(tid)
        elif parsed.scope is not None or not resolved_originating:
            # Any active assessment from the same engine whose originating resources were dropped
            active_same_engine = [
                EngineAssessmentDocument.model_validate(d)
                async for d in self._db["engine_assessments"].find(
                    {"engine_id": parsed.engine_id, "status": "active"}
                )
            ]
            current_set = set(resolved_originating)
            for prev in active_same_engine:
                prev_orig = set(prev.originating_resources)
                if prev_orig and prev_orig.isdisjoint(current_set):
                    await self._db["engine_assessments"].update_one(
                        {"_id": prev.id},
                        {"$set": {"status": "cleared", "cleared_at": now}},
                    )
                    await self._projections.clear_projections_for_assessment(
                        prev.id, cleared_at=now
                    )
                    cleared_ids.append(prev.id)

        ttl_s = (
            expires_in_seconds
            if expires_in_seconds is not None
            else self._settings.assessment_ttl_seconds
        )
        expires_at = parsed.expires_at or (now + timedelta(seconds=ttl_s) if ttl_s > 0 else None)

        doc_id = f"asm:{parsed.engine_id}:{parsed.assessment_id}"
        status: Zone2Status = "cleared" if not resolved_originating and not unresolved else "active"
        assessment = EngineAssessmentDocument(
            _id=doc_id,
            engine_id=parsed.engine_id,
            assessment_id=parsed.assessment_id,
            format=parsed.format,
            analysed_at=parsed.analysed_at,
            payload_hash=parsed.payload_hash,
            raw_payload=parsed.raw_payload,
            originating_resources=resolved_originating,
            impacted_nodes=resolved_nodes,
            impacted_edges=parsed.impacted_edges,
            unresolved=unresolved,
            inventory_version=live_version,
            status=status,
            cleared_at=now if status == "cleared" else None,
            expires_at=expires_at,
            created_at=now,
        )
        await self._db["engine_assessments"].replace_one(
            {"_id": assessment.id},
            assessment.model_dump(by_alias=True),
            upsert=True,
        )

        projection: ImpactProjectionDocument | None = None
        if resolved_originating:
            projection = await self._projections.derive_and_save(
                assessment,
                at_version=live_version,
                expires_in_seconds=expires_in_seconds,
            )

        return IntakeOutcome(
            assessment=assessment,
            projection=projection,
            created=True,
            cleared_assessment_ids=cleared_ids,
        )

    async def create_planned_change_assessment(
        self,
        ticket: ItsmRecordDocument,
    ) -> IntakeOutcome:
        """Execute a planned-maintenance topology assessment on Zone 2 (never in Zone 3)."""
        payload: dict[str, Any] = {
            "engine_id": "planned-change",
            "assessment_id": f"chg-{ticket.ticket_id}",
            "format": "graph",
            "originating_resources": list(ticket.ci_ids),
            "nodes": [
                {
                    "resource_id": cid,
                    "severity": "critical",
                    "cause": ticket.justification or ticket.short_description,
                }
                for cid in ticket.ci_ids
            ],
            "edges": [],
        }
        return await self.intake_assessment(payload)

    async def get_assessment(self, doc_id: str) -> EngineAssessmentDocument | None:
        doc = await self._db["engine_assessments"].find_one({"_id": doc_id})
        if doc is None:
            return None
        return EngineAssessmentDocument.model_validate(doc)
