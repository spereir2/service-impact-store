"""Zone 3 Outage Event Envelope repository and projection join helpers (tasks 5.1, 5.5)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from sis.config import Settings
from sis.db import VECTOR_INDEX_NAMES
from sis.models import (
    CustomerSiteRow,
    EngineAssessmentDocument,
    FreezeState,
    ImpactProjectionDocument,
    OutageEnvelopeDocument,
    OutageKind,
    OutageLifecycleState,
    utc_now,
)
from sis.rag.embed import Embedder, ensure_embedding, render_outage_summary


@dataclass
class ResolvedOutageView:
    """Clean read-time separation of envelope, per-engine assessments, and derived rows."""

    envelope: OutageEnvelopeDocument
    assessments: dict[str, EngineAssessmentDocument]
    projections: dict[str, ImpactProjectionDocument]
    customer_site_rows: list[CustomerSiteRow]


class OutageEnvelopeStore:
    """Persistence and read queries over Zone 3 `outages` envelopes."""

    def __init__(
        self,
        db: AsyncDatabase[dict[str, Any]],
        settings: Settings,
        embedder: Embedder,
    ) -> None:
        self._db = db
        self._settings = settings
        self._embedder = embedder

    async def save_envelope(
        self,
        outage: OutageEnvelopeDocument,
        *,
        scope_note: str = "",
    ) -> OutageEnvelopeDocument:
        """Validate, update summary/embedding if changed, and persist an outage envelope."""
        # Re-validate to guarantee extra="forbid" (zero local blast-radius rows)
        validated = OutageEnvelopeDocument.model_validate(outage.model_dump(by_alias=True))
        summary = render_outage_summary(validated, scope_note=scope_note)
        s_hash, vec, model_id, _ = ensure_embedding(
            summary,
            validated.summary_hash,
            validated.embedding,
            validated.embedding_model,
            self._embedder,
        )
        updated = validated.model_copy(
            update={
                "summary": summary,
                "summary_hash": s_hash,
                "embedding": vec,
                "embedding_model": model_id,
                "updated_at": utc_now(),
            }
        )
        await self._db["outages"].replace_one(
            {"_id": updated.id},
            updated.model_dump(by_alias=True),
            upsert=True,
        )
        return updated

    async def get_envelope(self, outage_id: str) -> OutageEnvelopeDocument | None:
        doc = await self._db["outages"].find_one({"_id": outage_id})
        if doc is None:
            return None
        return OutageEnvelopeDocument.model_validate(doc)

    async def resolve_view(self, outage: OutageEnvelopeDocument) -> ResolvedOutageView:
        """Join an outage envelope with its referenced Zone 2 assessments and projections."""
        asm_ids = [ptr.assessment_id for ptr in outage.assessment_refs.values()]
        prj_ids = [ptr.projection_id for ptr in outage.projection_refs.values()]

        assessments: dict[str, EngineAssessmentDocument] = {}
        if asm_ids:
            async for doc in self._db["engine_assessments"].find({"_id": {"$in": asm_ids}}):
                asm = EngineAssessmentDocument.model_validate(doc)
                assessments[asm.engine_id] = asm

        projections: dict[str, ImpactProjectionDocument] = {}
        rows: list[CustomerSiteRow] = []
        if prj_ids:
            async for doc in self._db["impact_projections"].find({"_id": {"$in": prj_ids}}):
                prj = ImpactProjectionDocument.model_validate(doc)
                projections[prj.engine_id] = prj
                rows.extend(prj.customer_site_rows)

        return ResolvedOutageView(
            envelope=outage,
            assessments=assessments,
            projections=projections,
            customer_site_rows=rows,
        )

    async def list_outages(
        self,
        *,
        kind: OutageKind | None = None,
        lifecycle_state: OutageLifecycleState | None = None,
        freeze_state: FreezeState | None = None,
        ticket_id: str | None = None,
        customer: str | None = None,
        site: str | None = None,
        from_dt: datetime | None = None,
        to_dt: datetime | None = None,
        limit: int = 100,
    ) -> list[OutageEnvelopeDocument]:
        """Query outage envelopes by structured filters, joining Zone 2 for customer/site."""
        query: dict[str, Any] = {}
        if kind is not None:
            query["kind"] = kind
        if lifecycle_state is not None:
            query["lifecycle_state"] = lifecycle_state
        if freeze_state is not None:
            query["freeze_state"] = freeze_state
        if ticket_id is not None:
            query["ticket_links.ticket_id"] = ticket_id
        if from_dt is not None or to_dt is not None:
            ts_filter: dict[str, Any] = {}
            if from_dt is not None:
                ts_filter["$gte"] = from_dt
            if to_dt is not None:
                ts_filter["$lte"] = to_dt
            query["window.started_at"] = ts_filter

        # Filter by customer or site via referenced Zone 2 impact_projections
        matching_proj_ids: set[str] | None = None
        if customer is not None or site is not None:
            prj_q: dict[str, Any] = {}
            if customer is not None:
                prj_q["customer_site_rows.customer_id"] = customer
            if site is not None:
                prj_q["customer_site_rows.site"] = site
            matching_proj_ids = {
                str(d["_id"])
                async for d in self._db["impact_projections"].find(prj_q, projection={"_id": 1})
            }
            if not matching_proj_ids:
                return []

        results: list[OutageEnvelopeDocument] = []
        cursor = self._db["outages"].find(query).sort("window.started_at", -1).limit(limit * 3)
        async for doc in cursor:
            outage = OutageEnvelopeDocument.model_validate(doc)
            if matching_proj_ids is not None:
                referenced = {p.projection_id for p in outage.projection_refs.values()}
                if referenced.isdisjoint(matching_proj_ids):
                    continue
            results.append(outage)
            if len(results) >= limit:
                break
        return results

    async def vector_search(
        self,
        query_text: str,
        *,
        kind: OutageKind | None = None,
        lifecycle_states: list[OutageLifecycleState] | None = None,
        freeze_state: FreezeState | None = None,
        limit: int = 10,
    ) -> list[tuple[OutageEnvelopeDocument, float]]:
        """Run MongoDB Atlas $vectorSearch over Zone 3 outage envelopes."""
        query_vec = self._embedder.embed_one(query_text)
        vs_filter: dict[str, Any] = {}
        if kind is not None:
            vs_filter["kind"] = kind
        if lifecycle_states:
            if len(lifecycle_states) == 1:
                vs_filter["lifecycle_state"] = lifecycle_states[0]
            else:
                vs_filter["lifecycle_state"] = {"$in": lifecycle_states}
        if freeze_state is not None:
            vs_filter["freeze_state"] = freeze_state

        vs_stage: dict[str, Any] = {
            "index": VECTOR_INDEX_NAMES["outages"],
            "path": "embedding",
            "queryVector": query_vec,
            "numCandidates": max(self._settings.vector_num_candidates, limit * 10),
            "limit": limit,
        }
        if vs_filter:
            vs_stage["filter"] = vs_filter

        pipeline: list[dict[str, Any]] = [
            {"$vectorSearch": vs_stage},
            {"$addFields": {"_vs_score": {"$meta": "vectorSearchScore"}}},
        ]
        results: list[tuple[OutageEnvelopeDocument, float]] = []
        cursor = await self._db["outages"].aggregate(pipeline)
        async for doc in cursor:
            score = float(doc.pop("_vs_score", 0.0))
            results.append((OutageEnvelopeDocument.model_validate(doc), score))
        return results
