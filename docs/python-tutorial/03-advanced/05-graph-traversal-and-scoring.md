# Graph traversal and scoring

Zone 1 is a directed graph. Each entity stores outgoing `edges` pointing at dependencies. Impact flows the other way: if a resource fails, dependants are affected. SIS therefore walks **upward** from impacted resources to customer services. A second walk goes **downward** to collect reachable resources.

## Edge direction

An edge lives on the dependent and points at the dependency:

```22:31:src/sis/models/entity.py
class Edge(BaseModel):
    """Typed design-time dependency edge pointing from dependent to dependency."""

    target: str
    rel: str
    type: EdgeType
    target_level: EntityLevel | None = None
    group: str | None = None
    group_mode: RedundancyMode | None = None
    source: str | None = None
```

`type` is `impacting` or `informational`. Only impacting edges reduce health. Informational edges record exposure without a health penalty.

The four levels have ranks in `LEVEL_ORDER`. Impacting edges must not point upward in that hierarchy; the entity validator enforces it.

## Reverse lookup

To walk upward, the code asks: which entities have an edge targeting these ids?

```66:69:src/sis/graph/repo.py
        elem_match: dict[str, Any] = {"target": {"$in": target_ids}}
        if edge_type is not None:
            elem_match["type"] = edge_type
        query: dict[str, Any] = {"edges": {"$elemMatch": elem_match}}
```

That query is served by the `edges_target_type` index.

## Upward BFS in `propagate_projection`

```67:70:src/sis/impact/propagate.py
    frontier = list(entities_by_id.keys())
    hop = 0

    while frontier:
```

Breadth-first search keeps a **frontier** of nodes discovered at the current hop.

On each hop:

1. Find informational dependants of the frontier and record exposure. They are not added to the next frontier.
2. Find impacting dependants. Record up to five paths per entity. Skip a path that would revisit the same entity (cycle safety).
3. Newly seen dependants become the next frontier.

```117:121:src/sis/impact/propagate.py
            if dep.id not in visited:
                visited.add(dep.id)
                next_frontier.append(dep.id)

        frontier = next_frontier
```

`visited` prevents infinite loops, including the same-level cycle in the NexFibre fixture.

The optional `on_hop_hook` lets tests observe hop numbers without changing the algorithm.

## Downward BFS

```163:167:src/sis/graph/repo.py
    async def reach_resources_from(self, start_id: str) -> list[str]:
        """Downward cycle-safe BFS along impacting edges returning reachable resource IDs."""
        visited: set[str] = set()
        frontier = [start_id]
        resources: list[str] = []
```

This walk follows `edge.target` from the start entity, collecting ids whose `level` is `resource`. Same ingredients: frontier, visited set, impacting edges only.

## Health scoring

After the walk, health is computed bottom-up. Entities are sorted by level rank so dependencies tend to be scored before dependants. Same-level cycles need a fixed-point loop:

```128:141:src/sis/impact/propagate.py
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
```

The loop repeats until no score changes, or until a safety bound.

```41:66:src/sis/impact/score.py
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
```

Rules in plain language:

- Informational edges are ignored here.
- Edges that share a `group` form a redundancy group. Ungrouped edges are singleton groups.
- `active/active` with more than one member uses the arithmetic mean.
- Otherwise the group score is the minimum (the active or weakest member).
- Entity health is the minimum across groups, and also against `direct_health` if the entity itself was seeded.

Severity maps to health through `settings.severity_weights` (`critical` → 0, `none` → 100). `health_to_severity` maps the derived score back to a tier.

## Failover retyping

When a standby becomes active, `retype_failover_edges` rewrites holder edges: the promoted target becomes `impacting`, peers in the same `active/standby` group become `informational`. That is a Zone 1 commit, which advances inventory version, which makes existing projections stale until the worker recomputes them.

## Customer/site rows

After scoring, projected entities at `customer_service` level become `CustomerSiteRow`s. Those rows are what operators and the demo assert on. They live on the Zone 2 projection, not on the Zone 3 envelope.

## Try this

Using `tests/test_impact_units.py`, compute by hand the active/active score when one member is 0 and the other is 100. Then explain why an informational edge to a failed backup leaves health at 100.

Hints: [../exercises.md](../exercises.md#03-advanced05-graph-traversal-and-scoring).

## Further reading

- [Python tutorial: data structures used as queues and sets](https://docs.python.org/3/tutorial/datastructures.html)
- Existing design notes: [../assurance-graph.md](../../assurance-graph.md), [../impact.md](../../impact.md)
- Next: [Embeddings, vector search, and RAG](06-embeddings-vector-search-rag.md)
