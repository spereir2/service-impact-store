# Walkthrough: impact assessment from engine JSON to projections

This tour follows `POST /sia/assessments` from raw SIA JSON to a Zone 2 projection and, when customer impact exists, a Zone 3 outage envelope.

## 1. HTTP entry

`src/sis/api/app.py` — `post_sia_assessment` (lines 234–268).

FastAPI validates the body as `SiaAssessmentRequest` (`src/sis/api/schemas.py`). The handler calls `ctx.assessments.intake_assessment`. If a projection was produced, it calls `ctx.intake.on_assessment_and_projection` and then `ctx.estimator.compute_and_store_estimates`. The response includes the assessment, projection id, outage id, and a freshness block.

## 2. Parse

`src/sis/impact/assessments.py` — `AssessmentService.intake_assessment` starts with `SiaPayloadParser.parse`.

`src/sis/impact/parsers.py` — `SiaPayloadParser.parse` (lines 262–369).

The parser hashes the payload, detects `graph`, `path_tree`, `netbox_trace`, or `flat`, and emits a `ParsedSiaPayload` with originating resources, impacted nodes, and edges. Unit tests in `tests/test_impact_units.py` lock each format.

## 3. Idempotency

Intake looks up `(engine_id, assessment_id)`. If a document exists with the same `payload_hash`, it returns the existing assessment and latest projection with `created=False`.

## 4. Resolve resource references

`AssessmentService._resolve_resource_ref` tries `_id`, then name, `attrs.cid`, `attrs.serial`, and `sources.id`. Unresolved refs are listed on the assessment; resolved nodes gain `entity_id`.

## 5. Clearance

If the payload names `clear_assessment_id`, that earlier assessment and its projections are marked cleared. Otherwise, active assessments from the same engine whose originating resources are disjoint from the current set are cleared. Clearance is independent per engine.

## 6. Persist Tier A and derive Tier B

A new `EngineAssessmentDocument` is upserted with id `asm:{engine_id}:{assessment_id}` and the live inventory version.

If any originating resource resolved, `ProjectionService.derive_and_save` calls `propagate_projection` and inserts the result.

`src/sis/impact/propagate.py` — `propagate_projection` (lines 31–208):

1. Choose snapshot version (live, unless `at_version` is passed).
2. Seed health from impacted nodes.
3. Upward BFS at that snapshot, recording paths and informational exposure.
4. Fixed-point health scoring via `compute_entity_health`.
5. Drop healthy non-seed entities.
6. Build `customer_site_rows` for customer services.
7. Return an `ImpactProjectionDocument` stamped with the snapshot version.

## 7. Open or update an outage

`src/sis/outages/intake.py` — `on_assessment_and_projection` (lines 139–235).

If the projection has no customer/site rows, no envelope is opened. Otherwise intake searches for an open unfrozen outage whose footprint overlaps. A match updates pointers, root cause, and timeline. No match creates an unplanned envelope with `correlation_status="pending"` and no tickets yet — impact-window-first.

The envelope stores pointers only. Customer/site rows stay on the projection. `OutageEnvelopeDocument` forbids extra fields so those rows cannot be copied onto the envelope by accident.

## 8. Estimates and freshness

The API then computes RAG estimates for the new or updated outage and assesses assessment freshness against the live inventory version.

## Files touched, in order

| Step | File | Function |
|---|---|---|
| HTTP | `src/sis/api/app.py` | `post_sia_assessment` |
| Parse | `src/sis/impact/parsers.py` | `SiaPayloadParser.parse` |
| Intake | `src/sis/impact/assessments.py` | `intake_assessment` |
| Project | `src/sis/impact/projections.py` | `derive_and_save` |
| Walk/score | `src/sis/impact/propagate.py`, `score.py` | `propagate_projection`, `compute_entity_health` |
| Correlate | `src/sis/outages/intake.py` | `on_assessment_and_projection` |
| Persist envelope | `src/sis/outages/envelope.py` | `save_envelope` |
| Estimate | `src/sis/rag/estimate.py` | `compute_and_store_estimates` |
| Freshness | `src/sis/freshness/assess.py` | `assess_assessment_freshness` |

## Try this

Read `scripts/demo_e2e.py` steps 2 and 3. Why does the second engine attach to the same `outage_id`, and which field on the envelope grows from one key to two?

Back to [walkthroughs](README.md).
