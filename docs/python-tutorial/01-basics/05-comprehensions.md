# Comprehensions

A comprehension builds a list, set, or dict in one expression. It is a compact `for` loop. SIS uses them heavily when transforming records.

## List comprehensions

```42:42:src/sis/ingestion/runner.py
        "sources": [s.model_dump() for s in ent.sources],
```

This means: for each `s` in `ent.sources`, call `s.model_dump()`, and collect the results in a list.

A filter can follow the `for`:

```170:170:src/sis/graph/repo.py
            batch_ids = [eid for eid in frontier if eid not in visited]
```

Only ids that have not been visited are kept.

You can nest loops. Outage intake builds a set of customer ids with a set comprehension that walks two levels:

```143:146:src/sis/outages/lifecycle.py
    sites = sorted({r.site for p in projections for r in p.customer_site_rows if r.site})
    customers = sorted(
        {r.customer_id for p in projections for r in p.customer_site_rows if r.customer_id}
    )
```

Read the set comprehension as: for each projection `p`, for each row `r`, if `r.site` is truthy, include `r.site`. `sorted(...)` then turns the set into a stable list.

## Set comprehensions

```86:86:src/sis/ingestion/reconcile.py
                    cand_systems = {s.system for s in candidate.sources}
```

The braces without `key: value` build a set. Duplicates disappear, which is what you want when asking "which systems contributed to this entity?"

## Dict comprehensions

```346:348:src/sis/rag/estimate.py
        engine_versions = {
            eng: ptr.inventory_version for eng, ptr in outage.projection_refs.items()
        }
```

`.items()` yields `(key, value)` pairs. The comprehension unpacks each pair and builds a new dict from engine id to stamped version.

## Async comprehensions

MongoDB async cursors can be consumed with `async for`. SIS also uses async comprehensions:

```55:60:src/sis/impact/projections.py
        active_docs = [
            ImpactProjectionDocument.model_validate(d)
            async for d in self._db["impact_projections"].find(
                {"status": "active", "inventory_version": {"$lt": new_version}}
            )
        ]
```

This is the same shape as a list comprehension, with `async for` because each document arrives asynchronously. Async iteration is covered again in [02-intermediate/08-iterators-and-generators.md](../02-intermediate/08-iterators-and-generators.md).

A related form builds a set of projection ids:

```153:156:src/sis/outages/envelope.py
            matching_proj_ids = {
                str(d["_id"])
                async for d in self._db["impact_projections"].find(prj_q, projection={"_id": 1})
            }
```

## When not to use a comprehension

If the loop has several statements, error handling, or `await` in the middle of a long body, a normal `for` loop is clearer. `Normaliser.normalise` uses an ordinary loop because each object is wrapped in `try` / `except` and may `continue`. Prefer a comprehension when the job is "map or filter this collection into a new one".

## Try this

Rewrite this loop as a list comprehension, then check your answer against `src/sis/rag/retrieve.py` line 89:

```python
source_ids = []
for s in ent.sources:
    source_ids.append(f"{s.system}:{s.id}")
```

Hints: [../exercises.md](../exercises.md#01-basics05-comprehensions).

## Further reading

- [Python tutorial: List comprehensions](https://docs.python.org/3/tutorial/datastructures.html#list-comprehensions)
- [Python tutorial: Nested comprehensions](https://docs.python.org/3/tutorial/datastructures.html#nested-list-comprehensions)
- [Language reference: Displays for lists, sets, and dicts](https://docs.python.org/3/reference/expressions.html#displays-for-lists-sets-and-dictionaries)
- Next: [f-strings](06-f-strings.md)
