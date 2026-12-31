# Zone 1 Ingestion (Resource + Service Inventory and ITSM Tickets)

Zone 1 ingests two foundational data kinds via pluggable, read-only `SourceAdapter` implementations:

1. **Resource + Service Inventory** (NetBox + ServiceNow CMDB in this prototype)
2. **Incidents / Change Request / Problem Tickets** (ServiceNow ITSM in this prototype)

## Read-Only Guarantee

Every outbound HTTP request to configured source hosts passes through `ReadOnlyHttpClient`, which rejects `POST`, `PUT`, `PATCH`, and `DELETE` with `ReadOnlyViolationError` before any network call is made, and logs every permitted `GET` request.

## Configuration (`SIS_*` Environment Variables)

- `SIS_API_KEY` (required by the FastAPI process; no default). Protected routes expect the `X-API-Key` header.
- `SIS_NETBOX_WEBHOOK_SECRET`, `SIS_SERVICENOW_WEBHOOK_SECRET` (required by the FastAPI process; no defaults). Webhook routes expect `X-Hook-Signature`.
- `SIS_NETBOX_URL`, `SIS_NETBOX_TOKEN`
- `SIS_SERVICENOW_URL`, `SIS_SERVICENOW_TOKEN`
- `SIS_WEBHOOK_DEBOUNCE_SECONDS` (default `2.0`)
- `SIS_CORRELATION_KEYS` (default `["serial", "hostname"]`)
- `SIS_CI_CLASS_LEVEL_MAP` (JSON object overriding source-type / CI-class mapping)

## Default Mapping Table (`ci_class_level_map`)

| Source Object Type / CI Class | Level | Kind |
|---|---|---|
| `dcim.site` | `resource` | `site` |
| `dcim.device` | `resource` | `device` |
| `dcim.interface` | `resource` | `interface` |
| `dcim.cable` | `resource` | `cable` |
| `circuits.circuit` | `resource` | `circuit` |
| `ipam.ipaddress` | `resource` | `ip_address` |
| `service.type` | `network_service` | `service_type` |
| `service.instance` / `ipam.service` | `network_service` | `service_instance` |
| `cmdb_ci_ip_router`, `cmdb_ci_ip_switch`, `cmdb_ci_netgear` | `resource` | `device` |
| `cmdb_ci_circuit` | `resource` | `circuit` |
| `cmdb_ci_service_technical` | `network_service` | `network_service` |
| `cmdb_ci_service_business`, `cmdb_ci_service_discovered` | `customer_service` | `customer_service` |
| `cmdb_ci_customer_topology` | `customer_topology` | `customer_topology` |

## Pipeline & Versioning

1. **Poll or Webhook** (`NetBoxAdapter`, `ServiceNowAdapter`, `WebhookDebouncer` with HMAC-SHA256 verification and TTL idempotency keys).
2. **Normalise** (`Normaliser`): maps objects to `EntityDocument` / `ItsmRecordDocument`, turns cables into topology edges, links `service.instance` to `service.type`, and isolates malformed objects into `IngestionRunDocument.errors` (`status: "partial"`).
3. **Reconcile** (`Reconciler`): merges cross-source assets on `correlation_keys`, preserves single-source entities (`single_source: true`), and remaps edge targets and ticket `ci_ids`.
4. **Diff, Embed & Commit** (`IngestionRunner` + `commit_run`): skips version advance on empty diffs; commits changed entities, history snapshots, and ITSM records in one multi-document transaction advancing `meta.inventory.version`.
