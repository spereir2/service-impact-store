"""Normaliser mapping raw SourceObjects to EntityDocument and ItsmRecordDocument (task 2.5)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

from sis.config import Settings
from sis.ingestion.adapters.base import SourceObject
from sis.models import (
    Alarm,
    Edge,
    EdgeType,
    EntityDocument,
    EntityLevel,
    IngestionError,
    ItsmRecordDocument,
    ItsmRecordType,
    RedundancyMode,
    RuntimeRole,
    RuntimeState,
    SourceRef,
    utc_now,
)


@dataclass
class NormalisedBatch:
    """Output of normalising a batch of SourceObjects with isolated per-object errors."""

    entities: list[EntityDocument]
    itsm_records: list[ItsmRecordDocument]
    errors: list[IngestionError]


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    if "T" in value:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)


def _extract_site_name(payload: dict[str, Any]) -> str | None:
    site = payload.get("site")
    if isinstance(site, dict):
        name = site.get("name")
        return str(name) if name is not None else None
    if isinstance(site, str):
        return site
    term_a = payload.get("termination_a")
    if isinstance(term_a, dict) and isinstance(term_a.get("site"), dict):
        return str(term_a["site"].get("name"))
    loc = payload.get("location")
    if isinstance(loc, str) and loc:
        return loc
    return None


def _entity_id_for(system: str, obj_type: str, source_id: str | int) -> str:
    prefix = "nb" if system == "netbox" else "sn" if system == "servicenow" else system
    return f"ent:{obj_type}:{prefix}-{source_id}"


def _valid_role(raw: Any) -> RuntimeRole:
    if raw in ("active", "standby", "none"):
        return cast(RuntimeRole, raw)
    return "active"


def _valid_edge_type(raw: Any) -> EdgeType:
    if raw == "informational":
        return "informational"
    return "impacting"


def _valid_group_mode(raw: Any) -> RedundancyMode | None:
    if raw in ("active/active", "active/standby"):
        return cast(RedundancyMode, raw)
    return None


class Normaliser:
    """Converts read-only SourceObjects into Zone 1 EntityDocuments and ItsmRecordDocuments."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def normalise(self, objects: list[SourceObject]) -> NormalisedBatch:
        entities_by_id: dict[str, EntityDocument] = {}
        itsm_by_id: dict[str, ItsmRecordDocument] = {}
        errors: list[IngestionError] = []

        # Collect relational objects for pass 2 once base entities exist
        cables: list[SourceObject] = []
        cmdb_rels: list[SourceObject] = []
        task_cis: list[SourceObject] = []
        sn_sysid_to_ent_id: dict[str, str] = {}

        # Pass 1: base entities & ITSM tickets
        for obj in objects:
            try:
                if obj.object_type == "cmdb_rel_ci":
                    cmdb_rels.append(obj)
                    continue
                if obj.object_type == "task_ci":
                    task_cis.append(obj)
                    continue
                if obj.object_type in ("incident", "problem", "change_request"):
                    ticket = self._normalise_itsm(obj)
                    itsm_by_id[ticket.id] = ticket
                    continue

                if obj.object_type == "dcim.cable":
                    cables.append(obj)

                entity = self._normalise_entity(obj)
                entities_by_id[entity.id] = entity
                if obj.system == "servicenow":
                    sn_sysid_to_ent_id[str(obj.source_id)] = entity.id
            except Exception as exc:
                errors.append(
                    IngestionError(
                        object_id=str(obj.source_id),
                        object_type=obj.object_type,
                        error=str(exc),
                    )
                )

        # Pass 2a: turn NetBox cables into topology edges between connected devices
        for cable_obj in cables:
            try:
                self._apply_cable_edges(cable_obj, entities_by_id)
            except Exception as exc:
                errors.append(
                    IngestionError(
                        object_id=str(cable_obj.source_id),
                        object_type="dcim.cable",
                        error=str(exc),
                    )
                )

        # Pass 2b: apply ServiceNow cmdb_rel_ci edges
        for rel_obj in cmdb_rels:
            try:
                self._apply_cmdb_rel(rel_obj, entities_by_id, sn_sysid_to_ent_id)
            except Exception as exc:
                errors.append(
                    IngestionError(
                        object_id=str(rel_obj.source_id),
                        object_type="cmdb_rel_ci",
                        error=str(exc),
                    )
                )

        # Pass 2c: resolve ITSM CI links (including task_ci)
        task_ci_map: dict[str, list[str]] = {}
        for tci in task_cis:
            p = tci.payload
            task_num = str(p.get("task_number") or "")
            ci_ref = p.get("entity_ref") or sn_sysid_to_ent_id.get(str(p.get("ci_item") or ""))
            if task_num and ci_ref:
                task_ci_map.setdefault(task_num, []).append(str(ci_ref))

        for ticket in itsm_by_id.values():
            resolved_cis: list[str] = []
            for raw_ci in ticket.ci_ids:
                mapped = sn_sysid_to_ent_id.get(raw_ci, raw_ci)
                if mapped not in resolved_cis:
                    resolved_cis.append(mapped)
            for extra_ci in task_ci_map.get(ticket.ticket_id, []):
                if extra_ci not in resolved_cis:
                    resolved_cis.append(extra_ci)
            ticket.ci_ids = resolved_cis

        return NormalisedBatch(
            entities=list(entities_by_id.values()),
            itsm_records=list(itsm_by_id.values()),
            errors=errors,
        )

    def _normalise_entity(self, obj: SourceObject) -> EntityDocument:
        p = obj.payload
        if not isinstance(p, dict):
            raise ValueError("Payload must be a JSON object")

        level_str, kind = self._settings.map_source_type(obj.object_type)
        level = cast(EntityLevel, level_str)
        name = str(
            p.get("name")
            or p.get("cid")
            or p.get("address")
            or p.get("label")
            or f"{obj.object_type}-{obj.source_id}"
        )
        if not name.strip():
            raise ValueError("Entity name cannot be empty")

        ent_id = _entity_id_for(obj.system, obj.object_type, obj.source_id)
        site = _extract_site_name(p)
        customer_id = str(p["company"]) if p.get("company") else None

        service_type_id: str | None = None
        if obj.object_type == "service.instance" and p.get("service_type_id") is not None:
            service_type_id = _entity_id_for("netbox", "service.type", p["service_type_id"])

        attrs: dict[str, Any] = {}
        if p.get("serial") or p.get("serial_number"):
            attrs["serial"] = str(p.get("serial") or p.get("serial_number"))
        if isinstance(p.get("role"), dict) and p["role"].get("slug"):
            attrs["role"] = str(p["role"]["slug"])
        if p.get("sys_class_name"):
            attrs["ci_class"] = str(p["sys_class_name"])
        if p.get("cid"):
            attrs["cid"] = str(p["cid"])
        if p.get("address"):
            attrs["address"] = str(p["address"])
        if p.get("label"):
            attrs["label"] = str(p["label"])
        if p.get("description"):
            attrs["description"] = str(p["description"])
        if site:
            attrs["site"] = site
        if customer_id:
            attrs["customer_id"] = customer_id

        raw_custom = p.get("custom_fields")
        custom: dict[str, Any] = raw_custom if isinstance(raw_custom, dict) else {}
        oper_status = str(custom.get("oper_status") or p.get("oper_status") or "up")
        role = _valid_role(custom.get("ha_role") or p.get("ha_role") or p.get("role_state"))
        raw_alarms_val = p.get("alarms")
        raw_alarms: list[Any] = raw_alarms_val if isinstance(raw_alarms_val, list) else []
        alarms = [Alarm.model_validate(a) for a in raw_alarms]

        edges: list[Edge] = []
        # Service instance dependencies
        for dep in p.get("depends_on", []):
            if not isinstance(dep, dict):
                continue
            dep_sys = str(dep.get("system", obj.system))
            dep_type = str(dep.get("type", "dcim.device"))
            dep_id = dep["id"]
            tgt_level_str, _ = self._settings.map_source_type(dep_type)
            edges.append(
                Edge(
                    target=_entity_id_for(dep_sys, dep_type, dep_id),
                    rel="depends_on",
                    type=_valid_edge_type(dep.get("edge_type")),
                    target_level=cast(EntityLevel, tgt_level_str),
                    group=dep.get("group"),
                    group_mode=_valid_group_mode(dep.get("group_mode")),
                    source=f"{obj.system}.{obj.object_type}:{obj.source_id}",
                )
            )

        # Service instance -> service type (informational catalogue reference)
        if service_type_id is not None:
            edges.append(
                Edge(
                    target=service_type_id,
                    rel="instance_of",
                    type="informational",
                    target_level="network_service",
                    source=f"netbox.service.instance:{obj.source_id}",
                )
            )

        return EntityDocument(
            _id=ent_id,
            level=level,
            kind=kind,
            name=name,
            site=site,
            customer_id=customer_id,
            service_type_id=service_type_id,
            sources=[SourceRef(system=obj.system, type=obj.object_type, id=obj.source_id)],
            single_source=True,
            attrs=attrs,
            edges=edges,
            state=RuntimeState(
                oper_status=oper_status,
                role=role,
                alarms=alarms,
                updated_at=obj.updated_at or utc_now(),
            ),
        )

    def _apply_cable_edges(
        self,
        cable_obj: SourceObject,
        entities_by_id: dict[str, EntityDocument],
    ) -> None:
        p = cable_obj.payload
        a_terms = p.get("a_terminations") or []
        b_terms = p.get("b_terminations") or []
        if not a_terms or not b_terms:
            return
        dev_a = a_terms[0].get("object", {}).get("device", {})
        dev_b = b_terms[0].get("object", {}).get("device", {})
        if not dev_a.get("id") or not dev_b.get("id"):
            return
        ent_a_id = _entity_id_for("netbox", "dcim.device", dev_a["id"])
        ent_b_id = _entity_id_for("netbox", "dcim.device", dev_b["id"])
        edge_source = f"netbox.cable:{cable_obj.source_id}"

        if ent_a_id in entities_by_id:
            entities_by_id[ent_a_id].edges.append(
                Edge(
                    target=ent_b_id,
                    rel="connected_to",
                    type="impacting",
                    target_level="resource",
                    source=edge_source,
                )
            )
        if ent_b_id in entities_by_id:
            entities_by_id[ent_b_id].edges.append(
                Edge(
                    target=ent_a_id,
                    rel="connected_to",
                    type="impacting",
                    target_level="resource",
                    source=edge_source,
                )
            )

    def _apply_cmdb_rel(
        self,
        rel_obj: SourceObject,
        entities_by_id: dict[str, EntityDocument],
        sn_sysid_to_ent_id: dict[str, str],
    ) -> None:
        p = rel_obj.payload
        parent_sys_id = str(p.get("parent") or "")
        parent_ent_id = sn_sysid_to_ent_id.get(parent_sys_id)
        if not parent_ent_id or parent_ent_id not in entities_by_id:
            return

        target_id = p.get("child_entity_ref") or sn_sysid_to_ent_id.get(str(p.get("child") or ""))
        if not target_id:
            return
        target_id = str(target_id)
        target_ent = entities_by_id.get(target_id)
        target_level: EntityLevel | None = target_ent.level if target_ent else None

        raw_rel = str(p.get("type") or "depends_on")
        rel_name = raw_rel.split("::")[0].strip().lower().replace(" ", "_")
        edge = Edge(
            target=target_id,
            rel=rel_name,
            type=_valid_edge_type(p.get("edge_type")),
            target_level=target_level,
            group=p.get("group"),
            group_mode=_valid_group_mode(p.get("group_mode")),
            source=f"servicenow.cmdb_rel_ci:{rel_obj.source_id}",
        )
        # Re-validate entity after appending edge to preserve level-direction invariants
        parent_ent = entities_by_id[parent_ent_id]
        updated_edges = [*parent_ent.edges, edge]
        entities_by_id[parent_ent_id] = EntityDocument.model_validate(
            {**parent_ent.model_dump(by_alias=True), "edges": updated_edges}
        )

    def _normalise_itsm(self, obj: SourceObject) -> ItsmRecordDocument:
        p = obj.payload
        rec_type = cast(ItsmRecordType, obj.object_type)
        ticket_id = str(p.get("number") or obj.source_id)
        if not p.get("short_description"):
            raise ValueError(f"ITSM record {ticket_id} missing short_description")

        ci_ids: list[str] = []
        if p.get("cmdb_ci"):
            ci_ids.append(str(p["cmdb_ci"]))

        work_notes_raw = p.get("work_notes")
        work_notes = (
            [str(n) for n in work_notes_raw]
            if isinstance(work_notes_raw, list)
            else ([str(work_notes_raw)] if work_notes_raw else [])
        )

        return ItsmRecordDocument(
            _id=f"itsm:{obj.system}:{ticket_id}",
            record_type=rec_type,
            system=obj.system,
            ticket_id=ticket_id,
            state=str(p.get("state") or "New"),
            short_description=str(p["short_description"]),
            description=str(p.get("description") or ""),
            assignment_group=p.get("assignment_group"),
            cause_code=p.get("close_code") or p.get("cause_code"),
            change_type=p.get("type") if rec_type == "change_request" else None,
            justification=p.get("justification"),
            planned_start=_parse_dt(p.get("start_date")),
            planned_end=_parse_dt(p.get("end_date")),
            resolved_at=_parse_dt(p.get("resolved_at")),
            resolution=p.get("fix_notes") or p.get("resolution"),
            fix_duration_s=(
                float(p["fix_duration_s"]) if p.get("fix_duration_s") is not None else None
            ),
            work_notes=work_notes,
            ci_ids=ci_ids,
            updated_at=obj.updated_at or utc_now(),
        )
