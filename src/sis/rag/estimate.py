"""RAG duration and time-to-fix estimation with staleness-aware confidence (tasks 7.2–7.5, D11)."""

from __future__ import annotations

import uuid
from typing import Any

import numpy as np
from pymongo.asynchronous.database import AsyncDatabase

from sis.config import Settings
from sis.db import VECTOR_INDEX_NAMES
from sis.freshness.assess import assess_outage_freshness
from sis.models import (
    CitedNeighbour,
    ConfidenceLevel,
    CurrentEstimatesSummary,
    DurationEstimate,
    EstimateRecordDocument,
    FreshnessBlock,
    ItsmRecordDocument,
    OutageEnvelopeDocument,
    TimeToFixEstimate,
    utc_now,
)
from sis.outages.envelope import OutageEnvelopeStore
from sis.rag.embed import Embedder


def weighted_quantiles(
    values: list[float],
    weights: list[float],
    quantiles: tuple[float, float, float] = (0.25, 0.50, 0.75),
) -> tuple[float, float, float]:
    """Compute similarity-weighted quantiles (P25, P50, P75)."""
    arr = np.asarray(values, dtype=float)
    w = np.asarray(weights, dtype=float)
    order = np.argsort(arr)
    arr = arr[order]
    w = np.maximum(w[order], 1e-6)
    cdf = np.cumsum(w) / np.sum(w)
    out = np.interp(list(quantiles), cdf, arr)
    return float(round(out[0], 2)), float(round(out[1], 2)), float(round(out[2], 2))


def downgrade_confidence(level: ConfidenceLevel) -> ConfidenceLevel:
    if level == "high":
        return "medium"
    return "low"


def _base_confidence(
    similarities: list[float],
    p25: float,
    p50: float,
    p75: float,
    settings: Settings,
) -> ConfidenceLevel:
    n = len(similarities)
    if n < settings.min_similar_neighbours:
        return "low"
    mean_sim = sum(similarities) / n
    iqr_ratio = ((p75 - p25) / p50) if p50 > 0 else 1.0
    if (
        n >= settings.high_confidence_neighbours
        and mean_sim >= settings.high_confidence_similarity
        and iqr_ratio <= settings.high_confidence_iqr_ratio
    ):
        return "high"
    return "medium"


class RagEstimator:
    """Computes versioned duration & time-to-fix RAG estimates over MongoDB Vector Search."""

    def __init__(
        self,
        db: AsyncDatabase[dict[str, Any]],
        settings: Settings,
        embedder: Embedder,
    ) -> None:
        self._db = db
        self._settings = settings
        self._embedder = embedder
        self._outages = OutageEnvelopeStore(db, settings, embedder)

    async def _build_outage_query_text(self, outage: OutageEnvelopeDocument) -> str:
        parts = [outage.summary or f"{outage.kind} outage"]
        ticket_ids = [t.ticket_id for t in outage.ticket_links]
        if ticket_ids:
            async for tdoc in self._db["itsm_records"].find({"ticket_id": {"$in": ticket_ids}}):
                rec = ItsmRecordDocument.model_validate(tdoc)
                parts.append(rec.short_description)
                if rec.description:
                    parts.append(rec.description)
                if rec.work_notes:
                    parts.extend(rec.work_notes)
        return " | ".join(p for p in parts if p)

    async def estimate_duration(
        self,
        outage: OutageEnvelopeDocument,
        freshness: FreshnessBlock,
    ) -> DurationEstimate:
        """Estimate total and remaining outage duration from similar resolved/closed outages."""
        query_text = await self._build_outage_query_text(outage)
        query_vec = self._embedder.embed_one(query_text)

        pipeline: list[dict[str, Any]] = [
            {
                "$vectorSearch": {
                    "index": VECTOR_INDEX_NAMES["outages"],
                    "path": "embedding",
                    "queryVector": query_vec,
                    "numCandidates": self._settings.vector_num_candidates,
                    "limit": self._settings.vector_limit + 5,
                    "filter": {
                        "kind": outage.kind,
                        "lifecycle_state": {"$in": ["resolved", "closed"]},
                    },
                }
            },
            {"$addFields": {"_vs_score": {"$meta": "vectorSearchScore"}}},
        ]

        durations: list[float] = []
        overruns: list[float] = []
        sims: list[float] = []
        neighbours: list[CitedNeighbour] = []
        excluded_misaligned = 0

        cursor = await self._db["outages"].aggregate(pipeline)
        async for doc in cursor:
            score = float(doc.pop("_vs_score", 0.0))
            if str(doc.get("_id")) == outage.id:
                continue
            if score < self._settings.similarity_threshold:
                continue
            cand = OutageEnvelopeDocument.model_validate(doc)
            # Exclude misaligned neighbours from estimation
            cand_fresh = await assess_outage_freshness(
                self._db, cand, live_version=freshness.live_version
            )
            if cand_fresh.status == "misaligned":
                excluded_misaligned += 1
                continue
            if cand.window.started_at is None or cand.window.ended_at is None:
                continue
            actual_s = (cand.window.ended_at - cand.window.started_at).total_seconds()
            if actual_s <= 0:
                continue

            durations.append(actual_s)
            sims.append(score)
            if cand.window.planned_start and cand.window.planned_end:
                planned_s = (cand.window.planned_end - cand.window.planned_start).total_seconds()
                overruns.append(max(0.0, actual_s - planned_s))
            neighbours.append(
                CitedNeighbour(
                    id=cand.id,
                    similarity=round(score, 4),
                    duration_s=round(actual_s, 2),
                    summary=cand.summary,
                )
            )
            if len(neighbours) >= self._settings.vector_limit:
                break

        planned_window_s: float | None = None
        if outage.window.planned_start and outage.window.planned_end:
            planned_window_s = round(
                (outage.window.planned_end - outage.window.planned_start).total_seconds(), 2
            )

        inputs_stale = not freshness.is_current and not freshness.is_frozen
        if len(durations) < self._settings.min_similar_neighbours:
            reason = (
                f"Found {len(durations)} similar past outages "
                f"(minimum {self._settings.min_similar_neighbours})."
            )
            if inputs_stale:
                reason += f" Inputs stale (version_lag={freshness.version_lag})."
            return DurationEstimate(
                point_s=planned_window_s,
                planned_window_s=planned_window_s,
                expected_overrun_s=0.0 if planned_window_s is not None else None,
                basis="insufficient_history",
                confidence="low",
                inputs_stale=inputs_stale,
                confidence_reason=reason,
                neighbours=neighbours,
                excluded_misaligned_count=excluded_misaligned,
            )

        p25, p50, p75 = weighted_quantiles(durations, sims)
        conf = _base_confidence(sims, p25, p50, p75, self._settings)
        reason = f"Derived from {len(durations)} similar {outage.kind} outages."

        if inputs_stale:
            conf = downgrade_confidence(conf)
            reason = (
                f"Downgraded due to stale inputs (status={freshness.status}, "
                f"version_lag={freshness.version_lag}). {reason}"
            )

        expected_overrun_s: float | None = None
        basis: Any = "similar_outages"
        point_s = p50
        if outage.kind == "planned" and planned_window_s is not None:
            basis = "planned_window_plus_overrun"
            if overruns:
                _, overrun_p50, _ = weighted_quantiles(overruns, sims[: len(overruns)])
                expected_overrun_s = round(overrun_p50, 2)
            else:
                expected_overrun_s = 0.0
            point_s = round(planned_window_s + expected_overrun_s, 2)

        remaining_s: float | None = None
        if outage.window.started_at is not None and outage.window.ended_at is None:
            elapsed = max(0.0, (utc_now() - outage.window.started_at).total_seconds())
            remaining_s = round(max(0.0, point_s - elapsed), 2)

        return DurationEstimate(
            point_s=point_s,
            p25_s=p25,
            p50_s=p50,
            p75_s=p75,
            remaining_s=remaining_s,
            planned_window_s=planned_window_s,
            expected_overrun_s=expected_overrun_s,
            basis=basis,
            confidence=conf,
            inputs_stale=inputs_stale,
            confidence_reason=reason,
            neighbours=neighbours,
            excluded_misaligned_count=excluded_misaligned,
        )

    async def estimate_time_to_fix(
        self,
        outage: OutageEnvelopeDocument,
        freshness: FreshnessBlock,
    ) -> TimeToFixEstimate:
        """Estimate time-to-fix from similar past resolved ServiceNow problems."""
        query_text = await self._build_outage_query_text(outage)
        query_vec = self._embedder.embed_one(query_text)

        pipeline: list[dict[str, Any]] = [
            {
                "$vectorSearch": {
                    "index": VECTOR_INDEX_NAMES["itsm_records"],
                    "path": "embedding",
                    "queryVector": query_vec,
                    "numCandidates": self._settings.vector_num_candidates,
                    "limit": self._settings.vector_limit + 5,
                    "filter": {"record_type": "problem"},
                }
            },
            {"$addFields": {"_vs_score": {"$meta": "vectorSearchScore"}}},
        ]

        fix_times: list[float] = []
        sims: list[float] = []
        resolutions: list[CitedNeighbour] = []

        cursor = await self._db["itsm_records"].aggregate(pipeline)
        async for doc in cursor:
            score = float(doc.pop("_vs_score", 0.0))
            if score < self._settings.similarity_threshold:
                continue
            prb = ItsmRecordDocument.model_validate(doc)
            if not prb.resolution or prb.fix_duration_s is None or prb.fix_duration_s <= 0:
                continue
            fix_times.append(prb.fix_duration_s)
            sims.append(score)
            resolutions.append(
                CitedNeighbour(
                    id=prb.id,
                    similarity=round(score, 4),
                    duration_s=round(prb.fix_duration_s, 2),
                    summary=prb.resolution,
                    source_id=prb.ticket_id,
                )
            )
            if len(resolutions) >= self._settings.vector_limit:
                break

        inputs_stale = not freshness.is_current and not freshness.is_frozen
        if len(fix_times) < self._settings.min_similar_neighbours:
            reason = (
                f"Found {len(fix_times)} similar problem resolutions "
                f"(minimum {self._settings.min_similar_neighbours})."
            )
            if inputs_stale:
                reason += f" Inputs stale (version_lag={freshness.version_lag})."
            return TimeToFixEstimate(
                point_s=round(sum(fix_times) / len(fix_times), 2) if fix_times else None,
                basis="insufficient_history",
                confidence="low",
                inputs_stale=inputs_stale,
                confidence_reason=reason,
                resolutions=resolutions,
            )

        p25, p50, p75 = weighted_quantiles(fix_times, sims)
        conf = _base_confidence(sims, p25, p50, p75, self._settings)
        reason = f"Derived from {len(fix_times)} resolved past problems."
        if inputs_stale:
            conf = downgrade_confidence(conf)
            reason = (
                f"Downgraded due to stale inputs (status={freshness.status}, "
                f"version_lag={freshness.version_lag}). {reason}"
            )

        return TimeToFixEstimate(
            point_s=p50,
            p25_s=p25,
            p50_s=p50,
            p75_s=p75,
            basis="similar_problems",
            confidence=conf,
            inputs_stale=inputs_stale,
            confidence_reason=reason,
            resolutions=resolutions,
        )

    async def compute_and_store_estimates(
        self,
        outage_id: str,
    ) -> EstimateRecordDocument | None:
        """Compute and persist versioned estimates for an unfrozen outage envelope."""
        outage = await self._outages.get_envelope(outage_id)
        if outage is None:
            raise KeyError(f"Outage not found: {outage_id}")
        if outage.freeze_state == "frozen":
            return None

        freshness = await assess_outage_freshness(self._db, outage)
        duration = await self.estimate_duration(outage, freshness)
        ttf = (
            await self.estimate_time_to_fix(outage, freshness)
            if outage.kind == "unplanned"
            else None
        )

        engine_versions = {
            eng: ptr.inventory_version for eng, ptr in outage.projection_refs.items()
        }
        stamped_v = (
            min(engine_versions.values())
            if engine_versions
            else (freshness.stamped_version or freshness.live_version)
        )
        now = utc_now()
        est_id = f"est:{outage.id}:{uuid.uuid4().hex[:8]}"
        record = EstimateRecordDocument(
            _id=est_id,
            outage_id=outage.id,
            inventory_version=stamped_v,
            engine_versions=engine_versions,
            embedding_model=self._embedder.model_id,
            duration=duration,
            time_to_fix=ttf,
            computed_at=now,
        )
        await self._db["estimate_history"].insert_one(record.model_dump(by_alias=True))

        summary = CurrentEstimatesSummary(
            estimate_id=est_id,
            inventory_version=stamped_v,
            embedding_model=self._embedder.model_id,
            duration=duration,
            time_to_fix=ttf,
            computed_at=now,
        )
        await self._db["outages"].update_one(
            {"_id": outage.id, "freeze_state": "unfrozen"},
            {"$set": {"current_estimates": summary.model_dump(), "updated_at": now}},
        )
        return record
