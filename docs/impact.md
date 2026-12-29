# Zone 2 Service Impacts: Engine Assessments & Derived Customer/Site Projections

Zone 2 strictly separates **engine-asserted impact** from **derived customer/site rows** across two collections:

1. **Tier A — `engine_assessments`:** Raw + normalised structured JSON SIA assessments keyed by `(engine_id, assessment_id)`.
2. **Tier B — `impact_projections`:** Version-stamped upward-BFS blast radius (`entities`, `customer_site_rows`, `informational_exposure`) linked via `assessment_ref`.

## Multi-Format SIA Intake (`SiaPayloadParser`)

NetBox core does not include a native SIA engine. `SiaPayloadParser` accepts four JSON formats without requiring pre-flattening:

- **`graph`:** `originating_resources`/`root_nodes`, `nodes[]`, `edges[]`.
- **`path_tree`:** Nested target/circuit/service trees (`target_object_type`, `impacted_circuits`, `impacted_services` with `path_dependency`) from NetBox path/service-mapping plugins.
- **`netbox_trace`:** Ordered 3-tuple segment arrays `[near_end, cable, far_end]` matching NetBox `GET /api/dcim/interfaces/{id}/trace/`.
- **`flat`:** Legacy resource lists (`resources` / `impacted_resources`).

Resource references resolve against Zone 1 by `_id`, `name`, `attrs.cid`, `attrs.serial`, or `sources.id`. Unresolved references are listed under `unresolved` without aborting valid nodes.

## Propagation, Scoring & Independent Lifecycles

- **Upward BFS (`impact/propagate.py`):** Captures `snapshot_version` once at walk start, reads point-in-time Zone 1 snapshots, traverses `impacting` edges upward with a visited set, records `informational` edges under `informational_exposure` without reducing health, and emits `customer_site_rows`.
- **Health Scoring (`impact/score.py`):** Severity defaults (`critical=0`, `major=40`, `minor=75`, `warning=90`, `none=100`). Impacting edges group by `edge.group`; `active/active` groups take the mean, `active/standby` and singleton groups take the minimum, and entity health is the minimum across groups.
- **Planned Maintenance:** Scheduled change assessments execute on Zone 2 under `engine_id="planned-change"`, keeping Zone 3 free of local blast-radius calculation.
- **Supersession, Clearance & Expiry:** Inventory advances recompute active projections and mark prior versions `superseded` (`superseded_by`). Recovery assessments clear matching engine records (`status: "cleared"`), and TTL expiry transitions overdue assessments/projections to `status: "expired"` independently.
