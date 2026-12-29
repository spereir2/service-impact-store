# Zone 3 Outage Event Envelopes

Zone 3 (`outages`) establishes each outage record as a **first-class correlation abstraction (event envelope)** — never a local blast-radius calculator or domain-truth generator.

## Three-Tier Separation

1. **Event lifecycle state (`outages`):** Identity, explicit `kind` (`planned` | `unplanned`), `lifecycle_state`, `freeze_state`, operational `window`, `ticket_links[]`, `linked_outages[]`, attributed `root_cause`, `timeline`, and pointers (`assessment_refs`, `projection_refs`). `OutageEnvelopeDocument` enforces `extra="forbid"` so local customer/site rows cannot be stored on the envelope.
2. **Engine-asserted impact (`engine_assessments`):** Raw + normalised SIA assertions per `engine_id`.
3. **Derived customer/site rows (`impact_projections`):** Blast radius (`customer_site_rows`, paths, health scores) joined at read time.

## Option A Intake & Multi-Ticket Linking Policy

- **Impact-window-first:** A Zone 2 assessment impacting customer services opens an `unplanned` envelope immediately (`ticket_links: []`, `correlation_status: "pending"`) before any ticket settles.
- **Multi-ticket attach:** Correlating tickets (`incident`, `change_request`, `problem`) attach into `ticket_links[]` with explicit roles (`primary`, `related`, `remediation`, `child`) without altering `kind` (linking an emergency change to an unplanned outage keeps `kind: "unplanned"`; linking an incident to a planned outage keeps `kind: "planned"`).
- **Planned changes:** Scheduled changes without an open matching envelope trigger a Zone 2 `planned-change` assessment and open a `planned` envelope referencing that projection.
- **Explicit multi-outage linking:** Separate ticket-initiated envelopes are connected via `linked_outages[]` (`POST /outages/{id}/link`) without silently mutating or deleting ownership.
- **Freeze state:** Closing or explicitly freezing an outage (`POST /outages/{id}/freeze`) locks `freeze_state: "frozen"` and `frozen_at`, preventing automated pointer updates or estimate recomputations from overwriting historical snapshots.
