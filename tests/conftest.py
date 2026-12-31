"""Shared pytest fixtures including session-scoped Atlas Local testcontainer."""

from __future__ import annotations

import os
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from pymongo import AsyncMongoClient, MongoClient
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import PyMongoError
from testcontainers.core.container import DockerContainer

from sis.config import Settings
from sis.db import ensure_collections_and_indexes

ATLAS_LOCAL_IMAGE = "mongodb/mongodb-atlas-local:8.0"
TEST_API_KEY = "sis-test-api-key"
TEST_NETBOX_WEBHOOK_SECRET = "sis-test-netbox-webhook-secret"
TEST_SERVICENOW_WEBHOOK_SECRET = "sis-test-servicenow-webhook-secret"

# FastAPI's module-level app is created at import time and requires configured secrets.
os.environ.setdefault("SIS_API_KEY", TEST_API_KEY)
os.environ.setdefault("SIS_NETBOX_WEBHOOK_SECRET", TEST_NETBOX_WEBHOOK_SECRET)
os.environ.setdefault("SIS_SERVICENOW_WEBHOOK_SECRET", TEST_SERVICENOW_WEBHOOK_SECRET)


def _wait_for_atlas_local(uri: str, timeout_s: float = 120.0) -> None:
    """Wait until MongoDB Atlas Local reports stable PRIMARY and mongot search service is ready."""
    deadline = time.monotonic() + timeout_s
    last_err: Exception | None = None
    consecutive_ok = 0
    while time.monotonic() < deadline:
        client: MongoClient[dict[str, Any]] | None = None
        try:
            client = MongoClient(uri, serverSelectionTimeoutMS=2000)
            hello = client.admin.command("hello")
            if hello.get("isWritablePrimary"):
                db = client["_healthcheck"]
                if "_probe" not in db.list_collection_names():
                    db.create_collection("_probe")
                # Verifies mongot Search Index Management service is actually reachable
                list(db["_probe"].list_search_indexes())
                consecutive_ok += 1
                if consecutive_ok >= 2:
                    client.drop_database("_healthcheck")
                    return
            else:
                consecutive_ok = 0
        except PyMongoError as exc:
            last_err = exc
            consecutive_ok = 0
        finally:
            if client is not None:
                client.close()
        time.sleep(2.0)
    raise TimeoutError(f"Atlas Local did not become ready in {timeout_s}s: {last_err}")


@pytest.fixture(scope="session")
def mongo_uri() -> Iterator[str]:
    """Provide a MongoDB Atlas Local URI via testcontainers (or SIS_TEST_MONGO_URI)."""
    override = os.environ.get("SIS_TEST_MONGO_URI")
    if override:
        _wait_for_atlas_local(override)
        yield override
        return

    container = DockerContainer(ATLAS_LOCAL_IMAGE).with_exposed_ports(27017)
    container.start()
    try:
        host = container.get_container_host_ip()
        port = container.get_exposed_port(27017)
        uri = f"mongodb://{host}:{port}/?directConnection=true"
        _wait_for_atlas_local(uri)
        yield uri
    finally:
        container.stop()


MongoEnv = tuple[
    AsyncMongoClient[dict[str, Any]],
    AsyncDatabase[dict[str, Any]],
    Settings,
]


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
    finally:
        await client.drop_database(db_name)
        await client.close()
