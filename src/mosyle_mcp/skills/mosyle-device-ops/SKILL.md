---
name: mosyle-device-ops
description: Safely run state-changing Mosyle device actions (lock, restart, shutdown, wipe, limbo, Lost Mode, Activation Lock, group membership). Use before calling any write tool of the mosyle MCP server.
---

# Mosyle device operations

1. **Resolve targets first.** Read before you write: `list_devices` / `get_device`
   (needs `os`: mac, ios, tvos, visionos) for UDIDs, `list_device_groups` for
   group ids. Never guess a UDID or serial number.
2. **Show the user the exact target list** (names, serials, count) and the
   action before any write. Prefer UDIDs over whole groups for anything
   destructive; a group id can expand to many devices.
3. **Pick the right tool.**
   - `lock_device` is a screen lock only. For a lost device use `lost_mode`
     (`enable` needs a `message`; `play_sound`, `request_location`, `disable`).
   - `restart_devices`, `shutdown_devices`: reversible except that a shut-down
     device cannot be woken remotely.
   - `change_to_limbo` unassigns devices from their users.
   - `wipe_devices` erases the device and cannot be undone.
   - `set_activation_lock` ties a device to the MDM account; enabling can lock
     the owner out.
4. **Gated tools need user approval.** The client may show the user a prompt
   itself (elicitation); if it does not, pass `confirm=true`. Gated tools:
   `lock_device`, `restart_devices`, `shutdown_devices`, `wipe_devices`,
   `change_to_limbo`, `delete_custom_device_attribute`, `delete_custom_variable`,
   `lost_mode` with `action=enable`, and `set_activation_lock` with `enable=true`. Pass `confirm` only after the user has
   approved the exact target list in this conversation. A refusal without
   `confirm` is the gate working, not an error to route around.
5. **Check the result.** Mosyle reports per-device failures (`DEVICES_NOTFOUND`,
   `MISSING_DATA`) as tool errors; relay the message, do not retry blindly.
6. **Never print tokens or Activation Lock bypass codes**, and do not try to
   obtain them.
