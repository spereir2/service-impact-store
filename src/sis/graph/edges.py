"""Failover edge re-typing within active/standby redundancy groups (task 3.3, D7.2)."""

from __future__ import annotations

from typing import Any

from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from sis.models import Edge, EntityDocument
from sis.rag.embed import Embedder, ensure_embedding, render_entity_summary
from sis.versioning import CommitResult, commit_run


async def retype_failover_edges(
    client: AsyncMongoClient[dict[str, Any]],
    db: AsyncDatabase[dict[str, Any]],
    embedder: Embedder,
    promoted_entity_id: str,
) -> CommitResult | None:
    """Re-type redundancy-group edges when a standby dependency becomes active.

    For every holder entity with an active/standby group referencing promoted_entity_id:
    - Edge targeting promoted_entity_id becomes `impacting`.
    - Peer edges in the same redundancy group become `informational`.
    Commits updated holder entities via commit_run() so record_version & inventory_version advance.
    """
    query = {
        "edges": {
            "$elemMatch": {
                "target": promoted_entity_id,
                "group": {"$ne": None},
            }
        }
    }
    updated_holders: list[EntityDocument] = []

    async for doc in db["entities"].find(query):
        holder = EntityDocument.model_validate(doc)
        affected_groups = {
            e.group
            for e in holder.edges
            if e.target == promoted_entity_id
            and e.group is not None
            and (e.group_mode is None or e.group_mode == "active/standby")
        }
        if not affected_groups:
            continue

        new_edges: list[Edge] = []
        changed = False
        for edge in holder.edges:
            if edge.group in affected_groups:
                desired_type = "impacting" if edge.target == promoted_entity_id else "informational"
                if edge.type != desired_type:
                    changed = True
                    new_edges.append(edge.model_copy(update={"type": desired_type}))
                else:
                    new_edges.append(edge)
            else:
                new_edges.append(edge)

        if not changed:
            continue

        candidate = holder.model_copy(update={"edges": new_edges})
        summary = render_entity_summary(candidate)
        s_hash, vec, model_id, _ = ensure_embedding(
            summary,
            holder.summary_hash,
            holder.embedding,
            holder.embedding_model,
            embedder,
        )
        updated_holders.append(
            candidate.model_copy(
                update={
                    "summary": summary,
                    "summary_hash": s_hash,
                    "embedding": vec,
                    "embedding_model": model_id,
                }
            )
        )

    if not updated_holders:
        return None

    return await commit_run(
        client,
        db,
        source="failover-retype",
        mode="webhook",
        entity_upserts=updated_holders,
        objects_processed=len(updated_holders),
    )
