# AGENTS.md

Guidance for AI coding agents (and humans) working in this repository.

## What this is

An MCP server for the Mosyle Business API (Apple MDM). Python 3.12+, managed
with uv. Stack: FastMCP 4.x, httpx2 (Pydantic's fork of httpx — `import
httpx2`), Pydantic v2.

## Hard constraints

- **Evidence before code.** Mosyle's official docs live only in the admin UI;
  the Markdown mirror (github.com/StableEnough/mosyle-business-api-docs) is
  the primary source, third-party clients fill gaps. Do not invent
  endpoints, operation names, or field names. Record the source for any new
  operation or field in `docs/api-notes.md` (mirror article first; else
  third-party client source or a live probe with real credentials).
- **Do not contact businessapi.mosyle.com with fabricated credentials** during
  development. Tests run against `httpx2.MockTransport` only.
- **Models are lenient on purpose** (`extra="allow"`, optional fields, epoch
  coercion). Do not tighten them to strict schemas: real tenants return
  fields we have not seen, and a validation error on one row must not abort
  an inventory. Skip-and-continue is the established behavior in
  `_extract_rows`.
- **Destructive operations stay gated.** `wipe_devices` and `change_to_limbo`
  require `confirm=true` at the tool layer. Never add a path that calls the
  client's wipe/limbo methods without that gate.
- **Never log or return the access token.** `mosyle_status` is the model:
  report `token_configured: true`, never the value. `MOSYLE_BASE_URL` must
  be https; `mask_error_details=True` keeps library exception text out of
  tool output.
- **Activation Lock bypass codes never reach tool output.** `Device`
  excludes `activation_bypass`/`activation_bypass_mdm` from serialization;
  keep any new secret-bearing field excluded the same way.

## Architecture map

- `src/mosyle_mcp/client.py` — one async method per API operation. Auth:
  `accesstoken` header always; `Authorization: Bearer` session token after
  `POST /login` when email/password are configured; HTTP Basic fallback.
- `src/mosyle_mcp/models.py` — response models. `Device`/`User` expose
  well-evidenced fields; everything else lands in pydantic extras.
- `src/mosyle_mcp/errors.py` — `MosyleError` base; `MosyleAuthError` (401),
  `MosyleAPIError` (other HTTP failures, top-level `status != "OK"`, and
  per-entry failure codes such as `DEVICES_NOTFOUND`).
- `src/mosyle_mcp/server.py` — FastMCP tools. Tool errors are wrapped into
  `fastmcp.exceptions.ToolError` with the operator-facing message.
- `src/mosyle_mcp/settings.py` — env config: `MOSYLE_ACCESS_TOKEN` (required),
  `MOSYLE_EMAIL`/`MOSYLE_PASSWORD` (together or not at all), `MOSYLE_BASE_URL`,
  `MOSYLE_TIMEOUT`.

## Checks (run all before considering work done)

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy            # strict mode, must be clean
uv run pytest          # all tests, no network allowed
```

mypy runs in `strict = true`; new code must pass without ignores. Ruff enforces
E/F/W/I/N/UP/B/SIM/ANN with 100-column lines.

Git hooks live in `.githooks/` (`git config core.hooksPath .githooks` is set
per checkout): pre-commit runs a betterleaks staged-secret scan plus ruff +
mypy; pre-push runs a full-history betterleaks scan plus pytest. Both refuse
to run if betterleaks is missing (override: `BETTERLEAKS_SKIP=1`); findings
print `--redact`ed.

## Testing conventions

- API mocking goes through `tests/conftest.py:MosyleMock` (httpx2
  MockTransport). Never hit the network in tests.
- Server-layer tests build the server with `create_server(settings,
  client=...)` injecting a mock-transport client.
- When you add a client method, add a test asserting the exact JSON body sent
  (operation name, option keys) and the parsed model output.
- When you add a tool, add it to `EXPECTED_TOOLS` in `tests/test_server.py`
  and test its gating if it mutates state.

## API shape quick reference

- Base: `https://businessapi.mosyle.com/v1`; every call is POST with a JSON
  body; GET returns 405.
- Success envelope: `{"status": "OK", "response": [ {...rows...} ]}` — note
  the **array** wrapper (Business differs from Manager v2, which uses an
  object).
- Errors: 401 `{"error": "accessToken Required"}`; 405
  `{"status": 405, "message": "INVALID_METHOD"}`; command failures usually
  arrive as HTTP 200 with top-level `status: "OK"` and a failure code in
  `response[i].status` (`MISSING_DATA`, `DEVICES_NOTFOUND`, ...), which
  `client.py` raises.
- Device list: `POST /devices {"operation": "list", "options": {...}}`;
  users: `POST /users {"operation": "list_users"}`.
- Device timestamps are unix epoch seconds **as strings**; booleans sometimes
  arrive as `"1"` strings.
