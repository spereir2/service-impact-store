"""Webhook HMAC verification, TTL idempotency, and debounced micro-runs (task 2.8, D4)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from sis.ingestion.adapters.base import SourceObject
from sis.ingestion.runner import IngestionRunner
from sis.models import utc_now
from sis.versioning import CommitResult


def compute_hmac_signature(body: bytes, secret: str) -> str:
    """Compute SHA-256 HMAC hex digest for webhook verification."""
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def verify_hmac_signature(body: bytes, signature: str | None, secret: str) -> bool:
    """Verify an HMAC-SHA256 signature header (accepts raw hex or 'sha256=<hex>')."""
    if not signature or not secret:
        return False
    cleaned = signature.removeprefix("sha256=").strip().lower()
    expected = compute_hmac_signature(body, secret).lower()
    return hmac.compare_digest(cleaned, expected)


@dataclass(frozen=True)
class WebhookEnqueueResult:
    """Outcome of submitting a single webhook delivery to the debouncer."""

    accepted: bool
    duplicate: bool
    delivery_key: str


class WebhookDebouncer:
    """Deduplicates webhook deliveries via MongoDB TTL collection and debounces into micro-runs."""

    def __init__(
        self,
        db: AsyncDatabase[dict[str, Any]],
        runner: IngestionRunner,
        *,
        debounce_seconds: float = 2.0,
        idempotency_ttl_seconds: int = 86400,
    ) -> None:
        self._db = db
        self._runner = runner
        self._debounce_seconds = debounce_seconds
        self._idempotency_ttl_seconds = idempotency_ttl_seconds
        self._lock = asyncio.Lock()
        self._pending: dict[str, list[SourceObject]] = {}
        self._flush_task: asyncio.Task[None] | None = None
        self.last_results: list[CommitResult] = []

    def make_delivery_key(
        self,
        *,
        system: str,
        object_id: str | int,
        action: str,
        timestamp: str,
    ) -> str:
        raw = f"{system}:{object_id}:{action}:{timestamp}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    async def enqueue(
        self,
        *,
        system: str,
        object_id: str | int,
        action: str,
        timestamp: str,
        objects: list[SourceObject],
    ) -> WebhookEnqueueResult:
        """Record idempotency key and buffer objects for a single debounced micro-run."""
        key = self.make_delivery_key(
            system=system,
            object_id=object_id,
            action=action,
            timestamp=timestamp,
        )
        now = utc_now()
        try:
            await self._db["webhook_idempotency"].insert_one(
                {
                    "_id": key,
                    "system": system,
                    "object_id": str(object_id),
                    "action": action,
                    "timestamp": timestamp,
                    "created_at": now,
                    "expires_at": now + timedelta(seconds=self._idempotency_ttl_seconds),
                }
            )
        except DuplicateKeyError:
            return WebhookEnqueueResult(accepted=False, duplicate=True, delivery_key=key)

        async with self._lock:
            self._pending.setdefault(system, []).extend(objects)
            if self._flush_task is None or self._flush_task.done():
                self._flush_task = asyncio.create_task(self._delayed_flush())

        return WebhookEnqueueResult(accepted=True, duplicate=False, delivery_key=key)

    async def _delayed_flush(self) -> None:
        await asyncio.sleep(self._debounce_seconds)
        await self.flush_now()

    async def flush_now(self) -> list[CommitResult]:
        """Immediately flush all buffered webhook deliveries into micro-run commits."""
        async with self._lock:
            if not self._pending:
                return []
            snapshot = self._pending
            self._pending = {}

        results: list[CommitResult] = []
        for system, objs in snapshot.items():
            res = await self._runner.ingest_source_objects(
                source=system,
                objects=objs,
                mode="webhook",
            )
            results.append(res)
            self.last_results.append(res)
        return results

    async def wait_for_flush(self) -> list[CommitResult]:
        """Await any scheduled debounce timer to finish flushing."""
        task = self._flush_task
        if task is not None and not task.done():
            await task
        return list(self.last_results)
