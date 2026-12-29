"""Option A outage intake, correlation, multi-ticket linking, and root cause (tasks 5.2, 5.3)."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from sis.config import Settings
from sis.impact.assessments import AssessmentService
from sis.models import (
    EngineAssessmentDocument,
    EngineAssessmentPointer,
    EngineProjectionPointer,
    ImpactProjectionDocument,
    ItsmRecordDocument,
    LinkedOutageRef,
    OutageEnvelopeDocument,
    OutageLifecycleState,
    OutageRelation,
    OutageWindow,
    RootCause,
    RootCauseEntry,
    TicketLink,
    TicketRole,
    TimelineEntry,
    utc_now,
)
from sis.outages.envelope import OutageEnvelopeStore
from sis.outages.freeze import OutageFrozenError
from sis.rag.embed import Embedder

_OPEN_STATES: tuple[OutageLifecycleState, ...] = ("scheduled", "active", "mitigated")


def _scope_note_for_projection(projection: ImpactProjectionDocument) -> str:
    customers = sorted({r.customer_id for r in projection.customer_site_rows if r.customer_id})
    sites = sorted({r.site for r in projection.customer_site_rows if r.site})
    parts = [f"{len(projection.customer_site_rows)} customer/site rows"]
    if customers:
        parts.append(f"customers={','.join(customers)}")
    if sites:
        parts.append(f"sites={','.join(sites)}")
    return " ".join(parts)


def _engine_root_cause(assessment: EngineAssessmentDocument) -> RootCauseEntry:
    causes = [n.cause for n in assessment.impacted_nodes if n.cause]
    detail = "; ".join(dict.fromkeys(causes)) if causes else "Impacted network resources reported"
    return RootCauseEntry(
        source=assessment.engine_id,
        detail=detail,
        resource_ids=list(assessment.originating_resources),
    )


def _ticket_root_cause(ticket: ItsmRecordDocument) -> RootCauseEntry:
    if ticket.record_type == "change_request":
        parts = [
            p for p in (ticket.change_type, ticket.justification, ticket.short_description) if p
        ]
        detail = " - ".join(parts)
    else:
        detail = ticket.short_description
    return RootCauseEntry(
        source=ticket.system,
        detail=detail,
        resource_ids=list(ticket.ci_ids),
        cause_code=ticket.cause_code,
    )


class OutageIntakeService:
    """Implements Option A outage envelope creation, multi-ticket attach, and explicit linking."""

    def __init__(
        self,
        db: AsyncDatabase[dict[str, Any]],
        settings: Settings,
        embedder: Embedder,
    ) -> None:
        self._db = db
        self._settings = settings
        self._embedder = embedder
        self._store = OutageEnvelopeStore(db, settings, embedder)
        self._assessments = AssessmentService(db, settings)

    async def _footprint_for_outage(self, outage: OutageEnvelopeDocument) -> set[str]:
        """Collect all entity IDs referenced by an outage's Zone 2 projections & tickets."""
        ids: set[str] = set()
        for entry in outage.root_cause.engines:
            ids.update(entry.resource_ids)
        for entry in outage.root_cause.tickets:
            ids.update(entry.resource_ids)

        prj_ids = [p.projection_id for p in outage.projection_refs.values()]
        if prj_ids:
            async for pdoc in self._db["impact_projections"].find({"_id": {"$in": prj_ids}}):
                prj = ImpactProjectionDocument.model_validate(pdoc)
                ids.update(e.entity_id for e in prj.entities)
        return ids

    async def _find_matching_open_outage(
        self,
        candidate_entity_ids: set[str],
        *,
        ticket_id: str | None = None,
    ) -> OutageEnvelopeDocument | None:
        if ticket_id is not None:
            linked = await self._db["outages"].find_one(
                {
                    "freeze_state": "unfrozen",
                    "ticket_links.ticket_id": ticket_id,
                }
            )
            if linked is not None:
                return OutageEnvelopeDocument.model_validate(linked)

        if not candidate_entity_ids:
            return None

        cutoff = utc_now() - timedelta(seconds=self._settings.correlation_window_seconds)
        cursor = self._db["outages"].find(
            {
                "freeze_state": "unfrozen",
                "lifecycle_state": {"$in": list(_OPEN_STATES)},
                "created_at": {"$gte": cutoff},
            }
        )
        async for doc in cursor:
            outage = OutageEnvelopeDocument.model_validate(doc)
            footprint = await self._footprint_for_outage(outage)
            if not footprint.isdisjoint(candidate_entity_ids):
                return outage
        return None

    async def on_assessment_and_projection(
        self,
        assessment: EngineAssessmentDocument,
        projection: ImpactProjectionDocument,
    ) -> OutageEnvelopeDocument | None:
        """Correlate a Zone 2 assessment/projection to an open outage or open one impact-first."""
        if not projection.customer_site_rows:
            return None

        footprint = {e.entity_id for e in projection.entities}
        footprint.update(assessment.originating_resources)
        existing = await self._find_matching_open_outage(footprint)
        now = utc_now()
        rc_entry = _engine_root_cause(assessment)

        if existing is not None:
            new_asm_refs = dict(existing.assessment_refs)
            new_asm_refs[assessment.engine_id] = EngineAssessmentPointer(
                assessment_id=assessment.id,
                inventory_version=assessment.inventory_version,
            )
            new_prj_refs = dict(existing.projection_refs)
            new_prj_refs[assessment.engine_id] = EngineProjectionPointer(
                projection_id=projection.id,
                inventory_version=projection.inventory_version,
            )
            engine_rcs = [
                e for e in existing.root_cause.engines if e.source != assessment.engine_id
            ]
            engine_rcs.append(rc_entry)

            updated = existing.model_copy(
                update={
                    "assessment_refs": new_asm_refs,
                    "projection_refs": new_prj_refs,
                    "root_cause": existing.root_cause.model_copy(update={"engines": engine_rcs}),
                    "timeline": [
                        *existing.timeline,
                        TimelineEntry(
                            timestamp=now,
                            event="assessment_updated",
                            detail=(
                                f"Updated pointers for engine {assessment.engine_id} "
                                f"at v{projection.inventory_version}"
                            ),
                            ref_id=assessment.id,
                        ),
                    ],
                }
            )
            return await self._store.save_envelope(
                updated,
                scope_note=_scope_note_for_projection(projection),
            )

        # Impact-window-first creation (before any ticket exists or settles)
        outage_id = f"out:{uuid.uuid4().hex[:10]}"
        envelope = OutageEnvelopeDocument(
            _id=outage_id,
            kind="unplanned",
            lifecycle_state="active",
            freeze_state="unfrozen",
            window=OutageWindow(started_at=assessment.analysed_at),
            correlation_status="pending",
            ticket_links=[],
            linked_outages=[],
            assessment_refs={
                assessment.engine_id: EngineAssessmentPointer(
                    assessment_id=assessment.id,
                    inventory_version=assessment.inventory_version,
                )
            },
            projection_refs={
                assessment.engine_id: EngineProjectionPointer(
                    projection_id=projection.id,
                    inventory_version=projection.inventory_version,
                )
            },
            root_cause=RootCause(engines=[rc_entry], tickets=[]),
            timeline=[
                TimelineEntry(
                    timestamp=now,
                    event="opened_impact_first",
                    detail=(
                        f"Opened unplanned outage envelope from engine {assessment.engine_id} "
                        f"before ticket correlation"
                    ),
                    ref_id=assessment.id,
                )
            ],
            created_at=now,
            updated_at=now,
        )
        return await self._store.save_envelope(
            envelope,
            scope_note=_scope_note_for_projection(projection),
        )

    async def on_itsm_ticket(self, ticket: ItsmRecordDocument) -> OutageEnvelopeDocument | None:
        """Apply Option A ticket intake: attach to open matching envelope or open ticket shell."""
        if ticket.record_type == "problem":
            return None

        now = utc_now()
        ci_set = set(ticket.ci_ids)
        existing = await self._find_matching_open_outage(ci_set, ticket_id=ticket.ticket_id)

        if existing is not None:
            return await self._attach_ticket_to_envelope(existing, ticket)

        if ticket.record_type == "change_request":
            # Planned maintenance runs its impact assessment on Zone 2, never inside Zone 3
            outcome = await self._assessments.create_planned_change_assessment(ticket)
            if outcome.projection is None or not outcome.projection.customer_site_rows:
                return None

            state_low = ticket.state.lower()
            lifecycle: OutageLifecycleState = "scheduled"
            if state_low in ("implement", "in progress"):
                lifecycle = "active"
            elif state_low in ("cancelled", "canceled"):
                lifecycle = "cancelled"
            elif state_low in ("closed", "resolved"):
                lifecycle = "resolved"

            outage_id = f"out:{uuid.uuid4().hex[:10]}"
            envelope = OutageEnvelopeDocument(
                _id=outage_id,
                kind="planned",
                lifecycle_state=lifecycle,
                freeze_state="unfrozen",
                window=OutageWindow(
                    started_at=ticket.planned_start if lifecycle == "active" else None,
                    planned_start=ticket.planned_start,
                    planned_end=ticket.planned_end,
                ),
                correlation_status="correlated",
                ticket_links=[
                    TicketLink(
                        system=ticket.system,
                        ticket_type="change_request",
                        ticket_id=ticket.ticket_id,
                        role="primary",
                        linked_at=now,
                    )
                ],
                assessment_refs={
                    outcome.assessment.engine_id: EngineAssessmentPointer(
                        assessment_id=outcome.assessment.id,
                        inventory_version=outcome.assessment.inventory_version,
                    )
                },
                projection_refs={
                    outcome.projection.engine_id: EngineProjectionPointer(
                        projection_id=outcome.projection.id,
                        inventory_version=outcome.projection.inventory_version,
                    )
                },
                root_cause=RootCause(
                    engines=[_engine_root_cause(outcome.assessment)],
                    tickets=[_ticket_root_cause(ticket)],
                ),
                timeline=[
                    TimelineEntry(
                        timestamp=now,
                        event="opened_planned_change",
                        detail=f"Opened planned outage envelope from change {ticket.ticket_id}",
                        ref_id=ticket.ticket_id,
                    )
                ],
                created_at=now,
                updated_at=now,
            )
            return await self._store.save_envelope(
                envelope,
                scope_note=_scope_note_for_projection(outcome.projection),
            )

        # Unmatched incident opens its own ticket-initiated unplanned envelope
        outage_id = f"out:{uuid.uuid4().hex[:10]}"
        envelope = OutageEnvelopeDocument(
            _id=outage_id,
            kind="unplanned",
            lifecycle_state="active",
            freeze_state="unfrozen",
            window=OutageWindow(started_at=now),
            correlation_status="correlated",
            ticket_links=[
                TicketLink(
                    system=ticket.system,
                    ticket_type="incident",
                    ticket_id=ticket.ticket_id,
                    role="primary",
                    linked_at=now,
                )
            ],
            root_cause=RootCause(engines=[], tickets=[_ticket_root_cause(ticket)]),
            timeline=[
                TimelineEntry(
                    timestamp=now,
                    event="opened_from_ticket",
                    detail=f"Opened ticket-initiated unplanned outage from {ticket.ticket_id}",
                    ref_id=ticket.ticket_id,
                )
            ],
            created_at=now,
            updated_at=now,
        )
        return await self._store.save_envelope(envelope)

    async def _attach_ticket_to_envelope(
        self,
        outage: OutageEnvelopeDocument,
        ticket: ItsmRecordDocument,
    ) -> OutageEnvelopeDocument:
        """Attach or update a ticket on an existing unfrozen envelope without altering `kind`."""
        now = utc_now()
        already_linked = any(t.ticket_id == ticket.ticket_id for t in outage.ticket_links)
        ticket_links = list(outage.ticket_links)
        timeline = list(outage.timeline)

        if not already_linked:
            role: TicketRole
            if outage.kind == "unplanned" and ticket.record_type == "change_request":
                role = "remediation"
            elif outage.kind == "planned" and ticket.record_type == "incident":
                role = "related"
            elif not ticket_links:
                role = "primary"
            else:
                role = "related"

            ticket_links.append(
                TicketLink(
                    system=ticket.system,
                    ticket_type=ticket.record_type,
                    ticket_id=ticket.ticket_id,
                    role=role,
                    linked_at=now,
                )
            )
            timeline.append(
                TimelineEntry(
                    timestamp=now,
                    event="ticket_linked",
                    detail=f"Linked {ticket.record_type} {ticket.ticket_id} with role={role}",
                    ref_id=ticket.ticket_id,
                )
            )

        # Update lifecycle state when primary/linked ticket transitions
        lifecycle = outage.lifecycle_state
        window = outage.window
        state_low = ticket.state.lower()
        if state_low in ("resolved",) and lifecycle not in ("resolved", "closed", "cancelled"):
            lifecycle = "resolved"
            window = window.model_copy(update={"ended_at": ticket.resolved_at or now})
            timeline.append(
                TimelineEntry(
                    timestamp=now,
                    event="lifecycle:resolved",
                    detail=f"Ticket {ticket.ticket_id} resolved: {ticket.resolution or ''}".strip(),
                    ref_id=ticket.ticket_id,
                )
            )
        elif state_low in ("cancelled", "canceled") and outage.kind == "planned":
            lifecycle = "cancelled"
            window = window.model_copy(update={"ended_at": now})
            timeline.append(
                TimelineEntry(
                    timestamp=now,
                    event="lifecycle:cancelled",
                    detail=f"Planned change {ticket.ticket_id} cancelled",
                    ref_id=ticket.ticket_id,
                )
            )
        elif state_low == "implement" and lifecycle == "scheduled":
            lifecycle = "active"
            window = window.model_copy(update={"started_at": now})
            timeline.append(
                TimelineEntry(
                    timestamp=now,
                    event="lifecycle:active",
                    detail=f"Planned change {ticket.ticket_id} entered Implement",
                    ref_id=ticket.ticket_id,
                )
            )

        ticket_rcs = [
            entry
            for entry in outage.root_cause.tickets
            if entry.detail != _ticket_root_cause(ticket).detail
        ]
        ticket_rcs.append(_ticket_root_cause(ticket))

        updated = outage.model_copy(
            update={
                "lifecycle_state": lifecycle,
                "window": window,
                "correlation_status": "correlated",
                "ticket_links": ticket_links,
                "root_cause": outage.root_cause.model_copy(update={"tickets": ticket_rcs}),
                "timeline": timeline,
            }
        )
        return await self._store.save_envelope(updated)

    async def link_ticket_explicit(
        self,
        outage_id: str,
        ticket_link: TicketLink,
    ) -> OutageEnvelopeDocument:
        """Explicitly attach a ticket to an unfrozen outage envelope without changing `kind`."""
        outage = await self._store.get_envelope(outage_id)
        if outage is None:
            raise KeyError(f"Outage not found: {outage_id}")
        if outage.freeze_state == "frozen":
            raise OutageFrozenError(f"Cannot link ticket to frozen outage {outage_id}")

        if any(t.ticket_id == ticket_link.ticket_id for t in outage.ticket_links):
            return outage

        now = utc_now()
        updated = outage.model_copy(
            update={
                "correlation_status": "correlated",
                "ticket_links": [*outage.ticket_links, ticket_link],
                "timeline": [
                    *outage.timeline,
                    TimelineEntry(
                        timestamp=now,
                        event="ticket_linked",
                        detail=(
                            f"Explicitly linked {ticket_link.ticket_type} "
                            f"{ticket_link.ticket_id} (role={ticket_link.role})"
                        ),
                        ref_id=ticket_link.ticket_id,
                    ),
                ],
            }
        )
        return await self._store.save_envelope(updated)

    async def link_outages_explicit(
        self,
        source_outage_id: str,
        target_outage_id: str,
        *,
        relation: OutageRelation = "related",
    ) -> tuple[OutageEnvelopeDocument, OutageEnvelopeDocument]:
        """Explicitly link two outage envelopes without mutating or deleting either's ownership."""
        src = await self._store.get_envelope(source_outage_id)
        tgt = await self._store.get_envelope(target_outage_id)
        if src is None:
            raise KeyError(f"Outage not found: {source_outage_id}")
        if tgt is None:
            raise KeyError(f"Outage not found: {target_outage_id}")

        inverse: OutageRelation = (
            "child" if relation == "parent" else "parent" if relation == "child" else "related"
        )
        now = utc_now()

        if not any(link.outage_id == target_outage_id for link in src.linked_outages):
            src = await self._store.save_envelope(
                src.model_copy(
                    update={
                        "linked_outages": [
                            *src.linked_outages,
                            LinkedOutageRef(
                                outage_id=target_outage_id,
                                relation=relation,
                                linked_at=now,
                            ),
                        ],
                        "timeline": [
                            *src.timeline,
                            TimelineEntry(
                                timestamp=now,
                                event="outage_linked",
                                detail=f"Linked to {target_outage_id} ({relation})",
                                ref_id=target_outage_id,
                            ),
                        ],
                    }
                )
            )

        if not any(link.outage_id == source_outage_id for link in tgt.linked_outages):
            tgt = await self._store.save_envelope(
                tgt.model_copy(
                    update={
                        "linked_outages": [
                            *tgt.linked_outages,
                            LinkedOutageRef(
                                outage_id=source_outage_id,
                                relation=inverse,
                                linked_at=now,
                            ),
                        ],
                        "timeline": [
                            *tgt.timeline,
                            TimelineEntry(
                                timestamp=now,
                                event="outage_linked",
                                detail=f"Linked to {source_outage_id} ({inverse})",
                                ref_id=source_outage_id,
                            ),
                        ],
                    }
                )
            )

        return src, tgt
