# Iterators and generators

An **iterable** is anything you can loop over. An **iterator** produces items one at a time. A **generator** is a function that uses `yield` to produce items lazily. SIS mostly consumes iterators from MongoDB and pytest; it rarely writes generator functions of its own.

## `for` consumes an iterable

```44:44:src/sis/ingestion/adapters/netbox.py
        for obj_type, path in NETBOX_ENDPOINTS:
```

Tuples, lists, dicts, and sets are iterable. `dict.items()` returns an iterable of pairs:

```127:127:src/sis/ingestion/webhooks.py
        for system, objs in snapshot.items():
```

## `async for` consumes an async iterator

PyMongo async cursors are async iterables. You cannot use a plain `for` on them:

```166:168:src/sis/ingestion/runner.py
            async for doc in cursor:
                ent = EntityDocument.model_validate(doc)
                existing_entities[ent.id] = ent
```

Each `await` for the next document is hidden inside `async for`. The same pattern appears when listing assessments:

```306:307:src/sis/api/app.py
        async for doc in ctx.db["engine_assessments"].find(query):
            asm = EngineAssessmentDocument.model_validate(doc)
```

Search-index listing uses an async comprehension, which is still async iteration:

```241:241:src/sis/db.py
        existing_search = [idx.get("name") async for idx in await col.list_search_indexes()]
```

`await col.list_search_indexes()` returns an async cursor; the comprehension drains it.

## `yield` in this codebase

SIS does not define generator functions that `yield` a stream of domain objects. `yield` appears in two roles:

1. **Context managers and fixtures**, where `yield` separates setup from teardown. See [06-context-managers.md](06-context-managers.md).
2. **Lifespan handlers** in FastAPI and MCP.

```142:142:src/sis/api/app.py
            yield
```

```69:70:tests/conftest.py
        yield override
        return
```

The session fixture `mongo_uri` yields a URI string to every test that needs MongoDB, then stops the container.

## `Iterator` and `AsyncIterator` as types

```64:64:tests/conftest.py
def mongo_uri() -> Iterator[str]:
```

A synchronous fixture that yields is typed as `Iterator[str]`.

```92:92:tests/conftest.py
async def mongo_env(mongo_uri: str) -> AsyncIterator[MongoEnv]:
```

An async fixture that yields is typed as `AsyncIterator[MongoEnv]`.

```128:128:src/sis/api/app.py
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
```

The lifespan yields `None` once.

## `zip` is an iterator

```119:119:src/sis/impact/parsers.py
        for src, dst in zip(ordered_refs, ordered_refs[1:], strict=False):
```

`zip` pairs neighbouring refs: first with second, second with third, and so on. `ordered_refs[1:]` is the list shifted by one. `strict=False` allows the two arguments to differ in length; the shorter one ends the loop. That is how a path becomes a list of edges.

## `enumerate` and `reversed`

These built-ins do not appear in the current SIS sources. Index-based loops use `range` when needed, for example bigrams in the hash embedder:

```57:58:src/sis/rag/embed.py
        for i in range(len(tokens) - 1):
            features.append(f"{tokens[i]}_{tokens[i + 1]}")
```

## Try this

In `src/sis/db.py` `ensure_collections_and_indexes`, find the `for name in ALL_COLLECTIONS` loop and the `async for` over search indexes. Why is one a normal `for` and the other `async for`?

Hints: [../exercises.md](../exercises.md#02-intermediate08-iterators-and-generators).

## Further reading

- [Python tutorial: Iterators](https://docs.python.org/3/tutorial/classes.html#iterators)
- [Python tutorial: Generators](https://docs.python.org/3/tutorial/classes.html#generators)
- [Built-in `zip`](https://docs.python.org/3/library/functions.html#zip)
- [PEP 492: `async for`](https://peps.python.org/pep-0492/)
- Next: [Logging](09-logging.md)
