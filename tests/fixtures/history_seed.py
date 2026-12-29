"""Synthetic historical outage and problem seed generator (task 7.1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from sis.models import (
    ItsmRecordDocument,
    OutageEnvelopeDocument,
    OutageWindow,
    RootCause,
    RootCauseEntry,
    TicketLink,
)
from sis.rag.embed import Embedder, ensure_embedding, render_itsm_summary, render_outage_summary

_UNPLANNED_ARCHETYPES: tuple[tuple[str, str, str, float, str], ...] = (
    (
        "fibre_cut",
        "Fibre cut on Manchester to London optical trunk affecting enterprise VPN",
        "Spliced severed 96-core dark fibre duct and verified optical RX power.",
        14400.0,
        "MAN1",
    ),
    (
        "line_card_failure",
        "Line card failure on core router causing BGP session resets",
        "Replaced faulty line card LC-2 and verified BGP convergence on core ring.",
        5400.0,
        "MAN1",
    ),
    (
        "bgp_flap",
        "BGP flap on core ring peering sessions causing transient packet loss",
        "Cleared route-reflector Dampening policy and stabilised iBGP timers.",
        2700.0,
        "LDS1",
    ),
    (
        "power_psu_fault",
        "Dual PSU power shelf failure at Birmingham aggregation site",
        "Swapped failed rectifier module and restored DC feed B.",
        7200.0,
        "BHM1",
    ),
    (
        "transponder_fault",
        "DWDM optical transponder laser degradation on wavelength circuit",
        "Migrated wavelength to standby transponder card and tuned OSNR.",
        4200.0,
        "LON1",
    ),
)

_PLANNED_ARCHETYPES: tuple[tuple[str, str, float, float, str], ...] = (
    (
        "os_upgrade",
        "Planned core router OS security upgrade maintenance window",
        7200.0,
        900.0,
        "MAN1",
    ),
    (
        "fibre_splice",
        "Planned dark fibre diversion splice during overnight maintenance",
        10800.0,
        1200.0,
        "LON1",
    ),
    (
        "card_migration",
        "Planned 100G line card capacity upgrade on PE router",
        5400.0,
        600.0,
        "BHM1",
    ),
)


async def seed_historical_corpus(
    db: AsyncDatabase[dict[str, Any]],
    embedder: Embedder,
    *,
    num_outages: int = 220,
    num_problems: int = 220,
    inventory_version: int = 1,
) -> tuple[int, int]:
    """Seed >= 200 resolved past outages and >= 200 resolved problems with embeddings."""
    base = datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)

    outage_docs: list[dict[str, Any]] = []
    for i in range(num_outages):
        is_planned = i % 3 == 0
        start = base + timedelta(hours=i * 6)
        jitter = ((i % 7) - 3) * 300.0

        if is_planned:
            code, desc, planned_s, base_overrun, site = _PLANNED_ARCHETYPES[
                i % len(_PLANNED_ARCHETYPES)
            ]
            actual_s = max(1800.0, planned_s + base_overrun + jitter * 0.5)
            outage = OutageEnvelopeDocument(
                _id=f"out:hist:p-{i:04d}",
                kind="planned",
                lifecycle_state="closed",
                freeze_state="frozen",
                frozen_at=start + timedelta(seconds=actual_s),
                window=OutageWindow(
                    started_at=start,
                    ended_at=start + timedelta(seconds=actual_s),
                    planned_start=start,
                    planned_end=start + timedelta(seconds=planned_s),
                ),
                correlation_status="correlated",
                ticket_links=[
                    TicketLink(
                        ticket_type="change_request",
                        ticket_id=f"CHG-HIST-{i:04d}",
                        role="primary",
                        linked_at=start,
                    )
                ],
                root_cause=RootCause(
                    engines=[RootCauseEntry(source="planned-change", detail=desc)],
                    tickets=[RootCauseEntry(source="servicenow", detail=desc, cause_code=code)],
                ),
                created_at=start,
                updated_at=start + timedelta(seconds=actual_s),
            )
            scope = f"planned maintenance at {site}"
        else:
            code, desc, _res, base_dur, site = _UNPLANNED_ARCHETYPES[i % len(_UNPLANNED_ARCHETYPES)]
            actual_s = max(900.0, base_dur + jitter)
            outage = OutageEnvelopeDocument(
                _id=f"out:hist:u-{i:04d}",
                kind="unplanned",
                lifecycle_state="resolved",
                freeze_state="frozen",
                frozen_at=start + timedelta(seconds=actual_s),
                window=OutageWindow(
                    started_at=start,
                    ended_at=start + timedelta(seconds=actual_s),
                ),
                correlation_status="correlated",
                ticket_links=[
                    TicketLink(
                        ticket_type="incident",
                        ticket_id=f"INC-HIST-{i:04d}",
                        role="primary",
                        linked_at=start,
                    )
                ],
                root_cause=RootCause(
                    engines=[RootCauseEntry(source="engine-optical", detail=desc)],
                    tickets=[RootCauseEntry(source="servicenow", detail=desc, cause_code=code)],
                ),
                created_at=start,
                updated_at=start + timedelta(seconds=actual_s),
            )
            scope = f"unplanned fault at {site}"

        summary = render_outage_summary(outage, scope_note=scope)
        s_hash, vec, model_id, _ = ensure_embedding(summary, "", None, None, embedder)
        outage = outage.model_copy(
            update={
                "summary": summary,
                "summary_hash": s_hash,
                "embedding": vec,
                "embedding_model": model_id,
            }
        )
        outage_docs.append(outage.model_dump(by_alias=True))

    problem_docs: list[dict[str, Any]] = []
    for i in range(num_problems):
        code, desc, resolution, base_fix, site = _UNPLANNED_ARCHETYPES[
            i % len(_UNPLANNED_ARCHETYPES)
        ]
        jitter = ((i % 5) - 2) * 240.0
        fix_s = max(600.0, base_fix + jitter)
        ts = base + timedelta(hours=i * 5)
        prb = ItsmRecordDocument(
            _id=f"itsm:servicenow:PRB-HIST-{i:04d}",
            record_type="problem",
            ticket_id=f"PRB-HIST-{i:04d}",
            state="Resolved",
            short_description=desc,
            description=f"{desc} at site {site}",
            cause_code=code,
            resolution=resolution,
            fix_duration_s=fix_s,
            inventory_version=inventory_version,
            updated_at=ts,
        )
        summary = render_itsm_summary(prb)
        s_hash, vec, model_id, _ = ensure_embedding(summary, "", None, None, embedder)
        prb = prb.model_copy(
            update={
                "summary": summary,
                "summary_hash": s_hash,
                "embedding": vec,
                "embedding_model": model_id,
            }
        )
        problem_docs.append(prb.model_dump(by_alias=True))

    if outage_docs:
        await db["outages"].insert_many(outage_docs)
    if problem_docs:
        await db["itsm_records"].insert_many(problem_docs)
    return len(outage_docs), len(problem_docs)
