"""Multi-format SIA JSON payload parser (graph, path_tree, netbox_trace, flat) (task 4.1, D6)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime
from typing import Any, cast

from pydantic import BaseModel, Field

from sis.models import ImpactedEdge, ImpactedNode, Severity, SiaFormat, utc_now

_VALID_SEVERITIES = {"critical", "major", "minor", "warning", "none"}


def _norm_severity(value: Any, default: Severity = "major") -> Severity:
    if isinstance(value, str):
        low = value.lower()
        if low in _VALID_SEVERITIES:
            return cast(Severity, low)
        if low in ("high", "down", "failed"):
            return "critical"
        if low in ("medium", "degraded"):
            return "major"
        if low == "low":
            return "minor"
    return default


def _parse_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    return None


def _hash_payload(raw: dict[str, Any] | list[Any]) -> str:
    canonical = json.dumps(raw, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ParsedSiaPayload(BaseModel):
    """Canonical engine assessment intermediate representation emitted by SiaPayloadParser."""

    engine_id: str
    assessment_id: str
    format: SiaFormat
    analysed_at: datetime = Field(default_factory=utc_now)
    payload_hash: str
    raw_payload: dict[str, Any] | list[Any]
    originating_resources: list[str] = Field(default_factory=list)
    impacted_nodes: list[ImpactedNode] = Field(default_factory=list)
    impacted_edges: list[ImpactedEdge] = Field(default_factory=list)
    scope: str | None = None
    clear_assessment_id: str | None = None
    expires_at: datetime | None = None


def _is_netbox_trace_list(items: list[Any]) -> bool:
    if not items:
        return False
    first = items[0]
    return isinstance(first, list) and len(first) == 3


def _extract_trace_ref(item: Any) -> list[str]:
    """Extract canonical resource refs from a NetBox trace tuple element."""
    refs: list[str] = []
    entries = item if isinstance(item, list) else [item]
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if isinstance(entry.get("device"), dict):
            dev = entry["device"]
            if dev.get("id") is not None:
                refs.append(f"ent:dcim.device:nb-{dev['id']}")
            elif dev.get("name"):
                refs.append(str(dev["name"]))
        elif "label" in entry and entry.get("id") is not None:
            refs.append(f"ent:dcim.cable:nb-{entry['id']}")
        elif entry.get("cid"):
            refs.append(str(entry["cid"]))
        elif entry.get("name"):
            refs.append(str(entry["name"]))
        elif entry.get("id") is not None:
            refs.append(str(entry["id"]))
    return refs


def _parse_netbox_trace(
    trace_segments: list[Any],
    severity: Severity,
    cause: str | None,
) -> tuple[list[str], list[ImpactedNode], list[ImpactedEdge]]:
    nodes_by_ref: dict[str, ImpactedNode] = {}
    edges: list[ImpactedEdge] = []
    originating: list[str] = []

    for seg in trace_segments:
        if not isinstance(seg, list) or len(seg) != 3:
            continue
        near_refs = _extract_trace_ref(seg[0])
        cable_refs = _extract_trace_ref(seg[1])
        far_refs = _extract_trace_ref(seg[2])

        ordered_refs = [*near_refs, *cable_refs, *far_refs]
        for ref in ordered_refs:
            if not originating:
                originating.append(ref)
            nodes_by_ref.setdefault(
                ref,
                ImpactedNode(resource_ref=ref, severity=severity, cause=cause),
            )
        for src, dst in zip(ordered_refs, ordered_refs[1:], strict=False):
            if src != dst:
                edges.append(ImpactedEdge(source=src, target=dst, rel="trace_segment"))

    return originating, list(nodes_by_ref.values()), edges


def _parse_graph(
    payload: dict[str, Any],
) -> tuple[list[str], list[ImpactedNode], list[ImpactedEdge]]:
    raw_nodes = payload.get("nodes") or []
    raw_edges = payload.get("edges") or []
    nodes: list[ImpactedNode] = []
    for n in raw_nodes:
        if isinstance(n, str):
            nodes.append(ImpactedNode(resource_ref=n))
        elif isinstance(n, dict):
            ref = str(n.get("resource_id") or n.get("id") or n.get("name") or "")
            if not ref:
                continue
            nodes.append(
                ImpactedNode(
                    resource_ref=ref,
                    severity=_norm_severity(n.get("severity")),
                    cause=n.get("cause"),
                )
            )

    edges: list[ImpactedEdge] = []
    for e in raw_edges:
        if isinstance(e, dict) and e.get("source") and e.get("target"):
            edges.append(
                ImpactedEdge(
                    source=str(e["source"]),
                    target=str(e["target"]),
                    rel=str(e.get("rel") or e.get("dependencyType") or "connected_to"),
                )
            )

    roots = payload.get("originating_resources") or payload.get("root_nodes") or []
    originating = [str(r) for r in roots]
    if not originating and nodes:
        originating = [nodes[0].resource_ref]
    return originating, nodes, edges


def _parse_path_tree(
    payload: dict[str, Any],
) -> tuple[list[str], list[ImpactedNode], list[ImpactedEdge]]:
    default_sev = _norm_severity(payload.get("severity"), default="critical")
    cause = payload.get("cause")
    nodes_by_ref: dict[str, ImpactedNode] = {}
    edges: list[ImpactedEdge] = []
    originating: list[str] = []

    target_ref = (
        payload.get("target_entity_id")
        or payload.get("target_name")
        or (
            f"ent:{payload['target_object_type']}:nb-{payload['target_id']}"
            if payload.get("target_object_type") and payload.get("target_id") is not None
            else None
        )
    )
    if target_ref:
        ref_str = str(target_ref)
        originating.append(ref_str)
        nodes_by_ref[ref_str] = ImpactedNode(
            resource_ref=ref_str,
            severity=default_sev,
            cause=cause,
        )

    for cir in payload.get("impacted_circuits") or []:
        if not isinstance(cir, dict):
            continue
        ref = str(cir.get("entity_id") or cir.get("cid") or cir.get("id") or "")
        if ref:
            nodes_by_ref.setdefault(
                ref,
                ImpactedNode(
                    resource_ref=ref,
                    severity=_norm_severity(cir.get("severity"), default=default_sev),
                    cause=cir.get("cause") or cause,
                ),
            )
            if not originating:
                originating.append(ref)

    for svc in payload.get("impacted_services") or []:
        if not isinstance(svc, dict):
            continue
        sev = _norm_severity(svc.get("criticality") or svc.get("severity"), default=default_sev)
        path = svc.get("path_dependency") or svc.get("path") or []
        path_refs = [str(p) for p in path if p]
        for ref in path_refs:
            nodes_by_ref.setdefault(
                ref,
                ImpactedNode(resource_ref=ref, severity=sev, cause=svc.get("cause") or cause),
            )
        for src, dst in zip(path_refs, path_refs[1:], strict=False):
            if src != dst:
                edges.append(ImpactedEdge(source=src, target=dst, rel="path_dependency"))
        svc_ref = str(svc.get("entity_id") or svc.get("name") or svc.get("id") or "")
        if svc_ref:
            nodes_by_ref.setdefault(
                svc_ref,
                ImpactedNode(resource_ref=svc_ref, severity=sev, cause=svc.get("cause") or cause),
            )
            if path_refs and path_refs[-1] != svc_ref:
                edges.append(ImpactedEdge(source=path_refs[-1], target=svc_ref, rel="impacts"))

    return originating, list(nodes_by_ref.values()), edges


def _parse_flat(
    items: list[Any],
    default_cause: str | None = None,
) -> tuple[list[str], list[ImpactedNode], list[ImpactedEdge]]:
    nodes: list[ImpactedNode] = []
    originating: list[str] = []
    for item in items:
        if isinstance(item, str):
            nodes.append(ImpactedNode(resource_ref=item, severity="critical", cause=default_cause))
            originating.append(item)
        elif isinstance(item, dict):
            ref = str(item.get("resource_id") or item.get("id") or item.get("name") or "")
            if not ref:
                continue
            nodes.append(
                ImpactedNode(
                    resource_ref=ref,
                    severity=_norm_severity(item.get("severity"), default="critical"),
                    cause=item.get("cause") or default_cause,
                )
            )
            originating.append(ref)
    return originating, nodes, []


class SiaPayloadParser:
    """Normalises structured and flat JSON SIA outputs into ParsedSiaPayload."""

    def parse(
        self,
        payload: dict[str, Any] | list[Any],
        *,
        engine_id: str | None = None,
        assessment_id: str | None = None,
        format_hint: SiaFormat | None = None,
    ) -> ParsedSiaPayload:
        payload_hash = _hash_payload(payload)

        if isinstance(payload, list):
            eng = engine_id or "default-sia"
            aid = assessment_id or f"asm-{uuid.uuid4().hex[:10]}"
            if format_hint == "netbox_trace" or (
                format_hint is None and _is_netbox_trace_list(payload)
            ):
                orig, nodes, edges = _parse_netbox_trace(payload, "critical", None)
                return ParsedSiaPayload(
                    engine_id=eng,
                    assessment_id=aid,
                    format="netbox_trace",
                    payload_hash=payload_hash,
                    raw_payload=payload,
                    originating_resources=orig,
                    impacted_nodes=nodes,
                    impacted_edges=edges,
                )
            orig, nodes, edges = _parse_flat(payload)
            return ParsedSiaPayload(
                engine_id=eng,
                assessment_id=aid,
                format="flat",
                payload_hash=payload_hash,
                raw_payload=payload,
                originating_resources=orig,
                impacted_nodes=nodes,
                impacted_edges=edges,
            )

        eng = str(engine_id or payload.get("engine_id") or "default-sia")
        aid = str(
            assessment_id
            or payload.get("assessment_id")
            or payload.get("result_id")
            or f"asm-{uuid.uuid4().hex[:10]}"
        )
        analysed_at = _parse_dt(payload.get("analysed_at") or payload.get("timestamp")) or utc_now()
        expires_at = _parse_dt(payload.get("expires_at"))
        scope = str(payload["scope"]) if payload.get("scope") else None
        clear_id = (
            str(payload["clear_assessment_id"]) if payload.get("clear_assessment_id") else None
        )
        fmt: SiaFormat | None = format_hint or (
            cast(SiaFormat, payload["format"])
            if payload.get("format") in ("graph", "path_tree", "netbox_trace", "flat")
            else None
        )

        # Auto-detect format when not explicitly supplied
        if fmt is None:
            if "trace" in payload and isinstance(payload["trace"], list):
                fmt = "netbox_trace"
            elif "nodes" in payload or "outageTopology" in payload:
                fmt = "graph"
            elif (
                "impacted_services" in payload
                or "impacted_circuits" in payload
                or "target_object_type" in payload
            ):
                fmt = "path_tree"
            elif "resources" in payload or "impacted_resources" in payload:
                fmt = "flat"
            else:
                raise ValueError("Unable to detect SIA payload format from JSON structure")

        if fmt == "netbox_trace":
            trace_data = payload.get("trace", [])
            sev = _norm_severity(payload.get("severity"), default="critical")
            orig, nodes, edges = _parse_netbox_trace(trace_data, sev, payload.get("cause"))
        elif fmt == "graph":
            graph_obj = (
                payload["outageTopology"]
                if isinstance(payload.get("outageTopology"), dict)
                else payload
            )
            orig, nodes, edges = _parse_graph(graph_obj)
        elif fmt == "path_tree":
            orig, nodes, edges = _parse_path_tree(payload)
        else:
            raw_list = payload.get("resources")
            if raw_list is None:
                raw_list = payload.get("impacted_resources", [])
            orig, nodes, edges = _parse_flat(raw_list, default_cause=payload.get("cause"))

        return ParsedSiaPayload(
            engine_id=eng,
            assessment_id=aid,
            format=fmt,
            analysed_at=analysed_at,
            payload_hash=payload_hash,
            raw_payload=payload,
            originating_resources=orig,
            impacted_nodes=nodes,
            impacted_edges=edges,
            scope=scope,
            clear_assessment_id=clear_id,
            expires_at=expires_at,
        )
