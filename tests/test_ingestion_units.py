"""Unit tests for NetBox/ServiceNow adapters, Normaliser, and Reconciler (tasks 2.3–2.6)."""

from __future__ import annotations

from datetime import timedelta

import httpx

from sis.config import Settings
from sis.ingestion.adapters.base import ReadOnlyHttpClient, SourceObject
from sis.ingestion.adapters.netbox import NetBoxAdapter
from sis.ingestion.adapters.servicenow import ServiceNowAdapter
from sis.ingestion.normalise import Normaliser
from sis.ingestion.reconcile import Reconciler
from tests.fixtures.nexfibre import BASE_TIME, build_nexfibre_dataset
from tests.mocks.netbox_mock import create_netbox_mock
from tests.mocks.servicenow_mock import create_servicenow_mock


async def test_netbox_adapter_poll_and_incremental() -> None:
    dataset = build_nexfibre_dataset()
    app = create_netbox_mock(dataset)
    async with ReadOnlyHttpClient(
        base_url="http://netbox-mock",
        transport=httpx.ASGITransport(app=app),
    ) as client:
        adapter = NetBoxAdapter(client, page_limit=20)
        objs = await adapter.poll()
        types = {o.object_type for o in objs}
        assert {
            "dcim.site",
            "dcim.device",
            "dcim.interface",
            "dcim.cable",
            "circuits.circuit",
            "ipam.ipaddress",
            "service.type",
            "service.instance",
        }.issubset(types)
        assert sum(1 for o in objs if o.object_type == "dcim.device") == 50
        assert all(r["method"] == "GET" for r in client.request_log)

        # Incremental poll after future high-water mark returns empty
        future = BASE_TIME + timedelta(hours=1)
        inc_objs = await adapter.poll(since=future)
        assert inc_objs == []


async def test_servicenow_adapter_poll_and_incremental() -> None:
    dataset = build_nexfibre_dataset()
    app = create_servicenow_mock(dataset)
    async with ReadOnlyHttpClient(
        base_url="http://servicenow-mock",
        transport=httpx.ASGITransport(app=app),
    ) as client:
        adapter = ServiceNowAdapter(client, page_limit=10)
        objs = await adapter.poll()
        types = {o.object_type for o in objs}
        assert "cmdb_ci_ip_router" in types
        assert "cmdb_ci_service_business" in types
        assert "cmdb_ci_customer_topology" in types
        assert "cmdb_rel_ci" in types
        assert "incident" in types
        assert "problem" in types
        assert "change_request" in types
        assert "task_ci" in types
        assert all(r["method"] == "GET" for r in client.request_log)

        future = BASE_TIME + timedelta(hours=1)
        inc = await adapter.poll(since=future)
        assert inc == []


async def test_normaliser_cables_service_types_and_levels() -> None:
    settings = Settings(_env_file=None, embedder="hash")  # type: ignore[call-arg]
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
        raw = await NetBoxAdapter(nb_http).poll() + await ServiceNowAdapter(sn_http).poll()

    batch = Normaliser(settings).normalise(raw)
    assert batch.errors == []

    by_id = {e.id: e for e in batch.entities}
    # NetBox device maps to resource/device with site metadata and cable-derived edge
    dev = next(
        e for e in batch.entities if e.name == "man1-core-r1" and e.sources[0].system == "netbox"
    )
    assert dev.level == "resource"
    assert dev.kind == "device"
    assert dev.site == "MAN1"
    assert any(
        edge.rel == "connected_to" and edge.source and "netbox.cable:" in edge.source
        for edge in dev.edges
    )

    # Service instance references service type
    svc = by_id["ent:service.instance:nb-951"]
    assert svc.service_type_id == "ent:service.type:nb-901"
    assert any(
        e.target == "ent:service.type:nb-901" and e.type == "informational" for e in svc.edges
    )

    # ITSM records linked to CIs (including task_ci)
    inc = next(t for t in batch.itsm_records if t.ticket_id == "INC0001001")
    assert "ent:circuits.circuit:nb-701" in inc.ci_ids


async def test_reconciler_merges_dual_source_and_keeps_single_source() -> None:
    settings = Settings(_env_file=None, embedder="hash")  # type: ignore[call-arg]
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
        raw = await NetBoxAdapter(nb_http).poll() + await ServiceNowAdapter(sn_http).poll()

    batch = Normaliser(settings).normalise(raw)
    reconciled = Reconciler(settings).reconcile(batch.entities, batch.itsm_records)

    # man1-core-r1 present in both NetBox and ServiceNow -> merged into exactly one record
    man1_cores = [e for e in reconciled.entities if e.name == "man1-core-r1"]
    assert len(man1_cores) == 1
    merged = man1_cores[0]
    assert merged.single_source is False
    assert {s.system for s in merged.sources} == {"netbox", "servicenow"}

    # Unmatched ServiceNow-only CI is kept and flagged single_source=True
    legacy = next(e for e in reconciled.entities if e.name == "man1-legacy-fw1")
    assert legacy.single_source is True
    assert [s.system for s in legacy.sources] == ["servicenow"]

    # Incident CI refs remapped to the merged NetBox canonical ID
    inc = next(t for t in reconciled.itsm_records if t.ticket_id == "INC0001001")
    assert merged.id in inc.ci_ids


def test_normaliser_isolates_malformed_object() -> None:
    settings = Settings(_env_file=None, embedder="hash")  # type: ignore[call-arg]
    bad = SourceObject(
        system="servicenow",
        object_type="incident",
        source_id="bad-1",
        payload={"number": "INC-BAD"},  # missing short_description
    )
    good = SourceObject(
        system="netbox",
        object_type="dcim.device",
        source_id=999,
        payload={"id": 999, "name": "good-r1", "site": {"name": "MAN1"}},
    )
    batch = Normaliser(settings).normalise([bad, good])
    assert len(batch.entities) == 1
    assert len(batch.errors) == 1
    assert batch.errors[0].object_id == "bad-1"
