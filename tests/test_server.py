"""Tests for the MCP server layer: tool registration, schemas, gating."""

from __future__ import annotations

import httpx2
import pytest
from conftest import DEVICE_ROW, MosyleMock, mosyle_ok
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError

from mosyle_mcp.client import MosyleClient
from mosyle_mcp.server import create_server
from mosyle_mcp.settings import Settings

EXPECTED_TOOLS = {
    "list_devices",
    "list_all_devices",
    "get_device",
    "update_device",
    "lock_device",
    "restart_devices",
    "wipe_devices",
    "change_to_limbo",
    "assign_device_user",
    "list_users",
    "create_user",
    "list_device_groups",
    "list_user_groups",
    "mosyle_status",
}


def build_server(mock: MosyleMock) -> FastMCP:
    settings = Settings(access_token="tok***", base_url="https://businessapi.mosyle.com/v1")
    client = MosyleClient(
        settings.access_token,
        client=httpx2.AsyncClient(base_url=settings.base_url, transport=mock.client()),
    )
    return create_server(settings, client=client)


async def test_tools_registered_with_schemas() -> None:
    server = build_server(MosyleMock())
    async with Client(server) as client:
        tools = await client.list_tools()
    names = {t.name for t in tools}
    assert names == EXPECTED_TOOLS
    by_name = {t.name: t for t in tools}
    # Destructive tools carry annotations.
    assert by_name["wipe_devices"].annotations is not None
    assert by_name["wipe_devices"].annotations.destructive_hint is True
    assert by_name["list_devices"].annotations is not None
    assert by_name["list_devices"].annotations.read_only_hint is True
    # Typed outputs: list_devices has an output schema.
    assert by_name["list_devices"].output_schema is not None


async def test_list_devices_tool_roundtrip() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([{"devices": [DEVICE_ROW]}])})
    server = build_server(mock)
    async with Client(server) as client:
        result = await client.call_tool("list_devices", {"os": "mac", "page_size": 10})
    assert result.structured_content is not None
    rows = result.structured_content["result"]
    assert len(rows) == 1
    assert rows[0]["serial_number"] == "SERIAL-1"
    assert mock.bodies[0]["options"]["os"] == "mac"


async def test_wipe_requires_confirm() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([])})
    server = build_server(mock)
    async with Client(server) as client:
        with pytest.raises(ToolError, match="confirm=true"):
            await client.call_tool("wipe_devices", {"deviceudids": ["U1"]})
    # No API call was made.
    assert mock.requests == []


async def test_wipe_with_confirm_calls_api() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([])})
    server = build_server(mock)
    async with Client(server) as client:
        result = await client.call_tool("wipe_devices", {"deviceudids": ["U1"], "confirm": True})
    assert result.structured_content is not None
    assert mock.bodies[0]["operation"] == "wipe_devices"


async def test_limbo_requires_confirm() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([])})
    server = build_server(mock)
    async with Client(server) as client:
        with pytest.raises(ToolError, match="confirm=true"):
            await client.call_tool("change_to_limbo", {"deviceudids": ["U1"]})
    assert mock.requests == []


async def test_limbo_with_confirm_calls_api() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([])})
    server = build_server(mock)
    async with Client(server) as client:
        result = await client.call_tool("change_to_limbo", {"deviceudids": ["U1"], "confirm": True})
    assert result.structured_content is not None
    assert mock.bodies[0]["operation"] == "change_to_limbo"


async def test_assign_device_user_canonical_keys() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([])})
    server = build_server(mock)
    async with Client(server) as client:
        await client.call_tool(
            "assign_device_user", {"assignments": [{"iduser": "u1", "serialnumber": "S1"}]}
        )
    assert mock.bodies[0]["assign"] == [{"iduser": "u1", "serialnumber": "S1"}]


async def test_assign_device_user_missing_keys_raises() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([])})
    server = build_server(mock)
    async with Client(server) as client:
        with pytest.raises(ToolError, match="iduser"):
            await client.call_tool("assign_device_user", {"assignments": [{"iduser": "u1"}]})
    assert mock.requests == []


async def test_get_device_rejects_mismatched_serial() -> None:
    """A serial-filtered response containing a different device must not be returned."""
    mock = MosyleMock(
        {
            "/v1/devices": lambda req: httpx2.Response(
                200,
                json=mosyle_ok(
                    [
                        {
                            "devices": [
                                {**DEVICE_ROW, "deviceudid": "UDID-A", "serial_number": "SER-A"}
                            ]
                        }
                    ]
                ),
            )
        }
    )
    server = build_server(mock)
    async with Client(server) as client:
        result = await client.call_tool("get_device", {"identifier": "ZZZ"})
    assert (result.structured_content or {}).get("result") is None


async def test_write_tool_annotations() -> None:
    server = build_server(MosyleMock())
    async with Client(server) as client:
        tools = await client.list_tools()
    by_name = {t.name: t for t in tools}
    expected = {
        "update_device": (False, True),
        "lock_device": (False, True),
        "restart_devices": (False, False),
        "wipe_devices": (True, False),
        "change_to_limbo": (True, True),
        "assign_device_user": (False, True),
        "create_user": (False, False),
    }
    for name, (destructive, idempotent) in expected.items():
        ann = by_name[name].annotations
        assert ann is not None, name
        assert ann.destructive_hint is destructive, name
        assert ann.idempotent_hint is idempotent, name


async def test_lock_pin_validation() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([])})
    server = build_server(mock)
    async with Client(server) as client:
        with pytest.raises(ToolError):
            await client.call_tool("lock_device", {"deviceudids": ["U1"], "pin_code": "abc"})


async def test_auth_error_surfaces_as_tool_error() -> None:
    mock = MosyleMock({"/v1/devices": (401, {"error": "accessToken Required"})})
    server = build_server(mock)
    async with Client(server) as client:
        with pytest.raises(ToolError, match="accessToken Required"):
            await client.call_tool("list_devices", {})


async def test_status_tool_never_leaks_token() -> None:
    server = build_server(MosyleMock())
    async with Client(server) as client:
        result = await client.call_tool("mosyle_status", {})
    assert result.structured_content is not None
    payload = result.structured_content or {}
    assert payload["token_configured"] is True
    assert "tok***" not in str(payload)


async def test_get_device_falls_back_to_udid() -> None:
    mock = MosyleMock(
        {
            "/v1/devices": lambda req: httpx2.Response(
                200,
                json=mosyle_ok(
                    [{"devices": [{**DEVICE_ROW, "deviceudid": "UDID-9"}]}]
                    if b"UDID-9" in req.content
                    else [{"devices": []}]
                ),
            )
        }
    )
    server = build_server(mock)
    async with Client(server) as client:
        result = await client.call_tool("get_device", {"identifier": "UDID-9"})
    device = (result.structured_content or {}).get("result")
    assert isinstance(device, dict)
    assert device["deviceudid"] == "UDID-9"


async def test_assign_device_user_normalizes_keys() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([])})
    server = build_server(mock)
    async with Client(server) as client:
        await client.call_tool(
            "assign_device_user",
            {"assignments": [{"user_id": "u1", "serial_number": "S1"}]},
        )
    assert mock.bodies[0]["assign"] == [{"iduser": "u1", "serialnumber": "S1"}]
