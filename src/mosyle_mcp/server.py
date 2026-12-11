"""FastMCP server exposing the Mosyle Business API as typed tools.

Configuration comes from environment variables (see :mod:`mosyle_mcp.settings`):
``MOSYLE_ACCESS_TOKEN`` is required; ``MOSYLE_EMAIL``/``MOSYLE_PASSWORD``
enable the session login Mosyle's docs require for operations;
``MOSYLE_BASE_URL`` and ``MOSYLE_TIMEOUT`` are optional.

Run with::

    uv run mosyle-mcp            # stdio transport (default)
"""

from __future__ import annotations

import functools
import hashlib
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal, TypedDict

from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.skills.provider import SkillsDirectoryProvider
from mcp.types import (
    ClientCapabilities,
    ElicitationCapability,
    ElicitRequest,
    ElicitRequestFormParams,
    InputRequiredResult,
)
from pydantic import Field

from .client import DEFAULT_BASE_URL, LOGS_BASE_URL, VERSION, MosyleClient
from .errors import MosyleAuthError, MosyleError
from .models import (
    ActionLog,
    CustomAttribute,
    Device,
    DeviceGroup,
    DeviceGroupInfo,
    OperationResult,
    OSFamily,
    ServerStatus,
    User,
    UserGroup,
)
from .settings import Settings

_INSTRUCTIONS = """\
Mosyle Business API tools for Apple device management (macOS, iOS, iPadOS, tvOS, visionOS).

Authentication is configured via environment variables before the server starts:
MOSYLE_ACCESS_TOKEN (required), MOSYLE_EMAIL and MOSYLE_PASSWORD for the session
login Mosyle requires on operations, MOSYLE_BASE_URL, MOSYLE_TIMEOUT.

Typical flow:
- list_devices / list_all_devices to inventory devices (os is required by Mosyle)
- list_users / list_device_groups / list_user_groups for directory data; device group
  ids feed the groups argument of the device commands
- update_device for day-to-day edits (lock_device is a screen lock, not Lost Mode)
- lock_device, restart_devices, shutdown_devices, wipe_devices, change_to_limbo,
  delete_custom_*, enabling Lost Mode and enabling Activation Lock need user approval:
  the client is asked (elicitation) or, if it cannot prompt, confirm=true is required
- lost_mode, user/user-group/device-group edits, custom attributes and variables, action
  logs, logs_stream (needs MOSYLE_LOGS_ACCESS_TOKEN) and Cisco ISE round out the API

All tool results are typed Pydantic models. API errors surface as tool errors
with Mosyle's own message.
"""

_OS = Annotated[
    OSFamily, Field(description="OS family (required by Mosyle): mac, ios, tvos, visionos")
]
_COLUMNS = Annotated[
    list[str] | None,
    Field(
        description="Return only these device attributes, e.g. serial_number, device_name, "
        "osversion, date_last_beat; omit for all (~75 per device, large)",
        max_length=100,
    ),
]


class Assignment(TypedDict):
    iduser: Annotated[
        str, Field(description="Internal Mosyle user id from list_users", min_length=1)
    ]
    serialnumber: Annotated[str, Field(description="Device serial number", min_length=1)]


def _wrap_client_errors[**P, R](func: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
    """Turn MosyleError into a ToolError so MCP clients see a clean message.

    FastMCP already converts unexpected exceptions into tool errors, but
    MosyleError messages are written for operators; wrapping keeps them
    first-class and prevents tracebacks from leaking internals.
    """

    @functools.wraps(func)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return await func(*args, **kwargs)
        except MosyleError as exc:
            raise ToolError(str(exc)) from None

    return wrapper


_audit_log = logging.getLogger("mosyle_mcp.audit")


def _audit(tool: str, mode: str, approved: bool, args: dict[str, Any]) -> None:
    """Log an approval decision: tool, how it was decided, and target counts only (no ids)."""
    sizes = {k: len(v) for k, v in args.items() if isinstance(v, list)}
    _audit_log.warning(
        "approval tool=%s mode=%s outcome=%s targets=%s",
        tool,
        mode,
        "approved" if approved else "denied",
        sizes,
    )


_APPROVAL_KEY = "approve"
_DENIED = "Cancelled: the user did not approve this action."


def _targets(udids: list[str] | None, groups: list[str] | None) -> str:
    return f"{len(udids or [])} device(s) and {len(groups or [])} group(s)"


async def _authorize(
    ctx: Context, tool: str, confirm: bool, prompt: str, refusal: str, args: dict[str, Any]
) -> InputRequiredResult | None:
    """Gate a destructive call. None means approved; otherwise return the result to the client.

    When the client supports elicitation the user's answer is final, so a model
    cannot self-approve by passing confirm=true: on the handshake protocol the
    server asks inline; on 2026-07-28 it returns an InputRequiredResult, and the
    client retries the same call with the answer (bound to `args` via request
    state). Other clients fall back to confirm=true.
    """
    elicits = ctx.request_context is not None and ctx.session.check_client_capability(
        ClientCapabilities(elicitation=ElicitationCapability())
    )
    if not elicits:
        _audit(tool, "confirm_flag", confirm, args)
        if not confirm:
            raise ToolError(refusal)
        return None
    if not ctx._is_modern_protocol():
        result = await ctx.elicit(prompt, response_type=bool)
        approved = result.action == "accept" and bool(result.data)
        _audit(tool, "elicitation", approved, args)
        if not approved:
            raise ToolError(_DENIED)
        return None
    binding = hashlib.sha256(json.dumps([prompt, args], sort_keys=True).encode()).hexdigest()
    answer = (ctx.input_responses or {}).get(_APPROVAL_KEY)
    if answer is None:
        return InputRequiredResult(
            input_requests={
                _APPROVAL_KEY: ElicitRequest(
                    params=ElicitRequestFormParams(
                        message=prompt,
                        requested_schema={
                            "type": "object",
                            "properties": {"approve": {"type": "boolean", "title": "Approve"}},
                            "required": ["approve"],
                        },
                    )
                )
            },
            request_state=binding,
        )
    content = getattr(answer, "content", None) or {}
    approved = (
        getattr(answer, "action", None) == "accept"
        and content.get("approve") is True
        and ctx.request_state == binding
    )
    _audit(tool, "elicitation", approved, args)
    if not approved:
        raise ToolError(_DENIED)
    return None


def create_server(
    settings: Settings | None = None,
    *,
    client: MosyleClient | None = None,
    logs_client: MosyleClient | None = None,
) -> FastMCP:
    """Build the FastMCP server bound to one Mosyle tenant.

    ``client`` overrides the tenant client (used by tests with a mock
    transport); production code passes only ``settings``. The client is
    closed when the server's lifespan ends.
    """
    resolved = settings or Settings.from_env()
    mosyle = client or MosyleClient(
        resolved.access_token,
        email=resolved.email,
        password=resolved.password,
        base_url=resolved.base_url,
        timeout=resolved.timeout,
    )
    # The Logs API is a separate host with its own token.
    logs = logs_client or (
        MosyleClient(resolved.logs_access_token, base_url=LOGS_BASE_URL, timeout=resolved.timeout)
        if resolved.logs_access_token
        else None
    )

    @asynccontextmanager
    async def close_client(_server: FastMCP) -> AsyncIterator[dict[str, Any]]:
        try:
            yield {}
        finally:
            await mosyle.aclose()
            if logs is not None:
                await logs.aclose()

    mcp = FastMCP(
        name="mosyle",
        version=VERSION,
        instructions=_INSTRUCTIONS,
        # Unexpected exceptions (transport libraries) can echo request data; ToolError still shows.
        mask_error_details=True,
        lifespan=close_client,
    )
    # Agent Skills (agentskills.io) served over the MCP skills extension.
    mcp.add_provider(SkillsDirectoryProvider(Path(__file__).parent / "skills"))
    # ------------------------------------------------------------- devices

    @mcp.tool(
        name="list_devices",
        annotations={"title": "List devices", "readOnlyHint": True, "openWorldHint": True},
    )
    @_wrap_client_errors
    async def list_devices(
        os: _OS,
        serial_numbers: Annotated[
            list[str] | None, Field(description="Filter by serial numbers", max_length=1000)
        ] = None,
        deviceudids: Annotated[
            list[str] | None, Field(description="Filter by device UDIDs", max_length=1000)
        ] = None,
        tags: Annotated[
            list[str] | None, Field(description="Filter by tags", max_length=1000)
        ] = None,
        models: Annotated[
            list[str] | None,
            Field(description="Filter by model identifiers, e.g. iPad12,1", max_length=1000),
        ] = None,
        osversions: Annotated[
            list[str] | None, Field(description="Filter by OS versions", max_length=1000)
        ] = None,
        page: Annotated[int | None, Field(description="Page number, 1-based", ge=1)] = None,
        page_size: Annotated[
            int | None, Field(description="Devices per page (Mosyle default 50)", ge=1, le=2000)
        ] = None,
        specific_columns: _COLUMNS = None,
    ) -> list[Device]:
        """List managed Apple devices with optional filters.

        Returns one page of devices. Each device carries its well-known
        fields (serial, name, OS, model, user, tags, IPs, MACs, check-in
        times) plus every extra field Mosyle returned. Use specific_columns
        to keep large pages small.
        """
        return await mosyle.list_devices(
            os=os,
            serial_numbers=serial_numbers,
            deviceudids=deviceudids,
            tags=tags,
            models=models,
            osversions=osversions,
            page=page,
            page_size=page_size,
            specific_columns=specific_columns,
        )

    @mcp.tool(
        name="list_all_devices",
        annotations={
            "title": "List all devices (paged)",
            "readOnlyHint": True,
            "openWorldHint": True,
        },
    )
    @_wrap_client_errors
    async def list_all_devices(
        os: _OS,
        page_size: Annotated[
            int, Field(description="Devices per request page", ge=1, le=2000)
        ] = 500,
        specific_columns: _COLUMNS = None,
        max_results: Annotated[
            int,
            Field(description="Fail instead of returning more devices than this", ge=1),
        ] = 1000,
    ) -> list[Device]:
        """Page through the full device inventory of an OS family.

        Mosyle reports no total count, so this walks pages until an empty
        page. Full rows are large: pass specific_columns for fleet-wide
        questions. Errors out past max_results so a huge fleet cannot flood
        the conversation.
        """
        devices = await mosyle.list_all_devices(
            os=os, page_size=page_size, specific_columns=specific_columns, limit=max_results
        )
        if len(devices) > max_results:
            raise ToolError(
                f"More than {max_results} devices; narrow with list_devices filters, "
                "pass specific_columns, or raise max_results."
            )
        return devices

    @mcp.tool(
        name="get_device",
        annotations={
            "title": "Get device by serial or UDID",
            "readOnlyHint": True,
            "openWorldHint": True,
        },
    )
    @_wrap_client_errors
    async def get_device(
        identifier: Annotated[str, Field(description="Device serial number or UDID")],
        os: _OS,
    ) -> Device | None:
        """Fetch a single device by serial number or UDID.

        Returns None when no device matches, and also when the API ignores
        the filter and returns a device whose serial/UDID differs from the
        requested identifier (the returned row is verified before use).
        """
        devices = await mosyle.list_devices(os=os, serial_numbers=[identifier])
        if not devices or identifier not in (
            devices[0].serial_number or "",
            devices[0].deviceudid or "",
        ):
            devices = await mosyle.list_devices(os=os, deviceudids=[identifier])
        if devices and identifier not in (
            devices[0].serial_number or "",
            devices[0].deviceudid or "",
        ):
            return None
        return devices[0] if devices else None

    @mcp.tool(
        name="update_device",
        annotations={"title": "Update device", "destructiveHint": True, "idempotentHint": True},
    )
    @_wrap_client_errors
    async def update_device(
        serial_number: Annotated[str, Field(description="Device serial number")],
        asset_tag: Annotated[str | None, Field(description="New asset tag")] = None,
        notes: Annotated[str | None, Field(description="New notes")] = None,
    ) -> OperationResult:
        """Update a device's asset tag and/or notes."""
        if asset_tag is None and notes is None:
            raise ToolError("Provide at least one field to update")
        return await mosyle.update_device(serial_number, asset_tag=asset_tag, notes=notes)

    @mcp.tool(
        name="lock_device",
        annotations={"title": "Lock device", "destructiveHint": False, "idempotentHint": True},
    )
    @_wrap_client_errors
    async def lock_device(
        ctx: Context,
        deviceudids: Annotated[
            list[str], Field(description="Device UDIDs to lock", min_length=1, max_length=1000)
        ],
        pin_code: Annotated[
            str | None,
            Field(
                description="6-digit passcode, macOS only (ignored on iOS; Mosyle reuses "
                "the last PIN when omitted)",
                pattern=r"^[0-9]{6}$",
            ),
        ] = None,
        message: Annotated[
            str | None, Field(description="Message shown on the locked device")
        ] = None,
        confirm: Annotated[
            bool, Field(description="Must be true to proceed when the client cannot prompt")
        ] = False,
    ) -> OperationResult | InputRequiredResult:
        """Lock the screen of one or more devices (not Lost Mode). Requires user approval."""
        if pending := await _authorize(
            ctx,
            "lock_device",
            confirm,
            f"Lock {len(deviceudids)} device(s)?",
            "Refusing to lock devices: pass confirm=true to proceed.",
            {"deviceudids": deviceudids},
        ):
            return pending
        return await mosyle.lock_device(deviceudids, pin_code, message)

    @mcp.tool(
        name="restart_devices",
        annotations={"title": "Restart devices", "destructiveHint": True, "idempotentHint": False},
    )
    @_wrap_client_errors
    async def restart_devices(
        ctx: Context,
        deviceudids: Annotated[
            list[str] | None,
            Field(description="Device UDIDs to restart", max_length=1000),
        ] = None,
        groups: Annotated[
            list[str] | None, Field(description="Device group IDs to restart", max_length=1000)
        ] = None,
        confirm: Annotated[
            bool, Field(description="Must be true to proceed when the client cannot prompt")
        ] = False,
    ) -> OperationResult | InputRequiredResult:
        """Restart one or more managed devices, by UDID and/or device group. Requires approval."""
        if pending := await _authorize(
            ctx,
            "restart_devices",
            confirm,
            f"Restart {_targets(deviceudids, groups)}?",
            "Refusing to restart devices: pass confirm=true to proceed.",
            {"deviceudids": deviceudids, "groups": groups},
        ):
            return pending
        return await mosyle.restart_devices(deviceudids, groups)

    @mcp.tool(
        name="shutdown_devices",
        annotations={
            "title": "Shut down devices",
            "destructiveHint": True,
            "idempotentHint": False,
        },
    )
    @_wrap_client_errors
    async def shutdown_devices(
        ctx: Context,
        deviceudids: Annotated[
            list[str] | None,
            Field(description="Device UDIDs to shut down", max_length=1000),
        ] = None,
        groups: Annotated[
            list[str] | None, Field(description="Device group IDs to shut down", max_length=1000)
        ] = None,
        confirm: Annotated[
            bool, Field(description="Must be true to proceed when the client cannot prompt")
        ] = False,
    ) -> OperationResult | InputRequiredResult:
        """Shut down one or more managed devices, by UDID and/or device group. Requires approval."""
        if pending := await _authorize(
            ctx,
            "shutdown_devices",
            confirm,
            f"Shut down {_targets(deviceudids, groups)}?",
            "Refusing to shut down devices: pass confirm=true to proceed.",
            {"deviceudids": deviceudids, "groups": groups},
        ):
            return pending
        return await mosyle.shutdown_devices(deviceudids, groups)

    @mcp.tool(
        name="wipe_devices",
        annotations={
            "title": "Wipe devices (DESTRUCTIVE)",
            "destructiveHint": True,
            "idempotentHint": False,
        },
    )
    @_wrap_client_errors
    async def wipe_devices(
        ctx: Context,
        deviceudids: Annotated[
            list[str] | None,
            Field(description="Device UDIDs to wipe", max_length=1000),
        ] = None,
        groups: Annotated[
            list[str] | None, Field(description="Device group IDs to wipe", max_length=1000)
        ] = None,
        confirm: Annotated[
            bool, Field(description="Must be true to proceed; wiping erases devices")
        ] = False,
    ) -> OperationResult | InputRequiredResult:
        """Wipe (factory reset) one or more devices, by UDID and/or device group.

        DESTRUCTIVE and irreversible. Requires confirm=true.
        """
        if pending := await _authorize(
            ctx,
            "wipe_devices",
            confirm,
            f"Wipe (factory reset) {_targets(deviceudids, groups)}? This cannot be undone.",
            "Refusing to wipe devices: pass confirm=true to acknowledge this "
            "erases the listed devices.",
            {"deviceudids": deviceudids, "groups": groups},
        ):
            return pending
        return await mosyle.wipe_devices(deviceudids, groups)

    @mcp.tool(
        name="change_to_limbo",
        annotations={
            "title": "Move devices to limbo",
            "destructiveHint": True,
            "idempotentHint": True,
        },
    )
    @_wrap_client_errors
    async def change_to_limbo(
        ctx: Context,
        deviceudids: Annotated[
            list[str] | None,
            Field(description="Device UDIDs to move to limbo", max_length=1000),
        ] = None,
        groups: Annotated[
            list[str] | None,
            Field(description="Device group IDs to move to limbo", max_length=1000),
        ] = None,
        confirm: Annotated[bool, Field(description="Must be true to proceed")] = False,
    ) -> OperationResult | InputRequiredResult:
        """Unassign devices from their users (Mosyle's "limbo" state),
        by UDID and/or device group.

        Requires confirm=true.
        """
        if pending := await _authorize(
            ctx,
            "change_to_limbo",
            confirm,
            f"Move {_targets(deviceudids, groups)} to limbo (unassign from their users)?",
            "Refusing to change devices to limbo: pass confirm=true to proceed.",
            {"deviceudids": deviceudids, "groups": groups},
        ):
            return pending
        return await mosyle.change_to_limbo(deviceudids, groups)

    @mcp.tool(
        name="assign_device_user",
        annotations={
            "title": "Assign user to device",
            "destructiveHint": True,
            "idempotentHint": True,
        },
    )
    @_wrap_client_errors
    async def assign_device_user(
        assignments: Annotated[
            list[Assignment],
            Field(
                description="Pairs of internal user id (iduser from list_users, not the "
                "user identifier) and device serial number",
                min_length=1,
                max_length=1000,
            ),
        ],
    ) -> OperationResult:
        """Assign users to devices (user-based enrollment pairing)."""
        return await mosyle.assign_device_user(
            [{"iduser": a["iduser"], "serialnumber": a["serialnumber"]} for a in assignments]
        )

    # --------------------------------------------------------------- users

    @mcp.tool(
        name="list_users",
        annotations={"title": "List users", "readOnlyHint": True, "openWorldHint": True},
    )
    @_wrap_client_errors
    async def list_users(
        iduser: Annotated[
            int | None, Field(description="Filter to one internal Mosyle user id")
        ] = None,
        types: Annotated[list[str] | None, Field(description="Filter by user types")] = None,
        identifiers: Annotated[list[str] | None, Field(description="Filter by identifiers")] = None,
        idusergroups: Annotated[
            list[int] | None, Field(description="Filter by user group ids")
        ] = None,
        names: Annotated[list[str] | None, Field(description="Filter by exact names")] = None,
        name_like: Annotated[str | None, Field(description="Filter by name substring")] = None,
        emails: Annotated[list[str] | None, Field(description="Filter by emails")] = None,
        assigned_devices: Annotated[
            bool, Field(description="Include each user's assigned devices")
        ] = False,
    ) -> list[User]:
        """List Mosyle users (directory accounts and admins), every page, optionally filtered."""
        return await mosyle.list_users(
            iduser=iduser,
            types=types,
            identifiers=identifiers,
            idusergroups=idusergroups,
            names=names,
            name_like=name_like,
            emails=emails,
            assigned_devices=assigned_devices,
        )

    @mcp.tool(
        name="count_users",
        annotations={"title": "Count users", "readOnlyHint": True, "openWorldHint": True},
    )
    @_wrap_client_errors
    async def count_users(
        types: Annotated[list[str] | None, Field(description="Filter by user types")] = None,
        idusergroups: Annotated[
            list[int] | None, Field(description="Filter by user group ids")
        ] = None,
        name_like: Annotated[str | None, Field(description="Filter by name substring")] = None,
    ) -> dict[str, int]:
        """Count users matching the filters without fetching them."""
        return {
            "count": await mosyle.count_users(
                types=types, idusergroups=idusergroups, name_like=name_like
            )
        }

    @mcp.tool(
        name="count_users_by_type",
        annotations={"title": "Count users by type", "readOnlyHint": True, "openWorldHint": True},
    )
    @_wrap_client_errors
    async def count_users_by_type() -> dict[str, int]:
        """Number of users per type (ADMIN, GROUP_ADMIN, ENDUSER)."""
        return await mosyle.count_users_by_type()

    @mcp.tool(
        name="list_user_ids",
        annotations={"title": "List user ids", "readOnlyHint": True, "openWorldHint": True},
    )
    @_wrap_client_errors
    async def list_user_ids() -> dict[str, list[int]]:
        """Internal ids of every user; cheaper than list_users when only ids are needed."""
        return {"ids": await mosyle.list_user_ids()}

    @mcp.tool(
        name="count_user_groups",
        annotations={"title": "Count user groups", "readOnlyHint": True, "openWorldHint": True},
    )
    @_wrap_client_errors
    async def count_user_groups() -> dict[str, int]:
        """Number of user groups."""
        return {"count": await mosyle.count_user_groups()}

    @mcp.tool(
        name="list_user_group_ids",
        annotations={"title": "List user group ids", "readOnlyHint": True, "openWorldHint": True},
    )
    @_wrap_client_errors
    async def list_user_group_ids() -> dict[str, list[int]]:
        """Ids of every user group; cheaper than list_user_groups when only ids are needed."""
        return {"ids": await mosyle.list_user_group_ids()}

    @mcp.tool(
        name="create_user",
        annotations={"title": "Create user", "destructiveHint": False, "idempotentHint": False},
    )
    @_wrap_client_errors
    async def create_user(
        user_id: Annotated[str, Field(description="User identifier set by the admin")],
        name: Annotated[str, Field(description="User's full name")],
        email: Annotated[str | None, Field(description="User email")] = None,
    ) -> OperationResult:
        """Create a Mosyle end user (the API only creates ENDUSER accounts)."""
        return await mosyle.create_user(user_id=user_id, name=name, email=email)

    # -------------------------------------------------------------- groups

    @mcp.tool(
        name="list_device_groups",
        annotations={"title": "List device groups", "readOnlyHint": True, "openWorldHint": True},
    )
    @_wrap_client_errors
    async def list_device_groups(os: _OS) -> list[DeviceGroup]:
        """List all device groups of an OS family; their ids target device commands."""
        return await mosyle.list_device_groups(os=os)

    @mcp.tool(
        name="list_user_groups",
        annotations={"title": "List user groups", "readOnlyHint": True, "openWorldHint": True},
    )
    @_wrap_client_errors
    async def list_user_groups() -> list[UserGroup]:
        """List all user groups."""
        return await mosyle.list_user_groups()

    @mcp.tool(
        name="update_user",
        annotations={"title": "Update user", "destructiveHint": False, "idempotentHint": True},
    )
    @_wrap_client_errors
    async def update_user(
        iduser: Annotated[str, Field(description="Internal user id from list_users")],
        name: Annotated[str | None, Field(description="New full name")] = None,
        identifier: Annotated[str | None, Field(description="New user identifier")] = None,
        email: Annotated[str | None, Field(description="New email")] = None,
        managedappleid: Annotated[str | None, Field(description="New Managed Apple ID")] = None,
        type: Annotated[str | None, Field(description="New user type")] = None,
    ) -> OperationResult:
        """Update a user; only the fields you pass change."""
        return await mosyle.update_user(
            iduser,
            name=name,
            identifier=identifier,
            email=email,
            managedappleid=managedappleid,
            type=type,
        )

    @mcp.tool(
        name="create_user_group",
        annotations={"title": "Create user group", "destructiveHint": False},
    )
    @_wrap_client_errors
    async def create_user_group(
        name: Annotated[str, Field(description="Group name")],
        identifier: Annotated[str, Field(description="Group identifier")],
        id_parent: Annotated[int | None, Field(description="Parent user group id")] = None,
        admins: Annotated[list[int] | None, Field(description="Admin user ids")] = None,
        endusers: Annotated[list[int] | None, Field(description="End-user ids")] = None,
    ) -> OperationResult:
        """Create a user group."""
        return await mosyle.create_user_group(
            name=name, identifier=identifier, id_parent=id_parent, admins=admins, endusers=endusers
        )

    @mcp.tool(
        name="update_user_group",
        annotations={
            "title": "Update user group",
            "destructiveHint": False,
            "idempotentHint": True,
        },
    )
    @_wrap_client_errors
    async def update_user_group(
        idusergroup: Annotated[str, Field(description="User group id from list_user_groups")],
        name: Annotated[str | None, Field(description="New name")] = None,
        identifier: Annotated[str | None, Field(description="New identifier")] = None,
        id_parent: Annotated[int | None, Field(description="New parent group id")] = None,
    ) -> OperationResult:
        """Update a user group; only the fields you pass change."""
        return await mosyle.update_user_group(
            idusergroup, name=name, identifier=identifier, id_parent=id_parent
        )

    @mcp.tool(
        name="add_users_to_group",
        annotations={
            "title": "Add users to group",
            "destructiveHint": False,
            "idempotentHint": True,
        },
    )
    @_wrap_client_errors
    async def add_users_to_group(
        idusergroup: Annotated[int, Field(description="User group id")],
        admins: Annotated[list[int] | None, Field(description="Admin user ids")] = None,
        endusers: Annotated[list[int] | None, Field(description="End-user ids")] = None,
    ) -> OperationResult:
        """Add admins and/or end users to a user group (at least one id)."""
        return await mosyle.add_users_to_group(idusergroup, admins=admins, endusers=endusers)

    @mcp.tool(
        name="remove_users_from_group",
        annotations={"title": "Remove users from group", "destructiveHint": True},
    )
    @_wrap_client_errors
    async def remove_users_from_group(
        idusergroup: Annotated[int, Field(description="User group id")],
        admins: Annotated[list[int] | None, Field(description="Admin user ids")] = None,
        endusers: Annotated[list[int] | None, Field(description="End-user ids")] = None,
    ) -> OperationResult:
        """Remove admins and/or end users from a user group (at least one id)."""
        return await mosyle.remove_users_from_group(idusergroup, admins=admins, endusers=endusers)

    @mcp.tool(
        name="get_device_group_info",
        annotations={"title": "Device group members", "readOnlyHint": True, "openWorldHint": True},
    )
    @_wrap_client_errors
    async def get_device_group_info(
        iddevicegroup: Annotated[int, Field(description="Device group id from list_device_groups")],
        security_compliance_status: Annotated[
            str | None, Field(description="Filter members by security compliance status")
        ] = None,
    ) -> DeviceGroupInfo:
        """Name and member device UDIDs of one device group."""
        return await mosyle.get_device_group_info(
            iddevicegroup, security_compliance_status=security_compliance_status
        )

    @mcp.tool(
        name="update_device_group_devices",
        annotations={"title": "Change device group members", "destructiveHint": False},
    )
    @_wrap_client_errors
    async def update_device_group_devices(
        iddevicegroup: Annotated[int, Field(description="Device group id")],
        add: Annotated[
            list[str] | None, Field(description="Device UDIDs to add", max_length=1000)
        ] = None,
        remove: Annotated[
            list[str] | None, Field(description="Device UDIDs to remove", max_length=1000)
        ] = None,
    ) -> OperationResult:
        """Add and/or remove devices in a device group (at least one UDID)."""
        return await mosyle.update_device_group_devices(iddevicegroup, add=add, remove=remove)

    # ----------------------------------------------- lost mode / activation lock

    @mcp.tool(
        name="lost_mode",
        annotations={"title": "Lost Mode (iOS)", "destructiveHint": True, "idempotentHint": False},
    )
    @_wrap_client_errors
    async def lost_mode(
        ctx: Context,
        action: Annotated[
            Literal["enable", "disable", "play_sound", "request_location"],
            Field(description="Lost Mode action"),
        ],
        message: Annotated[str, Field(description="Message shown on the device lock screen")],
        deviceudids: Annotated[
            list[str] | None, Field(description="Device UDIDs", max_length=1000)
        ] = None,
        groups: Annotated[
            list[str] | None, Field(description="Device group IDs", max_length=1000)
        ] = None,
        phone_number: Annotated[
            str | None, Field(description="Contact phone number shown on the lock screen")
        ] = None,
        confirm: Annotated[
            bool, Field(description="Must be true to enable when the client cannot prompt")
        ] = False,
    ) -> OperationResult | InputRequiredResult:
        """Enable/disable iOS Lost Mode, play the lost-device sound, or request location.

        Enabling locks the device and needs user approval.
        """
        if action == "enable" and (
            pending := await _authorize(
                ctx,
                "lost_mode",
                confirm,
                f"Enable Lost Mode on {_targets(deviceudids, groups)}? Message: {message!r}",
                "Refusing to enable Lost Mode: pass confirm=true to proceed.",
                {"deviceudids": deviceudids, "groups": groups, "message": message},
            )
        ):
            return pending
        return await mosyle.lost_mode(
            action,
            message=message,
            deviceudids=deviceudids,
            groups=groups,
            phone_number=phone_number,
        )

    @mcp.tool(
        name="set_activation_lock",
        annotations={
            "title": "Set Activation Lock",
            "destructiveHint": True,
            "idempotentHint": True,
        },
    )
    @_wrap_client_errors
    async def set_activation_lock(
        ctx: Context,
        deviceudids: Annotated[
            list[str], Field(description="Device UDIDs", min_length=1, max_length=1000)
        ],
        enable: Annotated[bool, Field(description="true to enable, false to disable")],
        lost_message: Annotated[
            str | None, Field(description="Lock-screen message (enable only)")
        ] = None,
        confirm: Annotated[
            bool, Field(description="Must be true to enable; enabling can lock out the owner")
        ] = False,
    ) -> OperationResult | InputRequiredResult:
        """Enable or disable MDM-initiated Activation Lock. Enabling requires confirm=true."""
        if enable and (
            pending := await _authorize(
                ctx,
                "set_activation_lock",
                confirm,
                f"Enable Activation Lock on {len(deviceudids)} device(s)? "
                "It can lock the owner out.",
                "Refusing to enable Activation Lock: pass confirm=true to acknowledge it "
                "can lock the devices to the MDM account.",
                {"deviceudids": deviceudids, "lost_message": lost_message},
            )
        ):
            return pending
        return await mosyle.set_activation_lock(
            deviceudids, enable=enable, lost_message=lost_message
        )

    # ------------------------------------------------ custom attributes / variables

    @mcp.tool(
        name="list_custom_device_attributes",
        annotations={
            "title": "List custom device attributes",
            "readOnlyHint": True,
            "openWorldHint": True,
        },
    )
    @_wrap_client_errors
    async def list_custom_device_attributes(
        os: _OS, name: Annotated[str | None, Field(description="Filter by name")] = None
    ) -> list[CustomAttribute]:
        """List custom device attributes of an OS family."""
        return await mosyle.list_custom_device_attributes(os=os, name=name)

    @mcp.tool(
        name="create_custom_device_attribute",
        annotations={"title": "Create custom device attribute", "destructiveHint": False},
    )
    @_wrap_client_errors
    async def create_custom_device_attribute(
        os: _OS,
        unique_id: Annotated[str, Field(description="Attribute unique id")],
        name: Annotated[str, Field(description="Attribute name")],
        value: Annotated[str, Field(description="Value to assign")],
        deviceudids: Annotated[
            list[str], Field(description="Device UDIDs", min_length=1, max_length=1000)
        ],
    ) -> OperationResult:
        """Create a custom device attribute and assign it to devices."""
        return await mosyle.create_custom_device_attribute(
            os=os, unique_id=unique_id, name=name, value=value, deviceudids=deviceudids
        )

    @mcp.tool(
        name="assign_custom_device_attribute",
        annotations={
            "title": "Assign custom device attribute",
            "destructiveHint": False,
            "idempotentHint": True,
        },
    )
    @_wrap_client_errors
    async def assign_custom_device_attribute(
        os: _OS,
        unique_id: Annotated[str, Field(description="Existing attribute unique id")],
        value: Annotated[str, Field(description="Value to assign")],
        deviceudids: Annotated[
            list[str], Field(description="Device UDIDs", min_length=1, max_length=1000)
        ],
    ) -> OperationResult:
        """Assign an existing custom attribute to devices."""
        return await mosyle.assign_custom_device_attribute(
            os=os, unique_id=unique_id, value=value, deviceudids=deviceudids
        )

    @mcp.tool(
        name="update_custom_device_attribute",
        annotations={
            "title": "Update custom device attribute",
            "destructiveHint": False,
            "idempotentHint": True,
        },
    )
    @_wrap_client_errors
    async def update_custom_device_attribute(
        os: _OS,
        old_unique_id: Annotated[str, Field(description="Current attribute unique id")],
        unique_id: Annotated[str, Field(description="New unique id (may equal the old one)")],
        name: Annotated[str, Field(description="Attribute name")],
        value: Annotated[str, Field(description="Attribute value")],
    ) -> OperationResult:
        """Update a custom device attribute."""
        return await mosyle.update_custom_device_attribute(
            os=os, old_unique_id=old_unique_id, unique_id=unique_id, name=name, value=value
        )

    @mcp.tool(
        name="remove_custom_device_attribute",
        annotations={"title": "Unassign custom device attribute", "destructiveHint": True},
    )
    @_wrap_client_errors
    async def remove_custom_device_attribute(
        os: _OS,
        unique_id: Annotated[str, Field(description="Attribute unique id")],
        deviceudids: Annotated[
            list[str], Field(description="Device UDIDs", min_length=1, max_length=1000)
        ],
    ) -> OperationResult:
        """Unassign a custom attribute from devices (the attribute itself stays)."""
        return await mosyle.remove_custom_device_attribute(
            os=os, unique_id=unique_id, deviceudids=deviceudids
        )

    @mcp.tool(
        name="delete_custom_device_attribute",
        annotations={
            "title": "Delete custom device attribute (DESTRUCTIVE)",
            "destructiveHint": True,
            "idempotentHint": True,
        },
    )
    @_wrap_client_errors
    async def delete_custom_device_attribute(
        ctx: Context,
        os: _OS,
        unique_id: Annotated[str, Field(description="Attribute unique id")],
        confirm: Annotated[bool, Field(description="Must be true to proceed")] = False,
    ) -> OperationResult | InputRequiredResult:
        """Delete a custom attribute from every device. Requires confirm=true."""
        if pending := await _authorize(
            ctx,
            "delete_custom_device_attribute",
            confirm,
            f"Delete custom attribute {unique_id!r} ({os}) from every device?",
            "Refusing to delete the attribute: pass confirm=true to proceed.",
            {"os": os, "unique_id": unique_id},
        ):
            return pending
        return await mosyle.delete_custom_device_attribute(os=os, unique_id=unique_id)

    @mcp.tool(
        name="list_custom_variables",
        annotations={"title": "List custom variables", "readOnlyHint": True, "openWorldHint": True},
    )
    @_wrap_client_errors
    async def list_custom_variables() -> OperationResult:
        """List custom variables (response shape is undocumented; returned as reported)."""
        return await mosyle.list_custom_variables()

    @mcp.tool(
        name="save_custom_variable",
        annotations={
            "title": "Save custom variable",
            "destructiveHint": False,
            "idempotentHint": True,
        },
    )
    @_wrap_client_errors
    async def save_custom_variable(
        name: Annotated[str, Field(description="Variable name")],
        value: Annotated[str, Field(description="Variable value")],
    ) -> OperationResult:
        """Create a custom variable or overwrite its value."""
        return await mosyle.save_custom_variable(name=name, value=value)

    @mcp.tool(
        name="delete_custom_variable",
        annotations={
            "title": "Delete custom variable",
            "destructiveHint": True,
            "idempotentHint": True,
        },
    )
    @_wrap_client_errors
    async def delete_custom_variable(
        ctx: Context,
        name: Annotated[str, Field(description="Variable name")],
        confirm: Annotated[bool, Field(description="Must be true to proceed")] = False,
    ) -> OperationResult | InputRequiredResult:
        """Delete a custom variable. Requires confirm=true."""
        if pending := await _authorize(
            ctx,
            "delete_custom_variable",
            confirm,
            f"Delete custom variable {name!r}?",
            "Refusing to delete the variable: pass confirm=true to proceed.",
            {"name": name},
        ):
            return pending
        return await mosyle.delete_custom_variable(name=name)

    # ------------------------------------------------------------------ logs

    @mcp.tool(
        name="list_action_logs",
        annotations={"title": "Admin action logs", "readOnlyHint": True, "openWorldHint": True},
    )
    @_wrap_client_errors
    async def list_action_logs(
        page: Annotated[int, Field(description="1-based page", ge=1)] = 1,
        start_date: Annotated[int | None, Field(description="Unix epoch seconds, from")] = None,
        end_date: Annotated[int | None, Field(description="Unix epoch seconds, to")] = None,
        idusers: Annotated[list[int] | None, Field(description="Admin user ids")] = None,
    ) -> list[ActionLog]:
        """One page of administrative action logs, optionally filtered."""
        return await mosyle.list_action_logs(
            page=page, start_date=start_date, end_date=end_date, idusers=idusers
        )

    @mcp.tool(
        name="logs_stream",
        annotations={"title": "Logs stream", "readOnlyHint": True, "openWorldHint": True},
    )
    @_wrap_client_errors
    async def logs_stream(
        log_types: Annotated[
            list[str], Field(description="Log types to fetch (see Mosyle docs)", min_length=1)
        ],
        page: Annotated[int, Field(description="1-based page", ge=1)] = 1,
    ) -> dict[str, Any]:
        """Fetch Mosyle log stream pages. Needs MOSYLE_LOGS_ACCESS_TOKEN (separate token)."""
        if logs is None:
            raise ToolError(
                "Logs stream is not configured: set MOSYLE_LOGS_ACCESS_TOKEN "
                "(the separate Logs API token) and restart the server."
            )
        return await logs.logs_stream(log_types, page=page)

    # ------------------------------------------------------------- cisco ise

    @mcp.tool(
        name="cisco_ise_update",
        annotations={"title": "Cisco ISE list update", "destructiveHint": True},
    )
    @_wrap_client_errors
    async def cisco_ise_update(
        action: Annotated[Literal["add", "remove"], Field(description="add or remove")],
        wifimac: Annotated[str, Field(description="Device Wi-Fi MAC address")],
        serialnumber: Annotated[str, Field(description="Device serial number")],
        model: Annotated[str | None, Field(description="Device model", max_length=50)] = None,
    ) -> OperationResult:
        """Add or remove a device on the Cisco ISE list."""
        return await mosyle.cisco_ise_update(
            action, wifimac=wifimac, serialnumber=serialnumber, model=model
        )

    @mcp.tool(
        name="list_cisco_ise",
        annotations={
            "title": "List Cisco ISE devices",
            "readOnlyHint": True,
            "openWorldHint": True,
        },
    )
    @_wrap_client_errors
    async def list_cisco_ise() -> dict[str, Any]:
        """Devices on the Cisco ISE list (raw response; shape is undocumented)."""
        return await mosyle.list_cisco_ise()

    # --------------------------------------------------------------- misc

    @mcp.tool(
        name="mosyle_status",
        annotations={"title": "Server status", "readOnlyHint": True, "openWorldHint": False},
    )
    async def mosyle_status() -> ServerStatus:
        """Report server configuration state (never returns the token itself)."""
        return ServerStatus(
            base_url=resolved.base_url or DEFAULT_BASE_URL,
            session_auth=bool(resolved.email and resolved.password),
            token_configured=bool(resolved.access_token),
            timeout=resolved.timeout,
        )

    return mcp


def main() -> None:
    """Console-script entry point: build the server and run stdio transport."""
    try:
        settings = Settings.from_env()
    except MosyleAuthError as exc:
        raise SystemExit(f"mosyle-mcp: {exc}") from None
    create_server(settings).run()


if __name__ == "__main__":
    main()
