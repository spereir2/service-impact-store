# Data types and collections

Python values have types. SIS stores telecom records, so you will constantly see strings, numbers, booleans, `None`, and the four built-in collections: `list`, `dict`, `set`, and `tuple`.

## Scalars

| Type | Example in this repo | Notes |
|---|---|---|
| `str` | `"service_impact_store"` | Text. Webhook bodies are `bytes` until decoded. |
| `int` | inventory version | Whole numbers. Versions are integers on purpose. |
| `float` | health scores, similarity | `compute_entity_health` returns `float`. |
| `bool` | `version_advanced` | `True` or `False`. |
| `None` | missing optional fields | Means "no value", not zero or empty string. |
| `datetime` | `utc_now()` | Timezone-aware UTC. |
| `bytes` | webhook `body` | Raw HTTP payload used for HMAC. |

`None` is checked with `is` / `is not`, which compares identity:

```45:47:src/sis/versioning.py
    doc = await db["meta"].find_one({"_id": INVENTORY_META_ID}, session=session)
    if doc is None:
        return 0
```

Use `==` for values (`status == "active"`). Use `is None` for the singleton `None`.

## Lists

A list is an ordered, mutable sequence.

```15:27:src/sis/db.py
ALL_COLLECTIONS: tuple[str, ...] = (
    "meta",
    "ingestion_runs",
    "entities",
    "entity_history",
    "itsm_records",
    "engine_assessments",
    "impact_projections",
    "outages",
    "estimate_history",
    "stream_offsets",
    "webhook_idempotency",
)
```

That example is actually a **tuple** (see below). Lists appear when the code needs to grow a collection:

```41:42:src/sis/ingestion/adapters/netbox.py
        objects: list[SourceObject] = []
        since_iso = since.isoformat().replace("+00:00", "Z") if since else None
```

`objects.append(...)` adds one item. `all_objects.extend(polled)` in the runner adds every item from another list.

Indexing is zero-based: `objs[0]` is the first webhook object. Slicing appears in the NetBox mock:

```31:31:tests/mocks/netbox_mock.py
    page = filtered[offset : offset + limit]
```

`filtered[offset : offset + limit]` is a new list containing that window of items.

## Dictionaries

A dict maps keys to values. MongoDB documents arrive as dicts. Settings maps are dicts. Lookups use square brackets or `.get`:

```108:112:src/sis/config.py
    def map_source_type(self, source_type: str) -> tuple[str, str]:
        """Resolve a source object type or CI class to (level, kind)."""
        if source_type in self.ci_class_level_map:
            return self.ci_class_level_map[source_type]
        return ("resource", source_type)
```

- `source_type in self.ci_class_level_map` tests key membership.
- `self.ci_class_level_map[source_type]` fetches the value, here a pair `(level, kind)`.
- `.get("version", 0)` returns `0` when the key is missing, which `get_live_inventory_version` uses.

Dicts preserve insertion order. `setdefault` inserts a key only when it is absent:

```115:116:src/sis/ingestion/reconcile.py
                    if key_val:
                        key_index.setdefault((key_name, key_val), stored.id)
```

## Sets

A set is an unordered collection of unique items. Membership tests are cheap, which is why graph walks use sets for `visited`:

```60:61:src/sis/impact/propagate.py
    visited: set[str] = set(entities_by_id.keys())
    paths_by_entity: dict[str, list[list[ImpactPathHop]]] = {
```

Set operations show up in freshness and correlation:

```63:65:src/sis/freshness/assess.py
        footprint = set(assessment.originating_resources) | {
            n.entity_id for n in assessment.impacted_nodes if n.entity_id
        }
```

`|` is union. `.isdisjoint(...)` in outage intake asks whether two footprints share no ids. `.update(...)` adds many items.

## Tuples

A tuple is an ordered, immutable sequence. Fixed records use tuples:

```23:24:src/sis/config.py
def default_ci_class_level_map() -> dict[str, tuple[str, str]]:
    """Default mapping from source object types / ServiceNow CI classes to (level, kind)."""
```

Each value is a pair. Returning a tuple lets the caller unpack: `level_str, kind = self._settings.map_source_type(obj.object_type)`.

`tuple[str, ...]` means "a tuple of any length whose items are strings". The `...` is part of the type syntax, not a placeholder.

## Truthiness

Empty collections, `0`, `""`, and `None` are falsy. That is why you see:

```64:65:src/sis/graph/repo.py
        if not target_ids:
            return []
```

and

```102:102:src/sis/versioning.py
    if not entities and not itsm_records:
```

Be careful with numbers: `if not inventory_version` would also treat `0` as missing. Version checks in this repo compare with integers explicitly.

## Choosing a collection

| Need | Use |
|---|---|
| Ordered items, possibly duplicates, will grow | `list` |
| Lookup by key | `dict` |
| Unique ids, membership, union/intersection | `set` |
| Fixed small record, dict key, or constant table | `tuple` |

## Try this

In `src/sis/ingestion/reconcile.py`, find one list, one dict, one set, and one tuple. For each, say why that collection fits the job.

Hints: [../exercises.md](../exercises.md#01-basics03-data-types-and-collections).

## Further reading

- [Python tutorial: Data structures](https://docs.python.org/3/tutorial/datastructures.html)
- [Built-in types](https://docs.python.org/3/library/stdtypes.html)
- [Truth value testing](https://docs.python.org/3/library/stdtypes.html#truth-value-testing)
- Next: [Control flow](04-control-flow.md)
