# Pydantic models

Pydantic v2 models declare fields with type hints and validate data when you construct them. SIS uses them for MongoDB documents, HTTP request bodies, and HTTP responses.

## A document model

```52:75:src/sis/models/entity.py
class EntityDocument(BaseModel):
    """Denormalised, versioned assurance-graph entity (Data Kind 1)."""

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(alias="_id")
    level: EntityLevel
    kind: str
    name: str
    site: str | None = None
    customer_id: str | None = None
    service_type_id: str | None = None
    sources: list[SourceRef] = Field(default_factory=list)
    single_source: bool = False
    attrs: dict[str, Any] = Field(default_factory=dict)
    edges: list[Edge] = Field(default_factory=list)
    state: RuntimeState = Field(default_factory=RuntimeState)
    record_version: int = Field(default=1, ge=1)
    inventory_version: int = Field(default=0, ge=0)
    summary: str = ""
    summary_hash: str = ""
    embedding: list[float] | None = None
    embedding_model: str | None = None
    embedding_pending: bool = False
```

Points to notice:

- `class EntityDocument(BaseModel)` — Pydantic, not a dataclass.
- `id: str = Field(alias="_id")` — Python code uses `entity.id`; MongoDB stores `_id`.
- `populate_by_name=True` — you may pass either `id=` or `_id=` when constructing.
- `Field(default_factory=list)` — each instance gets its own list.
- `ge=1` — `record_version` must be greater than or equal to 1.

Constructing with a bad `level` raises `ValidationError`. That is runtime checking, unlike ordinary type hints.

## Nested models

`sources: list[SourceRef]` means each item is itself a model:

```35:40:src/sis/models/common.py
class SourceRef(BaseModel):
    """Reference to an upstream read-only source record."""

    system: str
    type: str
    id: str | int
```

`id: str | int` accepts NetBox numeric ids and ServiceNow string sys_ids.

## Dumping and validating

Writing to MongoDB:

```182:187:src/sis/versioning.py
                    await db["entities"].replace_one(
                        {"_id": stamped_entity.id},
                        stamped_entity.model_dump(by_alias=True),
                        upsert=True,
                        session=session,
                    )
```

`model_dump(by_alias=True)` emits `_id` rather than `id`, matching the collection.

Reading from MongoDB:

```37:40:src/sis/graph/repo.py
        doc = await self._db["entities"].find_one({"_id": entity_id})
        if doc is None:
            return None
        return EntityDocument.model_validate(doc)
```

`model_validate` turns a dict into a typed object, or raises if the document is malformed.

## Copying with updates

Pydantic models are treated as immutable in this codebase even though they are not frozen. Updates go through `model_copy`:

```176:181:src/sis/versioning.py
                    stamped_entity = entity.model_copy(
                        update={
                            "record_version": next_rec_ver,
                            "inventory_version": new_version,
                        }
                    )
```

`model_copy(update={...})` returns a new instance with those fields replaced. The original `entity` is unchanged.

## Validators

```77:89:src/sis/models/entity.py
    @model_validator(mode="after")
    def validate_impacting_edge_direction(self) -> EntityDocument:
        """Enforce that impacting edges never point upward in the four-level hierarchy."""
        src_rank = LEVEL_ORDER[self.level]
        for edge in self.edges:
            if edge.type == "impacting" and edge.target_level is not None:
                tgt_rank = LEVEL_ORDER[edge.target_level]
                if tgt_rank > src_rank:
                    raise ValueError(
                        f"Impacting edge from level '{self.level}' cannot point upward "
                        f"to level '{edge.target_level}' (target={edge.target})"
                    )
        return self
```

`mode="after"` runs after field validation. The method can inspect the whole object. Raising `ValueError` fails construction.

A second validator fills `frozen_at` when an envelope is frozen:

```135:140:src/sis/models/outage.py
    @model_validator(mode="after")
    def validate_freeze_timestamp(self) -> OutageEnvelopeDocument:
        """Ensure frozen_at is present when freeze_state is frozen."""
        if self.freeze_state == "frozen" and self.frozen_at is None:
            self.frozen_at = utc_now()
        return self
```

## Extra fields forbidden

```112:112:src/sis/models/outage.py
    model_config = ConfigDict(populate_by_name=True, extra="forbid")
```

`extra="forbid"` means unknown keys are errors. The docstring on `OutageEnvelopeDocument` explains the design reason: locally computed blast-radius rows must not be persisted on the envelope.

## Request and response models

HTTP bodies use the same library. FastAPI reads the type hint and validates JSON against the model:

```25:31:src/sis/api/schemas.py
class EntitySearchRequest(BaseModel):
    query: str
    level: EntityLevel | None = None
    kind: str | None = None
    site: str | None = None
    source_system: str | None = None
    limit: int = Field(default=10, ge=1, le=50)
```

`limit` must be between 1 and 50 inclusive. Response models such as `AssessmentResponse` require a `freshness: FreshnessBlock`, so a Zone 2 handler cannot forget that field if it declares `response_model=AssessmentResponse`.

## Try this

Create an `EntityDocument` in a Python shell with `level="resource"` and an impacting edge whose `target_level` is `"customer_service"`. What happens, and which validator ran?

Hints: [../exercises.md](../exercises.md#02-intermediate03-pydantic-models).

## Further reading

- [Pydantic models](https://docs.pydantic.dev/latest/concepts/models/)
- [Pydantic fields](https://docs.pydantic.dev/latest/concepts/fields/)
- [Pydantic validators](https://docs.pydantic.dev/latest/concepts/validators/)
- [Pydantic configuration](https://docs.pydantic.dev/latest/api/config/)
- Next: [pydantic-settings](04-pydantic-settings.md)
