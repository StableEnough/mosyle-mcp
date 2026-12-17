# mosyle-mcp

[![CI](https://img.shields.io/github/actions/workflow/status/StableEnough/mosyle-mcp/ci.yml?label=CI)](https://github.com/StableEnough/mosyle-mcp/actions/workflows/ci.yml)
![Python 3.13+](https://img.shields.io/badge/python-3.13%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
![MCP server](https://img.shields.io/badge/MCP-server-8A2BE2)
![Agent Skills](https://img.shields.io/badge/Agent%20Skills-included-brightgreen)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
![mypy: strict](https://img.shields.io/badge/mypy-strict-2a6db2)

An MCP (Model Context Protocol) server for the [Mosyle Business API](https://business.mosyle.com/) —
Apple device management (macOS, iOS, iPadOS, tvOS, visionOS) over Model Context Protocol.

**[Documentation](https://stableenough.github.io/mosyle-mcp/)** — agent setup and API notes.

Built with [FastMCP](https://gofastmcp.com/), [httpx2](https://github.com/pydantic/httpx2)
(Pydantic's maintained fork of httpx), and [Pydantic v2](https://docs.pydantic.dev/) models.
Python managed with [uv](https://docs.astral.sh/uv/).

> **Heads up:** Mosyle's official API docs live only in the admin console. The
> shapes encoded here follow the Markdown mirror
> ([StableEnough/mosyle-business-api-docs](https://github.com/StableEnough/mosyle-business-api-docs)).
> See [`docs/api-notes.md`](docs/api-notes.md) for per-operation notes. Models
> are deliberately lenient: unknown API fields are preserved, not rejected.

## Tools

| Tool | Kind | Description |
|------|------|-------------|
| `list_devices` | read | One page of devices for an OS family (`os` required by Mosyle), with filters |
| `list_all_devices` | read | Every device of an OS family (walks all pages; `specific_columns` trims rows, fails past `max_results`, default 1000) |
| `get_device` | read | Fetch one device by serial or UDID within an OS family |
| `list_users` | read | All Mosyle users (walks all pages) |
| `list_device_groups` | read | All device groups of an OS family; ids feed `groups` targeting |
| `list_user_groups` | read | All user groups (walks all pages) |
| `count_users` / `count_users_by_type` / `count_user_groups` | read | Counts without fetching rows |
| `list_user_ids` / `list_user_group_ids` | read | Ids only (walks all pages) |
| `mosyle_status` | read | Report configuration state (never returns the token) |
| `update_device` | write | Update asset tag / notes |
| `lock_device` | write (confirm) | Lock the screen (macOS 6-digit PIN optional); not Lost Mode |
| `restart_devices` | write (confirm) | Restart devices by UDID and/or device group |
| `shutdown_devices` | write (confirm) | Shut down devices by UDID and/or device group |
| `assign_device_user` | write | Pair users with devices |
| `create_user` | write | Create an end user (the API only creates ENDUSER) |
| `change_to_limbo` | write (confirm) | Unassign devices from their users; requires `confirm=true` |
| `wipe_devices` | write (confirm, DESTRUCTIVE) | Factory-reset devices by UDID and/or group; requires `confirm=true` |
| `update_user` | write | Update a user's name, identifier, email, Managed Apple ID or type |
| `create_user_group` / `update_user_group` | write | Create or edit a user group |
| `add_users_to_group` | write | Add admins/end users to a user group |
| `remove_users_from_group` | write (destructive hint) | Remove admins/end users from a user group |
| `get_device_group_info` | read | Member UDIDs of one device group |
| `update_device_group_devices` | write | Add/remove devices in a device group |
| `lost_mode` | write (confirm to enable) | iOS Lost Mode: enable, disable, play sound, request location |
| `set_activation_lock` | write (confirm to enable) | Enable/disable MDM Activation Lock; enabling requires `confirm=true` |
| `list_custom_device_attributes` | read | Custom device attributes of an OS family |
| `create_` / `assign_` / `update_` / `remove_custom_device_attribute` | write | Manage custom attributes and their device assignments |
| `delete_custom_device_attribute` | write (confirm, DESTRUCTIVE) | Delete an attribute everywhere; requires `confirm=true` |
| `list_custom_variables` / `save_custom_variable` | read / write | Custom variables |
| `delete_custom_variable` | write (confirm) | Delete a variable; requires `confirm=true` |
| `list_action_logs` | read | One page of admin action logs, optional date/user filters |
| `logs_stream` | read | Mosyle Logs Stream; needs `MOSYLE_LOGS_ACCESS_TOKEN` |
| `cisco_ise_update` / `list_cisco_ise` | write / read | Cisco ISE device list |

Gated tools (marked `confirm`) ask the user through MCP elicitation when the
client supports it (inline on the handshake protocol, via an
`InputRequiredResult` round trip on 2026-07-28); the user's answer is final, even
if the model passes `confirm=true`. Clients without elicitation must pass
`confirm=true` instead. Either way
nothing reaches the API before approval; destructive tools carry the MCP `destructiveHint` annotation.
Mosyle reports per-command failures (`DEVICES_NOTFOUND`, `MISSING_DATA`, ...)
inside a successful-looking envelope; the server raises those as tool errors.

## Skills

The server also serves two [Agent Skills](https://agentskills.io/specification)
over the MCP skills extension (`skill://<name>/SKILL.md`), so skill-aware clients
pick up the usage guidance automatically:

- `mosyle-inventory`: efficient read-only queries and audit logs.
- `mosyle-device-ops`: safe use of state-changing tools and the `confirm` gates.

Sources live in `src/mosyle_mcp/skills/`.

## Setup

Requires [uv](https://docs.astral.sh/uv/) and Python 3.13+.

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
export MOSYLE_LOGS_ACCESS_TOKEN="..."                        # only for logs_stream (separate token)
```

## Run

```bash
uv run mosyle-mcp          # stdio transport (default)
```

## Configure your agent

Not on PyPI yet, so each snippet runs straight from GitHub with `uvx` (needs
[uv](https://docs.astral.sh/uv/)). Replace the placeholder values; the email and
password are the session login described above. For a local checkout, swap the
command for `uv run --directory /path/to/mosyle-mcp mosyle-mcp`.

**Copy/paste setup** — paste this into any coding agent (Claude Code, Codex, omp) and it installs and configures the server for you, without secrets passing through the chat:

```text
Install and configure the mosyle-mcp MCP server (https://github.com/StableEnough/mosyle-mcp) for the MCP client you are running in. Never ask me to paste a Mosyle token or password into this chat, and never print, echo or log one. Do not call the Mosyle API with made-up credentials. Do not call any write tool while verifying — read-only checks only.

Steps:
1. Check `uv` is installed. If not, tell me and stop.
2. Tell me to set MOSYLE_ACCESS_TOKEN, and MOSYLE_EMAIL plus MOSYLE_PASSWORD, in the shell that starts this client. The token comes from Mosyle Business: Organization > Integrations > Mosyle API Integration.
3. Register the server with `uvx --from git+https://github.com/StableEnough/mosyle-mcp mosyle-mcp` using this client's own mechanism, forwarding the variables by name where it supports it so no secret is written to a file.
4. Restart or reload the client.
5. Verify with the read-only `mosyle_status` tool: it must report `token_configured: true`.
6. Tell me what you changed and anything that failed.
```

Or see [`docs/agent-setup.md`](docs/agent-setup.md) for the full prompt.

**Claude Code**

```bash
claude mcp add mosyle --scope user \
  -e MOSYLE_ACCESS_TOKEN=<token> -e MOSYLE_EMAIL=<email> -e MOSYLE_PASSWORD=<password> \
  -- uvx --from git+https://github.com/StableEnough/mosyle-mcp mosyle-mcp
```

Check with `claude mcp list`, or `/mcp` inside a session. Claude Code stores the
values in plain text in `~/.claude.json`.

**Codex** (`~/.codex/config.toml`)

```toml
[mcp_servers.mosyle]
command = "uvx"
args = ["--from", "git+https://github.com/StableEnough/mosyle-mcp", "mosyle-mcp"]
# Forward these from your shell instead of writing secrets into the file:
env_vars = ["MOSYLE_ACCESS_TOKEN", "MOSYLE_EMAIL", "MOSYLE_PASSWORD"]
```

**omp** (`~/.omp/agent/mcp.json`)

```json
{
  "mcpServers": {
    "mosyle": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/StableEnough/mosyle-mcp", "mosyle-mcp"],
      "env": {
        "MOSYLE_ACCESS_TOKEN": "<token>",
        "MOSYLE_EMAIL": "<email>",
        "MOSYLE_PASSWORD": "<password>"
      }
    }
  }
}
```

Any other MCP client takes the same `command` / `args` / `env` triple.

### Let an agent set it up

[`docs/agent-setup.md`](docs/agent-setup.md) is a prompt you can paste into an AI
agent (or point it at the raw file) to install and configure the server for you
without the secrets passing through the chat.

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
docs/api-notes.md  # API notes, cited to the official docs
AGENTS.md           # guidance for AI coding agents working in this repo
```

## Security notes

- The access token is read from the environment only and is never returned by
  any tool (including `mosyle_status`).
- Destructive and disruptive operations need user approval (MCP elicitation, or `confirm=true`); decisions are logged to the `mosyle_mcp.audit` logger as counts only, never ids.
- Errors from the API surface as MCP tool errors with Mosyle's own message;
  tracebacks are not leaked to clients.

## License

[MIT](LICENSE)
