# Mosyle Business API — Notes

Source: Mosyle's official API docs, which live only in the Business admin UI.
The Markdown mirror at github.com/StableEnough/mosyle-business-api-docs
(captured 2026-12-10, 33 articles) is the reference for everything here;
`NN-*.md` below names the mirror article.

Anything the official docs do not cover is listed under
[Not in the official docs](#not-in-the-official-docs) and handled defensively.

## Protocol

- Base URL `https://businessapi.mosyle.com/v1`; every operation is a POST with
  a JSON body (`01-first-steps.md`, all endpoint articles).
- Auth: the API token (JWT) goes in the `accesstoken` HTTP header.
  `POST /login` with `{"email", "password"}` plus that header returns a
  24-hour session token in the **`Authorization` response header**
  (`Bearer ...`); the body is `{"UserID", "email"}`. Every other endpoint
  requires that bearer. HTTP Basic auth is deprecated (`01-first-steps.md`).

## Operations implemented

### `POST /devices` — `operation: "list"`

- Options: `os` (required; `ios`|`mac`|`tvos`|`visionos`), `serial_numbers`,
  `deviceudids`, `tags`, `models`, `osversions`, `page` (1-based, default 1),
  `page_size` (default 50), `enrolldate_start`/`_end`,
  `updatedate_start`/`_end`, `supervised`, `only_deviceudid`,
  `specific_columns` (`02-devices-list.md`). The tools expose
  `specific_columns`; full rows carry ~75 attributes, so `list_all_devices`
  also caps results.
- Pagination: the response carries `rows`, `page`, `page_size` but no total.
  The client walks pages until an empty page and stops on a repeated page;
  the same walk serves `list_users`, `list_devicegroup` and `list_usergroup`
  (50 rows per page by default, so a single request truncates larger
  tenants).

### `POST /devices` — `operation: "update_device"`

- Body: `serialnumber` + writable fields top-level: `asset_tag`
  (array[string]), `tags` (array[string]), `device_name`, `notes`,
  `lockmessage` (`03-devices-update.md`). The client exposes `asset_tag`
  (sent as a one-element array) and `notes`.

### `POST /devices` — `operation: "lock_device"`

- Body: `devices` (UDID list), optional `pincode` (6 digits, macOS only;
  ignored on iOS, last PIN reused when omitted), optional `lockmessage`
  (`09-devices-lock.md`). Screen lock only; Lost Mode is a separate
  `/lostmode` endpoint (`10-devices-lost-mode-ios.md`, not implemented).

### `POST /devices` — `restart_devices` / `shutdown_devices` / `wipe_devices` / `change_to_limbo`

- Body: `devices` (UDID list) and/or `groups` (device group ids).
  `change_to_limbo` unassigns devices from their users (`04`–`06`, `08`).

### `POST /devices` — `operation: "assign_device_user"`

- Body: `assign: [{"iduser": ..., "serialnumber": ...}]`. `iduser` is the
  internal Mosyle id from `list_users`, not the admin-set `user_id`
  (`07-devices-assign.md`, `19-users-list.md`).

### `POST /users` — `operation: "list_users"`

- Optional `options: {"idusers": [<int>]}` filter (`19-users-list.md`).

### `POST /users` — `operation: "create_user"`

- Body: `user_id` (admin-set identifier), `type` (only `ENDUSER` is allowed;
  the client always sends it), `name`, optional `email`
  (`20-users-create.md`).

### `POST /devicegroups` — `operation: "list_devicegroup"`

- Options: `os` (**required**; else `MISSING_DATA "Missing key: os"`), `page`.
  Rows: `id`, `name`, `device_numbers` (`27-device-groups-list.md`).

### `POST /usergroups` — `operation: "list_usergroup"`

- Rows under `usergroups`, id key `idusergroup` (`22-user-groups-list.md`).

## Response envelopes

- Success: `{"status": "OK", "response": [ {...} ]}` — an **array** wrapper;
  list rows sit under e.g. `response[0].devices` with `rows`, `page`,
  `page_size` metadata (`02-devices-list.md`).
- App-level failure: HTTP 200 with `status: "ERROR"` and `response[0].info`
  (`09-devices-lock.md`).
- Per-entry failure: top-level `status: "OK"` but `response[i].status` is a
  failure code (`MISSING_DATA`, `DEVICES_NOTFOUND`, `USERID_EXISTS`, ...; the
  full list is `_FAILED_STATUSES` in `client.py`). Success codes vary
  (`COMMAND_SENT`, `COMMAND_SENDED`, `DEVICE_UPDATED`), so the client matches
  known failures. List operations treat `*_NOTFOUND` as empty.

## Device row fields

From the `02-devices-list.md` example and `specific_columns` list:

- `date_*` fields are unix epoch seconds **as strings** (`"1694210840"`).
- Booleans arrive as `"1"`/`"0"` strings (`is_supervised`, `is_deleted`).
- `battery` and disk sizes are decimal strings (`"0.81"`).
- `tags` and `asset_tag` can be `null`.
- Some keys are capitalized (`HostName`, `LocalHostName`, `BuildVersion`).

The `Device` model declares a documented subset and preserves everything else
via pydantic `extra="allow"`.

## Not in the official docs

Handled defensively; do not build features on these:

- HTTP error bodies (401/404/405) are undocumented. The client maps by status
  code and shows an `error` or `message` key when one is present.
- `Device` also accepts lowercase `hostname`/`localhostname`/`buildversion`,
  and ids/`UserID` sent as ints; `DeviceGroup` reads `device_numbers` into
  `device_count` and declares an undocumented `os`; `UserGroup` reads
  `idusergroup` into `id`. All cost nothing if never seen.
- `asset_tag` on `update_device` is documented as an array; whether the live
  API also accepts a bare string is unverified.
- Untested candidates, no tools yet: `/devices` operations `clear_commands`,
  `clear_pending_commands` and `clear_failed_commands`. They appear only in the
  Mosyle Manager (Schools) client (`mosyle` 0.0.7 on PyPI), not in the Business
  mirror. Whether Business accepts them is unknown; test against a live tenant
  before adding tools.

## Summary modes of the list operations

`return_count`, `return_only_ids` and `group_by_types` change the response
shape, so they are separate tools (`count_users`, `list_user_ids`,
`count_users_by_type`, `count_user_groups`, `list_user_group_ids`) rather than
flags on `list_users` / `list_user_groups`. Shapes follow mirror articles 19
(users list) and 22 (user groups list).

## Added from the official mirror (not yet seen against a live tenant)

- `/users` `list_users` filters `types`, `identifiers`, `idusergroups`,
  `names`, `name_like`, `emails`, `assigned_devices`; `update_user`
  (`iduser` + optional `name`, `identifier`, `email`, `managedappleid`, `type`).
- `/usergroups` `create_usergroup`, `update_usergroup`, `insert_users`,
  `remove_users` (`admins`/`endusers` int arrays, at least one required).
- `/devicegroups` `get_info` (response is a dict: `devicegroup.{name,udids}`)
  and `update_devices` (top-level `iddevicegroup`, `add`, `remove`).
- `/lostmode` operations `enable`, `disable`, `play_sound`, `request_location`
  (`10-devices-lost-mode-ios.md`); `message` is required.
- `/devices` `enable_activationlock` / `disable_activationlock` (`11`).
- `/devices` custom attribute operations `list_custom_device_attributes`
  (rows under `info`, PascalCase keys), `create_`, `assign_`, `update_`,
  `remove_custom_device_attributes`, `delete_custom_device_attribute`
  (`12`–`18`).
- `/variables` `list`, `save`, `delete`.
- `/adminlogs`: no `operation` key; `page` (string) + `filter_options`
  (`start_date`, `end_date`, `idusers`); rows under `logs`
  (`30-action-logs-list.md`).
- `/logsstream` on `businessapilogs.mosyle.com/v1` with its own token
  (`MOSYLE_LOGS_ACCESS_TOKEN`): body `LogType` array + `page`; response
  returned raw (`33-mosyle-logs-stream.md`).
- `/ciscoise` (`action` add/remove, `wifimac`, `serialnumber`, `model`) and
  `/getciscoise` (`paging`); the docs give no response shape, so it is
  returned raw (`31`–`32`).
