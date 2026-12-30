"""Protocol-level tests for the runnable FastMCP server (sis.mcp.server)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from sis.config import Settings
from sis.impact.assessments import AssessmentService
from sis.ingestion.adapters.base import ReadOnlyHttpClient
from sis.ingestion.adapters.netbox import NetBoxAdapter
from sis.ingestion.adapters.servicenow import ServiceNowAdapter
from sis.ingestion.runner import IngestionRunner
from sis.mcp.server import create_mcp_server
from sis.outages.freeze import freeze_outage
from sis.outages.intake import OutageIntakeService
from sis.rag.embed import HashEmbedder
from tests.fixtures.nexfibre import build_nexfibre_dataset
from tests.mocks.netbox_mock import create_netbox_mock
from tests.mocks.servicenow_mock import create_servicenow_mock


def _decode_tool_result(result: Any) -> dict[str, Any]:
    """Decode MCP 2.x CallToolResult (or content list) into a plain dict."""
    if hasattr(result, "structured_content") and isinstance(result.structured_content, dict):
        return dict(result.structured_content)
    if hasattr(result, "content"):
        result = result.content
    assert isinstance(result, list) and len(result) >= 1
    return dict(json.loads(result[0].text))


async def _seed(
    client: AsyncMongoClient[dict[str, Any]],
    db: AsyncDatabase[dict[str, Any]],
    settings: Settings,
) -> tuple[IngestionRunner, HashEmbedder]:
    embedder = HashEmbedder(dims=settings.embedding_dims)
    runner = IngestionRunner(client, db, settings, embedder)
    dataset = build_nexfibre_dataset()
    nb_app = create_netbox_mock(dataset)
    sn_app = create_servicenow_mock(dataset)
    async with (
        ReadOnlyHttpClient(
            base_url="http://netbox-mock",
            transport=httpx.ASGITransport(app=nb_app),
        ) as nb_http,
        ReadOnlyHttpClient(
            base_url="http://servicenow-mock",
            transport=httpx.ASGITransport(app=sn_app),
        ) as sn_http,
    ):
        await runner.run_poll([NetBoxAdapter(nb_http), ServiceNowAdapter(sn_http)], use_hwm=False)
    return runner, embedder


async def test_fastmcp_registers_and_executes_all_five_tools_with_freshness(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, settings = mongo_env
    runner, embedder = await _seed(client, db, settings)

    asm_svc = AssessmentService(db, settings)
    intake = OutageIntakeService(db, settings, embedder)
    opt = await asm_svc.intake_assessment(
        {
            "engine_id": "engine-optical",
            "assessment_id": "mcp-opt-1",
            "resources": [
                {
                    "resource_id": "CIR-MAN1-LON1-PRI",
                    "severity": "critical",
                    "cause": "Fibre cut on Manchester primary trunk",
                }
            ],
        }
    )
    assert opt.projection is not None
    outage = await intake.on_assessment_and_projection(opt.assessment, opt.projection)
    assert outage is not None

    # Allow mongot to index newly inserted outage & entities
    await asyncio.sleep(1.5)

    mcp = create_mcp_server(client=client, db=db, settings=settings, embedder=embedder)

    # 1. Verify all 5 MCP tools are registered in MCP schema
    tools = await mcp.list_tools()
    tool_names = {t.name for t in tools}
    assert tool_names == {
        "agent_retrieve",
        "list_outages",
        "get_outage",
        "list_projections",
        "list_assessments",
    }

    # 2. Call all 5 tools at current version v1
    got = _decode_tool_result(
        await mcp.call_tool("get_outage", {"outage_id": outage.id, "include_projections": True})
    )
    assert got["freshness"]["status"] == "current"
    assert got["freshness"]["is_current"] is True
    assert "customer_site_rows" not in got["envelope"]
    assert len(got["customer_site_rows"]) >= 1
    assert "engine-optical" in got["assessments"]

    listed_out = _decode_tool_result(
        await mcp.call_tool("list_outages", {"customer": "cust-acme", "site": "MAN1"})
    )
    assert len(listed_out["items"]) == 1
    assert listed_out["items"][0]["freshness"]["status"] == "current"

    listed_prj = _decode_tool_result(
        await mcp.call_tool("list_projections", {"customer": "cust-acme", "site": "MAN1"})
    )
    assert len(listed_prj["items"]) == 1
    assert listed_prj["items"][0]["freshness"]["status"] == "current"

    listed_asm = _decode_tool_result(
        await mcp.call_tool("list_assessments", {"engine_id": "engine-optical"})
    )
    assert len(listed_asm["items"]) == 1
    assert listed_asm["items"][0]["freshness"]["status"] == "current"

    retrieved = _decode_tool_result(
        await mcp.call_tool(
            "agent_retrieve",
            {"query": "Fibre cut on Manchester primary trunk", "kinds": ["outage"], "limit": 5},
        )
    )
    assert retrieved["live_version"] == 1

    # 3. Advance inventory -> MCP tools surface stale status AND prepend warning to rendered_text
    await runner.apply_runtime_state("ent:circuits.circuit:nb-701", oper_status="down")

    stale_got = _decode_tool_result(await mcp.call_tool("get_outage", {"outage_id": outage.id}))
    assert stale_got["freshness"]["status"] == "stale"
    assert stale_got["freshness"]["is_current"] is False
    assert stale_got["rendered_text"].startswith("[STALE DATA WARNING:")

    stale_prj = _decode_tool_result(
        await mcp.call_tool("list_projections", {"require_current": True})
    )
    assert stale_prj["items"] == []
    assert stale_prj["excluded_count"] == 1

    stale_asm = _decode_tool_result(
        await mcp.call_tool("list_assessments", {"require_current": True})
    )
    assert stale_asm["items"] == []
    assert stale_asm["excluded_count"] == 1

    # 4. Freeze outage -> MCP get_outage reports frozen snapshot notice
    await freeze_outage(db, settings, embedder, outage.id)
    frozen_got = _decode_tool_result(await mcp.call_tool("get_outage", {"outage_id": outage.id}))
    assert frozen_got["freshness"]["is_frozen"] is True
    assert frozen_got["freshness"]["is_current"] is False
    assert frozen_got["rendered_text"].startswith("[FROZEN SNAPSHOT:")
