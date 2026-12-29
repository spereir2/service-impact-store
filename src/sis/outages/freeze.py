"""Zone 3 freeze state enforcement and frozen snapshot protection (task 5.4)."""

from __future__ import annotations

from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from sis.config import Settings
from sis.models import OutageEnvelopeDocument, TimelineEntry, utc_now
from sis.outages.envelope import OutageEnvelopeStore
from sis.rag.embed import Embedder


class OutageFrozenError(RuntimeError):
    """Raised when attempting to mutate a frozen outage envelope."""


async def freeze_outage(
    db: AsyncDatabase[dict[str, Any]],
    settings: Settings,
    embedder: Embedder,
    outage_id: str,
    *,
    reason: str = "Outage envelope frozen",
) -> OutageEnvelopeDocument:
    """Lock an outage envelope's assessment/projection pointers against future mutation."""
    store = OutageEnvelopeStore(db, settings, embedder)
    outage = await store.get_envelope(outage_id)
    if outage is None:
        raise KeyError(f"Outage not found: {outage_id}")
    if outage.freeze_state == "frozen":
        return outage

    now = utc_now()
    frozen = outage.model_copy(
        update={
            "freeze_state": "frozen",
            "frozen_at": now,
            "timeline": [
                *outage.timeline,
                TimelineEntry(timestamp=now, event="frozen", detail=reason),
            ],
        }
    )
    return await store.save_envelope(frozen)
