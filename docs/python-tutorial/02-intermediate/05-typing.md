# Typing: Literal, unions, generics, Protocols

This chapter builds on [01-basics/08-type-hints-basics.md](../01-basics/08-type-hints-basics.md). SIS uses a small, consistent subset of the typing toolbox.

## `Literal` instead of Enum

```10:15:src/sis/models/common.py
EntityLevel = Literal[
    "resource",
    "network_service",
    "customer_service",
    "customer_topology",
]
```

`EntityLevel` is a type alias. A value of that type must be one of those four strings. Pydantic enforces it at runtime; mypy enforces it statically.

The same pattern appears for edge types, severities, outage kinds, freshness status, and SIA formats. There is no `enum.Enum` in this repository. `Literal` keeps the stored MongoDB values as plain strings, which is convenient for queries such as `{"status": "active"}`.

A function can return a narrowed literal:

```98:98:src/sis/versioning.py
    final_status: Literal["succeeded", "partial"] = "partial" if run_errors else "succeeded"
```

## Unions with `|`

```44:44:src/sis/models/impact.py
    raw_payload: dict[str, Any] | list[Any]
```

An SIA payload may be a JSON object or a JSON array (NetBox traces and flat lists). The parser branches on `isinstance(payload, list)`.

```42:42:src/sis/versioning.py
    session: AsyncClientSession | None = None,
```

Optional session: pass one when already inside a transaction, otherwise `None`.

## Generics on library types

```36:38:src/sis/db.py
def create_mongo_client(settings: Settings) -> AsyncMongoClient[dict[str, Any]]:
    """Create a PyMongo AsyncMongoClient from Settings."""
    return AsyncMongoClient(settings.mongo_uri, tz_aware=True)
```

`AsyncMongoClient[dict[str, Any]]` means documents are dicts with string keys and arbitrary values. After `model_validate`, the code works with Pydantic objects rather than raw dicts.

MCP uses a generic server type:

```224:224:src/sis/mcp/server.py
) -> MCPServer[SisMcpTools]:
```

The type argument is the lifespan context object. Tool handlers receive `Context[SisMcpTools, Any]`.

## `Callable` and `Awaitable`

```75:75:src/sis/versioning.py
    on_before_commit: Callable[[AsyncClientSession, int], Awaitable[None]] | None = None,
```

Read this from the inside out:

- `Callable[[AsyncClientSession, int], ...]` — a function taking a session and an int.
- `Awaitable[None]` — calling it returns something you can `await`, and the awaited result is `None`.
- `| None` — the hook is optional.

`commit_run` awaits it inside the transaction if provided:

```220:221:src/sis/versioning.py
                if on_before_commit is not None:
                    await on_before_commit(session, new_version)
```

## `Protocol`: structural typing

```17:28:src/sis/rag/embed.py
class Embedder(Protocol):
    """Protocol implemented by Voyage, local, and deterministic hash embedders."""

    @property
    def model_id(self) -> str: ...

    @property
    def dims(self) -> int: ...

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_one(self, text: str) -> list[float]: ...
```

A protocol lists required attributes and methods. `HashEmbedder` does not inherit from `Embedder`. It matches because it has `model_id`, `dims`, `embed`, and `embed_one`. That is structural typing (PEP 544).

`SourceAdapter` is the other protocol:

```115:123:src/sis/ingestion/adapters/base.py
class SourceAdapter(Protocol):
    """Protocol implemented by pluggable read-only inventory and ITSM adapters."""

    @property
    def system(self) -> str: ...

    async def poll(self, since: datetime | None = None) -> list[SourceObject]: ...

    def parse_webhook(self, payload: dict[str, Any]) -> list[SourceObject]: ...
```

`IngestionRunner.run_poll` accepts `list[SourceAdapter]`. Both `NetBoxAdapter` and `ServiceNowAdapter` qualify.

The `...` in a protocol body means "no implementation here". It is not the tuple ellipsis from `tuple[str, ...]`, though they look similar.

## `cast` when the checker cannot see the proof

```66:69:src/sis/ingestion/normalise.py
def _valid_role(raw: Any) -> RuntimeRole:
    if raw in ("active", "standby", "none"):
        return cast(RuntimeRole, raw)
    return "active"
```

After the membership test, a human knows `raw` is a `RuntimeRole`. mypy still sees `Any`. `cast(RuntimeRole, raw)` tells the checker the narrower type. `cast` does not convert the value at runtime.

```154:154:src/sis/api/app.py
        return cast(AppContext, request.app.state.ctx)
```

FastAPI's `app.state` is dynamically typed. The lifespan handler stored an `AppContext` there; `cast` records that fact.

## `Sequence` for read-only lists

```26:26:src/sis/rag/embed.py
    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...
```

`Sequence[str]` accepts a list or a tuple. The embedder only needs to iterate, not append.

## `TypedDict` and `TypeVar`

This codebase does not define `TypedDict` or custom `TypeVar`s. Dicts that cross boundaries are either `dict[str, Any]` or Pydantic models.

## Try this

Read `build_embedder` in `src/sis/rag/embed.py` lines 178–191. What is the return type, and why can it return three different classes?

Hints: [../exercises.md](../exercises.md#02-intermediate05-typing).

## Further reading

- [typing — Support for type hints](https://docs.python.org/3/library/typing.html)
- [PEP 544: Protocols](https://peps.python.org/pep-0544/)
- [PEP 586: Literal types](https://peps.python.org/pep-0586/)
- [PEP 604: `X | Y` unions](https://peps.python.org/pep-0604/)
- Next: [Context managers](06-context-managers.md)
