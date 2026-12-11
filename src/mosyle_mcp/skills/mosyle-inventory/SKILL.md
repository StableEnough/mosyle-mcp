---
name: mosyle-inventory
description: Query Mosyle for devices, users, groups, custom attributes and admin logs efficiently. Use when answering inventory or audit questions with the mosyle MCP server.
---

# Mosyle inventory and audit

- **`os` is required** for device and device-group queries. For a fleet-wide
  answer, query each of `mac`, `ios`, `tvos`, `visionos` that applies.
- **One device:** `get_device` by serial or UDID. **Many:** `list_all_devices`
  with `specific_columns` (for example `serial_number`, `device_name`,
  `osversion`, `date_last_beat`). Full rows carry about 75 fields each, so
  trim columns before pulling a large fleet; it fails past `max_results`.
- **Directory:** `list_users` filters server-side (`types`, `emails`,
  `name_like`, `idusergroups`, `assigned_devices`); `count_users`, `count_users_by_type` and `list_user_ids` answer
  "how many" without fetching rows; `list_user_groups` and
  `list_device_groups` give ids. `get_device_group_info` returns a group's
  member UDIDs.
- **Custom data:** `list_custom_device_attributes` (per OS) and
  `list_custom_variables`.
- **Audit:** `list_action_logs` returns one page at a time with optional
  `start_date` / `end_date` (unix seconds) and `idusers`; `logs_stream` needs the
  separate `MOSYLE_LOGS_ACCESS_TOKEN` and errors clearly without it.
- Timestamps in results are ISO 8601; Mosyle's raw epoch strings are converted.
- Unknown fields are kept on rows, so report fields you did not expect instead
  of dropping them.
- All of this is read-only. Hand any change to the `mosyle-device-ops` skill.
