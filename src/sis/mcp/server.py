"""Runnable MCPServer wrapping Service Impact Store tools with freshness guarantees (D13)."""

from __future__ import annotations

import argparse
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal, cast

from mcp.server.mcpserver import Context, MCPServer
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from sis.config import Settings, get_settings
from sis.db import create_mongo_client, ensure_collections_and_indexes, get_database
from sis.freshness.assess import (
    assess_assessment_freshness,
    assess_outage_freshness,
    assess_projection_freshness,
    format_agent_context_text,
)
from sis.models import (
    EngineAssessmentDocument,
    EntityLevel,
    FreezeState,
    ImpactProjectionDocument,
    OutageKind,
    OutageLifecycleState,
    Zone2Status,
)
from sis.outages.envelope import OutageEnvelopeStore
from sis.rag.embed import Embedder, build_embedder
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
        level: EntityLevel | None = None,
        site: str | None = None,
        require_current: bool = False,
        limit: int = 5,
    ) -> dict[str, Any]:
        """Unified semantic retrieval across entities, outages, and problem resolutions."""
        result = await self._retriever.retrieve(
            query,
            kinds=kinds,
            level=level,
            site=site,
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
        freeze_state: FreezeState | None = None,
        customer: str | None = None,
        site: str | None = None,
        ticket_id: str | None = None,
        require_current: bool = False,
    ) -> dict[str, Any]:
        """List Zone 3 outage envelopes with mandatory freshness blocks and inline warnings."""
        envelopes = await self._outages.list_outages(
            kind=kind,
            lifecycle_state=lifecycle_state,
            freeze_state=freeze_state,
            customer=customer,
            site=site,
            ticket_id=ticket_id,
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
                    "outage": env.model_dump(mode="json", by_alias=True, exclude={"embedding"}),
                    "freshness": fb.model_dump(mode="json"),
                    "rendered_text": format_agent_context_text(env.summary, fb),
                }
            )
        return {"excluded_count": excluded, "items": items}

    async def tool_get_outage(
        self,
        outage_id: str,
        *,
        include_projections: bool = True,
    ) -> dict[str, Any]:
        """Read one outage envelope separated from per-engine assessments and customer/site rows."""
        env = await self._outages.get_envelope(outage_id)
        if env is None:
            raise ValueError(f"Outage not found: {outage_id}")
        fb = await assess_outage_freshness(self._db, env)
        assessments: dict[str, Any] = {}
        customer_site_rows: list[dict[str, Any]] = []
        if include_projections:
            view = await self._outages.resolve_view(env)
            assessments = {
                eng: asm.model_dump(mode="json", by_alias=True)
                for eng, asm in view.assessments.items()
            }
            customer_site_rows = [row.model_dump(mode="json") for row in view.customer_site_rows]
        return {
            "envelope": env.model_dump(mode="json", by_alias=True, exclude={"embedding"}),
            "assessments": assessments,
            "customer_site_rows": customer_site_rows,
            "freshness": fb.model_dump(mode="json"),
            "rendered_text": format_agent_context_text(env.summary, fb),
        }

    async def tool_list_projections(
        self,
        *,
        engine_id: str | None = None,
        customer: str | None = None,
        site: str | None = None,
        status: Zone2Status | None = "active",
        require_current: bool = False,
    ) -> dict[str, Any]:
        """List Zone 2 Tier B derived customer/site projections with mandatory freshness blocks."""
        query: dict[str, Any] = {}
        if status is not None:
            query["status"] = status
        if engine_id is not None:
            query["engine_id"] = engine_id
        if customer is not None:
            query["customer_site_rows.customer_id"] = customer
        if site is not None:
            query["customer_site_rows.site"] = site

        items: list[dict[str, Any]] = []
        excluded = 0
        async for doc in self._db["impact_projections"].find(query):
            prj = ImpactProjectionDocument.model_validate(doc)
            fb = await assess_projection_freshness(self._db, prj)
            if require_current and not fb.is_current:
                excluded += 1
                continue
            summary = (
                f"Projection {prj.id} (engine={prj.engine_id}, v={prj.inventory_version}, "
                f"customer_site_rows={len(prj.customer_site_rows)})"
            )
            items.append(
                {
                    "projection": prj.model_dump(mode="json", by_alias=True),
                    "freshness": fb.model_dump(mode="json"),
                    "rendered_text": format_agent_context_text(summary, fb),
                }
            )
        return {"excluded_count": excluded, "items": items}

    async def tool_list_assessments(
        self,
        *,
        engine_id: str | None = None,
        status: Zone2Status | None = "active",
        require_current: bool = False,
    ) -> dict[str, Any]:
        """List Zone 2 Tier A engine-asserted impact assessments with mandatory freshness blocks."""
        query: dict[str, Any] = {}
        if status is not None:
            query["status"] = status
        if engine_id is not None:
            query["engine_id"] = engine_id

        items: list[dict[str, Any]] = []
        excluded = 0
        async for doc in self._db["engine_assessments"].find(query):
            asm = EngineAssessmentDocument.model_validate(doc)
            fb = await assess_assessment_freshness(self._db, asm)
            if require_current and not fb.is_current:
                excluded += 1
                continue
            summary = (
                f"Assessment {asm.id} (engine={asm.engine_id}, format={asm.format}, "
                f"v={asm.inventory_version}, status={asm.status})"
            )
            items.append(
                {
                    "assessment": asm.model_dump(mode="json", by_alias=True),
                    "freshness": fb.model_dump(mode="json"),
                    "rendered_text": format_agent_context_text(summary, fb),
                }
            )
        return {"excluded_count": excluded, "items": items}


def create_mcp_server(
    *,
    client: AsyncMongoClient[dict[str, Any]] | None = None,
    db: AsyncDatabase[dict[str, Any]] | None = None,
    settings: Settings | None = None,
    embedder: Embedder | None = None,
) -> MCPServer[SisMcpTools]:
    """Build a runnable MCP 2.x server exposing Service Impact Store tools."""
    cfg = settings or get_settings()

    # Keep a direct reference when injected (e.g. in unit/integration tests calling call_tool())
    injected_tools: SisMcpTools | None = (
        SisMcpTools(db, cfg, embedder or build_embedder(cfg)) if db is not None else None
    )

    @asynccontextmanager
    async def server_lifespan(_server: MCPServer[SisMcpTools]) -> AsyncIterator[SisMcpTools]:
        if injected_tools is not None:
            yield injected_tools
            return

        emb = embedder or build_embedder(cfg)
        mongo_client = client or create_mongo_client(cfg)
        mongo_db = get_database(mongo_client, cfg)
        await ensure_collections_and_indexes(mongo_db, cfg)
        tools = SisMcpTools(mongo_db, cfg, emb)
        try:
            yield tools
        finally:
            if client is None:
                await mongo_client.close()

    mcp: MCPServer[SisMcpTools] = MCPServer(
        name="service-impact-store",
        instructions=(
            "Query the three-zone telecom Service Impact Store. Always inspect `freshness` "
            "and honour `[STALE DATA WARNING]` or `[FROZEN SNAPSHOT]` notices in `rendered_text`."
        ),
        lifespan=server_lifespan,
    )

    def _resolve_tools(ctx: Context[SisMcpTools, Any]) -> SisMcpTools:
        if injected_tools is not None:
            return injected_tools
        return ctx.request_context.lifespan_context

    @mcp.tool()
    async def agent_retrieve(
        ctx: Context[SisMcpTools, Any],
        query: str,
        kinds: list[str] | None = None,
        level: EntityLevel | None = None,
        site: str | None = None,
        require_current: bool = False,
        limit: int = 5,
    ) -> dict[str, Any]:
        """Semantic vector retrieval over entities, outages, and problem resolutions."""
        return await _resolve_tools(ctx).tool_agent_retrieve(
            query,
            kinds=kinds,
            level=level,
            site=site,
            require_current=require_current,
            limit=limit,
        )

    @mcp.tool()
    async def list_outages(
        ctx: Context[SisMcpTools, Any],
        kind: OutageKind | None = None,
        lifecycle_state: OutageLifecycleState | None = None,
        freeze_state: FreezeState | None = None,
        customer: str | None = None,
        site: str | None = None,
        ticket_id: str | None = None,
        require_current: bool = False,
    ) -> dict[str, Any]:
        """List Zone 3 outage event envelopes with freshness blocks and inline text notices."""
        return await _resolve_tools(ctx).tool_list_outages(
            kind=kind,
            lifecycle_state=lifecycle_state,
            freeze_state=freeze_state,
            customer=customer,
            site=site,
            ticket_id=ticket_id,
            require_current=require_current,
        )

    @mcp.tool()
    async def get_outage(
        ctx: Context[SisMcpTools, Any],
        outage_id: str,
        include_projections: bool = True,
    ) -> dict[str, Any]:
        """Get one outage envelope separated from per-engine assessments and customer/site rows."""
        return await _resolve_tools(ctx).tool_get_outage(
            outage_id,
            include_projections=include_projections,
        )

    @mcp.tool()
    async def list_projections(
        ctx: Context[SisMcpTools, Any],
        engine_id: str | None = None,
        customer: str | None = None,
        site: str | None = None,
        status: Zone2Status | None = "active",
        require_current: bool = False,
    ) -> dict[str, Any]:
        """List Zone 2 Tier B derived customer/site impact projections with freshness blocks."""
        return await _resolve_tools(ctx).tool_list_projections(
            engine_id=engine_id,
            customer=customer,
            site=site,
            status=status,
            require_current=require_current,
        )

    @mcp.tool()
    async def list_assessments(
        ctx: Context[SisMcpTools, Any],
        engine_id: str | None = None,
        status: Zone2Status | None = "active",
        require_current: bool = False,
    ) -> dict[str, Any]:
        """List Zone 2 Tier A engine-asserted impact assessments with freshness blocks."""
        return await _resolve_tools(ctx).tool_list_assessments(
            engine_id=engine_id,
            status=status,
            require_current=require_current,
        )

    return mcp


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Service Impact Store MCP server.")
    parser.add_argument(
        "--transport",
        choices=("stdio", "streamable-http", "sse"),
        default=os.environ.get("SIS_MCP_TRANSPORT", "stdio"),
        help="MCP transport protocol (default: stdio or SIS_MCP_TRANSPORT).",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("SIS_MCP_HOST", "0.0.0.0"),
        help="Bind host for HTTP transports (default: 0.0.0.0).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("SIS_MCP_PORT", "8003")),
        help="Bind port for HTTP transports (default: 8003).",
    )
    args = parser.parse_args()
    server = create_mcp_server()
    transport = cast(Literal["stdio", "sse", "streamable-http"], args.transport)
    if transport == "stdio":
        server.run(transport="stdio")
    else:
        server.run(transport=transport, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
