"""Thin MCP-compatible tool wrapper reusing the same freshness serialisers (task 7.6, D13)."""

from __future__ import annotations

from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from sis.config import Settings
from sis.freshness.assess import (
    assess_outage_freshness,
    assess_projection_freshness,
    format_agent_context_text,
)
from sis.models import ImpactProjectionDocument, OutageKind, OutageLifecycleState
from sis.outages.envelope import OutageEnvelopeStore
from sis.rag.embed import Embedder
from sis.rag.retrieve import AgentRetriever


class SisMcpTools:
    """Agent tool surface exposing Service Impact Store reads with staleness notices preserved."""

    def __init__(
        self,
        db: AsyncDatabase[dict[str, Any]],
        settings: Settings,
        embedder: Embedder,
    ) -> None:
        self._db = db
        self._settings = settings
        self._embedder = embedder
        self._retriever = AgentRetriever(db, settings, embedder)
        self._outages = OutageEnvelopeStore(db, settings, embedder)

    async def tool_agent_retrieve(
        self,
        query: str,
        *,
        kinds: list[str] | None = None,
        require_current: bool = False,
        limit: int = 5,
    ) -> dict[str, Any]:
        """MCP tool wrapping /agent/retrieve with inline staleness notices."""
        result = await self._retriever.retrieve(
            query,
            kinds=kinds,
            require_current=require_current,
            limit=limit,
        )
        rendered_blocks = [str(h["text"]) for h in result["hits"]]
        return {
            **result,
            "rendered_text": "\n\n---\n\n".join(rendered_blocks),
        }

    async def tool_list_outages(
        self,
        *,
        kind: OutageKind | None = None,
        lifecycle_state: OutageLifecycleState | None = None,
        customer: str | None = None,
        site: str | None = None,
        require_current: bool = False,
    ) -> dict[str, Any]:
        """MCP tool wrapping /outages with freshness blocks and inline text warnings."""
        envelopes = await self._outages.list_outages(
            kind=kind,
            lifecycle_state=lifecycle_state,
            customer=customer,
            site=site,
        )
        items: list[dict[str, Any]] = []
        excluded = 0
        for env in envelopes:
            fb = await assess_outage_freshness(self._db, env)
            if require_current and not fb.is_current:
                excluded += 1
                continue
            items.append(
                {
                    "outage": env.model_dump(by_alias=True, exclude={"embedding"}),
                    "freshness": fb.model_dump(),
                    "rendered_text": format_agent_context_text(env.summary, fb),
                }
            )
        return {"excluded_count": excluded, "items": items}

    async def tool_list_projections(
        self,
        *,
        customer: str | None = None,
        site: str | None = None,
        require_current: bool = False,
    ) -> dict[str, Any]:
        """MCP tool wrapping /projections with mandatory freshness blocks."""
        query: dict[str, Any] = {"status": "active"}
        if customer:
            query["customer_site_rows.customer_id"] = customer
        if site:
            query["customer_site_rows.site"] = site
        items: list[dict[str, Any]] = []
        excluded = 0
        async for doc in self._db["impact_projections"].find(query):
            prj = ImpactProjectionDocument.model_validate(doc)
            fb = await assess_projection_freshness(self._db, prj)
            if require_current and not fb.is_current:
                excluded += 1
                continue
            items.append(
                {
                    "projection": prj.model_dump(by_alias=True),
                    "freshness": fb.model_dump(),
                }
            )
        return {"excluded_count": excluded, "items": items}
