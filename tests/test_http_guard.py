"""Unit tests for the GET-only HTTP client guard (task 2.2)."""

from __future__ import annotations

import httpx
import pytest

from sis.ingestion.adapters.base import ReadOnlyHttpClient, ReadOnlyViolationError


async def test_read_only_client_allows_get_and_logs_only_gets() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True, "path": str(request.url.path)})

    async with ReadOnlyHttpClient(
        base_url="http://netbox.local",
        transport=httpx.MockTransport(handler),
    ) as client:
        resp = await client.get("/api/dcim/devices/")
        assert resp.status_code == 200
        assert resp.json()["ok"] is True
        assert len(client.request_log) == 1
        assert all(entry["method"] == "GET" for entry in client.request_log)


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
async def test_read_only_client_blocks_non_get_methods(method: str) -> None:
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200)

    async with ReadOnlyHttpClient(
        base_url="http://servicenow.local",
        transport=httpx.MockTransport(handler),
    ) as client:
        with pytest.raises(ReadOnlyViolationError, match=method):
            await client.request(method, "/api/now/table/incident")
        assert called is False
        assert client.request_log == []
