# Fixtures

`realistic-stack.json`: 5 servers, 45 tools. Tool names modelled on widely
used public MCP servers (filesystem, GitHub, Postgres, Brave Search,
memory). Descriptions and schemas are paraphrased and deliberately verbose
in the way real servers often are. Not captured live from those servers.

`remote-servers.json`: Streamable HTTP and legacy SSE server shapes plus a
local stdio server, for probing and parsing tests. URLs are examples.

Regenerate with `python examples/fixtures/generate_fixtures.py`.
