"""Pluggable SourceAdapter protocol and GET-only read-only HTTP client guard (D12)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, Field


class ReadOnlyViolationError(RuntimeError):
    """Raised whenever an outbound non-GET HTTP request targets a read-only source."""


class SourceObject(BaseModel):
    """Raw normalised envelope emitted by a read-only SourceAdapter."""

    system: str
    object_type: str
    source_id: str | int
    updated_at: datetime | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class _GetOnlyTransport(httpx.AsyncBaseTransport):
    """Transport wrapper that blocks non-GET methods to guarded source hosts."""

    def __init__(
        self,
        inner: httpx.AsyncBaseTransport,
        guarded_hosts: set[str],
        request_log: list[dict[str, str]],
    ) -> None:
        self._inner = inner
        self._guarded_hosts = guarded_hosts
        self._request_log = request_log

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host = (request.url.host or "").lower()
        method = request.method.upper()
        if (not self._guarded_hosts or host in self._guarded_hosts) and method != "GET":
            raise ReadOnlyViolationError(
                f"Blocked outbound {method} request to read-only source {request.url}"
            )
        self._request_log.append({"method": method, "url": str(request.url)})
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


class ReadOnlyHttpClient:
    """Async HTTP client that enforces GET-only access to configured source hosts."""

    def __init__(
        self,
        *,
        base_url: str = "",
        headers: dict[str, str] | None = None,
        guarded_hosts: set[str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 15.0,
    ) -> None:
        hosts: set[str] = {h.lower() for h in (guarded_hosts or set())}
        if base_url:
            parsed = urlparse(base_url)
            if parsed.hostname:
                hosts.add(parsed.hostname.lower())
        self.guarded_hosts = hosts
        self.request_log: list[dict[str, str]] = []
        inner = transport or httpx.AsyncHTTPTransport()
        guarded_transport = _GetOnlyTransport(inner, self.guarded_hosts, self.request_log)
        self._client = httpx.AsyncClient(
            base_url=base_url,
            headers=headers or {},
            transport=guarded_transport,
            timeout=timeout,
        )

    async def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        if method.upper() != "GET":
            full_url = f"{self._client.base_url}{url}" if not url.startswith("http") else url
            raise ReadOnlyViolationError(
                f"Blocked outbound {method.upper()} request to read-only source {full_url}"
            )
        return await self._client.request("GET", url, **kwargs)

    async def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("GET", url, **kwargs)

    async def post(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("POST", url, **kwargs)

    async def put(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("PUT", url, **kwargs)

    async def patch(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("PATCH", url, **kwargs)

    async def delete(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("DELETE", url, **kwargs)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> ReadOnlyHttpClient:
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()


class SourceAdapter(Protocol):
    """Protocol implemented by pluggable read-only inventory and ITSM adapters."""

    @property
    def system(self) -> str: ...

    async def poll(self, since: datetime | None = None) -> list[SourceObject]: ...

    def parse_webhook(self, payload: dict[str, Any]) -> list[SourceObject]: ...
