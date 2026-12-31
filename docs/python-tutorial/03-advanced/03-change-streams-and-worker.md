# Change streams and the worker loop

A MongoDB change stream is a cursor of data-change events. The SIS worker watches three collections and reacts: inventory version advances, entity runtime changes, and ITSM ticket updates. The code is `src/sis/worker/main.py`.

Change streams require a replica set. Atlas Local in Compose is a replica set, which is why `directConnection=true` appears in local URIs.

## Resume tokens

```45:56:src/sis/worker/main.py
    async def load_resume_token(self, stream_name: str) -> dict[str, Any] | None:
        doc = await self._db["stream_offsets"].find_one({"_id": f"resume:{stream_name}"})
        if doc is not None and isinstance(doc.get("resume_token"), dict):
            return dict(doc["resume_token"])
        return None

    async def save_resume_token(self, stream_name: str, token: dict[str, Any]) -> None:
        await self._db["stream_offsets"].replace_one(
            {"_id": f"resume:{stream_name}"},
            {"_id": f"resume:{stream_name}", "resume_token": token, "updated_at": utc_now()},
            upsert=True,
        )
```

After each processed event, the worker stores `stream.resume_token`. On restart, it passes `resume_after` so events are not skipped or replayed from the beginning of the oplog.

## Opening a stream

```92:99:src/sis/worker/main.py
        while not stop_event.is_set():
            token = await self.load_resume_token(collection_name)
            kwargs: dict[str, Any] = {"full_document": "updateLookup"}
            if token is not None:
                kwargs["resume_after"] = token

            try:
                stream_cm = await self._db[collection_name].watch(pipeline or [], **kwargs)
```

- `watch` is awaited to obtain the stream context manager.
- `full_document="updateLookup"` asks MongoDB to include the document after an update, not only the changed fields.
- `pipeline` can filter events. The meta watcher keeps only the inventory counter:

```135:140:src/sis/worker/main.py
        await self._watch_collection(
            "meta",
            [{"$match": {"documentKey._id": "inventory"}}],
            _on_meta,
            stop_event,
        )
```

## Stale tokens

```100:111:src/sis/worker/main.py
            except OperationFailure as exc:
                if exc.code in (260, 280, 286) and token is not None:
                    logger.warning(
                        "Clearing invalid resume token for %s (code=%s)",
                        collection_name,
                        exc.code,
                    )
                    await self._db["stream_offsets"].delete_one(
                        {"_id": f"resume:{collection_name}"}
                    )
                    continue
                raise
```

If the token is no longer in the oplog, the worker deletes it and opens a fresh stream. Other operation failures propagate.

## The inner loop

```113:128:src/sis/worker/main.py
            async with stream_cm as stream:
                while not stop_event.is_set():
                    change = await stream.try_next()
                    if change is None:
                        await asyncio.sleep(0.1)
                        continue
                    if change.get("operationType") == "invalidate":
                        await self._db["stream_offsets"].delete_one(
                            {"_id": f"resume:{collection_name}"}
                        )
                        break
                    full = change.get("fullDocument")
                    if isinstance(full, dict):
                        await handler(full)
                    if stream.resume_token:
                        await self.save_resume_token(collection_name, dict(stream.resume_token))
```

`try_next` returns an event or `None` if nothing is available yet. Sleeping 0.1 seconds avoids a busy spin. `invalidate` means the stream cannot continue (for example the collection was dropped); the token is cleared and the outer `while` reopens.

The handler receives the full document. Meta advances projections; entity changes may retype failover edges; ITSM changes run outage intake.

## Handlers

```58:69:src/sis/worker/main.py
    async def handle_meta_version_advance(self, new_version: int) -> list[str]:
        """Recompute active projections at new_version and update unfrozen outage pointers."""
        superseded = await self._projections.recompute_active_projections(new_version)
        updated_outage_ids = await propagate_projection_supersession(
            self._db,
            self._settings,
            self._embedder,
            superseded,
        )
        for oid in updated_outage_ids:
            await self._estimator.compute_and_store_estimates(oid)
        return updated_outage_ids
```

When Zone 1 commits a new version, Zone 2 projections are recomputed, unfrozen outages get new pointers, and RAG estimates are refreshed.

```71:75:src/sis/worker/main.py
    async def handle_entity_change(self, full_doc: dict[str, Any]) -> None:
        """Re-type redundancy-group edges when a standby entity transitions to active."""
        ent = EntityDocument.model_validate(full_doc)
        if ent.state.role == "active":
            await retype_failover_edges(self._client, self._db, self._embedder, ent.id)
```

```77:82:src/sis/worker/main.py
    async def handle_itsm_change(self, full_doc: dict[str, Any]) -> None:
        """Correlate ITSM ticket updates into unfrozen outages and recompute estimates."""
        ticket = ItsmRecordDocument.model_validate(full_doc)
        outage = await self._intake.on_itsm_ticket(ticket)
        if outage is not None and outage.freeze_state == "unfrozen":
            await self._estimator.compute_and_store_estimates(outage.id)
```

## Expiry sweep

```148:156:src/sis/worker/main.py
    async def expiry_sweep_loop(
        self,
        stop_event: asyncio.Event,
        interval_seconds: float = 30.0,
    ) -> None:
        while not stop_event.is_set():
            await self._projections.expire_due_records()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
```

Assessments and projections carry `expires_at`. The sweep marks due records `expired` independently of change streams.

## Process entry

```169:178:src/sis/worker/main.py
async def run_worker() -> None:
    settings = get_settings()
    client = create_mongo_client(settings)
    db = get_database(client, settings)
    await ensure_collections_and_indexes(db, settings)
    worker = ChangeStreamWorker(client, db, settings, build_embedder(settings))
    try:
        await worker.run()
    finally:
        await client.close()
```

Compose starts this with `python -m sis.worker.main`. The API process does not run the worker; both must be up for failover recomputation to catch up, which the demo script waits for.

## Try this

Explain why the meta watcher matches `documentKey._id: "inventory"` while the entities watcher passes `pipeline=None`. What would happen if every `meta` write triggered a full projection recompute?

Hints: [../exercises.md](../exercises.md#03-advanced03-change-streams-and-worker).

## Further reading

- [MongoDB change streams](https://www.mongodb.com/docs/manual/changestreams/)
- [Change streams with PyMongo](https://www.mongodb.com/docs/languages/python/pymongo-driver/current/monitoring-and-logging/change-streams/)
- [Resume a change stream](https://www.mongodb.com/docs/manual/changestreams/#resume-a-change-stream)
- Next: [Transactions and versioning](04-transactions-and-versioning.md)
