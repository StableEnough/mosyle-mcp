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
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any, TypedDict

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field

from .client import DEFAULT_BASE_URL, VERSION, MosyleClient
from .errors import MosyleAuthError, MosyleError
from .models import (
    Device,
    DeviceGroup,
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
- lock_device, restart_devices, update_device for day-to-day actions (lock_device
  is a screen lock, not Lost Mode)
- wipe_devices and change_to_limbo require confirm=true; shutdown_devices is not gated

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


def create_server(
    settings: Settings | None = None, *, client: MosyleClient | None = None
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

    @asynccontextmanager
    async def close_client(_server: FastMCP) -> AsyncIterator[dict[str, Any]]:
        try:
            yield {}
        finally:
            await mosyle.aclose()

    mcp = FastMCP(
        name="mosyle",
        version=VERSION,
        instructions=_INSTRUCTIONS,
        # Unexpected exceptions (transport libraries) can echo request data; ToolError still shows.
        mask_error_details=True,
        lifespan=close_client,
    )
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
    ) -> OperationResult:
        """Lock the screen of one or more devices (not Lost Mode)."""
        return await mosyle.lock_device(deviceudids, pin_code, message)

    @mcp.tool(
        name="restart_devices",
        annotations={"title": "Restart devices", "destructiveHint": True, "idempotentHint": False},
    )
    @_wrap_client_errors
    async def restart_devices(
        deviceudids: Annotated[
            list[str] | None,
            Field(description="Device UDIDs to restart", max_length=1000),
        ] = None,
        groups: Annotated[
            list[str] | None, Field(description="Device group IDs to restart", max_length=1000)
        ] = None,
    ) -> OperationResult:
        """Restart one or more managed devices, by UDID and/or device group."""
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
        deviceudids: Annotated[
            list[str] | None,
            Field(description="Device UDIDs to shut down", max_length=1000),
        ] = None,
        groups: Annotated[
            list[str] | None, Field(description="Device group IDs to shut down", max_length=1000)
        ] = None,
    ) -> OperationResult:
        """Shut down one or more managed devices, by UDID and/or device group."""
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
    ) -> OperationResult:
        """Wipe (factory reset) one or more devices, by UDID and/or device group.

        DESTRUCTIVE and irreversible. Requires confirm=true.
        """
        if not confirm:
            raise ToolError(
                "Refusing to wipe devices: pass confirm=true to acknowledge this "
                "erases the listed devices."
            )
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
        deviceudids: Annotated[
            list[str] | None,
            Field(description="Device UDIDs to move to limbo", max_length=1000),
        ] = None,
        groups: Annotated[
            list[str] | None,
            Field(description="Device group IDs to move to limbo", max_length=1000),
        ] = None,
        confirm: Annotated[bool, Field(description="Must be true to proceed")] = False,
    ) -> OperationResult:
        """Unassign devices from their users (Mosyle's "limbo" state),
        by UDID and/or device group.

        Requires confirm=true.
        """
        if not confirm:
            raise ToolError("Refusing to change devices to limbo: pass confirm=true to proceed.")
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
    ) -> list[User]:
        """List all Mosyle users (directory accounts and admins), every page."""
        return await mosyle.list_users(iduser=iduser)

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
