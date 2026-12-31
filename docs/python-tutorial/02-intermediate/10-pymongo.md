# PyMongo

SIS talks to MongoDB through PyMongo's **async** API: `AsyncMongoClient`, not the older synchronous `MongoClient` (except in the test health check). Documents are dicts. Collections are accessed like `db["entities"]`.

## Client and database

```36:46:src/sis/db.py
def create_mongo_client(settings: Settings) -> AsyncMongoClient[dict[str, Any]]:
    """Create a PyMongo AsyncMongoClient from Settings."""
    return AsyncMongoClient(settings.mongo_uri, tz_aware=True)


def get_database(
    client: AsyncMongoClient[dict[str, Any]],
    settings: Settings,
) -> AsyncDatabase[dict[str, Any]]:
    """Return the configured MongoDB database."""
    return client[settings.mongo_db]
```

`tz_aware=True` makes BSON datetimes timezone-aware, which matches `utc_now()`. `client[settings.mongo_db]` selects the database named in settings.

Every async call is awaited: `await db["meta"].find_one(...)`.

## Documents and `_id`

MongoDB documents are JSON-like dicts. The primary key is `_id`. SIS uses readable string ids such as `ent:dcim.device:nb-101` and `asm:engine-optical:opt-1`.

```37:38:src/sis/graph/repo.py
        doc = await self._db["entities"].find_one({"_id": entity_id})
        if doc is None:
```

`find_one` returns a dict or `None`.

## Queries

Equality is implicit: `{"_id": entity_id}` means `_id` equals that value.

Operators start with `$`:

```163:165:src/sis/ingestion/runner.py
            cursor = self._db["entities"].find(
                {"_id": {"$in": [e.id for e in reconciled.entities]}}
            )
```

`$in` matches any id in the list.

```28:35:src/sis/graph/edges.py
    query = {
        "edges": {
            "$elemMatch": {
                "target": promoted_entity_id,
                "group": {"$ne": None},
            }
        }
    }
```

`$elemMatch` requires a single array element to satisfy all listed conditions. `$ne` means "not equal".

Projections limit returned fields:

```47:49:src/sis/impact/assessments.py
        by_id = await self._db["entities"].find_one({"_id": ref}, projection={"_id": 1})
        if by_id is not None:
            return str(by_id["_id"])
```

`projection={"_id": 1}` asks MongoDB to return only `_id`.

`$or` tries several fields:

```51:61:src/sis/impact/assessments.py
        by_attr = await self._db["entities"].find_one(
            {
                "$or": [
                    {"name": ref},
                    {"attrs.cid": ref},
                    {"attrs.serial": ref},
                    {"sources.id": ref},
                ]
            },
            projection={"_id": 1},
        )
```

Dotted paths such as `attrs.cid` reach into nested documents. `sources.id` matches if any source subdocument has that id.

## Writes

```190:194:src/sis/impact/assessments.py
        await self._db["engine_assessments"].replace_one(
            {"_id": assessment.id},
            assessment.model_dump(by_alias=True),
            upsert=True,
        )
```

`replace_one` replaces the whole document. `upsert=True` inserts if no match exists.

```136:139:src/sis/impact/assessments.py
                await self._db["engine_assessments"].update_one(
                    {"_id": tid},
                    {"$set": {"status": "cleared", "cleared_at": now}},
                )
```

`update_one` with `$set` changes selected fields and leaves the rest untouched.

```88:92:src/sis/impact/projections.py
        res = await self._db["impact_projections"].update_many(
            {"assessment_ref": assessment_id, "status": "active"},
            {"$set": {"status": "cleared", "cleared_at": ts}},
        )
        return res.modified_count
```

`update_many` applies the same update to every matching document.

```53:58:src/sis/versioning.py
    doc = await db["meta"].find_one_and_update(
        {"_id": INVENTORY_META_ID},
        {"$setOnInsert": {"version": 0, "updated_at": utc_now()}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
```

`find_one_and_update` returns the document. `$setOnInsert` writes fields only when the upsert inserts. `$inc` appears in `commit_run` to advance the version.

```93:103:src/sis/ingestion/webhooks.py
            await self._db["webhook_idempotency"].insert_one(
                {
                    "_id": key,
                    "system": system,
                    "object_id": str(object_id),
                    "action": action,
                    "timestamp": timestamp,
                    "created_at": now,
                    "expires_at": now + timedelta(seconds=self._idempotency_ttl_seconds),
                }
            )
```

`insert_one` fails with `DuplicateKeyError` if `_id` already exists. That failure is the idempotency check.

## Sorting and limiting

```161:161:src/sis/outages/envelope.py
        cursor = self._db["outages"].find(query).sort("window.started_at", -1).limit(limit * 3)
```

`-1` is descending. The cursor methods can be chained before `async for`.

History reads sort by version:

```22:25:src/sis/graph/snapshot.py
    hist = await db["entity_history"].find_one(
        {"entity_id": entity_id, "inventory_version": {"$lte": at_version}},
        sort=[("inventory_version", -1), ("record_version", -1)],
    )
```

`$lte` means "less than or equal". The newest history row at or before the requested inventory version wins.

## Indexes

```115:120:src/sis/db.py
    await db["entities"].create_indexes(
        [
            IndexModel(
                [("edges.target", ASCENDING), ("edges.type", ASCENDING)],
                name="edges_target_type",
            ),
```

This multikey index supports reverse-dependency lookups on `edges.target` and `edges.type`.

A unique partial index:

```127:132:src/sis/db.py
            IndexModel(
                [("sources.system", ASCENDING), ("sources.id", ASCENDING)],
                name="sources_unique",
                unique=True,
                partialFilterExpression={"sources.0": {"$exists": True}},
            ),
```

Uniqueness applies only to documents that have at least one source.

A TTL index:

```228:236:src/sis/db.py
    await db["webhook_idempotency"].create_indexes(
        [
            IndexModel(
                [("expires_at", ASCENDING)],
                name="expires_at_ttl",
                expireAfterSeconds=0,
            )
        ]
    )
```

`expireAfterSeconds=0` means: delete the document when `expires_at` is reached.

Vector search indexes are created separately with `SearchIndexModel`; see [03-advanced/06-embeddings-vector-search-rag.md](../03-advanced/06-embeddings-vector-search-rag.md).

## Aggregation

Freshness metrics use an aggregation pipeline:

```57:69:src/sis/freshness/metrics.py
    pipeline: list[dict[str, Any]] = [
        {"$match": {"status": {"$in": ["succeeded", "partial"]}}},
        {"$sort": {"completed_at": -1}},
        {
            "$group": {
                "_id": "$source",
                "last_completed_at": {"$first": "$completed_at"},
                "status": {"$first": "$status"},
                "inventory_version": {"$first": "$inventory_version"},
            }
        },
    ]
    cursor = await db["ingestion_runs"].aggregate(pipeline)
```

`$match` filters, `$sort` orders, `$group` collapses rows per source, `$first` takes the first value after the sort.

`aggregate` is awaited to obtain the cursor, then `async for` reads rows. `find` returns the cursor directly.

## Transactions, change streams, vector search

Those topics sit on top of this chapter:

- [03-advanced/04-transactions-and-versioning.md](../03-advanced/04-transactions-and-versioning.md)
- [03-advanced/03-change-streams-and-worker.md](../03-advanced/03-change-streams-and-worker.md)
- [03-advanced/06-embeddings-vector-search-rag.md](../03-advanced/06-embeddings-vector-search-rag.md)

## Try this

Read `GraphRepository.find_dependants_batch` in `src/sis/graph/repo.py` lines 56–80. Write the MongoDB filter in English. Which index in `src/sis/db.py` is intended to serve it?

Hints: [../exercises.md](../exercises.md#02-intermediate10-pymongo).

## Further reading

- [PyMongo Async documentation](https://www.mongodb.com/docs/languages/python/pymongo-driver/current/)
- [MongoDB CRUD](https://www.mongodb.com/docs/manual/crud/)
- [MongoDB query operators](https://www.mongodb.com/docs/manual/reference/operator/query/)
- [MongoDB indexes](https://www.mongodb.com/docs/manual/indexes/)
- [TTL indexes](https://www.mongodb.com/docs/manual/core/index-ttl/)
- [Partial indexes](https://www.mongodb.com/docs/manual/core/index-partial/)
- Next: [httpx](11-httpx.md)
