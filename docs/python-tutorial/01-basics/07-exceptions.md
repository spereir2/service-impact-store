# Exceptions

When something goes wrong, Python can **raise** an exception. If nothing **catches** it, the current function stops and the error travels up the call stack. SIS uses exceptions for invalid input, missing records, frozen outages, and forbidden HTTP methods.

## Raising

```13:14:src/sis/ingestion/adapters/base.py
class ReadOnlyViolationError(RuntimeError):
    """Raised whenever an outbound non-GET HTTP request targets a read-only source."""
```

A custom exception is a class that inherits from a built-in exception. `RuntimeError` is a reasonable base for "this operation is not allowed". Raising it looks like this:

```83:87:src/sis/ingestion/adapters/base.py
        if method.upper() != "GET":
            full_url = f"{self._client.base_url}{url}" if not url.startswith("http") else url
            raise ReadOnlyViolationError(
                f"Blocked outbound {method.upper()} request to read-only source {full_url}"
            )
```

`raise` immediately leaves the function. The caller decides whether to catch it.

Other custom errors in the repo:

- `OutageFrozenError` in `src/sis/outages/freeze.py` — mutating a frozen envelope.
- Built-in `KeyError` — a missing outage or entity, later turned into HTTP 404.
- Built-in `ValueError` — malformed webhook payloads or invalid embedder settings.
- Built-in `HTTPException` — FastAPI's way to return an error status.

## Catching

```122:129:src/sis/ingestion/normalise.py
            except Exception as exc:
                errors.append(
                    IngestionError(
                        object_id=str(obj.source_id),
                        object_type=obj.object_type,
                        error=str(exc),
                    )
                )
```

This is a deliberate broad catch: one bad source object becomes an `IngestionError` on the batch, and the loop continues. The run can still succeed as `partial`. Catching `Exception` is usually too wide; here it is the isolation policy.

A narrower catch names the type:

```104:105:src/sis/ingestion/webhooks.py
        except DuplicateKeyError:
            return WebhookEnqueueResult(accepted=False, duplicate=True, delivery_key=key)
```

If MongoDB rejects a duplicate `_id`, the webhook is treated as a replay, not as a crash.

## `try` / `except` / `else` is unused; `try` / `finally` is common

Cleanup uses `try` / `finally` so the close happens whether the body succeeded or failed:

```141:145:src/sis/api/app.py
        try:
            yield
        finally:
            if owns:
                await mongo_client.close()
```

The `yield` is the lifespan of the FastAPI app. After shutdown, the client is closed if this process created it. Context managers, covered in [02-intermediate/06-context-managers.md](../02-intermediate/06-context-managers.md), package the same idea.

## Re-raising and chaining

```245:248:src/sis/db.py
            except OperationFailure as exc:
                # Ignore "Index already exists" race (code 68 / IndexAlreadyExists)
                if exc.code != 68:
                    raise
```

Bare `raise` re-raises the same exception. That preserves the original traceback.

When translating an exception, `raise ... from exc` keeps the cause:

```502:503:src/sis/api/app.py
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
```

The HTTP layer converts a missing record into a 404, and the original `KeyError` remains attached as `__cause__`.

Optional imports use the same pattern:

```100:105:src/sis/rag/embed.py
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:
                raise RuntimeError(
                    "LocalEmbedder requires the 'local-embed' extra (uv sync --extra local-embed)."
                ) from exc
```

## Suppressing expected errors

```111:113:src/sis/db.py
        if name not in existing:
            with contextlib.suppress(CollectionInvalid):
                await db.create_collection(name)
```

`contextlib.suppress(CollectionInvalid)` means: if collection creation races and MongoDB says the collection already exists, ignore that specific error. Other exceptions still propagate.

## Assertions

```59:60:src/sis/versioning.py
    assert doc is not None
    return int(doc["version"])
```

`assert` documents an invariant the author believes cannot fail after an upsert. It is not a substitute for validating user input. User input is validated with Pydantic or explicit `ValueError`.

## Try this

Read `tests/test_http_guard.py` lines 26–42. Which exception does the test expect, and how does `pytest.raises` relate to `raise` in the client?

Hints: [../exercises.md](../exercises.md#01-basics07-exceptions).

## Further reading

- [Python tutorial: Errors and exceptions](https://docs.python.org/3/tutorial/errors.html)
- [Built-in exceptions](https://docs.python.org/3/library/exceptions.html)
- [Language reference: `raise`](https://docs.python.org/3/reference/simple_stmts.html#the-raise-statement)
- Next: [Type hints basics](08-type-hints-basics.md)
