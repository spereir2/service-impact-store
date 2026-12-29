"""Assurance graph repository: single-read view, reverse dependants, vector search (task 3.1)."""

from __future__ import annotations

from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from sis.config import Settings
from sis.db import VECTOR_INDEX_NAMES
from sis.graph.snapshot import get_entities_at_version, get_entity_at_version
from sis.models import EdgeType, EntityDocument, EntityLevel
from sis.rag.embed import Embedder


class GraphRepository:
    """Read and search operations over the Zone 1 four-level assurance graph."""

    def __init__(
        self,
        db: AsyncDatabase[dict[str, Any]],
        settings: Settings,
        embedder: Embedder,
    ) -> None:
        self._db = db
        self._settings = settings
        self._embedder = embedder

    async def get_entity(
        self,
        entity_id: str,
        *,
        at_version: int | None = None,
    ) -> EntityDocument | None:
        if at_version is not None:
            return await get_entity_at_version(self._db, entity_id, at_version)
        doc = await self._db["entities"].find_one({"_id": entity_id})
        if doc is None:
            return None
        return EntityDocument.model_validate(doc)

    async def find_dependants(
        self,
        target_id: str,
        *,
        edge_type: EdgeType | None = None,
        at_version: int | None = None,
    ) -> list[EntityDocument]:
        """Find entities holding an edge to target_id using the edges.target/type multikey index."""
        return await self.find_dependants_batch(
            [target_id],
            edge_type=edge_type,
            at_version=at_version,
        )

    async def find_dependants_batch(
        self,
        target_ids: list[str],
        *,
        edge_type: EdgeType | None = None,
        at_version: int | None = None,
    ) -> list[EntityDocument]:
        """Batched reverse-dependency lookup with optional point-in-time substitution."""
        if not target_ids:
            return []
        elem_match: dict[str, Any] = {"target": {"$in": target_ids}}
        if edge_type is not None:
            elem_match["type"] = edge_type
        query: dict[str, Any] = {"edges": {"$elemMatch": elem_match}}

        raw_ids: list[str] = []
        current_docs: list[EntityDocument] = []
        async for doc in self._db["entities"].find(query):
            ent_id = str(doc["_id"])
            raw_ids.append(ent_id)
            if at_version is None:
                current_docs.append(EntityDocument.model_validate(doc))

        if at_version is None:
            return current_docs

        # Also check entity_history for entities whose version-N form held a matching edge
        hist_cursor = self._db["entity_history"].find(
            {
                "inventory_version": {"$lte": at_version},
                "document.edges": {"$elemMatch": elem_match},
            },
            projection={"entity_id": 1},
        )
        candidate_ids = set(raw_ids)
        async for hdoc in hist_cursor:
            candidate_ids.add(str(hdoc["entity_id"]))

        resolved = await get_entities_at_version(self._db, list(candidate_ids), at_version)
        target_set = set(target_ids)
        matched: list[EntityDocument] = []
        for ent in resolved.values():
            if any(
                e.target in target_set and (edge_type is None or e.type == edge_type)
                for e in ent.edges
            ):
                matched.append(ent)
        return matched

    async def explain_dependants(
        self,
        target_id: str,
        *,
        edge_type: EdgeType = "impacting",
    ) -> dict[str, Any]:
        """Return MongoDB query explain plan for reverse-dependency lookup."""
        query = {"edges": {"$elemMatch": {"target": target_id, "type": edge_type}}}
        plan: dict[str, Any] = await self._db.command(
            "explain",
            {"find": "entities", "filter": query},
            verbosity="queryPlanner",
        )
        return plan

    async def vector_search(
        self,
        query_text: str,
        *,
        level: EntityLevel | None = None,
        kind: str | None = None,
        site: str | None = None,
        source_system: str | None = None,
        limit: int = 10,
    ) -> list[tuple[EntityDocument, float]]:
        """Run MongoDB Atlas $vectorSearch over entities with optional pre-filters."""
        query_vec = self._embedder.embed_one(query_text)
        vs_filter: dict[str, Any] = {}
        if level is not None:
            vs_filter["level"] = level
        if kind is not None:
            vs_filter["kind"] = kind
        if site is not None:
            vs_filter["site"] = site
        if source_system is not None:
            vs_filter["sources.system"] = source_system

        vs_stage: dict[str, Any] = {
            "index": VECTOR_INDEX_NAMES["entities"],
            "path": "embedding",
            "queryVector": query_vec,
            "numCandidates": max(self._settings.vector_num_candidates, limit * 10),
            "limit": limit,
        }
        if vs_filter:
            vs_stage["filter"] = vs_filter

        pipeline: list[dict[str, Any]] = [
            {"$vectorSearch": vs_stage},
            {"$addFields": {"_vs_score": {"$meta": "vectorSearchScore"}}},
        ]
        results: list[tuple[EntityDocument, float]] = []
        cursor = await self._db["entities"].aggregate(pipeline)
        async for doc in cursor:
            score = float(doc.pop("_vs_score", 0.0))
            results.append((EntityDocument.model_validate(doc), score))
        return results

    async def reach_resources_from(self, start_id: str) -> list[str]:
        """Downward cycle-safe BFS along impacting edges returning reachable resource IDs."""
        visited: set[str] = set()
        frontier = [start_id]
        resources: list[str] = []

        while frontier:
            batch_ids = [eid for eid in frontier if eid not in visited]
            if not batch_ids:
                break
            visited.update(batch_ids)
            next_frontier: list[str] = []
            async for doc in self._db["entities"].find({"_id": {"$in": batch_ids}}):
                ent = EntityDocument.model_validate(doc)
                if ent.level == "resource":
                    resources.append(ent.id)
                for edge in ent.edges:
                    if edge.type == "impacting" and edge.target not in visited:
                        next_frontier.append(edge.target)
            frontier = next_frontier

        return resources
