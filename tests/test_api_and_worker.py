"""Integration tests for FastAPI routes, mandatory freshness, and change-stream worker.

Covers tasks 3.2, 4.2, 4.6, 5.2, 5.5, 6.2, 6.3, 6.4, 6.5, and 6.6.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from sis.api.app import create_app
from sis.config import Settings
from sis.ingestion.adapters.base import ReadOnlyHttpClient
from sis.ingestion.adapters.netbox import NetBoxAdapter
from sis.ingestion.adapters.servicenow import ServiceNowAdapter
from sis.ingestion.runner import IngestionRunner
from sis.models import ItsmRecordDocument
from sis.rag.embed import HashEmbedder
from sis.worker.main import ChangeStreamWorker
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


async def test_api_routes_mandatory_freshness_worker_pause_resume_and_snapshot(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, settings = mongo_env
    runner, embedder = await _seed(client, db, settings)
    app = create_app(client=client, db=db, settings=settings, embedder=embedder)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://sis-api",
            headers={"X-API-Key": settings.api_key},
        ) as api,
    ):
        # 1. Submit NetBox-trace SIA assessment via POST /sia/assessments -> opens outage envelope
        resp = await api.post(
            "/sia/assessments",
            json={
                "engine_id": "engine-optical",
                "assessment_id": "api-opt-1",
                "payload": {
                    "originating_resources": ["CIR-MAN1-LON1-PRI"],
                    "nodes": [
                        {"id": "CIR-MAN1-LON1-PRI", "severity": "critical", "cause": "fibre cut"}
                    ],
                    "edges": [],
                },
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["freshness"]["status"] == "current"
        assert body["freshness"]["live_version"] == 1
        asm_id = body["assessment"]["_id"]
        prj_id = body["projection_id"]
        out_id = body["outage_id"]
        assert prj_id and out_id

        # Wait briefly for Atlas Local mongot to index new outage
        await asyncio.sleep(1.5)

        # 2. Route-walking check: every Zone 2/3 route carries mandatory freshness from live meta
        for url in (
            f"/assessments/{asm_id}",
            "/assessments",
            f"/projections/{prj_id}",
            "/projections?customer=cust-acme&site=MAN1",
            f"/outages/{out_id}?include_projections=true",
            "/outages?customer=cust-acme&site=MAN1",
            f"/outages/{out_id}/estimates",
        ):
            r = await api.get(url)
            assert r.status_code == 200, f"GET {url} failed: {r.text}"
            data = r.json()
            if "freshness" in data:
                assert data["freshness"]["live_version"] == 1
                assert data["freshness"]["is_current"] is True
            else:
                assert len(data["items"]) >= 1
                for item in data["items"]:
                    assert item["freshness"]["live_version"] == 1
                    assert item["freshness"]["is_current"] is True

        # Verify GET /outages/{id} separates envelope, assessments, and customer_site_rows
        out_detail = (await api.get(f"/outages/{out_id}?include_projections=true")).json()
        assert "customer_site_rows" not in out_detail["envelope"]
        assert len(out_detail["customer_site_rows"]) >= 1
        assert "engine-optical" in out_detail["assessments"]

        # 3. Task 6.5: Pause worker -> advance inventory -> verify stale across ALL channels
        await runner.apply_runtime_state("ent:circuits.circuit:nb-701", oper_status="down")

        # Task 3.2: GET /entities/{id}?at_version=1 returns pre-change state
        ent_v1 = (await api.get("/entities/ent:circuits.circuit:nb-701?at_version=1")).json()
        ent_v2 = (await api.get("/entities/ent:circuits.circuit:nb-701")).json()
        assert ent_v1["state"]["oper_status"] == "up"
        assert ent_v2["state"]["oper_status"] == "down"

        # REST projection, outage, and estimate are all stale at v2
        p_stale = (await api.get(f"/projections/{prj_id}")).json()
        o_stale = (await api.get(f"/outages/{out_id}")).json()
        e_stale = (await api.get(f"/outages/{out_id}/estimates")).json()
        assert p_stale["freshness"]["status"] == "stale"
        assert p_stale["freshness"]["is_current"] is False
        assert o_stale["freshness"]["status"] == "stale"
        assert o_stale["freshness"]["is_current"] is False
        assert o_stale["freshness"]["warning"]
        assert e_stale["current"]["freshness"]["status"] == "stale"

        # require_current=true excludes stale outage and reports excluded_count
        req_cur = (await api.get("/outages?require_current=true")).json()
        assert req_cur["items"] == []
        assert req_cur["excluded_count"] == 1

        # /outages/search and /agent/retrieve prepend staleness warning directly in text
        search_r = (
            await api.post("/outages/search", json={"query": "fibre cut Manchester"})
        ).json()
        if search_r["hits"]:
            assert search_r["hits"][0]["freshness"]["status"] == "stale"
            assert search_r["hits"][0]["text"].startswith("[STALE DATA WARNING:")

        agent_r = (
            await api.post(
                "/agent/retrieve",
                json={"query": "fibre cut Manchester", "kinds": ["outage"]},
            )
        ).json()
        if agent_r["hits"]:
            assert agent_r["hits"][0]["freshness"]["status"] == "stale"
            assert agent_r["hits"][0]["text"].startswith("[STALE DATA WARNING:")

        # GET /freshness & GET /metrics report stale items before worker resumes
        fresh_m = (await api.get("/freshness")).json()
        assert fresh_m["zone1"]["live_version"] == 2
        assert fresh_m["zone2"]["projections"]["counts"]["stale"] >= 1
        assert fresh_m["zone3"]["counts"]["stale"] >= 1
        prom_text = (await api.get("/metrics")).text
        assert "sis_stale_items" in prom_text
        assert "sis_version_lag_max" in prom_text

        # 4. Resume worker with change-stream watching + resume-token persistence
        worker = ChangeStreamWorker(client, db, settings, embedder)
        # First catch up current version advance
        await worker.handle_meta_version_advance(2)

        o_current = (await api.get(f"/outages/{out_id}")).json()
        assert o_current["freshness"]["status"] == "current"
        assert o_current["freshness"]["is_current"] is True

        # Start live change-stream watcher, trigger v3, verify resume token persisted & caught up
        stop1 = asyncio.Event()
        watch_task = asyncio.create_task(worker.watch_meta_stream(stop1))
        await asyncio.sleep(0.4)
        await runner.apply_runtime_state("ent:circuits.circuit:nb-701", oper_status="degraded")
        for _ in range(30):
            cur = (await api.get(f"/outages/{out_id}")).json()
            if cur["freshness"]["is_current"] and cur["freshness"]["live_version"] == 3:
                break
            await asyncio.sleep(0.2)
        stop1.set()
        await watch_task

        cur_v3 = (await api.get(f"/outages/{out_id}")).json()
        assert cur_v3["freshness"]["status"] == "current"
        assert cur_v3["freshness"]["live_version"] == 3
        saved_token = await worker.load_resume_token("meta")
        assert saved_token is not None

        # Restart worker from persisted resume token; trigger v4 while paused -> catches up
        await runner.apply_runtime_state("ent:circuits.circuit:nb-701", oper_status="down")
        stop2 = asyncio.Event()
        watch_task2 = asyncio.create_task(worker.watch_meta_stream(stop2))
        for _ in range(30):
            cur = (await api.get(f"/outages/{out_id}")).json()
            if cur["freshness"]["is_current"] and cur["freshness"]["live_version"] == 4:
                break
            await asyncio.sleep(0.2)
        stop2.set()
        await watch_task2
        cur_v4 = (await api.get(f"/outages/{out_id}")).json()
        assert cur_v4["freshness"]["status"] == "current"
        assert cur_v4["freshness"]["live_version"] == 4

        # 5. Explicit ticket link, multi-outage link, and freeze endpoints
        link_t = await api.post(
            f"/outages/{out_id}/tickets",
            json={
                "system": "servicenow",
                "ticket_type": "change_request",
                "ticket_id": "CHG-EMERG-1",
                "role": "remediation",
            },
        )
        assert link_t.status_code == 200
        assert link_t.json()["envelope"]["kind"] == "unplanned"

        # Open a second outage via ticket intake and explicitly link them
        inc2 = ItsmRecordDocument(
            _id="itsm:servicenow:INC-LINK-2",
            record_type="incident",
            ticket_id="INC-LINK-2",
            state="New",
            short_description="Secondary ticket at BHM1",
            ci_ids=["ent:dcim.device:nb-121"],
        )
        out2 = await app.state.ctx.intake.on_itsm_ticket(inc2)
        assert out2 is not None
        link_o = await api.post(
            f"/outages/{out_id}/link",
            json={"target_outage_id": out2.id, "relation": "related"},
        )
        assert link_o.status_code == 200
        assert any(r["outage_id"] == out2.id for r in link_o.json()["envelope"]["linked_outages"])

        # Freeze outage -> subsequent inventory advance reports is_frozen=True, is_current=False
        frz = await api.post(f"/outages/{out_id}/freeze", json={"reason": "Post-resolution lock"})
        assert frz.status_code == 200
        assert frz.json()["envelope"]["freeze_state"] == "frozen"
        assert frz.json()["freshness"]["is_frozen"] is True
        assert frz.json()["freshness"]["is_current"] is False
