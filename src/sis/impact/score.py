"""Deterministic redundancy-aware health scoring (task 4.4, design D8)."""

from __future__ import annotations

from sis.models import Edge, EntityDocument, Severity


def severity_to_health(severity: Severity, weights: dict[str, int]) -> float:
    """Convert an impact severity to its configured 0..100 health score."""
    return float(weights.get(severity, 100))


def health_to_severity(health: float) -> Severity:
    """Map a derived 0..100 health score back to a canonical severity tier."""
    if health <= 0.0:
        return "critical"
    if health <= 40.0:
        return "major"
    if health <= 75.0:
        return "minor"
    if health < 100.0:
        return "warning"
    return "none"


def compute_entity_health(
    entity: EntityDocument,
    dependency_health: dict[str, float],
    *,
    direct_health: float | None = None,
) -> float:
    """Compute entity health (0..100) from impacting dependencies and redundancy groups.

    Rules (design D8):
    - Informational edges never reduce health.
    - Impacting dependencies are grouped by `edge.group` (ungrouped edges form singleton groups).
    - `active/active` group health = arithmetic mean of its members' health.
    - `active/standby` (or ungrouped) group health = minimum/active impacting member health.
    - Entity health = minimum across all impacting groups (and direct_health if directly impacted).
    """
    impacting_edges = [e for e in entity.edges if e.type == "impacting"]
    if not impacting_edges:
        return direct_health if direct_health is not None else 100.0

    groups: dict[str, list[Edge]] = {}
    singleton_idx = 0
    for edge in impacting_edges:
        if edge.group:
            groups.setdefault(edge.group, []).append(edge)
        else:
            groups[f"__single_{singleton_idx}"] = [edge]
            singleton_idx += 1

    group_scores: list[float] = []
    for edges in groups.values():
        member_scores = [dependency_health.get(e.target, 100.0) for e in edges]
        is_active_active = any(e.group_mode == "active/active" for e in edges)
        if is_active_active and len(member_scores) > 1:
            group_scores.append(sum(member_scores) / len(member_scores))
        else:
            group_scores.append(min(member_scores))

    derived = min(group_scores) if group_scores else 100.0
    if direct_health is not None:
        return min(derived, direct_health)
    return round(derived, 2)
