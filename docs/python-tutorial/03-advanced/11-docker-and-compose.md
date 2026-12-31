# Docker and Compose

The prototype runs as several containers: MongoDB Atlas Local, mock NetBox, mock ServiceNow, the FastAPI API, the change-stream worker, and the MCP server. The image definition is `Dockerfile`. The multi-service layout is `docker-compose.yml`.

## Dockerfile

```1:14:Dockerfile
FROM python:3.12-slim

WORKDIR /app

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY tests ./tests

RUN uv sync --frozen --no-dev

EXPOSE 8000
CMD ["uv", "run", "uvicorn", "sis.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
```

- Base image: official Python 3.12 slim.
- `uv` is installed with pip, then used to sync the locked environment.
- `tests/` is copied because Compose starts the mock servers from `tests.mocks.*`.
- `--frozen` refuses to update the lockfile during the build.
- `--no-dev` skips pytest, mypy, and Ruff in the runtime image.
- The default command serves the API. Other Compose services override `command`.

## Compose services

MongoDB:

```2:15:docker-compose.yml
  mongodb:
    image: mongodb/mongodb-atlas-local:8.0
    ports:
      - "27017:27017"
    environment:
      - MONGODB_INITDB_DATABASE=service_impact_store
    volumes:
      - atlas_local_data:/data/db
      - atlas_local_config:/data/configdb
    healthcheck:
      test: ["CMD", "mongosh", "--quiet", "--eval", "rs.status().myState === 1 ? 0 : 1"]
      interval: 5s
      timeout: 5s
      retries: 20
```

Atlas Local provides a replica set and vector search (`mongot`). The health check waits until the replica-set member is primary (`myState === 1`). Named volumes keep data across restarts.

The API service shows the usual pattern of build, command, ports, environment, and dependencies:

```29:49:docker-compose.yml
  api:
    build: .
    command: ["uv", "run", "uvicorn", "sis.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
    ports:
      - "8000:8000"
    environment:
      - SIS_MONGO_URI=mongodb://mongodb:27017/?directConnection=true
      - SIS_MONGO_DB=service_impact_store
      - SIS_NETBOX_URL=http://netbox-mock:8001
      - SIS_SERVICENOW_URL=http://servicenow-mock:8002
      - SIS_EMBEDDER=hash
      - SIS_API_KEY=${SIS_API_KEY:?SIS_API_KEY must be set}
      - SIS_NETBOX_WEBHOOK_SECRET=${SIS_NETBOX_WEBHOOK_SECRET:?SIS_NETBOX_WEBHOOK_SECRET must be set}
      - SIS_SERVICENOW_WEBHOOK_SECRET=${SIS_SERVICENOW_WEBHOOK_SECRET:?SIS_SERVICENOW_WEBHOOK_SECRET must be set}
    depends_on:
      mongodb:
        condition: service_healthy
      netbox-mock:
        condition: service_started
      servicenow-mock:
        condition: service_started
```

Inside the Compose network, hostnames are service names: `mongodb`, `netbox-mock`, `servicenow-mock`. `SIS_*` variables map onto `Settings` fields. The `${VAR:?message}` form fails Compose itself if `SIS_API_KEY` or either webhook HMAC secret is missing. The worker and MCP services do not set those values. `depends_on.condition: service_healthy` waits for MongoDB's health check before starting the API.

The worker uses the same image with a different command:

```51:54:docker-compose.yml
  worker:
    build: .
    command: ["uv", "run", "python", "-m", "sis.worker.main"]
    environment:
```

The MCP service runs the console script:

```64:68:docker-compose.yml
  mcp:
    build: .
    command: ["uv", "run", "sis-mcp", "--transport", "streamable-http", "--host", "0.0.0.0", "--port", "8003"]
    ports:
      - "8003:8003"
```

## Local workflow

```bash
export SIS_API_KEY="$(openssl rand -hex 32)"
export SIS_NETBOX_WEBHOOK_SECRET="$(openssl rand -hex 32)"
export SIS_SERVICENOW_WEBHOOK_SECRET="$(openssl rand -hex 32)"
docker compose up -d --build --wait
uv sync
uv run python scripts/demo_e2e.py http://localhost:8000
```

Set `SIS_API_KEY` and both webhook HMAC secrets in the same shell before Compose and the demo. Compose interpolates those values into the API container. `scripts/demo_e2e.py` reads `SIS_API_KEY` to send `X-API-Key`, and `SIS_NETBOX_WEBHOOK_SECRET` to sign the NetBox webhook. `--wait` blocks until health checks pass. The demo talks to published ports on localhost, not to Compose DNS names.

Protected routes reject a missing or wrong key with 401. `/health` and `/metrics` do not use the header. A manual call looks like:

```bash
curl -s http://localhost:8000/health
curl -s -H "X-API-Key: $SIS_API_KEY" http://localhost:8000/outages
```

Tests can reuse the Compose MongoDB by setting `SIS_TEST_MONGO_URI`, or they can start their own Atlas Local container through testcontainers (`tests/conftest.py`).

## Try this

Read `docker-compose.yml` and draw which services publish ports to the host. Then explain why the worker does not publish a port.

Hints: [../exercises.md](../exercises.md#03-advanced11-docker-and-compose).

## Further reading

- [Dockerfile reference](https://docs.docker.com/reference/dockerfile/)
- [Compose file reference](https://docs.docker.com/reference/compose-file/)
- [Compose healthcheck and depends_on](https://docs.docker.com/compose/how-tos/startup-order/)
- Next folder: [04-codebase-walkthroughs](../04-codebase-walkthroughs/README.md)
