# f-strings

An f-string is a string literal prefixed with `f`. Expressions inside `{...}` are evaluated and inserted. SIS uses f-strings for ids, log-style messages, HTTP error details, and summary text.

## Basic interpolation

```63:63:src/sis/ingestion/normalise.py
    return f"ent:{obj_type}:{prefix}-{source_id}"
```

If `obj_type` is `"dcim.device"`, `prefix` is `"nb"`, and `source_id` is `101`, the result is `ent:dcim.device:nb-101`. That string is the Zone 1 entity id.

## Format specifiers

```135:135:scripts/demo_e2e.py
            "timestamp": f"2026-06-01T10:00:{int(time.time()) % 60:02d}Z",
```

`{int(time.time()) % 60:02d}` means: take the expression, format it as a decimal integer (`d`), pad to width 2 with zeros (`02`). The webhook timestamp therefore always has two digits in the seconds field.

Rounding uses a precision specifier:

```215:215:src/sis/api/app.py
                    "score": round(score, 4),
```

That particular line uses `round` rather than an f-string. When scores are rendered into text, the same four-decimal idea appears as `round(score, 4)` stored on the hit.

## Expressions, not only names

```194:194:src/sis/api/app.py
            raise HTTPException(status_code=404, detail=f"Entity not found: {entity_id}")
```

Anything that can appear in an expression can appear in braces, including attribute access and function calls:

```159:159:src/sis/versioning.py
                            _id=f"hist:{entity.id}:v{prev_rec_ver}",
```

## Multi-line f-strings

Adjacent string literals concatenate. Freshness warnings use that to keep lines readable:

```56:59:src/sis/freshness/assess.py
            warning=(
                f"MISALIGNED: engine assessment stamped at version {stamped} "
                f"exceeds live inventory version {live}."
            ),
```

The parentheses group two f-strings into one value. There is no `+` operator.

## Raw strings and f-strings

HMAC helpers encode text before hashing:

```72:73:src/sis/ingestion/webhooks.py
        raw = f"{system}:{object_id}:{action}:{timestamp}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()
```

The f-string builds a stable delivery key. `.encode("utf-8")` turns it into bytes for SHA-256.

## What not to put in f-strings

Do not build MongoDB queries by concatenating untrusted strings. This codebase builds queries as dicts (`{"_id": entity_id}`), which keeps values as values. f-strings are for human-readable text and deterministic identifiers.

## Try this

Open `src/sis/rag/embed.py` and read `render_entity_summary` (lines 199–219). List every f-string and say which entity fields it includes. Then explain why `sorted(...)` is used before joining edge strings.

Hints: [../exercises.md](../exercises.md#01-basics06-f-strings).

## Further reading

- [Python tutorial: f-strings](https://docs.python.org/3/tutorial/inputoutput.html#formatted-string-literals)
- [Format specification mini-language](https://docs.python.org/3/library/string.html#format-specification-mini-language)
- [PEP 498: Literal string interpolation](https://peps.python.org/pep-0498/)
- Next: [Exceptions](07-exceptions.md)
