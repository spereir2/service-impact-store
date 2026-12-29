"""Unit tests for multi-format SIA parsers and redundancy health scoring (tasks 4.1, 4.4)."""

from __future__ import annotations

from sis.config import default_severity_weights
from sis.impact.parsers import SiaPayloadParser
from sis.impact.score import compute_entity_health
from sis.models import Edge, EntityDocument


def test_sia_parser_graph_format() -> None:
    parser = SiaPayloadParser()
    parsed = parser.parse(
        {
            "engine_id": "engine-optical",
            "assessment_id": "opt-1",
            "originating_resources": ["CIR-MAN1-LON1-PRI"],
            "nodes": [
                {"id": "CIR-MAN1-LON1-PRI", "severity": "critical", "cause": "fibre cut"},
                {"id": "man1-dwdm-1", "severity": "major"},
            ],
            "edges": [
                {"source": "CIR-MAN1-LON1-PRI", "target": "man1-dwdm-1", "rel": "terminates_on"}
            ],
        }
    )
    assert parsed.format == "graph"
    assert parsed.engine_id == "engine-optical"
    assert parsed.originating_resources == ["CIR-MAN1-LON1-PRI"]
    assert len(parsed.impacted_nodes) == 2
    assert len(parsed.impacted_edges) == 1


def test_sia_parser_path_tree_format() -> None:
    parser = SiaPayloadParser()
    parsed = parser.parse(
        {
            "engine_id": "netbox-path",
            "assessment_id": "nbp-1",
            "target_object_type": "dcim.device",
            "target_id": 101,
            "target_name": "man1-core-r1",
            "impacted_circuits": [{"id": 701, "cid": "CIR-MAN1-LON1-PRI"}],
            "impacted_services": [
                {
                    "id": 951,
                    "name": "NS-MPLS-MAN1-PRI",
                    "criticality": "high",
                    "path_dependency": ["man1-core-r1", "man1-pe-r1", "NS-MPLS-MAN1-PRI"],
                }
            ],
        }
    )
    assert parsed.format == "path_tree"
    refs = {n.resource_ref for n in parsed.impacted_nodes}
    assert {"man1-core-r1", "CIR-MAN1-LON1-PRI", "man1-pe-r1", "NS-MPLS-MAN1-PRI"}.issubset(refs)
    assert len(parsed.impacted_edges) >= 2


def test_sia_parser_netbox_trace_3tuple_format() -> None:
    parser = SiaPayloadParser()
    trace_payload = [
        [
            [{"id": 1001, "name": "et-0/0/0", "device": {"id": 101, "name": "man1-core-r1"}}],
            [{"id": 500, "label": "CAB-MAN1-OPT-PRI"}],
            [{"id": 1013, "name": "et-0/0/0", "device": {"id": 107, "name": "man1-dwdm-1"}}],
        ]
    ]
    parsed = parser.parse(
        trace_payload,
        engine_id="netbox-trace",
        assessment_id="tr-1",
    )
    assert parsed.format == "netbox_trace"
    refs = [n.resource_ref for n in parsed.impacted_nodes]
    assert "ent:dcim.device:nb-101" in refs
    assert "ent:dcim.cable:nb-500" in refs
    assert "ent:dcim.device:nb-107" in refs
    assert len(parsed.impacted_edges) == 2


def test_sia_parser_flat_format() -> None:
    parser = SiaPayloadParser()
    parsed = parser.parse(
        {
            "engine_id": "legacy-sia",
            "result_id": "flat-1",
            "resources": [
                {
                    "resource_id": "ent:circuits.circuit:nb-701",
                    "severity": "critical",
                    "cause": "cut",
                },
            ],
        }
    )
    assert parsed.format == "flat"
    assert parsed.originating_resources == ["ent:circuits.circuit:nb-701"]
    assert parsed.impacted_nodes[0].severity == "critical"


def test_health_scoring_single_and_redundant_groups() -> None:
    weights = default_severity_weights()
    assert weights["critical"] == 0

    # Single critical dependency -> health 0
    single = EntityDocument(
        _id="ent:cs:single",
        level="customer_service",
        kind="l3vpn",
        name="Single",
        edges=[Edge(target="ent:ns:1", rel="depends_on", type="impacting")],
    )
    assert compute_entity_health(single, {"ent:ns:1": 0.0}) == 0.0

    # Active/active group: one fails (0), one healthy (100) -> 50 (0 < health < 100)
    aa = EntityDocument(
        _id="ent:cs:aa",
        level="customer_service",
        kind="dia",
        name="Dual",
        edges=[
            Edge(
                target="ent:ns:a",
                rel="depends_on",
                type="impacting",
                group="g1",
                group_mode="active/active",
            ),
            Edge(
                target="ent:ns:b",
                rel="depends_on",
                type="impacting",
                group="g1",
                group_mode="active/active",
            ),
        ],
    )
    score = compute_entity_health(aa, {"ent:ns:a": 0.0, "ent:ns:b": 100.0})
    assert 0.0 < score < 100.0
    assert score == 50.0

    # Informational edge fails -> health remains 100
    info_only = EntityDocument(
        _id="ent:cs:info",
        level="customer_service",
        kind="l3vpn",
        name="Protected",
        edges=[
            Edge(target="ent:ns:pri", rel="depends_on", type="impacting"),
            Edge(target="ent:ns:bkp", rel="protects", type="informational"),
        ],
    )
    assert compute_entity_health(info_only, {"ent:ns:pri": 100.0, "ent:ns:bkp": 0.0}) == 100.0
