# Glossary

Short definitions for terms that appear throughout this tutorial. Each entry points at the code or chapter where the idea is used.

**Adapter.** A class that knows how to talk to one upstream system. `NetBoxAdapter` and `ServiceNowAdapter` implement the `SourceAdapter` protocol. See [02-intermediate/05-typing.md](02-intermediate/05-typing.md) and `src/sis/ingestion/adapters/base.py`.

**API key.** A shared secret in `SIS_API_KEY`. The FastAPI process requires a non-empty value at startup. Protected routes compare the `X-API-Key` header to that secret and return 401 when it is missing or wrong. `/health`, `/metrics`, and HMAC webhooks do not use this header. See [03-advanced/02-fastapi.md](03-advanced/02-fastapi.md).

**Assurance graph.** The four-level Zone 1 graph: `resource` → `network_service` → `customer_service` → `customer_topology`. Entities hold typed edges. See `src/sis/models/common.py` and `src/sis/graph/repo.py`.

**BFS (breadth-first search).** A graph walk that visits neighbours level by level. SIS uses an upward BFS in `src/sis/impact/propagate.py` and a downward BFS in `src/sis/graph/repo.py`. See [03-advanced/05-graph-traversal-and-scoring.md](03-advanced/05-graph-traversal-and-scoring.md).

**Change stream.** A MongoDB cursor of insert/update/replace events. The worker watches `meta`, `entities`, and `itsm_records`. See [03-advanced/03-change-streams-and-worker.md](03-advanced/03-change-streams-and-worker.md).

**Commit run.** `sis.versioning.commit_run` writes Zone 1 changes in one transaction and, when anything changed, increments the global inventory version. See [03-advanced/04-transactions-and-versioning.md](03-advanced/04-transactions-and-versioning.md).

**Dataclass.** A class whose fields are declared with type hints and filled in by `@dataclass`. SIS uses them for small result objects such as `CommitResult`. See [02-intermediate/02-dataclasses.md](02-intermediate/02-dataclasses.md).

**Embedder.** An object that turns text into a list of floats. `HashEmbedder`, `LocalEmbedder`, and `VoyageEmbedder` share the `Embedder` protocol. See `src/sis/rag/embed.py`.

**Envelope.** A Zone 3 outage document: identity, kind, lifecycle, freeze state, ticket links, and pointers to Zone 2 records. See `src/sis/models/outage.py`.

**Freshness block.** Mandatory metadata on Zone 2 and Zone 3 reads: `current`, `stale`, `misaligned`, or `frozen`. See `src/sis/freshness/assess.py` and [04-codebase-walkthroughs/03-freshness-stamped-read.md](04-codebase-walkthroughs/03-freshness-stamped-read.md).

**High-water mark.** The latest source timestamp successfully ingested, stored so the next poll can ask only for newer objects. See `IngestionRunner.get_high_water_mark` in `src/sis/ingestion/runner.py`.

**HMAC.** A keyed hash used to prove a webhook body was signed with a shared secret. The FastAPI process requires non-empty `SIS_NETBOX_WEBHOOK_SECRET` and `SIS_SERVICENOW_WEBHOOK_SECRET` at startup. Webhook routes compare `X-Hook-Signature` to that secret and return 401 when the signature is missing or wrong. See `src/sis/ingestion/webhooks.py` and [03-advanced/08-hmac-webhooks-and-idempotency.md](03-advanced/08-hmac-webhooks-and-idempotency.md).

**Idempotency.** Doing the same operation twice has the same effect as doing it once. Webhook deliveries are keyed in `webhook_idempotency`. Assessment intake is keyed by `(engine_id, assessment_id)` plus `payload_hash`.

**Inventory version.** A monotonically increasing integer in `meta` document `_id: "inventory"`. Zone 2 and Zone 3 records stamp the version they were computed against.

**Literal.** A type that allows only listed values, for example `Literal["planned", "unplanned"]`. SIS uses this instead of `Enum`.

**MCP.** Model Context Protocol. `sis-mcp` exposes five tools over stdio or Streamable HTTP. See [03-advanced/07-mcp-server.md](03-advanced/07-mcp-server.md).

**Projection.** A Zone 2 Tier B document: derived entities, customer/site rows, paths, and health scores for one assessment at one inventory version. See `src/sis/impact/propagate.py`.

**Protocol.** A typing construct that describes required methods without inheritance. `SourceAdapter` and `Embedder` are protocols. See [PEP 544](https://peps.python.org/pep-0544/).

**Pydantic model.** A class that validates data at runtime from type hints. Almost every stored document is a Pydantic model. See [02-intermediate/03-pydantic-models.md](02-intermediate/03-pydantic-models.md).

**RAG.** Retrieval-augmented generation in this project means: embed a query, retrieve similar historical outages or problems with `$vectorSearch`, then estimate duration from those neighbours. See [03-advanced/06-embeddings-vector-search-rag.md](03-advanced/06-embeddings-vector-search-rag.md).

**Reconcile.** Merge NetBox and ServiceNow records that describe the same asset, using correlation keys such as serial and hostname. See `src/sis/ingestion/reconcile.py`.

**Resume token.** A bookmark stored in `stream_offsets` so the worker can continue a change stream after a restart.

**SIA.** Service Impact Analysis. External engines POST structured JSON to `/sia/assessments`. Parsers accept `graph`, `path_tree`, `netbox_trace`, and `flat` formats.

**`src` layout.** Application code lives in `src/sis/` rather than a top-level `sis/` folder. Hatchling is told to package `src/sis`. See [01-basics/01-modules-packages-and-imports.md](01-basics/01-modules-packages-and-imports.md).

**Zone 1 / Zone 2 / Zone 3.** The three operational tiers described in the root [README.md](../../README.md) and [../architecture.md](../architecture.md).

Back to the [tutorial home](README.md).
