# Agent setup prompt

Paste everything below the line into Claude Code, Codex, omp or another coding
agent. It sets up the `mosyle-mcp` server for the agent's own client.

---

Install and configure the `mosyle-mcp` MCP server (https://github.com/StableEnough/mosyle-mcp)
for the MCP client you are running in.

Rules:

- Never ask me to paste a Mosyle token or password into this chat, and never
  print, echo or log one. If you need a value, tell me which environment variable
  to export and wait.
- Do not call the Mosyle API with made-up credentials.
- Do not call any write tool (wipe, limbo, lost mode, Activation Lock, deletes)
  while verifying. Read-only checks only.

Steps:

1. Check `uv` is installed (`uv --version`). If not, tell me and stop; do not
   install it without asking.
2. Tell me to set `MOSYLE_ACCESS_TOKEN`, and `MOSYLE_EMAIL` plus `MOSYLE_PASSWORD`
   (session login, needed on tenants with "Require User Credentials" on), in the
   shell that starts this client. The token comes from Mosyle Business:
   Organization > Integrations > Mosyle API Integration. Optional:
   `MOSYLE_LOGS_ACCESS_TOKEN` (separate Logs API token, only for `logs_stream`).
3. Register the server with the command
   `uvx --from git+https://github.com/StableEnough/mosyle-mcp mosyle-mcp`
   using this client's own mechanism, forwarding the variables by name where the
   client supports it so no secret is written to a file:
   - Claude Code: `claude mcp add mosyle --scope user -- uvx --from git+https://github.com/StableEnough/mosyle-mcp mosyle-mcp`
     (pass `-e NAME=value` only if I explicitly choose to store values there).
   - Codex: a `[mcp_servers.mosyle]` table in `~/.codex/config.toml` with
     `command`, `args` and `env_vars = [...]`.
   - omp: an entry under `mcpServers` in `~/.omp/agent/mcp.json`.
4. Restart or reload the client so it picks the server up.
5. Verify with the read-only `mosyle_status` tool: it must report
   `token_configured: true`. Then call `list_device_groups` with `os: "mac"` and
   report the count only.
6. Tell me what you changed (file paths) and anything that failed, with the
   exact error text.
