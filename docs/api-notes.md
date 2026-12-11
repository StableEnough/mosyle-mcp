# Mosyle Business API — Evidence Notes

Mosyle's docs live only in the Business admin UI; the unofficial Markdown
mirror at github.com/StableEnough/mosyle-business-api-docs (captured
2026-12-10, 33 articles) is now the primary source. Where this file cited
third-party clients before, the official mirror confirms or corrects them;
corrections are noted per item below.

Last researched: 2026-12-10.

## Protocol

| Fact | Evidence | Confidence |
|------|----------|------------|
| Base URL `https://businessapi.mosyle.com/v1` | runZero README, PS-Mosyle, terraform-provider-mosyle, karpadiem gist | High |
| POST-only operation endpoints; GET → 405 `{"status":405,"message":"INVALID_METHOD"}` | live probe (apis.io artifacts), runZero README | High |
| Auth: JWT token in `accesstoken` HTTP header | runZero README table, PS-Mosyle, terraform-provider-mosyle | High |
| Token-in-body → 401 `{"error":"accessToken Required"}` on Business | runZero README (failure-mode note), live probe | High |
| `POST /login` body `{"email","password"}` + accesstoken header; session JWT (valid 24 h) returned in the **`Authorization` response header**; that bearer is required on every other endpoint, HTTP Basic is deprecated | mirror `01-first-steps.md`; PS-Mosyle `Connect-Mosyle`, snipe-it `MosyleBusinessAdapterTest` | High |
| "Require User Credentials" enabled by default for new integrations, cannot be disabled | HPE ClearPass Mosyle guide | Medium |
| Version in path (`/v1`); `/v2` → 404 | live probe | High |

## Operations implemented

### `POST /devices` — `operation: "list"`

- Options with evidence: `os` (required; `ios`|`mac`|`tvos`|`visionos`),
  `serial_numbers`, `deviceudids`, `tags`, `models`, `osversions`, `page`
  (default 1), `page_size` (default 50), `enrolldate_start`/`_end`,
  `updatedate_start`/`_end`, `supervised`, `only_deviceudid`,
  `specific_columns`. Official docs confirm `page`/`page_size` are honored
  and 1-based (default 1). The tools expose `specific_columns`; full rows
  carry ~75 attributes, so `list_all_devices` also caps results.
- Sources: official mirror `docs/02-devices-list.md`; earlier:
  terraform-provider-mosyle, PS-Mosyle, karpadiem gist, runZero.
- Pagination: Mosyle reports **no total count** in the list response beyond
  the row metadata (`rows`, `page`, `page_size`). The client walks 1-based
  pages until an empty page and stops on a repeated page; the same walk
  serves `list_users`, `list_devicegroup` and `list_usergroup` (default 50
  rows per page, so a single request truncates larger tenants).
- Confidence: High.

### `POST /devices` — `operation: "update_device"`

- Body: `serialnumber` + writable fields top-level. Official docs document
  `asset_tag` (array[string]), `tags` (array[string]), `device_name`,
  `notes`, `lockmessage`. The client exposes `asset_tag` (sent as a
  one-element array) and `notes`. The earlier undocumented
  `department`/`room` were removed.
- Sources: official mirror `docs/03-devices-update.md`; earlier: karpadiem
  gist (sent `asset_tag` as a bare string; unverified which form the live API
  prefers), snipe-it.
- Confidence: High.

### `POST /devices` — `operation: "lock_device"`

- Body: `devices` (UDID list), optional `pincode` (6 digits, macOS only;
  ignored on iOS, last PIN reused when omitted), optional `lockmessage`.
  Screen lock only; Lost Mode is a separate `/lostmode` endpoint (not
  implemented).
- Sources: mirror `docs/09-devices-lock.md`; PS-Mosyle `Lock-MosyleDevice`.
  Confidence: High.

### `POST /devices` — `restart_devices` / `shutdown_devices` / `wipe_devices` / `change_to_limbo`

- Body: `devices` (UDID list) and/or `groups` (device group ids).
  `change_to_limbo` unassigns devices from their users.
- Sources: mirror `docs/04`–`06`, `08`; earlier PS-Mosyle, MOSBasic,
  terraform-provider-mosyle. Confidence: High.

### `POST /devices` — `operation: "assign_device_user"`

- Body: `assign: [{"iduser": ..., "serialnumber": ...}]`. `iduser` is the
  internal Mosyle id from `list_users`, not the admin-set `user_id`.
- Sources: mirror `docs/07-devices-assign.md`, `docs/19-users-list.md`;
  terraform-provider-mosyle `resource_assignment.go`. Confidence: High.

### `POST /users` — `operation: "list_users"`

- Optional `options: {"idusers": [<int>]}` filters to users (official mirror
  `docs/19-users-list.md`; the older `id` option is no longer sent).
- Sources: official mirror; karpadiem gist, terraform-provider-mosyle.
  Confidence: High.

### `POST /users` — `operation: "create_user"`

- Body: `user_id` (admin-set identifier), `type` (official docs allow only
  `ENDUSER`; the client always sends it), `name`, optional `email`.
- Sources: mirror `docs/20-users-create.md`; terraform-provider-mosyle
  `resource_user.go` (listed GROUP_ADMIN/ADMIN, contradicted by the mirror).
  Confidence: High.

### `POST /devicegroups` — `operation: "list_devicegroup"`

- Options: `os` (**required**; else `MISSING_DATA "Missing key: os"`), `page`.
  Rows: `id`, `name`, `device_numbers` (official mirror
  `docs/27-device-groups-list.md`). Confidence: High.

### `POST /usergroups` — `operation: "list_usergroup"`

- Rows under `usergroups`, id key `idusergroup`. Sources: mirror
  `docs/22-user-groups-list.md`; terraform-provider-mosyle. Confidence: High.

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
- Per-entry: top-level `status: "OK"` but `response[i].status` is a failure
  code (`MISSING_DATA`, `DEVICES_NOTFOUND`, `USERID_EXISTS`, ... — the full
  list from the official docs is `_FAILED_STATUSES` in `client.py`). Success
  codes vary (`COMMAND_SENT`, `COMMAND_SENDED`, `DEVICE_UPDATED`), so the
  client matches known failures. List operations treat `*_NOTFOUND` as empty.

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

- Full writable-field set for `update_device` beyond the officially
  documented ones.
- Any apps/profiles/command endpoints (one AI-generated repo claims
  `GET /devices|/apps|/profiles` — contradicts the POST-only contract;
  excluded).
- Webhook/event surface: none found. The Mosyle Logs Stream API
  (`businessapilogs.mosyle.com/v1`, endpoint `/logsstream`, admin-config
  required) is a pull-based log stream, not a webhook.

## Operations documented officially but not implemented

All confirmed by the mirror (2026-12-10 capture); none contradict the client,
they are simply not exposed as tools yet:

- `/users` `list_users` extra filters: `types`, `identifiers`,
  `idusergroups`, `names`, `name_like`, `emails` (the client sends only
  `idusers`).
- `/users` `update_user`; `/usergroups` create/update/add/remove users;
  `/devicegroups` `get_info`, add/remove device.
- `/adminlogs` — action logs list; body has **no `operation` key**: top-level
  `page` (string) + `filter_options` (`start_date`, `end_date`, `idusers`);
  response rows under `logs`.
- `/logsstream` on `businessapilogs.mosyle.com/v1` — required `LogType`
  array (zero_trust, action_logs, compliance, av, dns); separate admin
  integration config.
- Custom device variables/attributes (articles 12–18), lost mode (10),
  activation lock (11), Cisco ISE (31–32).

## Sources

- github.com/StableEnough/mosyle-business-api-docs (unofficial Markdown
  mirror of the admin-UI docs, captured 2026-12-10; primary source)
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
