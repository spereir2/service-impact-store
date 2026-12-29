"""Integration tests for 3-tier freshness, frozen snapshots, and metrics (tasks 6.1, 6.4–6.6)."""

from __future__ import annotations

from typing import Any

import httpx
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from sis.config import Settings
from sis.freshness.assess import (
    assess_assessment_freshness,
    assess_estimate_freshness,
    assess_outage_freshness,
    assess_projection_freshness,
    format_agent_context_text,
)
from sis.freshness.metrics import compute_freshness_metrics, render_prometheus_metrics
from sis.impact.assessments import AssessmentService
from sis.impact.projections import ProjectionService
from sis.ingestion.adapters.base import ReadOnlyHttpClient
from sis.ingestion.adapters.netbox import NetBoxAdapter
from sis.ingestion.adapters.servicenow import ServiceNowAdapter
from sis.ingestion.runner import IngestionRunner
from sis.models import EstimateRecordDocument
from sis.outages.freeze import freeze_outage
from sis.outages.intake import OutageIntakeService
from sis.outages.lifecycle import propagate_projection_supersession
from sis.rag.embed import HashEmbedder
from tests.fixtures.nexfibre import build_nexfibre_dataset
from tests.mocks.netbox_mock import create_netbox_mock
from tests.mocks.servicenow_mock import create_servicenow_mock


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


async def test_freshness_current_stale_footprint_misaligned_and_frozen(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, settings = mongo_env
    runner, embedder = await _seed(client, db, settings)

    asm_svc = AssessmentService(db, settings)
    prj_svc = ProjectionService(db, settings)
    intake = OutageIntakeService(db, settings, embedder)

    out = await asm_svc.intake_assessment(
        {
            "engine_id": "engine-optical",
            "assessment_id": "fresh-1",
            "resources": [{"resource_id": "CIR-MAN1-LON1-PRI", "severity": "critical"}],
        }
    )
    assert out.projection is not None
    outage = await intake.on_assessment_and_projection(out.assessment, out.projection)
    assert outage is not None

    # 1. Current at v1
    f_asm = await assess_assessment_freshness(db, out.assessment)
    f_prj = await assess_projection_freshness(db, out.projection)
    f_out = await assess_outage_freshness(db, outage)
    assert f_asm.status == "current" and f_asm.is_current is True
    assert f_prj.status == "current" and f_prj.is_current is True
    assert f_out.status == "current" and f_out.is_current is True

    # 2. Unrelated entity change advances live to v2 -> stale with footprint_changed=False
    unrelated = await db["entities"].find_one({"name": "edi1-acc-sw2"})
    assert unrelated is not None
    await runner.apply_runtime_state(str(unrelated["_id"]), oper_status="degraded")

    f_prj_unrel = await assess_projection_freshness(db, out.projection)
    assert f_prj_unrel.status == "stale"
    assert f_prj_unrel.is_current is False
    assert f_prj_unrel.version_lag == 1
    assert f_prj_unrel.footprint_changed is False

    # Agent text formatter prepends staleness notice
    agent_text = format_agent_context_text("Outage summary body", f_prj_unrel)
    assert agent_text.startswith("[STALE DATA WARNING:")
    assert "version 1" in agent_text and "live inventory is 2" in agent_text

    # 3. Footprint entity change advances live to v3 -> stale with footprint_changed=True
    await runner.apply_runtime_state("ent:circuits.circuit:nb-701", oper_status="down")
    f_prj_fp = await assess_projection_freshness(db, out.projection)
    assert f_prj_fp.status == "stale"
    assert f_prj_fp.version_lag == 2
    assert f_prj_fp.footprint_changed is True

    # Metrics reflect stale projection and outage before worker recomputes
    metrics = await compute_freshness_metrics(db)
    assert metrics["zone1"]["live_version"] == 3
    assert metrics["zone2"]["projections"]["counts"]["stale"] >= 1
    assert metrics["zone2"]["projections"]["max_version_lag"] >= 2
    assert metrics["zone3"]["counts"]["stale"] >= 1
    prom = render_prometheus_metrics(metrics)
    assert 'sis_stale_items{tier="projections",zone="zone2"}' in prom
    assert 'sis_version_lag_max{tier="outages",zone="zone3"}' in prom

    # 4. Recompute restores alignment to current at v3
    superseded = await prj_svc.recompute_active_projections(3)
    await propagate_projection_supersession(db, settings, embedder, superseded)
    refreshed_doc = await db["outages"].find_one({"_id": outage.id})
    assert refreshed_doc is not None
    refreshed = outage.model_validate(refreshed_doc)
    f_curr = await assess_outage_freshness(db, refreshed)
    assert f_curr.status == "current" and f_curr.is_current is True

    # 5. Corrupt outage pointer stamp -> misaligned
    corrupted = refreshed.model_copy(
        update={
            "projection_refs": {
                "engine-optical": refreshed.projection_refs["engine-optical"].model_copy(
                    update={"inventory_version": 99}
                )
            }
        }
    )
    f_mis = await assess_outage_freshness(db, corrupted)
    assert f_mis.status == "misaligned"
    assert f_mis.is_current is False
    assert f_mis.conflicting_stamps is not None

    # 6. Freeze outage at v3, then advance live to v4 -> frozen snapshot metadata
    frozen = await freeze_outage(db, settings, embedder, refreshed.id)
    await runner.apply_runtime_state("ent:circuits.circuit:nb-701", oper_status="up")
    f_frozen = await assess_outage_freshness(db, frozen)
    assert f_frozen.status == "frozen"
    assert f_frozen.is_frozen is True
    assert f_frozen.is_current is False
    assert f_frozen.snapshot_version == 3
    assert f_frozen.live_version == 4

    # Estimate freshness mirrors frozen & stale rules
    est = EstimateRecordDocument(
        _id="est:1",
        outage_id=frozen.id,
        inventory_version=3,
        embedding_model="hash-1024",
    )
    f_est_frozen = await assess_estimate_freshness(db, est, outage=frozen)
    assert f_est_frozen.is_frozen is True and f_est_frozen.is_current is False
    f_est_stale = await assess_estimate_freshness(db, est, outage=None)
    assert f_est_stale.status == "stale" and f_est_stale.version_lag == 1
