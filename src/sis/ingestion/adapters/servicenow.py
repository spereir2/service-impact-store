"""Read-only ServiceNow ingestion adapter (Table API polling + webhooks) (task 2.4)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sis.ingestion.adapters.base import ReadOnlyHttpClient, SourceObject

SERVICENOW_TABLES: tuple[str, ...] = (
    "cmdb_ci",
    "cmdb_rel_ci",
    "incident",
    "problem",
    "change_request",
    "task_ci",
)


def _parse_sn_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    if "T" in value:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)


class ServiceNowAdapter:
    """Read-only adapter for ServiceNow Table API polling and outbound REST webhooks."""

    def __init__(self, http_client: ReadOnlyHttpClient, page_limit: int = 50) -> None:
        self._http = http_client
        self._page_limit = page_limit

    @property
    def system(self) -> str:
        return "servicenow"

    async def poll(self, since: datetime | None = None) -> list[SourceObject]:
        """Poll ServiceNow CMDB and ITSM tables with incremental sys_updated_on filtering."""
        objects: list[SourceObject] = []
        query = (
            f"sys_updated_on>={since.astimezone(UTC).strftime('%Y-%m-%d %H:%M:%S')}"
            if since
            else None
        )

        for table in SERVICENOW_TABLES:
            offset = 0
            while True:
                params: dict[str, Any] = {
                    "sysparm_limit": self._page_limit,
                    "sysparm_offset": offset,
                }
                if query:
                    params["sysparm_query"] = query

                resp = await self._http.get(f"/api/now/table/{table}", params=params)
                resp.raise_for_status()
                rows = resp.json().get("result", [])
                for row in rows:
                    obj_type = (
                        str(row.get("sys_class_name") or "cmdb_ci") if table == "cmdb_ci" else table
                    )
                    objects.append(
                        SourceObject(
                            system="servicenow",
                            object_type=obj_type,
                            source_id=str(row["sys_id"]),
                            updated_at=_parse_sn_datetime(row.get("sys_updated_on")),
                            payload=row,
                        )
                    )
                if len(rows) < self._page_limit:
                    break
                offset += self._page_limit

        return objects

    def parse_webhook(self, payload: dict[str, Any]) -> list[SourceObject]:
        """Normalise a ServiceNow Business Rule outbound REST webhook payload."""
        table = str(payload.get("table") or payload.get("record_type") or "")
        record = payload.get("record") or payload.get("data")
        if not isinstance(record, dict) or "sys_id" not in record:
            raise ValueError("Malformed ServiceNow webhook payload: missing record.sys_id")
        obj_type = str(record.get("sys_class_name") or "cmdb_ci") if table == "cmdb_ci" else table
        ts = _parse_sn_datetime(payload.get("timestamp") or record.get("sys_updated_on"))
        return [
            SourceObject(
                system="servicenow",
                object_type=obj_type,
                source_id=str(record["sys_id"]),
                updated_at=ts,
                payload=record,
            )
        ]
