# Decorators

A decorator is a callable applied with `@` above a function or class. It receives the function and returns a replacement, usually a wrapper that adds behaviour. SIS uses decorators from FastAPI, Pydantic, pytest, MCP, functools, and contextlib.

## Route decorators

```162:164:src/sis/api/app.py
    @application.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}
```

`@application.get("/health")` registers `health` as the handler for `GET /health`. The function stays callable; FastAPI also stores it in the routing table.

A longer form passes extra options:

```224:228:src/sis/api/app.py
    @application.post(
        "/sia/assessments",
        response_model=AssessmentResponse,
        dependencies=[Depends(check_api_key)],
    )
```

`response_model` asks FastAPI to validate and serialise the return value. `dependencies` runs `check_api_key` before the handler.

## Dependency decorator companion: `Depends`

`Depends` is not written as `@Depends`. It is a default value that FastAPI interprets:

```146:149:src/sis/api/app.py
    def check_api_key(
        x_api_key: str | None = Header(default=None),
        ctx: AppContext = Depends(get_ctx),
    ) -> None:
```

When a request arrives, FastAPI calls `get_ctx`, injects the result as `ctx`, and reads the `X-API-Key` header. Protected routes reject a missing, empty, or wrong key with 401. See [03-advanced/02-fastapi.md](../03-advanced/02-fastapi.md).

## `@property`

```35:37:src/sis/ingestion/adapters/netbox.py
    @property
    def system(self) -> str:
        return "netbox"
```

Accessing `adapter.system` calls the method. Protocols in this repo require properties for `system`, `model_id`, and `dims`.

## `@model_validator`

```77:78:src/sis/models/entity.py
    @model_validator(mode="after")
    def validate_impacting_edge_direction(self) -> EntityDocument:
```

Pydantic discovers methods marked with this decorator and runs them during validation. Covered with examples in [03-pydantic-models.md](03-pydantic-models.md).

## `@dataclass`

```28:29:src/sis/versioning.py
@dataclass(frozen=True)
class CommitResult:
```

This decorator rewrites the class. See [02-dataclasses.md](02-dataclasses.md).

## `@lru_cache`

```114:116:src/sis/config.py
@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
```

The wrapper stores the return value. The next call with the same arguments returns the cached object.

## `@asynccontextmanager`

Covered in [06-context-managers.md](06-context-managers.md). The decorator turns a function containing `yield` into an async context manager.

## `@mcp.tool()`

```264:265:src/sis/mcp/server.py
    @mcp.tool()
    async def agent_retrieve(
```

The MCP server registers the coroutine as a tool named `agent_retrieve`. The function's docstring becomes the tool description.

## pytest decorators

```59:60:tests/conftest.py
@pytest.fixture(scope="session")
def mongo_uri() -> Iterator[str]:
```

```26:26:tests/test_http_guard.py
@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
```

`@pytest.fixture` marks a setup function. `@pytest.mark.parametrize` runs the test once per method. See [12-pytest.md](12-pytest.md).

## How to read a stack of decorators

Read from the function upward, but remember the closest decorator is applied first. In this repo, decorated functions usually have a single decorator, which keeps the reading order simple.

## Try this

List every decorator used in `src/sis/mcp/server.py`. For each, name the library it comes from and what it registers or wraps.

Hints: [../exercises.md](../exercises.md#02-intermediate07-decorators).

## Further reading

- [Python tutorial: Decorators are a form of higher-order function; see](https://docs.python.org/3/glossary.html#term-decorator)
- [Primer on Python decorators](https://docs.python.org/3/howto/descriptor.html) (descriptors underpin `@property`)
- [FastAPI path operation decorators](https://fastapi.tiangolo.com/tutorial/first-steps/)
- Next: [Iterators and generators](08-iterators-and-generators.md)
