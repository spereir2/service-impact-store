# Dataclasses

A dataclass is a class whose main job is to hold fields. The `@dataclass` decorator writes `__init__`, `__repr__`, and `__eq__` for you. SIS uses dataclasses for in-memory results and batches, and Pydantic models for documents that are validated and stored. Pydantic is the next chapter.

## A frozen result object

```28:37:src/sis/versioning.py
@dataclass(frozen=True)
class CommitResult:
    """Outcome of a Zone 1 commit_run execution."""

    run_id: str
    inventory_version: int
    version_advanced: bool
    entities_written: int
    itsm_written: int
    status: str
```

After `@dataclass(frozen=True)`:

- `CommitResult(run_id=..., inventory_version=..., ...)` works without a handwritten `__init__`.
- `frozen=True` makes instances immutable. Assigning `result.status = "failed"` would raise.
- Two results with the same field values compare equal.

`commit_run` returns this object so callers can read named fields instead of a bare tuple:

```122:129:src/sis/versioning.py
        return CommitResult(
            run_id=rid,
            inventory_version=current_version,
            version_advanced=False,
            entities_written=0,
            itsm_written=0,
            status=final_status,
        )
```

Other frozen results: `IntakeOutcome` in `src/sis/impact/assessments.py` and `WebhookEnqueueResult` in `src/sis/ingestion/webhooks.py`.

## Mutable dataclasses for batches

```28:34:src/sis/ingestion/normalise.py
@dataclass
class NormalisedBatch:
    """Output of normalising a batch of SourceObjects with isolated per-object errors."""

    entities: list[EntityDocument]
    itsm_records: list[ItsmRecordDocument]
    errors: list[IngestionError]
```

This one is not frozen. It is a short-lived container passed from the normaliser to the reconciler. The lists inside can still be mutated by later steps if needed; the dataclass simply groups them.

`ReconciledBatch` in `src/sis/ingestion/reconcile.py` and `ResolvedOutageView` in `src/sis/outages/envelope.py` follow the same pattern. `NexFibreDataset` in `tests/fixtures/nexfibre.py` is a large dataclass holding mock inventory tables.

## Dataclass versus Pydantic versus plain class

| Tool | Used when | Example |
|---|---|---|
| `@dataclass` | Internal Python value, no JSON schema needed | `CommitResult` |
| Pydantic `BaseModel` | Data crosses HTTP or MongoDB and must be validated | `EntityDocument` |
| Plain class | Behaviour and dependencies | `IngestionRunner` |

You can convert a Pydantic model to a dict (`model_dump`) and later validate a dict back into a model (`model_validate`). Dataclasses in this repo stay inside Python.

## Try this

Read `IntakeOutcome` in `src/sis/impact/assessments.py` lines 26–33. Why is `created: bool` useful to the API handler in `src/sis/api/app.py` around lines 229–258?

Hints: [../exercises.md](../exercises.md#02-intermediate02-dataclasses).

## Further reading

- [dataclasses — Data Classes](https://docs.python.org/3/library/dataclasses.html)
- [PEP 557: Data Classes](https://peps.python.org/pep-0557/)
- Next: [Pydantic models](03-pydantic-models.md)
