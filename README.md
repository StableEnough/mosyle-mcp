# mosyle-mcp

An MCP (Model Context Protocol) server for the [Mosyle Business API](https://business.mosyle.com/) —
Apple device management (macOS, iOS, iPadOS, tvOS, visionOS) over Model Context Protocol.

Built with [FastMCP](https://gofastmcp.com/), [httpx2](https://github.com/pydantic/httpx2)
(Pydantic's maintained fork of httpx), and [Pydantic v2](https://docs.pydantic.dev/) models.
Python managed with [uv](https://docs.astral.sh/uv/).

> **Heads up:** Mosyle's official API docs live only in the admin console. The
> shapes encoded here follow the Markdown mirror
> ([StableEnough/mosyle-business-api-docs](https://github.com/StableEnough/mosyle-business-api-docs)),
> with third-party clients (PS-Mosyle, terraform-provider-mosyle, snipe-it,
> runZero) filling gaps. See [`docs/api-notes.md`](docs/api-notes.md) for the
> evidence trail. Models are deliberately lenient: unknown API fields are
> preserved, not rejected.

## Tools

| Tool | Kind | Description |
|------|------|-------------|
| `list_devices` | read | One page of devices for an OS family (`os` required by Mosyle), with filters |
| `list_all_devices` | read | Every device of an OS family (walks all pages; `specific_columns` trims rows, fails past `max_results`, default 1000) |
| `get_device` | read | Fetch one device by serial or UDID within an OS family |
| `list_users` | read | All Mosyle users (walks all pages) |
| `list_device_groups` | read | All device groups of an OS family; ids feed `groups` targeting |
| `list_user_groups` | read | All user groups (walks all pages) |
| `mosyle_status` | read | Report configuration state (never returns the token) |
| `update_device` | write | Update asset tag / notes |
| `lock_device` | write | Lock the screen (macOS 6-digit PIN optional); not Lost Mode |
| `restart_devices` | write | Restart devices by UDID and/or device group |
| `shutdown_devices` | write (destructive hint) | Shut down devices by UDID and/or device group |
| `assign_device_user` | write | Pair users with devices |
| `create_user` | write | Create an end user (the API only creates ENDUSER) |
| `change_to_limbo` | write (confirm) | Unassign devices from their users; requires `confirm=true` |
| `wipe_devices` | write (confirm, DESTRUCTIVE) | Factory-reset devices by UDID and/or group; requires `confirm=true` |

Wipe and limbo require an explicit `confirm=true` argument before any API
call is made; destructive tools carry the MCP `destructiveHint` annotation.
Mosyle reports per-command failures (`DEVICES_NOTFOUND`, `MISSING_DATA`, ...)
inside a successful-looking envelope; the server raises those as tool errors.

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

Session authentication. Mosyle's docs require the login bearer token on every
operation, and "Require User Credentials" is on by default for new
integrations, so set both:

```bash
export MOSYLE_EMAIL="mdm-admin@example.com"
export MOSYLE_PASSWORD="***"
```

With both set, the server performs `POST /login` before the first API
operation and uses the returned 24-hour session bearer token; a transient
login failure is retried on the next call. Without them it sends the
`accesstoken` header alone, which only works on tenants with user
credentials disabled.

Optional overrides:

```bash
export MOSYLE_BASE_URL="https://businessapi.mosyle.com/v1"  # regional; https only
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
        "MOSYLE_ACCESS_TOKEN": "<your-access-token>"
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
