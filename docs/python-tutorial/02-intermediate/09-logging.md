# Logging

The `logging` module writes diagnostic messages with levels such as INFO and WARNING. In this repository, application logging is concentrated in the change-stream worker. Most other modules stay quiet and let exceptions or HTTP errors carry the failure.

## Creating a logger

```7:7:src/sis/worker/main.py
import logging
```

```24:24:src/sis/worker/main.py
logger = logging.getLogger(__name__)
```

`getLogger(__name__)` names the logger after the module, here `sis.worker.main`. That name appears in log output and lets operators raise or lower the level for one module.

## Configuring the process

```181:183:src/sis/worker/main.py
def main() -> None:
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_worker())
```

`basicConfig` installs a default handler if none exists. `level=logging.INFO` means INFO and above are emitted. The API process is started by Uvicorn, which has its own logging setup; `sis.api.app` does not call `basicConfig`.

## Writing messages

```102:106:src/sis/worker/main.py
                    logger.warning(
                        "Clearing invalid resume token for %s (code=%s)",
                        collection_name,
                        exc.code,
                    )
```

Use `%s` placeholders and extra arguments rather than an f-string. The logging module interpolates only if the message will actually be emitted.

```160:160:src/sis/worker/main.py
        logger.info("Starting Service Impact Store change-stream worker")
```

Startup is INFO. A stale resume token is WARNING because the worker recovered by clearing the token.

## What logging is not used for

- Request handling in FastAPI relies on Uvicorn access logs and HTTPException responses.
- Ingestion isolates per-object failures into `IngestionError` records stored on the run document, rather than only logging them.
- The demo script uses `print` because it is a command-line scenario runner, not a long-lived service.

When you add operational messages later, prefer `logging.getLogger(__name__)` over `print` in library modules.

## Try this

Start from `src/sis/worker/main.py` and find every `logger.` call. For each, say whether it is INFO or WARNING and what operator action it implies.

Hints: [../exercises.md](../exercises.md#02-intermediate09-logging).

## Further reading

- [Logging HOWTO](https://docs.python.org/3/howto/logging.html)
- [logging — Logging facility for Python](https://docs.python.org/3/library/logging.html)
- [Logging cookbook](https://docs.python.org/3/howto/logging-cookbook.html)
- Next: [PyMongo](10-pymongo.md)
