# httpx

httpx is an HTTP client with a requests-like API and first-class async support. SIS uses `httpx.AsyncClient` to poll NetBox and ServiceNow, and tests use `httpx.ASGITransport` to call FastAPI apps in-process.

## The read-only wrapper

SIS must not write to inventory sources. `ReadOnlyHttpClient` owns an `AsyncClient` and refuses non-GET methods:

```75:80:src/sis/ingestion/adapters/base.py
        self._client = httpx.AsyncClient(
            base_url=base_url,
            headers=headers or {},
            transport=guarded_transport,
            timeout=timeout,
        )
```

- `base_url` lets callers pass paths such as `"/api/dcim/devices/"`.
- `timeout=15.0` is seconds.
- `transport=guarded_transport` inserts the GET-only guard in front of the real transport.

```90:91:src/sis/ingestion/adapters/base.py
    async def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return await self.request("GET", url, **kwargs)
```

The adapter then:

```53:59:src/sis/ingestion/adapters/netbox.py
                    await self._http.get(next_url, params=params)
                    if first_page
                    else await self._http.get(next_url)
                )
                first_page = False
                resp.raise_for_status()
                body = resp.json()
```

- `params=` becomes the query string.
- `raise_for_status()` raises if the status is 4xx or 5xx.
- `resp.json()` parses the body as JSON.

## Custom transport

```40:48:src/sis/ingestion/adapters/base.py
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host = (request.url.host or "").lower()
        method = request.method.upper()
        if (not self._guarded_hosts or host in self._guarded_hosts) and method != "GET":
            raise ReadOnlyViolationError(
                f"Blocked outbound {method} request to read-only source {request.url}"
            )
        self._request_log.append({"method": method, "url": str(request.url)})
        return await self._inner.handle_async_request(request)
```

A transport is the object that actually sends a request. Wrapping it means even a mistaken `self._client.post(...)` would be blocked, not only the public `post` method.

## MockTransport in unit tests

```12:18:tests/test_http_guard.py
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True, "path": str(request.url.path)})

    async with ReadOnlyHttpClient(
        base_url="http://netbox.local",
        transport=httpx.MockTransport(handler),
    ) as client:
```

`MockTransport` never opens a socket. The handler inspects the request and returns a fake response. That is how the GET-only tests run without NetBox.

## ASGITransport in integration tests

```62:66:tests/test_api_and_worker.py
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://sis-api",
            headers={"X-API-Key": settings.api_key},
        ) as api,
```

`ASGITransport` sends the request into the FastAPI app directly. Combined with `create_app(...)` and injected MongoDB fixtures, tests exercise real routes without binding port 8000. Protected routes need `X-API-Key`; the fixture key lives on `settings.api_key`.

The same pattern talks to mock NetBox and ServiceNow apps in `_seed`.

## The demo script

```33:39:scripts/demo_e2e.py
    async with httpx.AsyncClient(
        base_url=base_url,
        timeout=30.0,
        headers={"X-API-Key": api_key},
    ) as client:
        # 0. Health check
        r = await client.get("/health")
```

The demo uses a real TCP client against Compose. It reads `SIS_API_KEY` and `SIS_NETBOX_WEBHOOK_SECRET` from the environment, exits if either value is empty, and sends the API key on every request as `X-API-Key`. `/health` itself does not require the header; later demo calls to protected routes do. Webhook posts send raw bytes so the HMAC matches the body the server reads:

```148:152:scripts/demo_e2e.py
        wr = await client.post(
            "/webhooks/netbox",
            content=raw_body,
            headers={"Content-Type": "application/json", "X-Hook-Signature": f"sha256={sig}"},
        )
```

`content=raw_body` sends those exact bytes. `json=wh_payload` would re-serialise and could change spacing, which would break the signature.

## URL parsing

```7:7:src/sis/ingestion/adapters/base.py
from urllib.parse import urlparse
```

```67:70:src/sis/ingestion/adapters/base.py
        if base_url:
            parsed = urlparse(base_url)
            if parsed.hostname:
                hosts.add(parsed.hostname.lower())
```

The guarded host set is derived from `base_url` so the transport knows which hosts are read-only sources.

## Try this

Read `NetBoxAdapter.poll` and list every httpx call. Then read `ServiceNowAdapter.poll` and compare pagination: NetBox follows `body["next"]`, ServiceNow increments `sysparm_offset`.

Hints: [../exercises.md](../exercises.md#02-intermediate11-httpx).

## Further reading

- [HTTPX](https://www.python-httpx.org/)
- [Async support](https://www.python-httpx.org/async/)
- [Transports](https://www.python-httpx.org/advanced/transports/)
- Next: [pytest](12-pytest.md)
