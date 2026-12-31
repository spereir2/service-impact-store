# Control flow

Control flow is how Python decides which lines run: branches (`if`), loops (`for`, `while`), and early exits (`return`, `continue`, `break`).

## `if` / `elif` / `else`

```13:23:src/sis/impact/score.py
def health_to_severity(health: float) -> Severity:
    """Map a derived 0..100 health score back to a canonical severity tier."""
    if health <= 0.0:
        return "critical"
    if health <= 40.0:
        return "major"
    if health <= 75.0:
        return "minor"
    if health < 100.0:
        return "warning"
    return "none"
```

Each `if` is a separate test. Because each branch `return`s, later tests run only when earlier ones failed. The order matters: `health <= 0.0` must be checked before `health <= 40.0`.

`elif` chains appear when one variable chooses among formats:

```337:351:src/sis/impact/parsers.py
        if fmt == "netbox_trace":
            trace_data = payload.get("trace", [])
            sev = _norm_severity(payload.get("severity"), default="critical")
            orig, nodes, edges = _parse_netbox_trace(trace_data, sev, payload.get("cause"))
        elif fmt == "graph":
            graph_obj = (
                payload["outageTopology"]
                if isinstance(payload.get("outageTopology"), dict)
                else payload
            )
            orig, nodes, edges = _parse_graph(graph_obj)
        elif fmt == "path_tree":
            orig, nodes, edges = _parse_path_tree(payload)
        else:
            raw_list = payload.get("resources")
```

This codebase does not use `match` / `case`. `if` / `elif` is the branching tool.

## Conditional expressions

A one-line `if` can produce a value:

```98:98:src/sis/versioning.py
    final_status: Literal["succeeded", "partial"] = "partial" if run_errors else "succeeded"
```

Read it as: the status is `"partial"` if `run_errors` is non-empty, otherwise `"succeeded"`.

## `for` loops

```44:47:src/sis/ingestion/adapters/netbox.py
        for obj_type, path in NETBOX_ENDPOINTS:
            params: dict[str, Any] = {"limit": self._page_limit, "offset": 0}
            if since_iso is not None:
                params["last_updated__gte"] = since_iso
```

`NETBOX_ENDPOINTS` is a tuple of pairs. Each iteration unpacks one pair into `obj_type` and `path`.

`continue` skips to the next iteration. The reconciler uses it to ignore self-edges after remapping:

```126:127:src/sis/ingestion/reconcile.py
                if new_target == ent.id:
                    continue
```

`break` leaves the loop. ServiceNow pagination stops when a short page arrives:

```74:76:src/sis/ingestion/adapters/servicenow.py
                if len(rows) < self._page_limit:
                    break
                offset += self._page_limit
```

## `while` loops

`while` repeats until a condition becomes false. Pagination in NetBox continues while a `next` URL exists:

```51:51:src/sis/ingestion/adapters/netbox.py
            while next_url:
```

Transaction retries use `while True` plus `return` or `raise`:

```131:134:src/sis/versioning.py
    attempt = 0
    while True:
        attempt += 1
        try:
```

The loop ends when the transaction commits and the function returns, or when a non-retryable error is re-raised. See [03-advanced/04-transactions-and-versioning.md](../03-advanced/04-transactions-and-versioning.md).

BFS uses `while frontier:` — keep walking while there are nodes left to visit:

```70:70:src/sis/impact/propagate.py
    while frontier:
```

## Short-circuit `and` / `or`

```151:160:src/sis/api/app.py
        presented = x_api_key or ""
        if (
            not configured
            or not presented
            or not hmac.compare_digest(
                presented.encode("utf-8"),
                configured.encode("utf-8"),
            )
        ):
            raise HTTPException(status_code=401, detail="Invalid API key")
```

Python evaluates `or` left to right and stops at the first truthy value. A missing `X-API-Key` becomes `""`, so `not presented` is true and the digest comparison never runs. The same `or` chain also rejects an empty configured key and a wrong key. `hmac.compare_digest` compares the two strings in constant time.

An earlier version of this check used `and` and treated a missing header as success:

```python
if ctx.settings.api_key and x_api_key is not None and x_api_key != ctx.settings.api_key:
    raise HTTPException(status_code=401, detail="Invalid API key")
```

If `x_api_key` was `None`, the `and` chain stopped and the request continued. That let keyless reads and writes through, including `GET /outages` and `POST /sia/assessments`. The current check fails closed: missing, empty, and wrong keys all return 401.

## `try` belongs with exceptions

`try` / `except` is control flow too. It is covered in [07-exceptions.md](07-exceptions.md) so this chapter can stay focused on ordinary branches and loops.

## Try this

Read `src/sis/ingestion/normalise.py` lines 101–129. Identify the `for` loop, each `continue`, and the `try` / `except` that isolates one bad object from the rest of the batch.

Hints: [../exercises.md](../exercises.md#01-basics04-control-flow).

## Further reading

- [Python tutorial: `if` statements](https://docs.python.org/3/tutorial/controlflow.html#if-statements)
- [Python tutorial: `for` statements](https://docs.python.org/3/tutorial/controlflow.html#for-statements)
- [Language reference: `while`](https://docs.python.org/3/reference/compound_stmts.html#the-while-statement)
- [Language reference: `break` and `continue`](https://docs.python.org/3/reference/simple_stmts.html#the-break-statement)
- Next: [Comprehensions](05-comprehensions.md)
