# Python tutorial through the SIS codebase

This tutorial teaches Python by reading the Service Impact Store (SIS) code in this repository. It is written for someone who can already follow a program, but who wants a guided path from everyday Python through the libraries and patterns this project actually uses.

SIS is a telecom assurance cache: it ingests read-only inventory from NetBox and ServiceNow, stores a versioned graph in MongoDB, accepts structured impact assessments, derives customer and site blast radius, wraps events in outage envelopes, stamps every Zone 2 and Zone 3 read with freshness, and estimates duration with vector-search RAG. The Python lives mainly under `src/sis/`, with tests in `tests/` and a demo script in `scripts/demo_e2e.py`.

Existing architecture notes remain in `docs/`. This folder is a separate, code-first reading course.

## How to use this tutorial

1. Open the cited file beside the chapter. Line numbers in citations match the current source.
2. Read the excerpt, then the plain-English notes under it.
3. Follow the cross-links when a later chapter depends on an earlier idea.
4. Try the short exercise at the end of each chapter. Hints and answers sit in [exercises.md](exercises.md).
5. Use [glossary.md](glossary.md) when a term such as *inventory version* or *change stream* is new.

Keep a terminal handy. These commands are useful while you read, and they do not change application behaviour:

```bash
uv run python -c "from sis.config import get_settings; print(get_settings().mongo_db)"
uv run ruff check
uv run mypy src
```

Starting the API or Compose also needs non-empty `SIS_API_KEY`, `SIS_NETBOX_WEBHOOK_SECRET`, and `SIS_SERVICENOW_WEBHOOK_SECRET`. Protected routes then expect `X-API-Key` with that same key. `scripts/demo_e2e.py` also needs `SIS_API_KEY` and `SIS_NETBOX_WEBHOOK_SECRET`.

## Suggested reading order

Read the folders in order. Inside each folder, follow the numbered files.

| Stage | Folder | What you will be able to do afterwards |
|---|---|---|
| 1 | [01-basics/](01-basics/README.md) | Read modules, functions, collections, control flow, comprehensions, f-strings, exceptions, and basic type hints in this repo. |
| 2 | [02-intermediate/](02-intermediate/README.md) | Follow classes, dataclasses, Pydantic models, settings, typing, context managers, decorators, iterators, logging, PyMongo, httpx, and pytest. |
| 3 | [03-advanced/](03-advanced/README.md) | Trace async I/O, FastAPI, the change-stream worker, transactions, graph scoring, embeddings, MCP, HMAC webhooks, metrics, packaging, and Compose. |
| 4 | [04-codebase-walkthroughs/](04-codebase-walkthroughs/README.md) | Walk four end-to-end flows, naming each file and function along the way. |

If you already know Python well, skim [01-basics](01-basics/README.md), then start at [02-intermediate](02-intermediate/README.md). If you want the system story first, read [the architecture overview](#how-the-packages-fit-together) below, then return to the basics.

## How the packages fit together

Three processes share one MongoDB database:

- **API** (`sis.api.app`) serves HTTP, polls sources, accepts webhooks and SIA JSON.
- **Worker** (`sis.worker.main`) watches MongoDB change streams and recomputes derived data.
- **MCP server** (`sis.mcp.server`) exposes five read tools to agents.

```mermaid
flowchart TB
    subgraph processes["Python processes"]
        API["sis.api.app<br/>FastAPI"]
        WRK["sis.worker.main<br/>change-stream worker"]
        MCP["sis.mcp.server<br/>MCP tools"]
    end

    subgraph packages["Shared packages under src/sis"]
        CFG["config.py<br/>Settings"]
        DB["db.py<br/>client, collections, indexes"]
        VER["versioning.py<br/>commit_run"]
        ING["ingestion/<br/>adapters, normalise, reconcile, runner, webhooks"]
        GRAPH["graph/<br/>repo, snapshot, failover edges"]
        IMP["impact/<br/>parsers, propagate, score, assessments, projections"]
        OUT["outages/<br/>envelope, intake, freeze, lifecycle"]
        FR["freshness/<br/>assess, metrics"]
        RAG["rag/<br/>embed, retrieve, estimate"]
        MOD["models/<br/>Pydantic documents"]
    end

    subgraph mongo["MongoDB"]
        Z1["Zone 1: entities, itsm_records, meta"]
        Z2["Zone 2: engine_assessments, impact_projections"]
        Z3["Zone 3: outages, estimate_history"]
    end

    API --> CFG
    WRK --> CFG
    MCP --> CFG
    API --> ING
    API --> IMP
    API --> OUT
    API --> FR
    API --> RAG
    WRK --> GRAPH
    WRK --> IMP
    WRK --> OUT
    WRK --> RAG
    MCP --> FR
    MCP --> RAG
    MCP --> OUT
    ING --> VER
    GRAPH --> VER
    VER --> Z1
    IMP --> Z2
    OUT --> Z3
    RAG --> Z1
    RAG --> Z3
    Z1 --> WRK
```

A useful mental model:

1. **Zone 1** is inventory truth as ingested. `commit_run` advances a global `inventory_version`.
2. **Zone 2** stores engine assertions (Tier A) and derived projections (Tier B).
3. **Zone 3** stores outage envelopes that point at Zone 2 records. Envelopes never persist locally computed blast-radius rows.
4. **Freshness** compares a record's stamped version with the live Zone 1 version at read time.

## Map from concepts to SIS files

| Concept | Start here |
|---|---|
| Package layout, `src/`, `__init__.py`, `pyproject.toml` | [01-basics/01-modules-packages-and-imports.md](01-basics/01-modules-packages-and-imports.md) |
| Functions, defaults, keyword-only arguments | [01-basics/02-functions.md](01-basics/02-functions.md) |
| `str`, `int`, `list`, `dict`, `set`, `tuple` | [01-basics/03-data-types-and-collections.md](01-basics/03-data-types-and-collections.md) |
| `if`, `for`, `while`, `try` | [01-basics/04-control-flow.md](01-basics/04-control-flow.md) |
| Comprehensions | [01-basics/05-comprehensions.md](01-basics/05-comprehensions.md) |
| f-strings | [01-basics/06-f-strings.md](01-basics/06-f-strings.md) |
| Exceptions | [01-basics/07-exceptions.md](01-basics/07-exceptions.md) |
| Basic type hints | [01-basics/08-type-hints-basics.md](01-basics/08-type-hints-basics.md) |
| Classes | [02-intermediate/01-classes.md](02-intermediate/01-classes.md) |
| Dataclasses | [02-intermediate/02-dataclasses.md](02-intermediate/02-dataclasses.md) |
| Pydantic v2 models | [02-intermediate/03-pydantic-models.md](02-intermediate/03-pydantic-models.md) |
| pydantic-settings | [02-intermediate/04-pydantic-settings.md](02-intermediate/04-pydantic-settings.md) |
| `Literal`, unions, generics, `Protocol` | [02-intermediate/05-typing.md](02-intermediate/05-typing.md) |
| Context managers | [02-intermediate/06-context-managers.md](02-intermediate/06-context-managers.md) |
| Decorators | [02-intermediate/07-decorators.md](02-intermediate/07-decorators.md) |
| Iterators, `async for`, fixture `yield` | [02-intermediate/08-iterators-and-generators.md](02-intermediate/08-iterators-and-generators.md) |
| Logging | [02-intermediate/09-logging.md](02-intermediate/09-logging.md) |
| PyMongo documents, queries, indexes | [02-intermediate/10-pymongo.md](02-intermediate/10-pymongo.md) |
| httpx | [02-intermediate/11-httpx.md](02-intermediate/11-httpx.md) |
| pytest | [02-intermediate/12-pytest.md](02-intermediate/12-pytest.md) |
| `async` / `await` / asyncio | [03-advanced/01-async-await.md](03-advanced/01-async-await.md) |
| FastAPI | [03-advanced/02-fastapi.md](03-advanced/02-fastapi.md) |
| Change streams and the worker | [03-advanced/03-change-streams-and-worker.md](03-advanced/03-change-streams-and-worker.md) |
| Transactions and versioning | [03-advanced/04-transactions-and-versioning.md](03-advanced/04-transactions-and-versioning.md) |
| BFS and health scoring | [03-advanced/05-graph-traversal-and-scoring.md](03-advanced/05-graph-traversal-and-scoring.md) |
| Embeddings, `$vectorSearch`, RAG | [03-advanced/06-embeddings-vector-search-rag.md](03-advanced/06-embeddings-vector-search-rag.md) |
| MCP server | [03-advanced/07-mcp-server.md](03-advanced/07-mcp-server.md) |
| HMAC webhooks and idempotency | [03-advanced/08-hmac-webhooks-and-idempotency.md](03-advanced/08-hmac-webhooks-and-idempotency.md) |
| Prometheus metrics | [03-advanced/09-prometheus-metrics.md](03-advanced/09-prometheus-metrics.md) |
| uv, Ruff, mypy, `py.typed` | [03-advanced/10-packaging-and-tooling.md](03-advanced/10-packaging-and-tooling.md) |
| Docker and Compose | [03-advanced/11-docker-and-compose.md](03-advanced/11-docker-and-compose.md) |
| NetBox poll to version advance | [04-codebase-walkthroughs/01-netbox-poll.md](04-codebase-walkthroughs/01-netbox-poll.md) |
| SIA JSON to projections | [04-codebase-walkthroughs/02-impact-assessment.md](04-codebase-walkthroughs/02-impact-assessment.md) |
| Freshness-stamped API read | [04-codebase-walkthroughs/03-freshness-stamped-read.md](04-codebase-walkthroughs/03-freshness-stamped-read.md) |
| RAG estimate | [04-codebase-walkthroughs/04-rag-estimate.md](04-codebase-walkthroughs/04-rag-estimate.md) |

## What this codebase does not use

A few Python features are common in other projects and absent here. Knowing that saves hunting:

- There is no `enum.Enum`. Closed sets of strings use `typing.Literal` (see [02-intermediate/05-typing.md](02-intermediate/05-typing.md)).
- FastAPI routes are registered on one `FastAPI` instance. There is no `APIRouter` and no custom middleware class.
- The walrus operator (`:=`) does not appear.
- `match` / `case` does not appear. Branching uses `if` / `elif`.
- Application logging is concentrated in the worker. Most modules stay silent and let exceptions surface.

## Further reading

- [Python tutorial](https://docs.python.org/3/tutorial/)
- [PEP 8 – Style Guide for Python Code](https://peps.python.org/pep-0008/)
- Existing system docs: [../architecture.md](../architecture.md), [../data-model.md](../data-model.md)
