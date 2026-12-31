# async/await and asyncio

SIS spends most of its time waiting: MongoDB replies, HTTP responses from NetBox, debounce timers, change-stream events. `async` / `await` lets one thread handle that waiting without blocking other work.

This chapter assumes [PEP 492](https://peps.python.org/pep-0492/) syntax: `async def`, `await`, `async with`, `async for`.

## Coroutines

```40:44:src/sis/versioning.py
async def get_live_inventory_version(
    db: AsyncDatabase[dict[str, Any]],
    session: AsyncClientSession | None = None,
) -> int:
    """Read the live Zone 1 inventory version directly from meta (uncached)."""
```

`async def` defines a coroutine function. Calling it returns a coroutine object. You must `await` it to run it:

```45:45:src/sis/versioning.py
    doc = await db["meta"].find_one({"_id": INVENTORY_META_ID}, session=session)
```

While `find_one` waits for MongoDB, the event loop can run other tasks.

A plain `def` cannot `await`. That is why almost every I/O function in `src/sis/` is `async def`. Pure CPU helpers such as `severity_to_health` stay synchronous.

## The event loop entry points

```181:183:src/sis/worker/main.py
def main() -> None:
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_worker())
```

`asyncio.run` creates a loop, runs the coroutine until it finishes, and closes the loop. The demo script does the same:

```222:224:scripts/demo_e2e.py
def main() -> None:
    base = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
    asyncio.run(run_demo(base))
```

Uvicorn owns the loop for the API process. You do not call `asyncio.run` in `sis.api.app`.

## Concurrent tasks with `gather`

```161:166:src/sis/worker/main.py
        await asyncio.gather(
            self.watch_meta_stream(stop),
            self.watch_entities_stream(stop),
            self.watch_itsm_stream(stop),
            self.expiry_sweep_loop(stop),
        )
```

`gather` schedules four coroutines and waits until all of them finish. They share one loop and take turns at `await` points. If one raises, `gather` propagates the error.

## Background tasks

```109:110:src/sis/ingestion/webhooks.py
            if self._flush_task is None or self._flush_task.done():
                self._flush_task = asyncio.create_task(self._delayed_flush())
```

`create_task` starts `_delayed_flush` without waiting for it. The webhook handler can return `accepted: true` immediately. The flush later sleeps, then ingests:

```114:116:src/sis/ingestion/webhooks.py
    async def _delayed_flush(self) -> None:
        await asyncio.sleep(self._debounce_seconds)
        await self.flush_now()
```

`asyncio.sleep` yields to the loop. `time.sleep` would freeze the whole process.

## Locks

```59:59:src/sis/ingestion/webhooks.py
        self._lock = asyncio.Lock()
```

```107:108:src/sis/ingestion/webhooks.py
        async with self._lock:
            self._pending.setdefault(system, []).extend(objects)
```

Two webhook requests can overlap. The lock makes the pending-buffer update atomic with respect to other coroutines. It is an asyncio lock, not a threading lock, because the concurrency here is cooperative tasks on one loop.

## Events and timeouts

```114:117:src/sis/worker/main.py
                while not stop_event.is_set():
                    change = await stream.try_next()
                    if change is None:
                        await asyncio.sleep(0.1)
```

`stop_event` is an `asyncio.Event`. The expiry loop waits on it with a timeout so it can sweep every 30 seconds or exit promptly:

```154:156:src/sis/worker/main.py
            await self._projections.expire_due_records()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
```

If the event is not set within `interval_seconds`, `wait_for` raises `TimeoutError`, which is suppressed, and the loop sweeps again.

## Retry backoff

```235:237:src/sis/versioning.py
            if is_transient and attempt < max_retries:
                await asyncio.sleep(0.05 * attempt)
                continue
```

Transient transaction errors wait a little longer on each attempt (`0.05`, `0.10`, ... seconds).

## Mixing sync and async

The hash embedder is synchronous CPU work (`hashlib`, lists of floats). Callers invoke `embed_one` directly from async functions. That is acceptable for small texts. The Voyage and local embedders also expose sync methods; they are called the same way.

`tests/conftest.py` `_wait_for_atlas_local` uses synchronous `MongoClient` and `time.sleep` because it runs during fixture setup before the async tests need the database.

## Try this

Read `ChangeStreamWorker.run` and `_watch_collection`. Draw the four concurrent loops. Mark every `await` where a loop can pause.

Hints: [../exercises.md](../exercises.md#03-advanced01-async-await).

## Further reading

- [asyncio — Asynchronous I/O](https://docs.python.org/3/library/asyncio.html)
- [Coroutines and tasks](https://docs.python.org/3/library/asyncio-task.html)
- [Synchronisation primitives](https://docs.python.org/3/library/asyncio-sync.html)
- [PEP 492: Coroutines with async and await syntax](https://peps.python.org/pep-0492/)
- Next: [FastAPI](02-fastapi.md)
