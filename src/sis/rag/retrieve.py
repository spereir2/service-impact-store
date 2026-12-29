"""Unified agent-facing semantic memory retrieval with mandatory freshness (task 7.6)."""

from __future__ import annotations

from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from sis.config import Settings
from sis.db import VECTOR_INDEX_NAMES
from sis.freshness.assess import assess_outage_freshness, format_agent_context_text
from sis.models import (
    EntityDocument,
    EntityLevel,
    FreshnessBlock,
    ItsmRecordDocument,
    OutageEnvelopeDocument,
)
from sis.rag.embed import Embedder
from sis.versioning import get_live_inventory_version


class AgentRetriever:
    """Unified vector memory retrieval across entities, outages, and ITSM problems."""

    def __init__(
        self,
        db: AsyncDatabase[dict[str, Any]],
        settings: Settings,
        embedder: Embedder,
    ) -> None:
        self._db = db
        self._settings = settings
        self._embedder = embedder

    async def retrieve(
        self,
        query: str,
        *,
        kinds: list[str] | None = None,
        level: EntityLevel | None = None,
        site: str | None = None,
        require_current: bool = False,
        limit: int = 10,
    ) -> dict[str, Any]:
        """Search entities, outages, and problems; attach FreshnessBlock & text notices."""
        selected = set(kinds) if kinds else {"entity", "outage", "problem"}
        query_vec = self._embedder.embed_one(query)
        live_version = await get_live_inventory_version(self._db)

        raw_hits: list[dict[str, Any]] = []

        if "entity" in selected:
            ent_filter: dict[str, Any] = {}
            if level is not None:
                ent_filter["level"] = level
            if site is not None:
                ent_filter["site"] = site
            vs_stage: dict[str, Any] = {
                "index": VECTOR_INDEX_NAMES["entities"],
                "path": "embedding",
                "queryVector": query_vec,
                "numCandidates": max(self._settings.vector_num_candidates, limit * 10),
                "limit": limit,
            }
            if ent_filter:
                vs_stage["filter"] = ent_filter
            cursor = await self._db["entities"].aggregate(
                [
                    {"$vectorSearch": vs_stage},
                    {"$addFields": {"_vs_score": {"$meta": "vectorSearchScore"}}},
                ]
            )
            async for doc in cursor:
                score = float(doc.pop("_vs_score", 0.0))
                ent = EntityDocument.model_validate(doc)
                fb = FreshnessBlock(
                    status="current",
                    is_current=True,
                    stamped_version=ent.inventory_version,
                    live_version=live_version,
                    version_lag=0,
                )
                raw_hits.append(
                    {
                        "kind": "entity",
                        "id": ent.id,
                        "score": round(score, 4),
                        "source_ids": [f"{s.system}:{s.id}" for s in ent.sources],
                        "summary": ent.summary,
                        "text": format_agent_context_text(ent.summary, fb),
                        "freshness": fb.model_dump(),
                    }
                )

        if "outage" in selected:
            cursor = await self._db["outages"].aggregate(
                [
                    {
                        "$vectorSearch": {
                            "index": VECTOR_INDEX_NAMES["outages"],
                            "path": "embedding",
                            "queryVector": query_vec,
                            "numCandidates": max(self._settings.vector_num_candidates, limit * 10),
                            "limit": limit,
                        }
                    },
                    {"$addFields": {"_vs_score": {"$meta": "vectorSearchScore"}}},
                ]
            )
            async for doc in cursor:
                score = float(doc.pop("_vs_score", 0.0))
                outage = OutageEnvelopeDocument.model_validate(doc)
                fb = await assess_outage_freshness(self._db, outage, live_version=live_version)
                raw_hits.append(
                    {
                        "kind": "outage",
                        "id": outage.id,
                        "score": round(score, 4),
                        "source_ids": [t.ticket_id for t in outage.ticket_links],
                        "summary": outage.summary,
                        "text": format_agent_context_text(outage.summary, fb),
                        "freshness": fb.model_dump(),
                    }
                )

        if "problem" in selected:
            cursor = await self._db["itsm_records"].aggregate(
                [
                    {
                        "$vectorSearch": {
                            "index": VECTOR_INDEX_NAMES["itsm_records"],
                            "path": "embedding",
                            "queryVector": query_vec,
                            "numCandidates": max(self._settings.vector_num_candidates, limit * 10),
                            "limit": limit,
                            "filter": {"record_type": "problem"},
                        }
                    },
                    {"$addFields": {"_vs_score": {"$meta": "vectorSearchScore"}}},
                ]
            )
            async for doc in cursor:
                score = float(doc.pop("_vs_score", 0.0))
                prb = ItsmRecordDocument.model_validate(doc)
                fb = FreshnessBlock(
                    status="current",
                    is_current=True,
                    stamped_version=prb.inventory_version,
                    live_version=live_version,
                    version_lag=0,
                )
                body = prb.resolution or prb.summary
                raw_hits.append(
                    {
                        "kind": "problem",
                        "id": prb.id,
                        "score": round(score, 4),
                        "source_ids": [prb.ticket_id],
                        "summary": prb.summary,
                        "resolution": prb.resolution,
                        "fix_duration_s": prb.fix_duration_s,
                        "text": format_agent_context_text(body, fb),
                        "freshness": fb.model_dump(),
                    }
                )

        raw_hits.sort(key=lambda h: float(h["score"]), reverse=True)

        excluded_count = 0
        if require_current:
            filtered: list[dict[str, Any]] = []
            for h in raw_hits:
                if h["freshness"]["is_current"]:
                    filtered.append(h)
                else:
                    excluded_count += 1
            raw_hits = filtered

        return {
            "query": query,
            "live_version": live_version,
            "excluded_count": excluded_count,
            "hits": raw_hits[:limit],
        }
