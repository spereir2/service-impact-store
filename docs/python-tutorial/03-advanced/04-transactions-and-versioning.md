# Transactions and versioning

Zone 1 writes go through `commit_run` in `src/sis/versioning.py`. When inventory actually changes, several collections must move together: archive history, replace entities, stamp tickets, increment the global version, and close the ingestion run. A multi-document transaction makes that atomic.

Transactions, like change streams, need a replica set.

## The live version

```40:48:src/sis/versioning.py
async def get_live_inventory_version(
    db: AsyncDatabase[dict[str, Any]],
    session: AsyncClientSession | None = None,
) -> int:
    """Read the live Zone 1 inventory version directly from meta (uncached)."""
    doc = await db["meta"].find_one({"_id": INVENTORY_META_ID}, session=session)
    if doc is None:
        return 0
    return int(doc.get("version", 0))
```

The singleton document `_id: "inventory"` holds the current version. Freshness checks call this function at read time. There is no in-process cache, so a worker recompute is visible to the next API read.

## No-op runs do not advance the version

```102:104:src/sis/versioning.py
    if not entities and not itsm_records:
        current_version = await get_live_inventory_version(db)
        run_doc = IngestionRunDocument(
```

If the poll found nothing new, the run is still recorded, but `version_advanced` is false. That keeps freshness from flapping when a poll is a no-op.

## The transaction

```135:148:src/sis/versioning.py
            async with (
                client.start_session() as session,
                await session.start_transaction(),
            ):
                now = utc_now()
                meta_doc = await db["meta"].find_one_and_update(
                    {"_id": INVENTORY_META_ID},
                    {"$inc": {"version": 1}, "$set": {"updated_at": now}},
                    upsert=True,
                    return_document=ReturnDocument.AFTER,
                    session=session,
                )
                assert meta_doc is not None
                new_version = int(meta_doc["version"])
```

Every operation inside the block passes `session=session`. If any write fails, the whole transaction aborts: the version increment disappears with the entity writes.

For each changed entity that already exists, the previous document is copied into `entity_history`, then the live document is replaced with incremented `record_version` and the new `inventory_version`. Point-in-time reads in `src/sis/graph/snapshot.py` use that history.

## Retrying transient errors

```231:238:src/sis/versioning.py
        except PyMongoError as exc:
            is_transient = exc.has_error_label("TransientTransactionError") or (
                isinstance(exc, OperationFailure) and exc.code == 112
            )
            if is_transient and attempt < max_retries:
                await asyncio.sleep(0.05 * attempt)
                continue
            raise
```

Two concurrent commits can conflict. MongoDB labels some of those failures `TransientTransactionError`. Write conflict is code 112. The loop retries with linear backoff, up to `max_retries`. Each successful retry reads the latest version and increments again, so versions stay monotonic and distinct.

## Snapshot reads

```18:20:src/sis/graph/snapshot.py
    current = await db["entities"].find_one({"_id": entity_id})
    if current is not None and int(current.get("inventory_version", 0)) <= at_version:
        return EntityDocument.model_validate(current)
```

If the live document is already old enough, it is the snapshot. Otherwise history is searched for the newest row at or before `at_version`. Impact propagation always walks the graph at one snapshot version so a projection is internally consistent.

## Who calls `commit_run`

- `IngestionRunner.ingest_source_objects` after diffing.
- `IngestionRunner.apply_runtime_state` for volatile state updates.
- `retype_failover_edges` after rewriting redundancy edges.

All three therefore advance Zone 1 through the same door, which is what lets the worker watch a single `meta.inventory` document.

## Try this

Read `tests/test_versioning.py` from the first test through the second `commit_run`. What happens to `record_version` and `entity_history` on the second write of the same entity?

Hints: [../exercises.md](../exercises.md#03-advanced04-transactions-and-versioning).

## Further reading

- [MongoDB transactions](https://www.mongodb.com/docs/manual/core/transactions/)
- [PyMongo transactions](https://www.mongodb.com/docs/languages/python/pymongo-driver/current/crud/transactions/)
- [Production considerations: retry transactions](https://www.mongodb.com/docs/manual/core/transactions-production-consideration/)
- Next: [Graph traversal and scoring](05-graph-traversal-and-scoring.md)
