"""Contract tests for NetBox and ServiceNow mock servers and NexFibre UK fixtures (task 2.1)."""

from __future__ import annotations

import httpx

from tests.mocks.netbox_mock import create_netbox_mock
from tests.mocks.servicenow_mock import create_servicenow_mock


async def test_netbox_mock_pagination_and_trace() -> None:
    app = create_netbox_mock()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://netbox-mock",
    ) as client:
        # 50 devices paginated at limit=20
        r1 = await client.get("/api/dcim/devices/", params={"limit": 20, "offset": 0})
        assert r1.status_code == 200
        b1 = r1.json()
        assert b1["count"] == 50
        assert len(b1["results"]) == 20
        assert b1["next"] is not None

        r2 = await client.get(b1["next"])
        assert len(r2.json()["results"]) == 20

        # Sites, circuits, cables, IPs, service types, services
        assert (await client.get("/api/dcim/sites/")).json()["count"] == 5
        assert (await client.get("/api/circuits/circuits/")).json()["count"] == 4
        assert (await client.get("/api/dcim/cables/")).json()["count"] == 10
        assert (await client.get("/api/ipam/ip-addresses/")).json()["count"] == 3
        assert (await client.get("/api/plugins/service-catalog/service-types/")).json()[
            "count"
        ] == 2
        assert (await client.get("/api/ipam/services/")).json()["count"] == 7

        # NetBox /trace/ returns 3-tuple segment array
        first_cable = (await client.get("/api/dcim/cables/")).json()["results"][0]
        iface_id = first_cable["a_terminations"][0]["object_id"]
        trace_resp = await client.get(f"/api/dcim/interfaces/{iface_id}/trace/")
        assert trace_resp.status_code == 200
        trace = trace_resp.json()
        assert len(trace) == 1
        assert len(trace[0]) == 3


async def test_servicenow_mock_pagination_and_tables() -> None:
    app = create_servicenow_mock()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://servicenow-mock",
    ) as client:
        r_ci = await client.get(
            "/api/now/table/cmdb_ci", params={"sysparm_limit": 5, "sysparm_offset": 0}
        )
        assert r_ci.status_code == 200
        assert int(r_ci.headers["X-Total-Count"]) >= 15
        assert len(r_ci.json()["result"]) == 5

        assert len((await client.get("/api/now/table/cmdb_rel_ci")).json()["result"]) == 10
        assert len((await client.get("/api/now/table/incident")).json()["result"]) == 1
        problems = (await client.get("/api/now/table/problem")).json()["result"]
        assert len(problems) == 2
        assert all(p.get("fix_notes") and p.get("fix_duration_s") for p in problems)
        assert len((await client.get("/api/now/table/change_request")).json()["result"]) == 1
        assert len((await client.get("/api/now/table/task_ci")).json()["result"]) == 2
