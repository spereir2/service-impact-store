# pydantic-settings

Application configuration is a Pydantic model that reads environment variables. The class lives in `src/sis/config.py`.

## The Settings class

```50:58:src/sis/config.py
class Settings(BaseSettings):
    """Service Impact Store configuration loaded from SIS_* environment variables."""

    model_config = SettingsConfigDict(
        env_prefix="SIS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )
```

- `BaseSettings` is Pydantic's settings subclass.
- `env_prefix="SIS_"` means the field `mongo_uri` is loaded from `SIS_MONGO_URI`.
- `env_file=".env"` reads a local dotenv file when present. `.env` is gitignored. Copy `.env.example` and fill in `SIS_API_KEY`, `SIS_NETBOX_WEBHOOK_SECRET`, and `SIS_SERVICENOW_WEBHOOK_SECRET` for local API runs.
- `extra="ignore"` drops unknown keys rather than failing.

A field with a default still yields to the environment:

```61:62:src/sis/config.py
    mongo_uri: str = "mongodb://localhost:27017/?directConnection=true"
    mongo_db: str = "service_impact_store"
```

If `SIS_MONGO_URI` is set, that value wins. `tests/test_config.py` checks both defaults and overrides. Tests pass `_env_file=None` so a developer's `.env` cannot leak into assertions:

```28:28:tests/test_config.py
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
```

The `# type: ignore[call-arg]` comment is there because the constructor argument comes from pydantic-settings and mypy's stubs may not list it. mypy is configured with `warn_unused_ignores = true`, so a stale ignore would fail the type check.

## Required API key, empty default

```64:65:src/sis/config.py
    # API auth — required by the FastAPI process; empty means unset (no built-in default)
    api_key: str = ""
```

`api_key` defaults to an empty string. There is no built-in development key. `SIS_API_KEY` fills the field when it is set. The FastAPI process then refuses to start if the value is still empty. Worker and MCP processes load the same `Settings` class and do not require the key. `tests/test_config.py` asserts the empty default and that `SIS_API_KEY` overrides it.

## Required webhook HMAC secrets, empty defaults

```70:74:src/sis/config.py
    # HMAC webhook secrets — required by the FastAPI process; empty means unset
    netbox_webhook_secret: str = ""
    servicenow_url: str = "http://localhost:8002"
    servicenow_token: str = ""
    servicenow_webhook_secret: str = ""
```

`netbox_webhook_secret` and `servicenow_webhook_secret` also default to empty strings. Earlier versions shipped well-known defaults (`dev-netbox-secret` and `dev-servicenow-secret`). Anyone who knew those values could sign a webhook body and have SIS accept it. The FastAPI process now refuses to start unless `SIS_NETBOX_WEBHOOK_SECRET` and `SIS_SERVICENOW_WEBHOOK_SECRET` are both non-empty. Worker and MCP processes still do not need them. `tests/test_config.py` asserts the empty defaults and the environment overrides.

## Literal choices for embedders

```77:77:src/sis/config.py
    embedder: Literal["voyage", "local", "hash"] = "voyage"
```

Only those three strings are valid. Compose sets `SIS_EMBEDDER=hash` so containers do not need a Voyage API key.

## Structured defaults

```84:84:src/sis/config.py
    severity_weights: dict[str, int] = Field(default_factory=default_severity_weights)
```

`default_factory` calls `default_severity_weights()` for each new `Settings` instance. Environment overrides can supply JSON, which pydantic-settings parses into a dict. The test `test_settings_env_overrides` sets `SIS_SEVERITY_WEIGHTS` to a JSON object.

## Methods on settings

```108:112:src/sis/config.py
    def map_source_type(self, source_type: str) -> tuple[str, str]:
        """Resolve a source object type or CI class to (level, kind)."""
        if source_type in self.ci_class_level_map:
            return self.ci_class_level_map[source_type]
        return ("resource", source_type)
```

Settings is not only a bag of strings. This method is the mapping table used by the normaliser.

## Cached accessor

```115:118:src/sis/config.py
@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
```

`@lru_cache(maxsize=1)` remembers the first `Settings()` result. Later calls reuse it, so the process does not re-read the environment on every request. Tests that need isolation construct `Settings(...)` directly instead of calling `get_settings()`.

## Try this

Run:

```bash
SIS_MONGO_DB=tutorial uv run python -c "from sis.config import Settings; print(Settings(_env_file=None).mongo_db)"
```

Then read `tests/test_config.py` and match each assertion to a field in `Settings`.

Hints: [../exercises.md](../exercises.md#02-intermediate04-pydantic-settings).

## Further reading

- [Pydantic Settings management](https://docs.pydantic.dev/latest/concepts/pydantic_settings/)
- [functools.lru_cache](https://docs.python.org/3/library/functools.html#functools.lru_cache)
- Next: [Typing](05-typing.md)
