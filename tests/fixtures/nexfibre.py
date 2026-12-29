"""Fictional UK ISP topology fixtures ('NexFibre UK') for NetBox and ServiceNow mocks.

Provides ~50 devices across 5 UK sites, interfaces, cables (with /trace/ paths),
circuits, IP addresses, service types/instances, CMDB CIs & relationships
(including active/standby, active/active, and a same-level cycle), plus ITSM
incidents, problems (with resolutions and fix durations), change requests, and task_ci.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

BASE_TIME = datetime(2026, 6, 1, 8, 0, 0, tzinfo=UTC)


def _iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


def _sn_dt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class NexFibreDataset:
    sites: list[dict[str, Any]]
    devices: list[dict[str, Any]]
    interfaces: list[dict[str, Any]]
    cables: list[dict[str, Any]]
    circuits: list[dict[str, Any]]
    ip_addresses: list[dict[str, Any]]
    service_types: list[dict[str, Any]]
    services: list[dict[str, Any]]
    # ServiceNow
    cmdb_cis: list[dict[str, Any]]
    cmdb_rels: list[dict[str, Any]]
    incidents: list[dict[str, Any]]
    problems: list[dict[str, Any]]
    change_requests: list[dict[str, Any]]
    task_cis: list[dict[str, Any]]


def build_nexfibre_dataset() -> NexFibreDataset:
    """Build deterministic NexFibre UK fixtures matching NetBox & ServiceNow API schemas."""
    sites = [
        {
            "id": 1,
            "name": "MAN1",
            "slug": "man1",
            "region": "North West",
            "last_updated": _iso(BASE_TIME),
        },
        {
            "id": 2,
            "name": "LON1",
            "slug": "lon1",
            "region": "London",
            "last_updated": _iso(BASE_TIME),
        },
        {
            "id": 3,
            "name": "BHM1",
            "slug": "bhm1",
            "region": "Midlands",
            "last_updated": _iso(BASE_TIME),
        },
        {
            "id": 4,
            "name": "LDS1",
            "slug": "lds1",
            "region": "Yorkshire",
            "last_updated": _iso(BASE_TIME),
        },
        {
            "id": 5,
            "name": "EDI1",
            "slug": "edi1",
            "region": "Scotland",
            "last_updated": _iso(BASE_TIME),
        },
    ]
    site_by_name = {s["name"]: s for s in sites}

    # Build 50 devices: 10 per site (2 core, 2 agg, 2 pe, 2 olt, 2 access)
    roles = [
        ("core-r1", "core-router", "active"),
        ("core-r2", "core-router", "active"),
        ("agg-sw1", "agg-switch", "active"),
        ("agg-sw2", "agg-switch", "standby"),
        ("pe-r1", "pe-router", "active"),
        ("pe-r2", "pe-router", "active"),
        ("dwdm-1", "optical-transponder", "active"),
        ("dwdm-2", "optical-transponder", "standby"),
        ("acc-sw1", "access-switch", "active"),
        ("acc-sw2", "access-switch", "active"),
    ]
    devices: list[dict[str, Any]] = []
    dev_id = 100
    for site in sites:
        slug = site["slug"]
        for suffix, role, oper_role in roles:
            dev_id += 1
            devices.append(
                {
                    "id": dev_id,
                    "name": f"{slug}-{suffix}",
                    "serial": f"NF-{site['name']}-{dev_id}",
                    "site": {"id": site["id"], "name": site["name"], "slug": slug},
                    "role": {"name": role, "slug": role},
                    "status": {"value": "active", "label": "Active"},
                    "custom_fields": {"ha_role": oper_role, "oper_status": "up"},
                    "last_updated": _iso(BASE_TIME + timedelta(minutes=dev_id % 10)),
                }
            )
    dev_by_name = {d["name"]: d for d in devices}

    # Interfaces: 2 per device (100 interfaces)
    interfaces: list[dict[str, Any]] = []
    iface_id = 1000
    iface_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for dev in devices:
        for port in ("et-0/0/0", "et-0/0/1"):
            iface_id += 1
            iface = {
                "id": iface_id,
                "name": port,
                "device": {"id": dev["id"], "name": dev["name"]},
                "site": dev["site"],
                "enabled": True,
                "type": {"value": "100gbase-x-qsfp28", "label": "100GBASE-X"},
                "last_updated": dev["last_updated"],
            }
            interfaces.append(iface)
            iface_by_key[(dev["name"], port)] = iface

    # Cables linking core -> agg -> pe -> access + inter-core links
    cable_specs = [
        ("man1-core-r1", "et-0/0/0", "man1-dwdm-1", "et-0/0/0", "CAB-MAN1-OPT-PRI"),
        ("man1-core-r2", "et-0/0/0", "man1-dwdm-2", "et-0/0/0", "CAB-MAN1-OPT-BKP"),
        ("man1-core-r1", "et-0/0/1", "man1-pe-r1", "et-0/0/0", "CAB-MAN1-PE1"),
        ("man1-core-r2", "et-0/0/1", "man1-pe-r2", "et-0/0/0", "CAB-MAN1-PE2"),
        ("man1-pe-r1", "et-0/0/1", "man1-acc-sw1", "et-0/0/0", "CAB-MAN1-ACC1"),
        ("man1-pe-r2", "et-0/0/1", "man1-acc-sw2", "et-0/0/0", "CAB-MAN1-ACC2"),
        ("lon1-core-r1", "et-0/0/0", "lon1-pe-r1", "et-0/0/0", "CAB-LON1-PE1"),
        ("bhm1-core-r1", "et-0/0/0", "bhm1-pe-r1", "et-0/0/0", "CAB-BHM1-PE1"),
        ("lds1-core-r1", "et-0/0/0", "lds1-pe-r1", "et-0/0/0", "CAB-LDS1-PE1"),
        ("edi1-core-r1", "et-0/0/0", "edi1-pe-r1", "et-0/0/0", "CAB-EDI1-PE1"),
    ]
    cables: list[dict[str, Any]] = []
    for idx, (d_a, p_a, d_b, p_b, label) in enumerate(cable_specs, start=500):
        ia = iface_by_key[(d_a, p_a)]
        ib = iface_by_key[(d_b, p_b)]
        cables.append(
            {
                "id": idx,
                "label": label,
                "status": {"value": "connected", "label": "Connected"},
                "a_terminations": [
                    {
                        "object_type": "dcim.interface",
                        "object_id": ia["id"],
                        "object": {
                            "id": ia["id"],
                            "name": ia["name"],
                            "device": ia["device"],
                        },
                    }
                ],
                "b_terminations": [
                    {
                        "object_type": "dcim.interface",
                        "object_id": ib["id"],
                        "object": {
                            "id": ib["id"],
                            "name": ib["name"],
                            "device": ib["device"],
                        },
                    }
                ],
                "last_updated": _iso(BASE_TIME + timedelta(minutes=5)),
            }
        )

    # Circuits (WAN / Dark Fibre)
    circuits = [
        {
            "id": 701,
            "cid": "CIR-MAN1-LON1-PRI",
            "provider": {"id": 1, "name": "OpenFibre Wholesale"},
            "type": {"name": "Dark Fibre", "slug": "dark-fibre"},
            "status": {"value": "active", "label": "Active"},
            "termination_a": {"site": site_by_name["MAN1"], "device": dev_by_name["man1-dwdm-1"]},
            "termination_z": {"site": site_by_name["LON1"], "device": dev_by_name["lon1-dwdm-1"]},
            "custom_fields": {"ha_role": "active", "oper_status": "up"},
            "last_updated": _iso(BASE_TIME + timedelta(minutes=2)),
        },
        {
            "id": 702,
            "cid": "CIR-MAN1-LON1-BKP",
            "provider": {"id": 2, "name": "CityLink Optical"},
            "type": {"name": "Dark Fibre", "slug": "dark-fibre"},
            "status": {"value": "active", "label": "Active"},
            "termination_a": {"site": site_by_name["MAN1"], "device": dev_by_name["man1-dwdm-2"]},
            "termination_z": {"site": site_by_name["LON1"], "device": dev_by_name["lon1-dwdm-2"]},
            "custom_fields": {"ha_role": "standby", "oper_status": "up"},
            "last_updated": _iso(BASE_TIME + timedelta(minutes=2)),
        },
        {
            "id": 703,
            "cid": "CIR-MAN1-LDS1-01",
            "provider": {"id": 1, "name": "OpenFibre Wholesale"},
            "type": {"name": "100G Wavelength", "slug": "wavelength"},
            "status": {"value": "active", "label": "Active"},
            "termination_a": {"site": site_by_name["MAN1"], "device": dev_by_name["man1-core-r1"]},
            "termination_z": {"site": site_by_name["LDS1"], "device": dev_by_name["lds1-core-r1"]},
            "custom_fields": {"ha_role": "active", "oper_status": "up"},
            "last_updated": _iso(BASE_TIME + timedelta(minutes=2)),
        },
        {
            "id": 704,
            "cid": "CIR-LON1-BHM1-01",
            "provider": {"id": 1, "name": "OpenFibre Wholesale"},
            "type": {"name": "100G Wavelength", "slug": "wavelength"},
            "status": {"value": "active", "label": "Active"},
            "termination_a": {"site": site_by_name["LON1"], "device": dev_by_name["lon1-core-r1"]},
            "termination_z": {"site": site_by_name["BHM1"], "device": dev_by_name["bhm1-core-r1"]},
            "custom_fields": {"ha_role": "active", "oper_status": "up"},
            "last_updated": _iso(BASE_TIME + timedelta(minutes=2)),
        },
    ]

    # IP Addresses
    ip_addresses = [
        {
            "id": 801,
            "address": "10.10.1.1/30",
            "status": {"value": "active", "label": "Active"},
            "assigned_object": {
                "device": {"id": dev_by_name["man1-core-r1"]["id"], "name": "man1-core-r1"}
            },
            "site": site_by_name["MAN1"],
            "last_updated": _iso(BASE_TIME),
        },
        {
            "id": 802,
            "address": "10.10.1.2/30",
            "status": {"value": "active", "label": "Active"},
            "assigned_object": {
                "device": {"id": dev_by_name["lon1-core-r1"]["id"], "name": "lon1-core-r1"}
            },
            "site": site_by_name["LON1"],
            "last_updated": _iso(BASE_TIME),
        },
        {
            "id": 803,
            "address": "10.10.2.1/30",
            "status": {"value": "active", "label": "Active"},
            "assigned_object": {
                "device": {"id": dev_by_name["lds1-core-r1"]["id"], "name": "lds1-core-r1"}
            },
            "site": site_by_name["LDS1"],
            "last_updated": _iso(BASE_TIME),
        },
    ]

    # Service types (design-time catalogue definitions) & network service instances
    service_types = [
        {
            "id": 901,
            "name": "MPLS-L3VPN-Type",
            "slug": "mpls-l3vpn-type",
            "description": "Carrier MPLS Layer 3 VPN network service template",
            "last_updated": _iso(BASE_TIME),
        },
        {
            "id": 902,
            "name": "DIA-Fibre-Type",
            "slug": "dia-fibre-type",
            "description": "Dedicated Internet Access fibre template",
            "last_updated": _iso(BASE_TIME),
        },
    ]

    services = [
        {
            "id": 951,
            "name": "NS-MPLS-MAN1-PRI",
            "service_type_id": 901,
            "site": site_by_name["MAN1"],
            "ha_role": "active",
            "depends_on": [
                {
                    "system": "netbox",
                    "type": "circuits.circuit",
                    "id": 701,
                    "edge_type": "impacting",
                },
                {
                    "system": "netbox",
                    "type": "dcim.device",
                    "id": dev_by_name["man1-core-r1"]["id"],
                    "edge_type": "impacting",
                },
                {
                    "system": "netbox",
                    "type": "dcim.device",
                    "id": dev_by_name["man1-pe-r1"]["id"],
                    "edge_type": "impacting",
                },
            ],
            "last_updated": _iso(BASE_TIME + timedelta(minutes=3)),
        },
        {
            "id": 952,
            "name": "NS-MPLS-MAN1-BKP",
            "service_type_id": 901,
            "site": site_by_name["MAN1"],
            "ha_role": "standby",
            "depends_on": [
                {
                    "system": "netbox",
                    "type": "circuits.circuit",
                    "id": 702,
                    "edge_type": "impacting",
                },
                {
                    "system": "netbox",
                    "type": "dcim.device",
                    "id": dev_by_name["man1-core-r2"]["id"],
                    "edge_type": "impacting",
                },
                {
                    "system": "netbox",
                    "type": "dcim.device",
                    "id": dev_by_name["man1-pe-r2"]["id"],
                    "edge_type": "impacting",
                },
            ],
            "last_updated": _iso(BASE_TIME + timedelta(minutes=3)),
        },
        {
            "id": 953,
            "name": "NS-DIA-MAN1-A",
            "service_type_id": 902,
            "site": site_by_name["MAN1"],
            "ha_role": "active",
            "depends_on": [
                {
                    "system": "netbox",
                    "type": "dcim.device",
                    "id": dev_by_name["man1-pe-r1"]["id"],
                    "edge_type": "impacting",
                },
                {
                    "system": "netbox",
                    "type": "dcim.device",
                    "id": dev_by_name["man1-acc-sw1"]["id"],
                    "edge_type": "impacting",
                },
            ],
            "last_updated": _iso(BASE_TIME + timedelta(minutes=3)),
        },
        {
            "id": 954,
            "name": "NS-DIA-MAN1-B",
            "service_type_id": 902,
            "site": site_by_name["MAN1"],
            "ha_role": "active",
            "depends_on": [
                {
                    "system": "netbox",
                    "type": "dcim.device",
                    "id": dev_by_name["man1-pe-r2"]["id"],
                    "edge_type": "impacting",
                },
                {
                    "system": "netbox",
                    "type": "dcim.device",
                    "id": dev_by_name["man1-acc-sw2"]["id"],
                    "edge_type": "impacting",
                },
            ],
            "last_updated": _iso(BASE_TIME + timedelta(minutes=3)),
        },
        # Same-level cyclic network services (for Task 3.4 / 3.5 cycle tolerance!)
        {
            "id": 955,
            "name": "NS-RING-LDS1-A",
            "service_type_id": 901,
            "site": site_by_name["LDS1"],
            "ha_role": "active",
            "depends_on": [
                {
                    "system": "netbox",
                    "type": "circuits.circuit",
                    "id": 703,
                    "edge_type": "impacting",
                },
                {
                    "system": "netbox",
                    "type": "service.instance",
                    "id": 956,
                    "edge_type": "impacting",
                },
            ],
            "last_updated": _iso(BASE_TIME + timedelta(minutes=3)),
        },
        {
            "id": 956,
            "name": "NS-RING-LDS1-B",
            "service_type_id": 901,
            "site": site_by_name["LDS1"],
            "ha_role": "active",
            "depends_on": [
                {
                    "system": "netbox",
                    "type": "dcim.device",
                    "id": dev_by_name["lds1-core-r1"]["id"],
                    "edge_type": "impacting",
                },
                {
                    "system": "netbox",
                    "type": "service.instance",
                    "id": 955,
                    "edge_type": "impacting",
                },
            ],
            "last_updated": _iso(BASE_TIME + timedelta(minutes=3)),
        },
        {
            "id": 957,
            "name": "NS-MPLS-BHM1",
            "service_type_id": 901,
            "site": site_by_name["BHM1"],
            "ha_role": "active",
            "depends_on": [
                {
                    "system": "netbox",
                    "type": "circuits.circuit",
                    "id": 704,
                    "edge_type": "impacting",
                },
                {
                    "system": "netbox",
                    "type": "dcim.device",
                    "id": dev_by_name["bhm1-core-r1"]["id"],
                    "edge_type": "impacting",
                },
            ],
            "last_updated": _iso(BASE_TIME + timedelta(minutes=3)),
        },
    ]

    # ServiceNow CMDB CIs: device overlap, single-source CI, customer services & topologies
    cmdb_cis: list[dict[str, Any]] = []
    for dname in (
        "man1-core-r1",
        "man1-core-r2",
        "man1-pe-r1",
        "man1-pe-r2",
        "lon1-core-r1",
        "lds1-core-r1",
        "bhm1-core-r1",
    ):
        dev = dev_by_name[dname]
        cmdb_cis.append(
            {
                "sys_id": f"sn-ci-{dev['id']}",
                "name": dev["name"],
                "serial_number": dev["serial"],
                "sys_class_name": "cmdb_ci_ip_router",
                "location": dev["site"]["name"],
                "operational_status": "1",
                "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=4)),
            }
        )

    # Single-source ServiceNow CI (unmatched in NetBox)
    cmdb_cis.append(
        {
            "sys_id": "sn-ci-legacy-fw-1",
            "name": "man1-legacy-fw1",
            "serial_number": "SN-LEGACY-999",
            "sys_class_name": "cmdb_ci_netgear",
            "location": "MAN1",
            "operational_status": "1",
            "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=4)),
        }
    )

    # Customer Services (level: customer_service)
    cmdb_cis.extend(
        [
            {
                "sys_id": "sn-cs-acme-vpn",
                "name": "Acme Enterprise VPN MAN1",
                "sys_class_name": "cmdb_ci_service_business",
                "location": "MAN1",
                "company": "cust-acme",
                "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=5)),
            },
            {
                "sys_id": "sn-cs-acme-dia",
                "name": "Acme Dual-Homed DIA MAN1",
                "sys_class_name": "cmdb_ci_service_business",
                "location": "MAN1",
                "company": "cust-acme",
                "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=5)),
            },
            {
                "sys_id": "sn-cs-northbank-vpn",
                "name": "NorthBank Ring VPN LDS1",
                "sys_class_name": "cmdb_ci_service_business",
                "location": "LDS1",
                "company": "cust-northbank",
                "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=5)),
            },
            {
                "sys_id": "sn-cs-nhs-wan",
                "name": "NHS Midlands Core WAN BHM1",
                "sys_class_name": "cmdb_ci_service_business",
                "location": "BHM1",
                "company": "cust-nhs",
                "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=5)),
            },
        ]
    )

    # Customer Topologies (level: customer_topology)
    cmdb_cis.extend(
        [
            {
                "sys_id": "sn-ct-acme-uk",
                "name": "Acme UK Enterprise Topology",
                "sys_class_name": "cmdb_ci_customer_topology",
                "location": "MAN1",
                "company": "cust-acme",
                "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=5)),
            },
            {
                "sys_id": "sn-ct-northbank-uk",
                "name": "NorthBank UK Topology",
                "sys_class_name": "cmdb_ci_customer_topology",
                "location": "LDS1",
                "company": "cust-northbank",
                "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=5)),
            },
            {
                "sys_id": "sn-ct-nhs-midlands",
                "name": "NHS Midlands Topology",
                "sys_class_name": "cmdb_ci_customer_topology",
                "location": "BHM1",
                "company": "cust-nhs",
                "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=5)),
            },
        ]
    )

    # CMDB Relationships (dependent -> dependency)
    cmdb_rels = [
        # Acme VPN: active/standby (NS-MPLS-MAN1-PRI impacting, NS-MPLS-MAN1-BKP informational)
        {
            "sys_id": "rel-1",
            "parent": "sn-cs-acme-vpn",
            "child_entity_ref": "ent:service.instance:nb-951",
            "type": "Depends on::Used by",
            "edge_type": "impacting",
            "group": "grp-acme-vpn-ha",
            "group_mode": "active/standby",
            "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=5)),
        },
        {
            "sys_id": "rel-2",
            "parent": "sn-cs-acme-vpn",
            "child_entity_ref": "ent:service.instance:nb-952",
            "type": "Protected by::Protects",
            "edge_type": "informational",
            "group": "grp-acme-vpn-ha",
            "group_mode": "active/standby",
            "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=5)),
        },
        # Acme DIA: active/active across NS-DIA-MAN1-A and NS-DIA-MAN1-B
        {
            "sys_id": "rel-3",
            "parent": "sn-cs-acme-dia",
            "child_entity_ref": "ent:service.instance:nb-953",
            "type": "Depends on::Used by",
            "edge_type": "impacting",
            "group": "grp-acme-dia-aa",
            "group_mode": "active/active",
            "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=5)),
        },
        {
            "sys_id": "rel-4",
            "parent": "sn-cs-acme-dia",
            "child_entity_ref": "ent:service.instance:nb-954",
            "type": "Depends on::Used by",
            "edge_type": "impacting",
            "group": "grp-acme-dia-aa",
            "group_mode": "active/active",
            "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=5)),
        },
        # NorthBank VPN -> cyclic NS-RING-LDS1-A
        {
            "sys_id": "rel-5",
            "parent": "sn-cs-northbank-vpn",
            "child_entity_ref": "ent:service.instance:nb-955",
            "type": "Depends on::Used by",
            "edge_type": "impacting",
            "group": None,
            "group_mode": None,
            "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=5)),
        },
        # NHS Midlands -> NS-MPLS-BHM1
        {
            "sys_id": "rel-6",
            "parent": "sn-cs-nhs-wan",
            "child_entity_ref": "ent:service.instance:nb-957",
            "type": "Depends on::Used by",
            "edge_type": "impacting",
            "group": None,
            "group_mode": None,
            "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=5)),
        },
        # Customer Topologies -> Customer Services
        {
            "sys_id": "rel-7",
            "parent": "sn-ct-acme-uk",
            "child": "sn-cs-acme-vpn",
            "type": "Aggregates::Member of",
            "edge_type": "impacting",
            "group": None,
            "group_mode": None,
            "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=5)),
        },
        {
            "sys_id": "rel-8",
            "parent": "sn-ct-acme-uk",
            "child": "sn-cs-acme-dia",
            "type": "Aggregates::Member of",
            "edge_type": "impacting",
            "group": None,
            "group_mode": None,
            "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=5)),
        },
        {
            "sys_id": "rel-9",
            "parent": "sn-ct-northbank-uk",
            "child": "sn-cs-northbank-vpn",
            "type": "Aggregates::Member of",
            "edge_type": "impacting",
            "group": None,
            "group_mode": None,
            "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=5)),
        },
        {
            "sys_id": "rel-10",
            "parent": "sn-ct-nhs-midlands",
            "child": "sn-cs-nhs-wan",
            "type": "Aggregates::Member of",
            "edge_type": "impacting",
            "group": None,
            "group_mode": None,
            "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=5)),
        },
    ]

    incidents = [
        {
            "sys_id": "inc-sys-1",
            "number": "INC0001001",
            "state": "In Progress",
            "short_description": "Fibre cut on Manchester to London primary optical span",
            "description": "Loss of light detected on MAN1-LON1 primary dark fibre circuit.",
            "assignment_group": "Optical-NOC",
            "close_code": "fibre_cut",
            "cmdb_ci": f"sn-ci-{dev_by_name['man1-core-r1']['id']}",
            "work_notes": ["OTDR trace places break 14km south of MAN1"],
            "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=10)),
        }
    ]

    problems = [
        {
            "sys_id": "prb-sys-1",
            "number": "PRB0002001",
            "state": "Resolved",
            "short_description": "Line card failure on MAN1 core router causing BGP flap",
            "description": "LC-2 ASIC fault triggered BGP session resets on core ring.",
            "assignment_group": "Core-IP-Engineering",
            "close_code": "hardware_line_card",
            "cmdb_ci": f"sn-ci-{dev_by_name['man1-core-r1']['id']}",
            "fix_notes": "Replaced faulty LC-2 line card and confirmed BGP convergence.",
            "fix_duration_s": 5400,
            "sys_updated_on": _sn_dt(BASE_TIME - timedelta(days=5)),
        },
        {
            "sys_id": "prb-sys-2",
            "number": "PRB0002002",
            "state": "Resolved",
            "short_description": "Fibre cut on dark fibre trunk between Manchester and London",
            "description": "Third-party civil works severed 96-core duct.",
            "assignment_group": "Optical-Field-Ops",
            "close_code": "fibre_cut",
            "cmdb_ci": f"sn-ci-{dev_by_name['man1-core-r1']['id']}",
            "fix_notes": "Spliced damaged fibre span and restored optical power within spec.",
            "fix_duration_s": 14400,
            "sys_updated_on": _sn_dt(BASE_TIME - timedelta(days=12)),
        },
    ]

    change_requests = [
        {
            "sys_id": "chg-sys-1",
            "number": "CHG0003001",
            "state": "Scheduled",
            "type": "Normal",
            "short_description": "Core router OS upgrade on man1-core-r1",
            "description": "Planned maintenance window for Junos security patch.",
            "justification": "Security compliance upgrade with failover validation",
            "assignment_group": "Core-IP-Engineering",
            "cmdb_ci": f"sn-ci-{dev_by_name['man1-core-r1']['id']}",
            "start_date": _sn_dt(BASE_TIME + timedelta(hours=6)),
            "end_date": _sn_dt(BASE_TIME + timedelta(hours=8)),
            "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=8)),
        }
    ]

    task_cis = [
        {
            "sys_id": "tci-1",
            "task": "inc-sys-1",
            "task_number": "INC0001001",
            "ci_item": f"sn-ci-{dev_by_name['man1-core-r1']['id']}",
            "entity_ref": "ent:circuits.circuit:nb-701",
            "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=10)),
        },
        {
            "sys_id": "tci-2",
            "task": "chg-sys-1",
            "task_number": "CHG0003001",
            "ci_item": f"sn-ci-{dev_by_name['man1-core-r1']['id']}",
            "entity_ref": None,
            "sys_updated_on": _sn_dt(BASE_TIME + timedelta(minutes=8)),
        },
    ]

    return NexFibreDataset(
        sites=sites,
        devices=devices,
        interfaces=interfaces,
        cables=cables,
        circuits=circuits,
        ip_addresses=ip_addresses,
        service_types=service_types,
        services=services,
        cmdb_cis=cmdb_cis,
        cmdb_rels=cmdb_rels,
        incidents=incidents,
        problems=problems,
        change_requests=change_requests,
        task_cis=task_cis,
    )
