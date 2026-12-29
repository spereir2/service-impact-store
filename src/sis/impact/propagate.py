"""Upward BFS impact propagation & customer/site projection (tasks 4.3, 4.5, D6)."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from sis.config import Settings
from sis.graph.repo import GraphRepository
from sis.graph.snapshot import get_entities_at_version
from sis.impact.score import compute_entity_health, health_to_severity, severity_to_health
from sis.models import (
    LEVEL_ORDER,
    CustomerSiteRow,
    EngineAssessmentDocument,
    EntityDocument,
    ImpactPathHop,
    ImpactProjectionDocument,
    InformationalExposure,
    ProjectedEntity,
    utc_now,
)
from sis.rag.embed import HashEmbedder
from sis.versioning import get_live_inventory_version


async def propagate_projection(
    db: AsyncDatabase[dict[str, Any]],
    settings: Settings,
    assessment: EngineAssessmentDocument,
    *,
    at_version: int | None = None,
    on_hop_hook: Callable[[int], Awaitable[None]] | None = None,
    expires_in_seconds: int | None = None,
) -> ImpactProjectionDocument:
    """Walk the Zone 1 graph upward at one consistent snapshot version to derive Zone 2 Tier B."""
    snapshot_version = (
        at_version if at_version is not None else await get_live_inventory_version(db)
    )
    repo = GraphRepository(db, settings, HashEmbedder(dims=settings.embedding_dims))
    weights = settings.severity_weights

    # Seed entities from resolved impacted nodes on the engine assessment
    seed_severities: dict[str, float] = {}
    for node in assessment.impacted_nodes:
        if node.entity_id:
            h = severity_to_health(node.severity, weights)
            if node.entity_id not in seed_severities or h < seed_severities[node.entity_id]:
                seed_severities[node.entity_id] = h

    seed_ids = list(seed_severities.keys())
    entities_by_id: dict[str, EntityDocument] = await get_entities_at_version(
        db, seed_ids, snapshot_version
    )

    visited: set[str] = set(entities_by_id.keys())
    paths_by_entity: dict[str, list[list[ImpactPathHop]]] = {
        eid: [[ImpactPathHop(entity_id=eid, rel=None)]] for eid in entities_by_id
    }
    info_exposure: list[InformationalExposure] = []
    seen_info: set[tuple[str, str, str]] = set()

    frontier = list(entities_by_id.keys())
    hop = 0

    while frontier:
        hop += 1
        if on_hop_hook is not None:
            await on_hop_hook(hop)

        # Collect informational exposure without adding to frontier
        info_dependants = await repo.find_dependants_batch(
            frontier,
            edge_type="informational",
            at_version=snapshot_version,
        )
        frontier_set = set(frontier)
        for dep in info_dependants:
            for edge in dep.edges:
                if edge.type == "informational" and edge.target in frontier_set:
                    sig = (dep.id, edge.rel, edge.target)
                    if sig not in seen_info:
                        seen_info.add(sig)
                        info_exposure.append(
                            InformationalExposure(
                                entity_id=dep.id,
                                level=dep.level,
                                rel=edge.rel,
                                target_entity_id=edge.target,
                            )
                        )

        # Follow impacting edges upward (cycle-safe via visited set)
        imp_dependants = await repo.find_dependants_batch(
            frontier,
            edge_type="impacting",
            at_version=snapshot_version,
        )
        next_frontier: list[str] = []
        for dep in imp_dependants:
            entities_by_id[dep.id] = dep
            # Record paths from any impacted frontier target
            new_paths = paths_by_entity.setdefault(dep.id, [])
            for edge in dep.edges:
                if edge.type == "impacting" and edge.target in frontier_set:
                    for base_path in paths_by_entity.get(edge.target, []):
                        if any(h.entity_id == dep.id for h in base_path):
                            continue
                        candidate = [*base_path, ImpactPathHop(entity_id=dep.id, rel=edge.rel)]
                        if len(new_paths) < 5:
                            new_paths.append(candidate)

            if dep.id not in visited:
                visited.add(dep.id)
                next_frontier.append(dep.id)

        frontier = next_frontier

    # Compute deterministic health bottom-up with fixed-point iteration (handles same-level cycles)
    ordered_entities = sorted(
        entities_by_id.values(),
        key=lambda e: (LEVEL_ORDER[e.level], e.id),
    )
    health_map: dict[str, float] = {}
    for _ in range(max(2, len(ordered_entities))):
        changed = False
        for ent in ordered_entities:
            direct_h = seed_severities.get(ent.id)
            if direct_h is not None and ent.level == "resource":
                new_h = direct_h
            else:
                new_h = compute_entity_health(ent, health_map, direct_health=direct_h)
            if health_map.get(ent.id) != new_h:
                health_map[ent.id] = new_h
                changed = True
        if not changed:
            break

    # Filter out any entity that ended up completely healthy (100.0) unless directly seeded
    projected_entities: list[ProjectedEntity] = []
    for ent in ordered_entities:
        h = health_map[ent.id]
        if h >= 100.0 and ent.id not in seed_severities:
            continue
        projected_entities.append(
            ProjectedEntity(
                entity_id=ent.id,
                level=ent.level,
                kind=ent.kind,
                name=ent.name,
                site=ent.site,
                customer_id=ent.customer_id,
                severity=health_to_severity(h),
                health=h,
                inventory_version=snapshot_version,
                paths=paths_by_entity.get(ent.id, []),
            )
        )

    # Map customer_service -> impacted customer_topology parent for CustomerSiteRow projection
    cs_to_ct: dict[str, str] = {}
    for ent in ordered_entities:
        if ent.level == "customer_topology":
            for edge in ent.edges:
                if edge.type == "impacting":
                    cs_to_ct[edge.target] = ent.id

    customer_site_rows: list[CustomerSiteRow] = []
    for pe in projected_entities:
        if pe.level == "customer_service":
            customer_site_rows.append(
                CustomerSiteRow(
                    customer_id=pe.customer_id,
                    customer_service_id=pe.entity_id,
                    customer_service_name=pe.name,
                    customer_topology_id=cs_to_ct.get(pe.entity_id),
                    site=pe.site,
                    severity=pe.severity,
                    health=pe.health,
                    inventory_version=snapshot_version,
                    paths=pe.paths,
                )
            )

    now = utc_now()
    ttl_s = (
        expires_in_seconds if expires_in_seconds is not None else settings.projection_ttl_seconds
    )
    short_uid = uuid.uuid4().hex[:6]
    proj_id = (
        f"prj:{assessment.engine_id}:{assessment.assessment_id}:v{snapshot_version}:{short_uid}"
    )
    return ImpactProjectionDocument(
        _id=proj_id,
        assessment_ref=assessment.id,
        engine_id=assessment.engine_id,
        inventory_version=snapshot_version,
        entities=projected_entities,
        customer_site_rows=customer_site_rows,
        informational_exposure=info_exposure,
        status="active",
        expires_at=now + timedelta(seconds=ttl_s) if ttl_s > 0 else None,
        computed_at=now,
    )
