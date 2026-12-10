# Mosyle Business API — Evidence Notes

Mosyle publishes **no public API documentation**. Every shape implemented in
this repo is reconstructed from third-party evidence. This file records the
sources and confidence per item so future changes can be weighed against the
same trail.

Last researched: 2026-12-10.

## Protocol

| Fact | Evidence | Confidence |
|------|----------|------------|
| Base URL `https://businessapi.mosyle.com/v1` | runZero README, PS-Mosyle, terraform-provider-mosyle, karpadiem gist | High |
| POST-only operation endpoints; GET → 405 `{"status":405,"message":"INVALID_METHOD"}` | live probe (apis.io artifacts), runZero README | High |
| Auth: JWT token in `accesstoken` HTTP header | runZero README table, PS-Mosyle, terraform-provider-mosyle | High |
| Token-in-body → 401 `{"error":"accessToken Required"}` on Business | runZero README (failure-mode note), live probe | High |
| `POST /login` body `{"email","password"}` + accesstoken header; session JWT returned in the **`Authorization` response header** with an `Expires` header | PS-Mosyle `Connect-Mosyle`, snipe-it `MosyleBusinessAdapterTest` | High |
| "Require User Credentials" enabled by default for new integrations, cannot be disabled | HPE ClearPass Mosyle guide | Medium |
| Version in path (`/v1`); `/v2` → 404 | live probe | High |

## Operations implemented

### `POST /devices` — `operation: "list"`

- Options with evidence: `os` (`mac`|`ios`|`tvos`|`visionos` — Business uses
  `mac`, not Manager's `macos`), `serial_numbers`, `deviceudids`, `tags`,
  `models`, `osversions`, `page`, `page_size`, `enrolldate_start`/`_end`.
- Sources: terraform-provider-mosyle `data_source_devices.go` +
  `resource_assignment.go`; PS-Mosyle `Get-MosyleDevice`; karpadiem gist.
- Pagination: Mosyle reports **no total count**. Default page size observed
  ~500 (runZero). Termination = empty page. Whether Business honors `page` is
  not confirmed by any Business client in the wild — the client walks pages
  and stops on a repeated page (runZero's no-progress guard).
- Confidence: High for operation name and filters; Medium for paging options.

### `POST /devices` — `operation: "update_device"`

- Body: `serialnumber` + writable fields top-level (`asset_tag` best
  documented; `notes` Business-only per snipe-it docblock; `department`/`room`
  unverified — kept optional and unused by default).
- Sources: karpadiem gist, snipe-it `MosyleBusinessAdapter::push()`.
- Confidence: High for asset_tag; Low for department/room.

### `POST /devices` — `operation: "lock_device"`

- Body: `devices` (UDID list), `pincode` (6 digits), optional `lockmessage`.
- Source: PS-Mosyle `Lock-MosyleDevice`. Confidence: Medium (single source).

### `POST /devices` — `operation: "restart_devices"`

- Body: `devices` (UDID list). Sources: PS-Mosyle
  `Restart-MosyleDevice`, MOSBasic bulkops. Confidence: Medium.

### `POST /devices` — `operation: "wipe_devices"` / `"change_to_limbo"`

- Body: `devices` (UDID list). Sources: MOSBasic `iosLimboNWipe.sh`
  (bulkops analog), terraform-provider-mosyle `resource_assignment.go`
  (change_to_limbo on /devices). Confidence: Medium.

### `POST /devices` — `operation: "assign_device_user"`

- Body: `assign: [{"iduser": ..., "serialnumber": ...}]`.
- Source: terraform-provider-mosyle `resource_assignment.go`. Confidence: High.

### `POST /users` — `operation: "list_users"`

- Optional `options: {"id": <userid>}` for a single user.
- Sources: karpadiem gist, terraform-provider-mosyle. Confidence: High.

### `POST /users` — `operation: "create_user"`

- Body: `user_id`, `type` (ENDUSER|GROUP_ADMIN|ADMIN), `name`, optional email.
- Source: terraform-provider-mosyle `resource_user.go`. Confidence: Medium.

### `POST /devicegroups` — `operation: "list_devicegroup"`

- Source: terraform-provider-mosyle `data_source_device_groups.go`.
- Confidence: Medium (single source; response key `devicegroups`).

### `POST /usergroups` — `operation: "list_usergroup"`

- Source: terraform-provider-mosyle `data_source_user_groups.go`.
- Confidence: Medium (response key `usergroups`).

## Response envelopes

Success: `{"status": "OK", "response": [ {...} ]}` — **array wrapper**.
Business differs from Manager v2 (`response.devices` object vs array);
snipe-it test comment confirms: "Business returns response[0].devices.
Manager returns response.devices."

Rows carry `rows`, `page`, `page_size` metadata (snipe-it Business fixture).

Error envelopes:
- 401: `{"error": "accessToken Required"}` / `{"error": "Invalid accessToken"}`
- 405: `{"status": 405, "message": "INVALID_METHOD"}`
- 404 (unknown route): body `Ops, something happened!`
- App-level: HTTP 200 with `status: "ERROR"` and `response[0].info`
  (karpadiem gist checks this).

## Device row fields

Union across terraform-provider-mosyle schema, HPE ClearPass "Available Data
Fields", FMX field tables, karpadiem gist, runZero. Key facts:

- `date_*` fields are unix epoch seconds **as strings** (snipe-it test:
  `'date_info' => '1694210840'`).
- Booleans sometimes arrive as `"1"` strings.
- `battery` is a decimal string (e.g. `"0.81"`).
- `device_model_name` can be absent; `model_name`/`device_model` fallbacks
  exist (snipe-it fallback test).
- Rows can omit `userid` entirely (user-enrolled devices have `userid` but no
  serial — karpadiem gist).
- `tags` is a comma-separated string, not a list.

The `Device` model declares the well-evidenced subset and preserves everything
else via pydantic `extra="allow"`.

## Known unknowns (do not guess)

- Whether Business honors `page`/`page_size` options (no Business client sends
  them in the wild; Manager v2 does).
- Page numbering base (0-based per runZero, 1-based per snipe-it —
  contradictory, unverified for Business).
- Full writable-field set for `update_device` beyond `asset_tag`/`notes`.
- Any apps/profiles/command endpoints (one AI-generated repo claims
  `GET /devices|/apps|/profiles` — contradicts the POST-only contract;
  excluded).
- Webhook/event surface: none found.

## Sources

- github.com/JasonRobertson/PS-Mosyle (PowerShell; login, device list
  filters, lock/restart)
- github.com/SMillerDev/terraform-provider-mosyle (Go; endpoints, operations,
  response schema)
- github.com/grokability/snipe-it `app/SyncAdapters/MosyleBusiness/` (PHP;
  Business response-shape mocks, field normalize)
- github.com/runZeroInc/runzero-custom-integrations/tree/main/mosyle
  (README + mosyle.star; Manager v2 + Business auth table, paging notes)
- gist.github.com/karpadiem/133f1ffe6ba62b2a8ca33aff840bd384 (Python; live
  Business script, update_device, list_users, error handling)
- github.com/JCSmillie/MOSBasic (shell; bulkops operations, lostmode)
- arubanetworking.hpe.com ClearPass Mosyle integration guide (fields,
  Require User Credentials)
- docs.axonius.com/docs/mosyle, oomnitza.zendesk.com (token generation flow)
- apis.io/apis/mosyle/mosyle-business-api (auth/error artifacts; its
  `listdevices`/`listusers` endpoint names conflict with working clients and
  were treated as unreliable)
