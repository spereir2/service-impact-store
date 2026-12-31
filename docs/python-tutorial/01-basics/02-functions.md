# Functions

A function is a named block of code. SIS uses functions for small helpers and methods on classes for behaviour that needs stored state. This chapter stays with plain functions. Classes arrive in [02-intermediate/01-classes.md](../02-intermediate/01-classes.md).

## Defining and calling

```30:32:src/sis/models/common.py
def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(UTC)
```

- `def utc_now()` names the function.
- `() -> datetime` is a type hint: no arguments, returns a `datetime`. See [08-type-hints-basics.md](08-type-hints-basics.md).
- The docstring explains the contract. [PEP 257](https://peps.python.org/pep-0257/) describes that convention.
- `return` sends a value back to the caller.

Call it as `utc_now()`. Models use it as a default factory so each new document gets a fresh timestamp rather than one timestamp captured at import time:

```40:40:src/sis/models/entity.py
    raised_at: datetime = Field(default_factory=utc_now)
```

## Parameters, defaults, and keyword-only arguments

```63:77:src/sis/versioning.py
async def commit_run(
    client: AsyncMongoClient[dict[str, Any]],
    db: AsyncDatabase[dict[str, Any]],
    *,
    source: str,
    mode: str = "poll",
    entity_upserts: list[EntityDocument] | None = None,
    itsm_upserts: list[ItsmRecordDocument] | None = None,
    errors: list[IngestionError] | None = None,
    objects_processed: int | None = None,
    high_water_mark: Any = None,
    run_id: str | None = None,
    on_before_commit: Callable[[AsyncClientSession, int], Awaitable[None]] | None = None,
    max_retries: int = 8,
) -> CommitResult:
```

Read this signature in three parts:

1. `client` and `db` are positional-or-keyword. Callers usually pass them by position.
2. The bare `*` means every parameter after it is **keyword-only**. You must write `source="netbox"`, not pass `source` as a third positional argument. That makes long call sites readable.
3. Defaults such as `mode: str = "poll"` apply when the caller omits the argument.

The same pattern appears on HTTP helpers:

```57:65:src/sis/ingestion/adapters/base.py
    def __init__(
        self,
        *,
        base_url: str = "",
        headers: dict[str, str] | None = None,
        guarded_hosts: set[str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 15.0,
    ) -> None:
```

Here even `base_url` is keyword-only. `ReadOnlyHttpClient(base_url=ctx.settings.netbox_url)` is the intended call.

## Mutable defaults are avoided

A default of `[]` would be shared across calls. SIS uses `None` and then substitutes a new list inside the function:

```88:90:src/sis/versioning.py
    entities = entity_upserts or []
    itsm_records = itsm_upserts or []
    run_errors = errors or []
```

`x or []` means: if `x` is `None` (or another falsy value), use a fresh empty list. Pydantic fields use `Field(default_factory=list)` for the same reason; see [02-intermediate/03-pydantic-models.md](../02-intermediate/03-pydantic-models.md).

## Nested functions

A function can be defined inside another function. FastAPI uses that so route handlers close over the application object:

```153:154:src/sis/api/app.py
    def get_ctx(request: Request) -> AppContext:
        return cast(AppContext, request.app.state.ctx)
```

`get_ctx` lives inside `create_app`. It can see `application` from the enclosing scope. Nested functions also appear in the worker:

```131:133:src/sis/worker/main.py
        async def _on_meta(full: dict[str, Any]) -> None:
            if "version" in full:
                await self.handle_meta_version_advance(int(full["version"]))
```

## `*args` and `**kwargs`

`**kwargs` collects extra keyword arguments into a dictionary. The read-only HTTP client forwards them to httpx:

```82:88:src/sis/ingestion/adapters/base.py
    async def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        if method.upper() != "GET":
            full_url = f"{self._client.base_url}{url}" if not url.startswith("http") else url
            raise ReadOnlyViolationError(
                f"Blocked outbound {method.upper()} request to read-only source {full_url}"
            )
        return await self._client.request("GET", url, **kwargs)
```

A caller can write `await client.get("/api/dcim/devices/", params=params)` and `params` travels through `**kwargs`.

`*args` collects extra positional arguments. The async context-manager exit method accepts whatever the runtime passes and ignores the details:

```111:112:src/sis/ingestion/adapters/base.py
    async def __aexit__(self, *args: object) -> None:
        await self.aclose()
```

## Lambdas

A `lambda` is a tiny anonymous function. SIS uses them as sort keys:

```126:126:src/sis/impact/propagate.py
        key=lambda e: (LEVEL_ORDER[e.level], e.id),
```

`sorted(..., key=lambda e: ...)` calls the lambda once per entity and sorts by the returned tuple: level rank first, then id.

## Leading underscores

Names such as `_parse_iso` or `_entity_material_fingerprint` are module-private by convention. Python does not enforce that. It signals "used inside this module". Public functions such as `commit_run` have no underscore.

## Try this

Find three functions in `src/sis/impact/score.py`. For each one, write down its parameters, return type, and whether any argument is keyword-only.

Hints: [../exercises.md](../exercises.md#01-basics02-functions).

## Further reading

- [Python tutorial: Defining functions](https://docs.python.org/3/tutorial/controlflow.html#defining-functions)
- [Python tutorial: More on defining functions](https://docs.python.org/3/tutorial/controlflow.html#more-on-defining-functions)
- [PEP 3102: Keyword-only arguments](https://peps.python.org/pep-3102/)
- [PEP 257: Docstring conventions](https://peps.python.org/pep-0257/)
- Next: [Data types and collections](03-data-types-and-collections.md)
