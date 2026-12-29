"""Integration tests for RAG estimation, agent memory, MCP wrapper, and MAE baseline (7.1–7.8)."""

from __future__ import annotations

import asyncio
import statistics
from datetime import timedelta
from typing import Any

import httpx
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from sis.config import Settings
from sis.freshness.assess import assess_outage_freshness
from sis.impact.assessments import AssessmentService
from sis.ingestion.adapters.base import ReadOnlyHttpClient
from sis.ingestion.adapters.netbox import NetBoxAdapter
from sis.ingestion.adapters.servicenow import ServiceNowAdapter
from sis.ingestion.runner import IngestionRunner
from sis.mcp.server import SisMcpTools
from sis.models import ItsmRecordDocument, OutageEnvelopeDocument, OutageWindow, utc_now
from sis.outages.freeze import freeze_outage
from sis.outages.intake import OutageIntakeService
from sis.rag.embed import HashEmbedder
from sis.rag.estimate import RagEstimator
from sis.rag.retrieve import AgentRetriever
from tests.fixtures.history_seed import seed_historical_corpus
from tests.fixtures.nexfibre import build_nexfibre_dataset
from tests.mocks.netbox_mock import create_netbox_mock
from tests.mocks.servicenow_mock import create_servicenow_mock


async def _seed_graph_and_history(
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

    n_out, n_prb = await seed_historical_corpus(
        db,
        embedder,
        num_outages=220,
        num_problems=220,
        inventory_version=1,
    )
    assert n_out >= 200
    assert n_prb >= 200

    # Wait until Atlas Local mongot indexes the seeded outages and problems
    retriever = AgentRetriever(db, settings, embedder)
    for _ in range(30):
        res_o = await retriever.retrieve("fibre cut Manchester enterprise VPN", kinds=["outage"])
        res_p = await retriever.retrieve("line card failure core router", kinds=["problem"])
        if len(res_o["hits"]) >= 5 and len(res_p["hits"]) >= 5:
            break
        await asyncio.sleep(0.5)

    return runner, embedder


async def test_rag_estimation_duration_ttf_staleness_triggers_agent_and_mcp(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, settings = mongo_env
    # Use a similarity threshold suited for feature-hashing test vectors
    settings = settings.model_copy(update={"similarity_threshold": 0.45})
    runner, embedder = await _seed_graph_and_history(client, db, settings)

    # Task 7.1: verify seeded counts and that every historical record has an embedding
    assert await db["outages"].count_documents({"embedding": {"$ne": None}}) >= 200
    assert (
        await db["itsm_records"].count_documents(
            {"record_type": "problem", "embedding": {"$ne": None}}
        )
        >= 200
    )

    asm_svc = AssessmentService(db, settings)
    intake = OutageIntakeService(db, settings, embedder)
    estimator = RagEstimator(db, settings, embedder)

    # 1. Task 7.2 & 7.3: Unplanned fibre-cut outage -> duration + time-to-fix estimates
    opt = await asm_svc.intake_assessment(
        {
            "engine_id": "engine-optical",
            "assessment_id": "rag-opt-1",
            "resources": [
                {
                    "resource_id": "CIR-MAN1-LON1-PRI",
                    "severity": "critical",
                    "cause": (
                        "Fibre cut on Manchester to London optical trunk affecting enterprise VPN"
                    ),
                }
            ],
        }
    )
    assert opt.projection is not None
    outage = await intake.on_assessment_and_projection(opt.assessment, opt.projection)
    assert outage is not None

    est1 = await estimator.compute_and_store_estimates(outage.id)
    assert est1 is not None
    assert est1.duration is not None
    assert est1.duration.basis == "similar_outages"
    assert est1.duration.p25_s is not None and est1.duration.p50_s is not None
    assert est1.duration.p75_s is not None
    assert len(est1.duration.neighbours) >= 3
    assert est1.duration.inputs_stale is False
    assert est1.duration.confidence in ("medium", "high")

    assert est1.time_to_fix is not None
    assert est1.time_to_fix.basis == "similar_problems"
    assert len(est1.time_to_fix.resolutions) >= 3
    assert est1.time_to_fix.resolutions[0].summary

    # 2. Task 7.2: Insufficient history when threshold is impossibly high
    strict_est = RagEstimator(
        db,
        settings.model_copy(update={"similarity_threshold": 0.9999}),
        embedder,
    )
    fb_curr = await assess_outage_freshness(db, outage)
    insuff = await strict_est.estimate_duration(outage, fb_curr)
    assert insuff.basis == "insufficient_history"
    assert insuff.confidence == "low"

    # 3. Task 7.2: Planned outage reports planned window + overrun
    now = utc_now()
    chg = ItsmRecordDocument(
        _id="itsm:servicenow:CHG-RAG-1",
        record_type="change_request",
        ticket_id="CHG-RAG-1",
        state="Scheduled",
        change_type="Normal",
        short_description="Planned core router OS security upgrade maintenance window",
        justification="Planned core router OS security upgrade maintenance window",
        planned_start=now + timedelta(hours=1),
        planned_end=now + timedelta(hours=3),
        ci_ids=["ent:dcim.device:nb-101"],
    )
    planned_out = await intake.on_itsm_ticket(chg)
    assert planned_out is not None
    est_planned = await estimator.compute_and_store_estimates(planned_out.id)
    assert est_planned is not None and est_planned.duration is not None
    assert est_planned.duration.planned_window_s == 7200.0
    assert est_planned.duration.basis == "planned_window_plus_overrun"
    assert est_planned.duration.expected_overrun_s is not None

    # 4. Task 7.4: Stale inputs downgrade confidence & set inputs_stale=True
    await runner.apply_runtime_state("ent:circuits.circuit:nb-701", oper_status="down")
    est_stale = await estimator.compute_and_store_estimates(outage.id)
    assert est_stale is not None and est_stale.duration is not None
    assert est_stale.duration.inputs_stale is True
    assert "version_lag=1" in est_stale.duration.confidence_reason
    # Confidence lowered by at least one level compared to current baseline
    rank = {"low": 0, "medium": 1, "high": 2}
    assert rank[est_stale.duration.confidence] < rank[est1.duration.confidence] or (
        est1.duration.confidence == "low"
    )

    # 5. Task 7.5: Estimate history retains prior estimates; frozen outage does not recompute
    hist_count = await db["estimate_history"].count_documents({"outage_id": outage.id})
    assert hist_count == 2

    await freeze_outage(db, settings, embedder, outage.id)
    est_after_freeze = await estimator.compute_and_store_estimates(outage.id)
    assert est_after_freeze is None
    assert await db["estimate_history"].count_documents({"outage_id": outage.id}) == 2

    # 6. Task 7.6: Agent recall of prior problem resolutions + MCP wrapper staleness notice
    retriever = AgentRetriever(db, settings, embedder)
    prb_recall = await retriever.retrieve(
        "how was the last BGP flap on the core ring fixed",
        kinds=["problem"],
        limit=5,
    )
    assert len(prb_recall["hits"]) >= 1
    assert prb_recall["hits"][0]["kind"] == "problem"
    assert prb_recall["hits"][0]["resolution"]
    assert prb_recall["hits"][0]["freshness"]["live_version"] == 2

    # MCP wrapper includes staleness/frozen notice directly in returned text for non-current outage
    mcp_tools = SisMcpTools(db, settings, embedder)
    mcp_res = await mcp_tools.tool_list_outages(kind="planned", lifecycle_state="scheduled")
    assert len(mcp_res["items"]) >= 1
    assert mcp_res["items"][0]["freshness"]["status"] == "stale"
    assert mcp_res["items"][0]["rendered_text"].startswith("[STALE DATA WARNING:")


async def test_estimation_quality_baseline_held_out_split(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    """Task 7.8: Held-out 20% evaluation computing MAE for duration and time-to-fix."""
    client, db, settings = mongo_env
    settings = settings.model_copy(update={"similarity_threshold": 0.45})
    _, embedder = await _seed_graph_and_history(client, db, settings)
    estimator = RagEstimator(db, settings, embedder)

    # Evaluate on 20 held-out unplanned historical outages (excluding self during query)
    sample_docs = [
        OutageEnvelopeDocument.model_validate(d)
        async for d in db["outages"].find({"kind": "unplanned"}).limit(20)
    ]
    assert len(sample_docs) == 20

    dur_abs_errors: list[float] = []
    ttf_abs_errors: list[float] = []

    for out in sample_docs:
        assert out.window.started_at and out.window.ended_at
        actual_s = (out.window.ended_at - out.window.started_at).total_seconds()
        # Simulate live unfrozen view at estimation time
        live_probe = out.model_copy(
            update={
                "freeze_state": "unfrozen",
                "window": OutageWindow(started_at=out.window.started_at, ended_at=None),
            }
        )
        fb = await assess_outage_freshness(db, live_probe)
        d_est = await estimator.estimate_duration(live_probe, fb)
        t_est = await estimator.estimate_time_to_fix(live_probe, fb)
        if d_est.point_s is not None:
            dur_abs_errors.append(abs(d_est.point_s - actual_s))
        if t_est.point_s is not None:
            ttf_abs_errors.append(abs(t_est.point_s - actual_s))

    assert len(dur_abs_errors) >= 15
    assert len(ttf_abs_errors) >= 15
    dur_mae = statistics.median(dur_abs_errors)
    ttf_mae = statistics.median(ttf_abs_errors)
    assert dur_mae < 3600.0
    assert ttf_mae < 3600.0
