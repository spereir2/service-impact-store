# Type hints basics

Type hints annotate what kind of value a name should hold. Python does not enforce them at runtime by itself. This project runs **mypy in strict mode**, so hints are part of the contract. Pydantic *does* enforce many of them at runtime for models.

## Annotating variables and functions

```61:62:src/sis/config.py
    mongo_uri: str = "mongodb://localhost:27017/?directConnection=true"
    mongo_db: str = "service_impact_store"
```

`mongo_uri: str` means the attribute is a string. The `= "..."` part is the default value.

```8:10:src/sis/impact/score.py
def severity_to_health(severity: Severity, weights: dict[str, int]) -> float:
    """Convert an impact severity to its configured 0..100 health score."""
    return float(weights.get(severity, 100))
```

- `severity: Severity` — the first argument.
- `weights: dict[str, int]` — a dict from string keys to int values.
- `-> float` — the return type.

`Severity` is an alias defined with `Literal`; that is covered in [02-intermediate/05-typing.md](../02-intermediate/05-typing.md). For now, treat it as "one of a few allowed strings".

## Built-in generics

Since Python 3.9 you can write `list[str]` and `dict[str, int]` directly. This repo requires 3.12, so you will not see `from typing import List`.

```15:15:src/sis/db.py
ALL_COLLECTIONS: tuple[str, ...] = (
```

```102:102:src/sis/config.py
    correlation_keys: list[str] = Field(default_factory=lambda: ["serial", "hostname"])
```

## Optional values: `X | None`

```28:28:src/sis/models/entity.py
    target_level: EntityLevel | None = None
```

The edge may omit `target_level`. The `|` syntax is the modern union (PEP 604). Older code used `Optional[EntityLevel]`; this repo uses `|`.

A function that may fail to find a record returns `None`:

```29:34:src/sis/graph/repo.py
    async def get_entity(
        self,
        entity_id: str,
        *,
        at_version: int | None = None,
    ) -> EntityDocument | None:
```

Callers must handle both possibilities. The API does that with a 404:

```178:180:src/sis/api/app.py
        ent = await ctx.graph.get_entity(entity_id, at_version=at_version)
        if ent is None:
            raise HTTPException(status_code=404, detail=f"Entity not found: {entity_id}")
```

## `Any`

```66:66:src/sis/models/entity.py
    attrs: dict[str, Any] = Field(default_factory=dict)
```

`Any` means "mypy, do not check this value". It is used at boundaries where JSON is genuinely untyped: source payloads, MongoDB documents before validation, and `**kwargs`. Prefer a precise type when you know it.

## `from __future__ import annotations`

```3:3:src/sis/models/entity.py
from __future__ import annotations
```

With this import, annotations are stored as strings and evaluated later. That avoids some circular-import problems and makes forward references easier. Combined with mypy, the annotations still get checked.

## Why the tests annotate fixtures

```84:84:tests/conftest.py
async def mongo_env(mongo_uri: str) -> AsyncIterator[MongoEnv]:
```

The return type tells readers and mypy that the fixture yields a client, a database, and settings. Strict mypy would otherwise complain about missing annotations.

## Try this

Pick `src/sis/freshness/assess.py` function `assess_assessment_freshness`. Write the parameter list and return type in English. Which parameter is optional, and what does the function do when it is omitted?

Hints: [../exercises.md](../exercises.md#01-basics08-type-hints-basics).

## Further reading

- [Python tutorial: type hints in the stdlib sense](https://docs.python.org/3/library/typing.html)
- [PEP 484: Type hints](https://peps.python.org/pep-0484/)
- [PEP 604: Allow writing union types as `X | Y`](https://peps.python.org/pep-0604/)
- [mypy: Getting started](https://mypy.readthedocs.io/en/stable/getting_started.html)
- Next folder: [02-intermediate](../02-intermediate/README.md)
