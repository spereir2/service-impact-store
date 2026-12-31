# Context managers

A context manager runs setup, then a block, then cleanup. The `with` statement is the synchronous form. `async with` is the asynchronous form. SIS uses both so clients, sessions, and transactions close even when an error occurs.

## `async with` on the HTTP client

```108:112:src/sis/ingestion/adapters/base.py
    async def __aenter__(self) -> ReadOnlyHttpClient:
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()
```

The poll endpoint uses that:

```642:645:src/sis/api/app.py
        async with (
            ReadOnlyHttpClient(base_url=ctx.settings.netbox_url) as nb_http,
            ReadOnlyHttpClient(base_url=ctx.settings.servicenow_url) as sn_http,
        ):
```

When the block ends, both clients close. Parentheses let one `async with` manage two managers.

## Transactions as nested context managers

```135:138:src/sis/versioning.py
            async with (
                client.start_session() as session,
                await session.start_transaction(),
            ):
```

`client.start_session()` is an async context manager that yields a session. `session.start_transaction()` is awaited to obtain another async context manager. Leaving the block commits if the body succeeded, or aborts if an exception escaped. Details are in [03-advanced/04-transactions-and-versioning.md](../03-advanced/04-transactions-and-versioning.md).

## Lifespan: `@asynccontextmanager`

```6:7:src/sis/api/app.py
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
```

```117:135:src/sis/api/app.py
    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        owns = client is None
        emb = embedder or build_embedder(cfg)
        mongo_client = client or create_mongo_client(cfg)
        mongo_db = db if db is not None else get_database(mongo_client, cfg)
        await ensure_collections_and_indexes(mongo_db, cfg)
        application.state.ctx = AppContext(
            mongo_client,
            mongo_db,
            cfg,
            emb,
            owns_client=owns,
        )
        try:
            yield
        finally:
            if owns:
                await mongo_client.close()
```

`@asynccontextmanager` turns a generator-style async function into an async context manager. Code before `yield` is startup. Code after `yield` is shutdown. FastAPI calls this around the life of the application.

The MCP server uses the same decorator and yields a `SisMcpTools` instance instead of `None`.

## pytest fixtures that `yield`

```101:105:tests/conftest.py
    try:
        yield client, db, settings
    finally:
        await client.drop_database(db_name)
        await client.close()
```

A fixture that `yield`s is a context manager for the test. Setup runs first; teardown runs after the test, including when the test fails.

## `contextlib.suppress`

```112:113:src/sis/db.py
            with contextlib.suppress(CollectionInvalid):
                await db.create_collection(name)
```

This is a synchronous `with`. It swallows only `CollectionInvalid`. The worker uses the async-friendly cousin `contextlib.suppress(TimeoutError)` around `wait_for` in the expiry loop.

## Change streams

```113:114:src/sis/worker/main.py
            async with stream_cm as stream:
                while not stop_event.is_set():
```

The stream is closed when the `async with` block exits, including after an `invalidate` event breaks the inner loop.

## Try this

Find every `async with` in `tests/test_api_and_worker.py` helper `_seed` and in the test body. For each one, name the resource being opened and what would leak if `aclose` were skipped.

Hints: [../exercises.md](../exercises.md#02-intermediate06-context-managers).

## Further reading

- [Python tutorial: context managers in classes](https://docs.python.org/3/reference/datamodel.html#with-statement-context-managers)
- [contextlib — Utilities for with-statement contexts](https://docs.python.org/3/library/contextlib.html)
- [PEP 343: The with statement](https://peps.python.org/pep-0343/)
- Next: [Decorators](07-decorators.md)
