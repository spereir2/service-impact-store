# MCP server

MCP (Model Context Protocol) lets an agent call tools. SIS exposes five read tools through `src/sis/mcp/server.py`. The console script `sis-mcp` is registered in `pyproject.toml`. Compose runs Streamable HTTP on port 8003.

The installed SDK in this project provides `mcp.server.mcpserver.MCPServer`. The server reuses the same freshness helpers as the HTTP API.

## Tool surface class

```37:50:src/sis/mcp/server.py
class SisMcpTools:
    """Agent tool surface exposing Service Impact Store reads with staleness notices preserved."""

    def __init__(
        self,
        db: AsyncDatabase[dict[str, Any]],
        settings: Settings,
        embedder: Embedder,
    ) -> None:
        self._db = db
        self._settings = settings
        self._embedder = embedder
        self._retriever = AgentRetriever(db, settings, embedder)
        self._outages = OutageEnvelopeStore(db, settings, embedder)
```

`SisMcpTools` is ordinary Python. Each `tool_*` method performs one read, attaches freshness, and builds `rendered_text` with `format_agent_context_text` so agents see `[STALE DATA WARNING]` or `[FROZEN SNAPSHOT]` inline.

## Lifespan

```233:248:src/sis/mcp/server.py
    @asynccontextmanager
    async def server_lifespan(_server: MCPServer[SisMcpTools]) -> AsyncIterator[SisMcpTools]:
        if injected_tools is not None:
            yield injected_tools
            return

        emb = embedder or build_embedder(cfg)
        mongo_client = client or create_mongo_client(cfg)
        mongo_db = get_database(mongo_client, cfg)
        await ensure_collections_and_indexes(mongo_db, cfg)
        tools = SisMcpTools(mongo_db, cfg, emb)
        try:
            yield tools
        finally:
            if client is None:
                await mongo_client.close()
```

Tests inject a database and skip owning a client. Production creates the client, ensures indexes, yields tools, then closes.

```250:257:src/sis/mcp/server.py
    mcp: MCPServer[SisMcpTools] = MCPServer(
        name="service-impact-store",
        instructions=(
            "Query the three-zone telecom Service Impact Store. Always inspect `freshness` "
            "and honour `[STALE DATA WARNING]` or `[FROZEN SNAPSHOT]` notices in `rendered_text`."
        ),
        lifespan=server_lifespan,
    )
```

`instructions` are shown to the client as server guidance.

## Registering tools

```264:275:src/sis/mcp/server.py
    @mcp.tool()
    async def agent_retrieve(
        ctx: Context[SisMcpTools, Any],
        query: str,
        kinds: list[str] | None = None,
        level: EntityLevel | None = None,
        site: str | None = None,
        require_current: bool = False,
        limit: int = 5,
    ) -> dict[str, Any]:
        """Semantic vector retrieval over entities, outages, and problem resolutions."""
        return await _resolve_tools(ctx).tool_agent_retrieve(
```

The nested function is the MCP tool. Its parameters become the tool schema. `ctx` is injected by the SDK and is not a client argument. `_resolve_tools` returns either injected test tools or `ctx.request_context.lifespan_context`.

The five tools are `agent_retrieve`, `list_outages`, `get_outage`, `list_projections`, and `list_assessments`.

## CLI

```353:378:src/sis/mcp/server.py
def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Service Impact Store MCP server.")
    parser.add_argument(
        "--transport",
        choices=("stdio", "streamable-http", "sse"),
        default=os.environ.get("SIS_MCP_TRANSPORT", "stdio"),
        help="MCP transport protocol (default: stdio or SIS_MCP_TRANSPORT).",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("SIS_MCP_HOST", "0.0.0.0"),
        help="Bind host for HTTP transports (default: 0.0.0.0).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("SIS_MCP_PORT", "8003")),
        help="Bind port for HTTP transports (default: 8003).",
    )
    args = parser.parse_args()
    server = create_mcp_server()
    transport = cast(Literal["stdio", "sse", "streamable-http"], args.transport)
    if transport == "stdio":
        server.run(transport="stdio")
    else:
        server.run(transport=transport, host=args.host, port=args.port)
```

`argparse` reads flags, falling back to environment variables. `stdio` is the default for local agent hosts. Compose passes `--transport streamable-http`.

## Tests

`tests/test_mcp_server.py` builds the server with an injected database, calls tools, and decodes `CallToolResult`. That keeps protocol tests independent of a live MCP client process.

## Try this

Compare `SisMcpTools.tool_get_outage` with the FastAPI handler `get_outage`. Which freshness function do both call, and which extra fields does the MCP tool add for agents?

Hints: [../exercises.md](../exercises.md#03-advanced07-mcp-server).

## Further reading

- [Model Context Protocol](https://modelcontextprotocol.io/)
- [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)
- [argparse](https://docs.python.org/3/library/argparse.html)
- Next: [HMAC webhooks and idempotency](08-hmac-webhooks-and-idempotency.md)
