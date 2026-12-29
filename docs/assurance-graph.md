# Assurance Graph

The Zone 1 assurance graph models infrastructure and customer services across **four ordered levels**:

```
customer_topology (3) → customer_service (2) → network_service (1) → resource (0)
```

## Edge Semantics

- **Direction:** Edges point from the dependent entity to its dependency (downward or same-level). Impact therefore propagates **upward** against edge direction.
- **Validation:** Every edge requires `type ∈ {"impacting", "informational"}`. An `impacting` edge pointing to a strictly higher level is rejected at Pydantic validation time.
- **Redundancy & Failover:** Edges in an `active/standby` group start with the primary path as `impacting` and the standby path as `informational`. When the standby dependency transitions to `state.role == "active"`, `retype_failover_edges()` flips the edges, regenerates the holder's summary and embedding, and commits a new record version.
- **Cycle Tolerance:** Same-level cycles (such as ring network services `NS-RING-LDS1-A <-> NS-RING-LDS1-B`) are allowed; all traversals maintain a visited set to guarantee termination without duplicate visits.
- **Indexing:** Reverse dependency lookups query `{"edges": {"$elemMatch": {"target": ..., "type": ...}}}` backed by the multikey index `edges_target_type`.
- **Point-in-Time Reads:** `get_entity_at_version(db, id, N)` reads current `entities` and substitutes the latest `entity_history` snapshot with `inventory_version <= N` whenever the live entity changed after `N`.
