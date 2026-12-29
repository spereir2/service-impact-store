"""Mock NetBox REST API server with pagination, last_updated__gte, and /trace/ (task 2.1)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Query, Request

from tests.fixtures.nexfibre import NexFibreDataset, build_nexfibre_dataset


def _parse_iso(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def _paginate(
    items: list[dict[str, Any]],
    request: Request,
    limit: int,
    offset: int,
    last_updated_gte: str | None,
) -> dict[str, Any]:
    filtered = items
    if last_updated_gte:
        cutoff = _parse_iso(last_updated_gte)
        filtered = [i for i in items if _parse_iso(i["last_updated"]) >= cutoff]

    total = len(filtered)
    page = filtered[offset : offset + limit]

    base_url = str(request.url).split("?")[0]
    next_url: str | None = None
    prev_url: str | None = None
    if offset + limit < total:
        params: dict[str, Any] = {"limit": limit, "offset": offset + limit}
        if last_updated_gte:
            params["last_updated__gte"] = last_updated_gte
        next_url = f"{base_url}?{urlencode(params)}"
    if offset > 0:
        params = {"limit": limit, "offset": max(0, offset - limit)}
        if last_updated_gte:
            params["last_updated__gte"] = last_updated_gte
        prev_url = f"{base_url}?{urlencode(params)}"

    return {"count": total, "next": next_url, "previous": prev_url, "results": page}


def create_netbox_mock(dataset: NexFibreDataset | None = None) -> FastAPI:
    data = dataset or build_nexfibre_dataset()
    api = FastAPI(title="NetBox Mock", version="0.1.0")
    api.state.dataset = data

    @api.get("/api/status/")
    async def status() -> dict[str, str]:
        return {"status": "ok", "source": "netbox-mock"}

    @api.get("/api/dcim/sites/")
    async def list_sites(
        request: Request,
        limit: int = Query(default=25, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        last_updated__gte: str | None = None,
    ) -> dict[str, Any]:
        return _paginate(data.sites, request, limit, offset, last_updated__gte)

    @api.get("/api/dcim/devices/")
    async def list_devices(
        request: Request,
        limit: int = Query(default=25, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        last_updated__gte: str | None = None,
    ) -> dict[str, Any]:
        return _paginate(data.devices, request, limit, offset, last_updated__gte)

    @api.get("/api/dcim/interfaces/")
    async def list_interfaces(
        request: Request,
        limit: int = Query(default=25, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        last_updated__gte: str | None = None,
    ) -> dict[str, Any]:
        return _paginate(data.interfaces, request, limit, offset, last_updated__gte)

    @api.get("/api/dcim/interfaces/{interface_id}/trace/")
    async def trace_interface(interface_id: int) -> list[list[Any]]:
        """Return NetBox-format 3-tuple trace segments: [near_end, cable, far_end]."""
        for cable in data.cables:
            a_term = cable["a_terminations"][0]["object"]
            b_term = cable["b_terminations"][0]["object"]
            if a_term["id"] == interface_id:
                return [
                    [
                        [a_term],
                        [{"id": cable["id"], "label": cable["label"]}],
                        [b_term],
                    ]
                ]
            if b_term["id"] == interface_id:
                return [
                    [
                        [b_term],
                        [{"id": cable["id"], "label": cable["label"]}],
                        [a_term],
                    ]
                ]
        raise HTTPException(status_code=404, detail=f"No trace for interface {interface_id}")

    @api.get("/api/dcim/cables/")
    async def list_cables(
        request: Request,
        limit: int = Query(default=25, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        last_updated__gte: str | None = None,
    ) -> dict[str, Any]:
        return _paginate(data.cables, request, limit, offset, last_updated__gte)

    @api.get("/api/circuits/circuits/")
    async def list_circuits(
        request: Request,
        limit: int = Query(default=25, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        last_updated__gte: str | None = None,
    ) -> dict[str, Any]:
        return _paginate(data.circuits, request, limit, offset, last_updated__gte)

    @api.get("/api/ipam/ip-addresses/")
    async def list_ip_addresses(
        request: Request,
        limit: int = Query(default=25, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        last_updated__gte: str | None = None,
    ) -> dict[str, Any]:
        return _paginate(data.ip_addresses, request, limit, offset, last_updated__gte)

    @api.get("/api/plugins/service-catalog/service-types/")
    async def list_service_types(
        request: Request,
        limit: int = Query(default=25, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        last_updated__gte: str | None = None,
    ) -> dict[str, Any]:
        return _paginate(data.service_types, request, limit, offset, last_updated__gte)

    @api.get("/api/ipam/services/")
    async def list_services(
        request: Request,
        limit: int = Query(default=25, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        last_updated__gte: str | None = None,
    ) -> dict[str, Any]:
        return _paginate(data.services, request, limit, offset, last_updated__gte)

    return api


app = create_netbox_mock()
