# mosyle-mcp

An MCP (Model Context Protocol) server for the [Mosyle Business API](https://business.mosyle.com/) —
Apple device management (macOS, iOS, iPadOS, tvOS, visionOS) over Model Context Protocol.

Built with [FastMCP](https://gofastmcp.com/), [httpx2](https://github.com/pydantic/httpx2)
(Pydantic's maintained fork of httpx), and [Pydantic v2](https://docs.pydantic.dev/) models.
Python managed with [uv](https://docs.astral.sh/uv/).

> **Heads up:** Mosyle publishes no public API reference. The endpoint and field
> shapes encoded here were reconstructed from working third-party clients
> (PS-Mosyle, terraform-provider-mosyle, snipe-it, runZero) and integration
> guides. See [`docs/api-notes.md`](docs/api-notes.md) for the evidence trail
> and confidence levels. Models are deliberately lenient: unknown API fields
> are preserved, not rejected.

## Tools

| Tool | Kind | Description |
|------|------|-------------|
| `list_devices` | read | List devices with filters (os, serials, UDIDs, tags, models, OS versions, paging) |
| `list_all_devices` | read | Page through a full OS-family inventory |
| `get_device` | read | Fetch one device by serial or UDID |
| `list_users` | read | List Mosyle users |
| `list_device_groups` | read | List device groups (Smart Groups) |
| `list_user_groups` | read | List user groups |
| `mosyle_status` | read | Report configuration state (never returns the token) |
| `update_device` | write | Update asset tag / department / room / notes |
| `lock_device` | write | Lock devices with a 6-digit passcode |
| `restart_devices` | write | Restart devices |
| `assign_device_user` | write | Pair users with devices |
| `create_user` | write | Create an ENDUSER / GROUP_ADMIN / ADMIN |
| `change_to_limbo` | write (confirm) | Move devices to limbo; requires `confirm=true` |
| `wipe_devices` | write (confirm, DESTRUCTIVE) | Factory-reset devices; requires `confirm=true` |

Destructive tools carry MCP annotations (`destructiveHint`) and require an
explicit `confirm=true` argument before any API call is made.

## Setup

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12+.

```bash
uv sync
```

### Credentials

Create an API token in the Mosyle Business admin console:
**Organization → Integrations → Mosyle API Integration → Add new token**, then
enable it. Export:

```bash
export MOSYLE_ACCESS_TOKEN="***"   # required
```

Optional — session-based authentication (required by some tenants; "Require
User Credentials" is enabled by default for new integrations):

```bash
export MOSYLE_EMAIL="mdm-admin@example.com"
export MOSYLE_PASSWORD="***"
```

With both set, the server performs `POST /login` before the first API
operation and uses the returned session bearer token; a transient login
failure is retried on the next call. Without them it uses token-only
auth (the `accesstoken` header alone).

Optional overrides:

```bash
export MOSYLE_BASE_URL="https://businessapi.mosyle.com/v1"  # regional/self-hosted
export MOSYLE_TIMEOUT=30                                     # per-request seconds
```

## Run

```bash
uv run mosyle-mcp          # stdio transport (default)
```

Or with any MCP client, e.g. Claude Desktop / omp:

```json
{
  "mcpServers": {
    "mosyle": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/mosyle-mcp", "mosyle-mcp"],
      "env": {
        "MOSYLE_ACCESS_TOKEN": "<your-t…oken>"
      }
    }
  }
}
```

## Development

```bash
uv run pytest        # unit tests (mocked transport, no network)
uv run ruff check .  # lint
uv run ruff format . # format
uv run mypy          # strict typecheck
```

Enable the repo's git hooks once per clone (requires
[betterleaks](https://github.com/betterleaks/betterleaks) on `PATH`):

```bash
git config core.hooksPath .githooks
```

pre-commit scans staged changes for secrets, then runs ruff + mypy; pre-push
scans the full history and runs pytest. Both refuse to run without
betterleaks (override: `BETTERLEAKS_SKIP=1`).

## Layout

```
src/mosyle_mcp/
  client.py    # httpx2 async client: one method per API operation
  models.py    # pydantic v2 request/response models (lenient by design)
  errors.py    # typed error hierarchy + response mapping
  server.py    # FastMCP server: tool definitions and safety gating
  settings.py  # environment configuration
docs/api-notes.md  # API evidence and confidence notes
AGENTS.md           # guidance for AI coding agents working in this repo
```

## Security notes

- The access token is read from the environment only and is never returned by
  any tool (including `mosyle_status`).
- Wipe and limbo operations are gated behind `confirm=true`.
- Errors from the API surface as MCP tool errors with Mosyle's own message;
  tracebacks are not leaked to clients.
