"""Mock ServiceNow Table API server with pagination and sys_updated_on filtering (task 2.1)."""

from __future__ import annotations

import re
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Response

from tests.fixtures.nexfibre import NexFibreDataset, build_nexfibre_dataset

_UPDATED_RE = re.compile(r"sys_updated_on>=([0-9\- :]+)")


def _filter_query(items: list[dict[str, Any]], sysparm_query: str | None) -> list[dict[str, Any]]:
    if not sysparm_query:
        return items
    match = _UPDATED_RE.search(sysparm_query)
    if not match:
        return items
    cutoff = match.group(1).strip()
    return [i for i in items if str(i.get("sys_updated_on", "")) >= cutoff]


def create_servicenow_mock(dataset: NexFibreDataset | None = None) -> FastAPI:
    data = dataset or build_nexfibre_dataset()
    api = FastAPI(title="ServiceNow Mock", version="0.1.0")
    api.state.dataset = data

    tables: dict[str, list[dict[str, Any]]] = {
        "cmdb_ci": data.cmdb_cis,
        "cmdb_rel_ci": data.cmdb_rels,
        "incident": data.incidents,
        "problem": data.problems,
        "change_request": data.change_requests,
        "task_ci": data.task_cis,
    }

    @api.get("/api/now/status")
    async def status() -> dict[str, str]:
        return {"status": "ok", "source": "servicenow-mock"}

    @api.get("/api/now/table/{table_name}")
    async def list_table(
        table_name: str,
        response: Response,
        sysparm_limit: int = Query(default=25, ge=1, le=200),
        sysparm_offset: int = Query(default=0, ge=0),
        sysparm_query: str | None = None,
    ) -> dict[str, Any]:
        if table_name not in tables:
            raise HTTPException(status_code=404, detail=f"Unknown table: {table_name}")
        filtered = _filter_query(tables[table_name], sysparm_query)
        response.headers["X-Total-Count"] = str(len(filtered))
        page = filtered[sysparm_offset : sysparm_offset + sysparm_limit]
        return {"result": page}

    return api


app = create_servicenow_mock()
