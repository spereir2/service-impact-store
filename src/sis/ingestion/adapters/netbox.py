"""Read-only NetBox ingestion adapter (polling + webhooks) (task 2.3)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sis.ingestion.adapters.base import ReadOnlyHttpClient, SourceObject

NETBOX_ENDPOINTS: tuple[tuple[str, str], ...] = (
    ("dcim.site", "/api/dcim/sites/"),
    ("dcim.device", "/api/dcim/devices/"),
    ("dcim.interface", "/api/dcim/interfaces/"),
    ("dcim.cable", "/api/dcim/cables/"),
    ("circuits.circuit", "/api/circuits/circuits/"),
    ("ipam.ipaddress", "/api/ipam/ip-addresses/"),
    ("service.type", "/api/plugins/service-catalog/service-types/"),
    ("service.instance", "/api/ipam/services/"),
)


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class NetBoxAdapter:
    """Read-only adapter for NetBox REST API polling and Event Rule webhooks."""

    def __init__(self, http_client: ReadOnlyHttpClient, page_limit: int = 50) -> None:
        self._http = http_client
        self._page_limit = page_limit

    @property
    def system(self) -> str:
        return "netbox"

    async def poll(self, since: datetime | None = None) -> list[SourceObject]:
        """Poll all supported NetBox object types with pagination and incremental filtering."""
        objects: list[SourceObject] = []
        since_iso = since.isoformat().replace("+00:00", "Z") if since else None

        for obj_type, path in NETBOX_ENDPOINTS:
            params: dict[str, Any] = {"limit": self._page_limit, "offset": 0}
            if since_iso is not None:
                params["last_updated__gte"] = since_iso

            next_url: str | None = path
            first_page = True
            while next_url:
                resp = (
                    await self._http.get(next_url, params=params)
                    if first_page
                    else await self._http.get(next_url)
                )
                first_page = False
                resp.raise_for_status()
                body = resp.json()
                for item in body.get("results", []):
                    objects.append(
                        SourceObject(
                            system="netbox",
                            object_type=obj_type,
                            source_id=item["id"],
                            updated_at=_parse_iso(item.get("last_updated")),
                            payload=item,
                        )
                    )
                next_url = body.get("next")

        return objects

    def parse_webhook(self, payload: dict[str, Any]) -> list[SourceObject]:
        """Normalise a NetBox Event Rule webhook payload into SourceObject(s)."""
        model = str(payload.get("model") or payload.get("object_type") or "")
        data = payload.get("data")
        if not isinstance(data, dict) or "id" not in data:
            raise ValueError("Malformed NetBox webhook payload: missing data.id")
        obj_type = model if "." in model else f"dcim.{model}" if model else "dcim.device"
        ts = _parse_iso(payload.get("timestamp") or data.get("last_updated"))
        return [
            SourceObject(
                system="netbox",
                object_type=obj_type,
                source_id=data["id"],
                updated_at=ts,
                payload=data,
            )
        ]
