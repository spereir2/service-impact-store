"""End-to-end scenario runner against live `docker compose up` stack (task 8.1).

Exercises:
1. Read-only poll of NetBox + ServiceNow mocks (asserting zero non-GET requests)
2. NetBox-trace/graph SIA assessment opens impact-window-first outage before ticket settles
3. Second SIA engine adds independent assessment pointers to the same outage
4. Incident + emergency remediation change attach to ticket_links without altering kind='unplanned'
5. Failover webhook advances inventory -> stale flag across channels -> worker recomputes to current
6. Outage freezes -> subsequent inventory advance preserves locked snapshot (is_frozen=True)
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from typing import Any

import httpx

from sis.ingestion.webhooks import compute_hmac_signature


async def run_demo(base_url: str = "http://localhost:8000") -> None:
    api_key = os.environ.get("SIS_API_KEY", "")
    if not api_key:
        raise SystemExit("SIS_API_KEY must be set to call protected API routes")
    nb_secret = os.environ.get("SIS_NETBOX_WEBHOOK_SECRET", "")
    if not nb_secret:
        raise SystemExit("SIS_NETBOX_WEBHOOK_SECRET must be set to sign NetBox webhooks")
    async with httpx.AsyncClient(
        base_url=base_url,
        timeout=30.0,
        headers={"X-API-Key": api_key},
    ) as client:
        # 0. Health check
        r = await client.get("/health")
        r.raise_for_status()
        print("0. API healthy:", r.json())

        # 1. Read-only ingestion poll
        poll = (await client.post("/ingestion/poll", params={"use_hwm": "false"})).json()
        assert poll["all_requests_get_only"] is True, f"Non-GET detected: {poll}"
        v_initial = poll["inventory_version"]
        print(f"1. Read-only poll complete: v={v_initial}, entities={poll['entities_written']}")

        # 2. Graph/trace SIA assessment on CIR-MAN1-LDS1-01 (no pre-existing incident)
        #    opens an impact-window-first outage BEFORE any ticket settles
        asm1 = (
            await client.post(
                "/sia/assessments",
                json={
                    "engine_id": "engine-optical",
                    "assessment_id": f"e2e-opt-{int(time.time())}",
                    "payload": {
                        "originating_resources": ["CIR-MAN1-LDS1-01"],
                        "nodes": [
                            {
                                "id": "CIR-MAN1-LDS1-01",
                                "severity": "critical",
                                "cause": "Fibre cut on MAN1-LDS1 wavelength circuit",
                            }
                        ],
                        "edges": [],
                    },
                },
            )
        ).json()
        assert asm1["freshness"]["status"] == "current"
        outage_id = asm1["outage_id"]
        assert outage_id, "Expected impact-window-first outage envelope"
        out_initial = (await client.get(f"/outages/{outage_id}")).json()
        assert out_initial["envelope"]["kind"] == "unplanned"
        assert out_initial["envelope"]["correlation_status"] == "pending"
        assert out_initial["envelope"]["ticket_links"] == []
        assert len(out_initial["customer_site_rows"]) >= 1
        print(
            f"2. Impact-first outage opened: {outage_id} "
            f"(rows={len(out_initial['customer_site_rows'])}, freshness=current)"
        )

        # 3. Second SIA engine adds independent assessment pointers
        asm2 = (
            await client.post(
                "/sia/assessments",
                json={
                    "engine_id": "engine-ip",
                    "assessment_id": f"e2e-ip-{int(time.time())}",
                    "payload": {
                        "resources": [
                            {
                                "resource_id": "lds1-core-r1",
                                "severity": "critical",
                                "cause": "Leeds core router BGP flap",
                            }
                        ]
                    },
                },
            )
        ).json()
        assert asm2["outage_id"] == outage_id
        out_multi = (await client.get(f"/outages/{outage_id}")).json()
        assert set(out_multi["envelope"]["assessment_refs"].keys()) == {
            "engine-optical",
            "engine-ip",
        }
        print("3. Multi-engine pointers attached:", list(out_multi["envelope"]["assessment_refs"]))

        # 4. Attach incident + emergency remediation change WITHOUT changing kind='unplanned'
        for link_body in (
            {
                "system": "servicenow",
                "ticket_type": "incident",
                "ticket_id": "INC-LDS1-E2E",
                "role": "primary",
            },
            {
                "system": "servicenow",
                "ticket_type": "change_request",
                "ticket_id": "CHG-EMERG-E2E",
                "role": "remediation",
            },
        ):
            lr = await client.post(f"/outages/{outage_id}/tickets", json=link_body)
            lr.raise_for_status()
        out_tickets = (await client.get(f"/outages/{outage_id}")).json()
        assert out_tickets["envelope"]["kind"] == "unplanned"
        assert len(out_tickets["envelope"]["ticket_links"]) == 2
        print("4. Multi-ticket links attached; kind remains 'unplanned'")

        # 5. Failover webhook advances inventory -> worker recomputes projections back to current
        wh_payload: dict[str, Any] = {
            "event": "updated",
            "model": "service.instance",
            "timestamp": f"2026-06-01T10:00:{int(time.time()) % 60:02d}Z",
            "data": {
                "id": 952,
                "name": "NS-MPLS-MAN1-BKP",
                "service_type_id": 901,
                "site": {"name": "MAN1"},
                "ha_role": "active",
            },
        }
        raw_body = json.dumps(wh_payload).encode("utf-8")
        sig = compute_hmac_signature(raw_body, nb_secret)
        wr = await client.post(
            "/webhooks/netbox",
            content=raw_body,
            headers={"Content-Type": "application/json", "X-Hook-Signature": f"sha256={sig}"},
        )
        wr.raise_for_status()
        assert wr.json()["accepted"] is True

        # Wait for debounce (2s) + worker change stream recompute to catch up to new live version
        caught_up = False
        latest_live = v_initial
        for _ in range(40):
            o_check = (await client.get(f"/outages/{outage_id}")).json()
            latest_live = o_check["freshness"]["live_version"]
            if latest_live > v_initial and o_check["freshness"]["status"] == "current":
                caught_up = True
                break
            await asyncio.sleep(0.5)
        assert caught_up, f"Worker did not recompute outage to current (live={latest_live})"
        print(
            f"5. Failover webhook advanced inventory to v={latest_live}; "
            "outage recomputed to current"
        )

        # 6. Freeze outage -> advance inventory again -> frozen snapshot stays locked
        frz = (
            await client.post(
                f"/outages/{outage_id}/freeze",
                json={"reason": "Resolved and frozen for SLA audit"},
            )
        ).json()
        assert frz["envelope"]["freeze_state"] == "frozen"
        assert frz["freshness"]["is_frozen"] is True
        assert frz["freshness"]["is_current"] is False
        locked_snap = frz["freshness"]["snapshot_version"]

        # Trigger another webhook update to advance inventory past locked_snap
        wh_payload2 = {
            "event": "updated",
            "model": "dcim.device",
            "timestamp": f"2026-06-01T10:05:{int(time.time()) % 60:02d}Z",
            "data": {
                "id": 101,
                "name": "man1-core-r1",
                "site": {"name": "MAN1"},
                "custom_fields": {"oper_status": "up", "ha_role": "active"},
            },
        }
        raw2 = json.dumps(wh_payload2).encode("utf-8")
        sig2 = compute_hmac_signature(raw2, nb_secret)
        await client.post(
            "/webhooks/netbox",
            content=raw2,
            headers={"Content-Type": "application/json", "X-Hook-Signature": f"sha256={sig2}"},
        )
        await asyncio.sleep(3.5)

        final_out = (await client.get(f"/outages/{outage_id}")).json()
        assert final_out["freshness"]["is_frozen"] is True
        assert final_out["freshness"]["is_current"] is False
        assert final_out["freshness"]["snapshot_version"] == locked_snap
        print(
            f"6. Frozen outage snapshot remained locked at v={locked_snap} "
            f"(live={final_out['freshness']['live_version']})"
        )

        # Verify freshness & Prometheus metrics endpoints
        fresh = (await client.get("/freshness")).json()
        prom = (await client.get("/metrics")).text
        assert fresh["zone3"]["frozen_count"] >= 1
        assert "sis_frozen_outages" in prom
        print("E2E_DEMO_PASSED")


def main() -> None:
    base = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
    asyncio.run(run_demo(base))


if __name__ == "__main__":
    main()
