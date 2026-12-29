"""Cross-source entity reconciliation on configurable correlation keys (task 2.6)."""

from __future__ import annotations

from dataclasses import dataclass

from sis.config import Settings
from sis.models import Edge, EntityDocument, ItsmRecordDocument, SourceRef


@dataclass
class ReconciledBatch:
    """Entities and ITSM records after cross-source correlation and reference remapping."""

    entities: list[EntityDocument]
    itsm_records: list[ItsmRecordDocument]
    id_remap: dict[str, str]
    single_source_ids: list[str]


def _extract_key(entity: EntityDocument, key_name: str) -> str | None:
    if key_name == "serial":
        val = entity.attrs.get("serial")
        return str(val).strip().lower() if val else None
    if key_name in ("hostname", "name"):
        return entity.name.strip().lower() if entity.name else None
    val = entity.attrs.get(key_name)
    return str(val).strip().lower() if val else None


def _merge_sources(a: list[SourceRef], b: list[SourceRef]) -> list[SourceRef]:
    seen = {(s.system, s.type, str(s.id)) for s in a}
    merged = list(a)
    for src in b:
        sig = (src.system, src.type, str(src.id))
        if sig not in seen:
            merged.append(src)
            seen.add(sig)
    return merged


def _merge_edges(a: list[Edge], b: list[Edge]) -> list[Edge]:
    seen = {(e.target, e.rel, e.type, e.group) for e in a}
    merged = list(a)
    for edge in b:
        sig = (edge.target, edge.rel, edge.type, edge.group)
        if sig not in seen:
            merged.append(edge)
            seen.add(sig)
    return merged


class Reconciler:
    """Merges entities representing the same real-world asset across read-only sources."""

    def __init__(self, settings: Settings) -> None:
        self._keys = settings.correlation_keys

    def reconcile(
        self,
        entities: list[EntityDocument],
        itsm_records: list[ItsmRecordDocument] | None = None,
    ) -> ReconciledBatch:
        tickets = itsm_records or []
        # Deterministic ordering: prefer NetBox as canonical anchor when matching with ServiceNow
        ordered = sorted(
            entities,
            key=lambda e: (
                0 if any(s.system == "netbox" for s in e.sources) else 1,
                e.id,
            ),
        )

        merged_by_id: dict[str, EntityDocument] = {}
        key_index: dict[tuple[str, str], str] = {}
        id_remap: dict[str, str] = {}

        for ent in ordered:
            matched_id: str | None = None
            for key_name in self._keys:
                key_val = _extract_key(ent, key_name)
                if key_val and (key_name, key_val) in key_index:
                    candidate_id = key_index[(key_name, key_val)]
                    candidate = merged_by_id[candidate_id]
                    # Only reconcile across different systems at the same hierarchy level
                    cand_systems = {s.system for s in candidate.sources}
                    ent_systems = {s.system for s in ent.sources}
                    if candidate.level == ent.level and cand_systems != ent_systems:
                        matched_id = candidate_id
                        break

            if matched_id is not None:
                base = merged_by_id[matched_id]
                merged_sources = _merge_sources(base.sources, ent.sources)
                merged_attrs = {**ent.attrs, **base.attrs}
                merged_edges = _merge_edges(base.edges, ent.edges)
                systems = {s.system for s in merged_sources}
                merged_by_id[matched_id] = base.model_copy(
                    update={
                        "sources": merged_sources,
                        "single_source": len(systems) <= 1,
                        "site": base.site or ent.site,
                        "customer_id": base.customer_id or ent.customer_id,
                        "attrs": merged_attrs,
                        "edges": merged_edges,
                    }
                )
                id_remap[ent.id] = matched_id
            else:
                systems = {s.system for s in ent.sources}
                stored = ent.model_copy(update={"single_source": len(systems) <= 1})
                merged_by_id[stored.id] = stored
                for key_name in self._keys:
                    key_val = _extract_key(stored, key_name)
                    if key_val:
                        key_index.setdefault((key_name, key_val), stored.id)

        # Remap edge targets and ITSM ci_ids pointing to merged-away secondary IDs
        final_entities: list[EntityDocument] = []
        single_source_ids: list[str] = []
        for ent in merged_by_id.values():
            remapped_edges: list[Edge] = []
            seen_edges: set[tuple[str, str, str, str | None]] = set()
            for edge in ent.edges:
                new_target = id_remap.get(edge.target, edge.target)
                if new_target == ent.id:
                    continue
                sig = (new_target, edge.rel, edge.type, edge.group)
                if sig not in seen_edges:
                    seen_edges.add(sig)
                    remapped_edges.append(edge.model_copy(update={"target": new_target}))
            updated_ent = ent.model_copy(update={"edges": remapped_edges})
            final_entities.append(updated_ent)
            if updated_ent.single_source:
                single_source_ids.append(updated_ent.id)

        final_tickets: list[ItsmRecordDocument] = []
        for ticket in tickets:
            remapped_cis: list[str] = []
            for cid in ticket.ci_ids:
                mapped = id_remap.get(cid, cid)
                if mapped not in remapped_cis:
                    remapped_cis.append(mapped)
            final_tickets.append(ticket.model_copy(update={"ci_ids": remapped_cis}))

        return ReconciledBatch(
            entities=final_entities,
            itsm_records=final_tickets,
            id_remap=id_remap,
            single_source_ids=single_source_ids,
        )
