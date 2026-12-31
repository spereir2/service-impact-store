# Classes

A class is a blueprint for objects that bundle data and behaviour. SIS services are classes: `IngestionRunner`, `GraphRepository`, `AssessmentService`, `ChangeStreamWorker`, and others.

## Defining a class

```72:87:src/sis/ingestion/runner.py
class IngestionRunner:
    """Orchestrates read-only ingestion runs and run-time state updates into Zone 1."""

    def __init__(
        self,
        client: AsyncMongoClient[dict[str, Any]],
        db: AsyncDatabase[dict[str, Any]],
        settings: Settings,
        embedder: Embedder,
    ) -> None:
        self._client = client
        self._db = db
        self._settings = settings
        self._embedder = embedder
        self._normaliser = Normaliser(settings)
        self._reconciler = Reconciler(settings)
```

- `class IngestionRunner:` starts the definition.
- `__init__` runs when you write `IngestionRunner(client, db, settings, embedder)`.
- `self` is the instance being created. Attributes stored on `self` live as long as the object.
- Leading underscores (`self._db`) mark attributes as internal.

The runner then exposes methods such as `run_poll` and `ingest_source_objects`. A method is a function whose first parameter is `self`.

## Instance versus class

```python
runner = IngestionRunner(client, db, settings, embedder)
result = await runner.run_poll([nb, sn], use_hwm=False)
```

`IngestionRunner` is the class. `runner` is one instance. Two runners could exist with different databases; tests rely on that.

## Inheritance

Custom exceptions inherit from built-in ones:

```15:16:src/sis/outages/freeze.py
class OutageFrozenError(RuntimeError):
    """Raised when attempting to mutate a frozen outage envelope."""
```

`OutageFrozenError` *is a* `RuntimeError`, so `except RuntimeError` would catch it, and `except OutageFrozenError` catches only this case. The API catches the specific type and returns HTTP 409.

httpx transport wrapping also uses inheritance:

```27:38:src/sis/ingestion/adapters/base.py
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
```

`_GetOnlyTransport` subclasses `httpx.AsyncBaseTransport` and overrides `handle_async_request`. That is classical inheritance: reuse the parent's interface, replace one method.

Embedders use a lighter form. `CountingEmbedder` in tests subclasses `HashEmbedder` and overrides `embed_one` to count calls:

```31:38:tests/test_embed.py
class CountingEmbedder(HashEmbedder):
    def __init__(self, dims: int = 1024) -> None:
        super().__init__(dims=dims, model_id="counting-hash")
        self.calls = 0

    def embed_one(self, text: str) -> list[float]:
        self.calls += 1
        return super().embed_one(text)
```

`super().__init__(...)` runs the parent constructor. `super().embed_one(text)` reuses the parent implementation after incrementing the counter.

## Composition over inheritance for services

Most SIS services do **not** inherit from each other. `AssessmentService` *has a* `ProjectionService`:

```39:43:src/sis/impact/assessments.py
    def __init__(self, db: AsyncDatabase[dict[str, Any]], settings: Settings) -> None:
        self._db = db
        self._settings = settings
        self._parser = SiaPayloadParser()
        self._projections = ProjectionService(db, settings)
```

That is composition: one object holds another and delegates work to it. The API's `AppContext` is the largest example; it constructs every service the HTTP layer needs.

## Properties

A `@property` looks like an attribute but runs a method:

```35:37:src/sis/ingestion/adapters/netbox.py
    @property
    def system(self) -> str:
        return "netbox"
```

Callers write `adapter.system`, not `adapter.system()`. The `SourceAdapter` protocol requires this property. Decorators are covered in [07-decorators.md](07-decorators.md).

## Dunder methods

Names with double underscores are protocol hooks. `ReadOnlyHttpClient` implements async context-manager hooks:

```108:112:src/sis/ingestion/adapters/base.py
    async def __aenter__(self) -> ReadOnlyHttpClient:
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()
```

`async with ReadOnlyHttpClient(...) as client:` calls those methods. See [06-context-managers.md](06-context-managers.md).

## Try this

Open `src/sis/api/app.py` and read `AppContext.__init__` (lines 72–100). List the service objects it stores. Which of those objects themselves construct further helpers?

Hints: [../exercises.md](../exercises.md#02-intermediate01-classes).

## Further reading

- [Python tutorial: Classes](https://docs.python.org/3/tutorial/classes.html)
- [Language reference: Class definitions](https://docs.python.org/3/reference/compound_stmts.html#class-definitions)
- [Data model: special method names](https://docs.python.org/3/reference/datamodel.html#special-method-names)
- Next: [Dataclasses](02-dataclasses.md)
