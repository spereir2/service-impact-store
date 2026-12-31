# pytest

pytest discovers functions named `test_*` and runs them. SIS tests live in `tests/`. Configuration is in `pyproject.toml`.

## Configuration

```42:46:pyproject.toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
testpaths = ["tests"]
addopts = "-q"
```

- `testpaths = ["tests"]` — only look under `tests/`.
- `asyncio_mode = "auto"` — `async def test_...` runs without an extra marker.
- `addopts = "-q"` — quiet output.

Run the suite with:

```bash
SIS_TEST_MONGO_URI="mongodb://localhost:27017/?directConnection=true" uv run pytest
```

## A minimal test

```4:5:tests/test_skeleton.py
def test_package_imports() -> None:
    assert __version__ == "0.1.0"
```

`assert` is the whole check. If it fails, pytest shows the values.

## Fixtures

A fixture is a named setup function. Tests request it by parameter name.

```91:108:tests/conftest.py
@pytest.fixture
async def mongo_env(mongo_uri: str) -> AsyncIterator[MongoEnv]:
    """Provide an isolated database with all collections and indexes initialised."""
    db_name = f"sis_test_{uuid.uuid4().hex[:10]}"
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        mongo_uri=mongo_uri,
        mongo_db=db_name,
        embedder="hash",
        api_key=TEST_API_KEY,
        netbox_webhook_secret=TEST_NETBOX_WEBHOOK_SECRET,
        servicenow_webhook_secret=TEST_SERVICENOW_WEBHOOK_SECRET,
    )
    client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(mongo_uri, tz_aware=True)
    db = client[db_name]
    await ensure_collections_and_indexes(db, settings)
    try:
        yield client, db, settings
```

`conftest.py` is special: fixtures defined there are available to every test module without imports. The same file sets `SIS_API_KEY` and both webhook HMAC secrets before FastAPI's module-level app is imported, and `mongo_env` passes the matching test values into `Settings` so `create_app` can start. `tests/test_api_auth.py` checks missing, empty, and wrong API keys. `tests/test_webhook_auth.py` checks missing configuration and webhook signatures.

`mongo_env` depends on `mongo_uri`. pytest resolves that chain. `scope="session"` on `mongo_uri` starts Atlas Local once per test session.

A test receives the yielded tuple:

```30:33:tests/test_versioning.py
async def test_commit_run_advances_version_and_records_history(
    mongo_env: tuple[AsyncMongoClient[dict[str, Any]], AsyncDatabase[dict[str, Any]], Settings],
) -> None:
    client, db, _ = mongo_env
```

The trailing comma unpack is ordinary tuple unpacking. `_` discards settings.

## monkeypatch

```12:12:tests/test_config.py
def test_settings_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
```

```55:59:tests/test_config.py
def test_settings_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SIS_API_KEY", "override-api-key")
    monkeypatch.setenv("SIS_NETBOX_WEBHOOK_SECRET", "override-netbox-secret")
    monkeypatch.setenv("SIS_SERVICENOW_WEBHOOK_SECRET", "override-servicenow-secret")
    monkeypatch.setenv("SIS_MONGO_URI", "mongodb://mongo:27017/?replicaSet=rs0")
```

`monkeypatch` is a built-in fixture. `setenv` and `delenv` change the environment for the duration of the test and restore it afterwards.

## Parametrize

```26:27:tests/test_http_guard.py
@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
async def test_read_only_client_blocks_non_get_methods(method: str) -> None:
```

pytest runs the test four times, once per HTTP method. The failure message includes the parameter.

## Expecting exceptions

```39:40:tests/test_http_guard.py
        with pytest.raises(ReadOnlyViolationError, match=method):
            await client.request(method, "/api/now/table/incident")
```

The test passes only if that exception is raised and its message matches `method`.

## `nonlocal`

```31:32:tests/test_http_guard.py
        nonlocal called
        called = True
```

The nested handler assigns to `called` from the enclosing test function. `nonlocal` is required for that assignment. The test then asserts `called is False`, proving the guard blocked the request before the transport ran.

## Unit tests versus integration tests

- `tests/test_impact_units.py` builds Pydantic objects in memory and calls parsers and scorers. No MongoDB.
- `tests/test_versioning.py` needs `mongo_env` and exercises transactions.
- `tests/test_api_and_worker.py` seeds mocks, creates the FastAPI app, and drives HTTP plus the worker.

Helpers such as `_device` in `test_versioning.py` and `_seed` in `test_api_and_worker.py` keep tests readable.

## Try this

Open `tests/test_impact_units.py` `test_health_scoring_single_and_redundant_groups`. For each assertion, name the scoring rule from `src/sis/impact/score.py` that it locks in.

Hints: [../exercises.md](../exercises.md#02-intermediate12-pytest).

## Further reading

- [pytest documentation](https://docs.pytest.org/en/stable/)
- [How to use fixtures](https://docs.pytest.org/en/stable/how-to/fixtures.html)
- [Parametrizing tests](https://docs.pytest.org/en/stable/how-to/parametrize.html)
- [pytest-asyncio](https://pytest-asyncio.readthedocs.io/en/latest/)
- Next folder: [03-advanced](../03-advanced/README.md)
