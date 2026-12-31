# FastAPI

FastAPI is the HTTP framework for the SIS API. The application factory is `create_app` in `src/sis/api/app.py`. Uvicorn loads the module-level `app` object.

This codebase does **not** use `APIRouter` or custom middleware. Routes are nested functions registered on one `FastAPI` instance. OpenAPI still works: visit `/docs` when the API is running.

## Factory and module-level app

```104:125:src/sis/api/app.py
def create_app(
    *,
    client: AsyncMongoClient[dict[str, Any]] | None = None,
    db: AsyncDatabase[dict[str, Any]] | None = None,
    settings: Settings | None = None,
    embedder: Embedder | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    if not cfg.api_key:
        raise RuntimeError(
            "SIS_API_KEY is required. Set a non-empty API key in the environment or settings."
        )
    if not cfg.netbox_webhook_secret:
        raise RuntimeError(
            "SIS_NETBOX_WEBHOOK_SECRET is required. "
            "Set a non-empty webhook secret in the environment or settings."
        )
    if not cfg.servicenow_webhook_secret:
        raise RuntimeError(
            "SIS_SERVICENOW_WEBHOOK_SECRET is required. "
            "Set a non-empty webhook secret in the environment or settings."
        )
```

Tests call `create_app(client=..., db=..., settings=..., embedder=...)` to inject fakes. Production uses the defaults. The factory refuses to build an app when `api_key` or either webhook HMAC secret is empty, so importing `sis.api.app` or starting Uvicorn requires non-empty `SIS_API_KEY`, `SIS_NETBOX_WEBHOOK_SECRET`, and `SIS_SERVICENOW_WEBHOOK_SECRET`.

```147:151:src/sis/api/app.py
    application = FastAPI(
        title="Service Impact Store",
        version="0.1.0",
        lifespan=lifespan,
    )
```

`title` and `version` appear in the OpenAPI document. `lifespan` is the startup/shutdown context manager from [02-intermediate/06-context-managers.md](../02-intermediate/06-context-managers.md).

```675:675:src/sis/api/app.py
app = create_app()
```

Compose starts `uvicorn sis.api.app:app`. Importing the module builds the default app, which is why Compose and the test suite both set `SIS_API_KEY` and both webhook HMAC secrets before that import.

## Shared state

```134:140:src/sis/api/app.py
        application.state.ctx = AppContext(
            mongo_client,
            mongo_db,
            cfg,
            emb,
            owns_client=owns,
        )
```

`AppContext` holds the MongoDB client, database, settings, embedder, and every service. Handlers receive it through dependency injection.

## Dependency injection

```153:154:src/sis/api/app.py
    def get_ctx(request: Request) -> AppContext:
        return cast(AppContext, request.app.state.ctx)
```

```182:183:src/sis/api/app.py
        at_version: int | None = Query(default=None),
        ctx: AppContext = Depends(get_ctx),
```

FastAPI sees `Depends(get_ctx)`, calls `get_ctx`, and passes the result as `ctx`. Handlers stay free of global lookups.

API-key checking is a dependency listed on the route:

```178:178:src/sis/api/app.py
    @application.get("/entities/{entity_id:path}/dependants", dependencies=[Depends(check_api_key)])
```

```156:170:src/sis/api/app.py
    def check_api_key(
        x_api_key: str | None = Header(default=None),
        ctx: AppContext = Depends(get_ctx),
    ) -> None:
        configured = ctx.settings.api_key
        presented = x_api_key or ""
        if (
            not configured
            or not presented
            or not hmac.compare_digest(
                presented.encode("utf-8"),
                configured.encode("utf-8"),
            )
        ):
            raise HTTPException(status_code=401, detail="Invalid API key")
```

`Header(default=None)` reads `X-API-Key` (FastAPI converts underscores to hyphens). Missing, empty, and wrong keys all raise 401. `hmac.compare_digest` avoids leaking key bytes through comparison timing. An earlier check used `x_api_key is not None` as a gate, so a request that omitted the header skipped authentication entirely. `/health` and `/metrics` omit this dependency. Webhook routes do not use it either; they verify HMAC instead.

Ruff is told that `Depends`, `Query`, and `Header` are safe in defaults:

```56:57:pyproject.toml
[tool.ruff.lint.flake8-bugbear]
extend-immutable-calls = ["fastapi.Depends", "fastapi.Query", "fastapi.Header"]
```

Without that, flake8-bugbear would warn about function calls in argument defaults.

## Path, query, and body parameters

```196:200:src/sis/api/app.py
    @application.get("/entities/{entity_id:path}", dependencies=[Depends(check_api_key)])
    async def get_entity(
        entity_id: str,
        at_version: int | None = Query(default=None),
        ctx: AppContext = Depends(get_ctx),
```

- `{entity_id:path}` allows slashes inside the id.
- `at_version` comes from the query string because it is not in the path and is not a Pydantic body model.
- `Query(default=None, alias="type")` on the dependants route exposes `?type=` while the Python parameter is `edge_type`.

POST bodies are Pydantic models:

```239:242:src/sis/api/app.py
    async def post_sia_assessment(
        req: SiaAssessmentRequest,
        ctx: AppContext = Depends(get_ctx),
    ) -> AssessmentResponse:
```

FastAPI parses JSON into `SiaAssessmentRequest` and returns 422 if validation fails.

## Response models and OpenAPI

```270:274:src/sis/api/app.py
    @application.get(
        "/assessments/{assessment_doc_id:path}",
        response_model=AssessmentResponse,
        dependencies=[Depends(check_api_key)],
    )
```

`response_model=AssessmentResponse` documents the response and filters output through that model. Because `AssessmentResponse` requires `freshness`, the OpenAPI schema shows the freshness block.

Some routes return plain dicts, for example `GET /entities/{id}` and `GET /health`. Those still appear in OpenAPI, with a looser schema.

`GET /metrics` returns a raw `Response` so Prometheus text is not JSON-encoded:

```595:599:src/sis/api/app.py
    @application.get("/metrics")
    async def get_metrics(ctx: AppContext = Depends(get_ctx)) -> Response:
        metrics = await compute_freshness_metrics(ctx.db)
        text = render_prometheus_metrics(metrics)
        return Response(content=text, media_type="text/plain; version=0.0.4; charset=utf-8")
```

## Errors

```203:204:src/sis/api/app.py
        if ent is None:
            raise HTTPException(status_code=404, detail=f"Entity not found: {entity_id}")
```

`HTTPException` becomes a JSON error body with that status. Frozen-outage mutations become 409. Invalid HMAC becomes 401.

## Route order

More specific paths are registered before greedier ones. `GET /outages/{outage_id:path}/estimates` is declared before `GET /outages/{outage_id:path}`. The `:path` converter would otherwise swallow `/estimates` as part of the id.

## Webhook handlers read raw bodies

```609:611:src/sis/api/app.py
        body = await request.body()
        if not verify_hmac_signature(body, x_hook_signature, ctx.settings.netbox_webhook_secret):
            raise HTTPException(status_code=401, detail="Invalid NetBox webhook HMAC signature")
```

HMAC must use the exact bytes. Parsing JSON first and re-encoding would be unsafe. After verification, `await request.json()` parses the payload.

## Try this

Pick `POST /ingestion/poll`. Trace how `use_hwm` enters the handler, how the two HTTP clients are opened, and which fields of `CommitResult` are copied into the JSON response.

Hints: [../exercises.md](../exercises.md#03-advanced02-fastapi).

## Further reading

- [FastAPI tutorial](https://fastapi.tiangolo.com/tutorial/)
- [Dependencies](https://fastapi.tiangolo.com/tutorial/dependencies/)
- [Query parameters](https://fastapi.tiangolo.com/tutorial/query-params/)
- [Request body](https://fastapi.tiangolo.com/tutorial/body/)
- [Response model](https://fastapi.tiangolo.com/tutorial/response-model/)
- [Lifespan events](https://fastapi.tiangolo.com/advanced/events/)
- [Handling errors](https://fastapi.tiangolo.com/tutorial/handling-errors/)
- Next: [Change streams and the worker](03-change-streams-and-worker.md)
