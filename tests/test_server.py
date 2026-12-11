"""Tests for the MCP server layer: tool registration, schemas, gating."""

from __future__ import annotations

import json
from typing import Any

import httpx2
import pytest
from conftest import DEVICE_ROW, MosyleMock, mosyle_ok
from fastmcp import Client, FastMCP
from fastmcp.client.elicitation import ElicitResult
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
    "shutdown_devices",
    "wipe_devices",
    "change_to_limbo",
    "assign_device_user",
    "list_users",
    "list_user_group_ids",
    "count_user_groups",
    "list_user_ids",
    "count_users_by_type",
    "count_users",
    "create_user",
    "list_device_groups",
    "list_user_groups",
    "mosyle_status",
    "update_user",
    "create_user_group",
    "update_user_group",
    "add_users_to_group",
    "remove_users_from_group",
    "get_device_group_info",
    "update_device_group_devices",
    "lost_mode",
    "set_activation_lock",
    "list_custom_device_attributes",
    "create_custom_device_attribute",
    "assign_custom_device_attribute",
    "update_custom_device_attribute",
    "remove_custom_device_attribute",
    "delete_custom_device_attribute",
    "list_custom_variables",
    "save_custom_variable",
    "delete_custom_variable",
    "list_action_logs",
    "logs_stream",
    "cisco_ise_update",
    "list_cisco_ise",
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


async def test_list_tool_bounds_in_schema() -> None:
    """List inputs are capped at 1000 items; the cap must not be dropped."""
    server = build_server(MosyleMock())
    async with Client(server) as client:
        tools = await client.list_tools()
    by_name = {t.name: t for t in tools}
    schema = by_name["wipe_devices"].input_schema or {}
    props = schema.get("properties", {})
    # wipe_devices caps deviceudids/groups at 1000 items (nullable lists, so
    # maxItems nests under anyOf).
    for key in ("deviceudids", "groups"):
        any_of = props[key].get("anyOf", [props[key]])
        assert any(isinstance(item.get("maxItems"), int) for item in any_of), key
    # list_devices filters are nullable lists; maxItems nests under anyOf.
    tags = by_name["list_devices"].input_schema["properties"]["tags"]
    any_of = tags.get("anyOf", [tags])
    assert any(isinstance(item.get("maxItems"), int) for item in any_of)


async def test_injected_client_redirect_invariant() -> None:
    """Injected clients get follow_redirects=False; self-built clients pin trust_env=False."""
    import httpx2

    from mosyle_mcp.client import MosyleClient

    injected = httpx2.AsyncClient(
        base_url="https://businessapi.mosyle.com/v1",
        transport=MosyleMock().client(),
        follow_redirects=True,
        trust_env=True,
    )
    mosyle = MosyleClient("tok***", client=injected)
    assert mosyle._client is injected
    assert injected.follow_redirects is False
    # trust_env is read-only on httpx2 clients; injected-client posture is
    # the caller's responsibility. Self-built clients pin it at construction.
    owned = MosyleClient("tok***")
    assert owned._client.follow_redirects is False
    assert owned._client.trust_env is False
    await owned.aclose()


async def test_list_devices_tool_roundtrip() -> None:
    row = {**DEVICE_ROW, "activation_bypass": "FAKE-BYPASS", "activation_bypass_mdm": "FAKE-MDM"}
    mock = MosyleMock({"/v1/devices": mosyle_ok([{"devices": [row]}])})
    server = build_server(mock)
    async with Client(server) as client:
        result = await client.call_tool("list_devices", {"os": "mac", "page_size": 10})
    assert result.structured_content is not None
    rows = result.structured_content["result"]
    assert len(rows) == 1
    assert rows[0]["serial_number"] == "SERIAL-1"
    assert mock.bodies[0]["options"]["os"] == "mac"
    assert "FAKE-BYPASS" not in str(result.content) and "FAKE-MDM" not in str(result.content)
    assert "activation_bypass" not in rows[0] and "activation_bypass_mdm" not in rows[0]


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


async def test_wipe_with_groups_confirm() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([])})
    server = build_server(mock)
    async with Client(server) as client:
        result = await client.call_tool("wipe_devices", {"groups": ["G1"], "confirm": True})
    assert result.structured_content is not None
    assert mock.bodies[0] == {"operation": "wipe_devices", "groups": ["G1"]}


async def test_shutdown_devices_tool() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([])})
    server = build_server(mock)
    async with Client(server) as client:
        result = await client.call_tool(
            "shutdown_devices", {"deviceudids": ["U1"], "confirm": True}
        )
    assert result.structured_content is not None
    assert mock.bodies[0] == {"operation": "shutdown_devices", "devices": ["U1"]}


async def test_device_command_requires_targets() -> None:
    """No UDIDs and no groups is a tool error, not an empty API call."""
    mock = MosyleMock({"/v1/devices": mosyle_ok([])})
    server = build_server(mock)
    async with Client(server) as client:
        with pytest.raises(ToolError, match="UDIDs or group"):
            await client.call_tool("restart_devices", {"confirm": True})
    assert mock.requests == []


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
        result = await client.call_tool("get_device", {"identifier": "ZZZ", "os": "mac"})
    assert (result.structured_content or {}).get("result") is None


async def test_write_tool_annotations() -> None:
    server = build_server(MosyleMock())
    async with Client(server) as client:
        tools = await client.list_tools()
    by_name = {t.name: t for t in tools}
    expected = {
        "update_device": (True, True),
        "lock_device": (False, True),
        "restart_devices": (True, False),
        "shutdown_devices": (True, False),
        "wipe_devices": (True, False),
        "change_to_limbo": (True, True),
        "assign_device_user": (True, True),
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
            await client.call_tool("list_devices", {"os": "mac"})


async def test_status_tool_never_leaks_token() -> None:
    server = build_server(MosyleMock())
    async with Client(server) as client:
        result = await client.call_tool("mosyle_status", {})
    assert result.structured_content is not None
    payload = result.structured_content or {}
    assert payload["token_configured"] is True
    assert "tok***" not in str(payload)


async def test_get_device_falls_back_to_udid() -> None:
    def route(req: httpx2.Request) -> httpx2.Response:
        import json

        options = json.loads(req.content).get("options", {})
        # The UDID is not a valid serial: the serial query must come back
        # empty so the tool falls back to the deviceudids query.
        if "deviceudids" in options and "UDID-9" in options["deviceudids"]:
            return httpx2.Response(
                200, json=mosyle_ok([{"devices": [{**DEVICE_ROW, "deviceudid": "UDID-9"}]}])
            )
        return httpx2.Response(200, json=mosyle_ok([{"devices": []}]))

    mock = MosyleMock({"/v1/devices": route})
    server = build_server(mock)
    async with Client(server) as client:
        result = await client.call_tool("get_device", {"identifier": "UDID-9", "os": "mac"})
    device = (result.structured_content or {}).get("result")
    assert isinstance(device, dict)
    assert device["deviceudid"] == "UDID-9"
    # Query order: serial filter first, UDID filter second.
    assert mock.bodies[0]["options"] == {"os": "mac", "serial_numbers": ["UDID-9"]}
    assert mock.bodies[1]["options"] == {"os": "mac", "deviceudids": ["UDID-9"]}


async def test_assign_device_user_requires_internal_user_id() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([])})
    server = build_server(mock)
    async with Client(server) as client:
        await client.call_tool(
            "assign_device_user", {"assignments": [{"iduser": "100001", "serialnumber": "S1"}]}
        )
        # The admin-set user_id is a different identifier; it must not pass as iduser.
        with pytest.raises(ToolError):
            await client.call_tool(
                "assign_device_user", {"assignments": [{"user_id": "u1", "serialnumber": "S1"}]}
            )
    assert mock.bodies == [
        {"operation": "assign_device_user", "assign": [{"iduser": "100001", "serialnumber": "S1"}]}
    ]


async def test_list_all_devices_fails_past_max_results() -> None:
    def route(req: httpx2.Request) -> httpx2.Response:
        page = json.loads(req.content)["options"]["page"]
        row = {**DEVICE_ROW, "deviceudid": f"U{page}"}
        return httpx2.Response(200, json=mosyle_ok([{"devices": [row]}]))

    server = build_server(MosyleMock({"/v1/devices": route}))
    async with Client(server) as client:
        with pytest.raises(ToolError, match="More than 2 devices"):
            await client.call_tool("list_all_devices", {"os": "mac", "max_results": 2})


async def test_device_output_omits_null_fields() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([{"devices": [{"deviceudid": "U1"}]}])})
    async with Client(build_server(mock)) as client:
        result = await client.call_tool("list_devices", {"os": "mac"})
    assert (result.structured_content or {})["result"] == [{"deviceudid": "U1"}]


async def test_lifespan_closes_owned_client() -> None:
    settings = Settings(access_token="tok***", base_url="https://businessapi.mosyle.com/v1")
    mosyle = MosyleClient(settings.access_token)
    async with Client(create_server(settings, client=mosyle)):
        pass
    assert mosyle._client.is_closed


@pytest.mark.parametrize(
    ("tool", "args", "path"),
    [
        ("delete_custom_device_attribute", {"os": "mac", "unique_id": "d"}, "/v1/devices"),
        ("delete_custom_variable", {"name": "V"}, "/v1/variables"),
        ("set_activation_lock", {"deviceudids": ["U1"], "enable": True}, "/v1/devices"),
    ],
)
async def test_new_destructive_tools_require_confirm(
    tool: str, args: dict[str, object], path: str
) -> None:
    mock = MosyleMock({path: mosyle_ok([])})
    async with Client(build_server(mock)) as client:
        with pytest.raises(ToolError, match="confirm=true"):
            await client.call_tool(tool, args)
        await client.call_tool(tool, {**args, "confirm": True})
    assert len(mock.requests) == 1


async def test_disable_activation_lock_needs_no_confirm() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([])})
    async with Client(build_server(mock)) as client:
        await client.call_tool("set_activation_lock", {"deviceudids": ["U1"], "enable": False})
    assert mock.bodies[0]["operation"] == "disable_activationlock"


async def test_logs_stream_requires_logs_token() -> None:
    async with Client(build_server(MosyleMock())) as client:
        with pytest.raises(ToolError, match="MOSYLE_LOGS_ACCESS_TOKEN"):
            await client.call_tool("logs_stream", {"log_types": ["Login"]})


async def test_skills_served_as_resources() -> None:
    server = create_server(Settings(access_token="t"))
    async with Client(server) as client:
        uris = {str(r.uri) for r in await client.list_resources()}
    assert {
        "skill://mosyle-device-ops/SKILL.md",
        "skill://mosyle-inventory/SKILL.md",
    } <= uris


@pytest.mark.parametrize("answer", ["accept_true", "accept_false", "decline", "cancel"])
async def test_elicitation_is_the_gate_when_client_supports_it(answer: str) -> None:
    prompts: list[str] = []

    async def handler(
        message: str, response_type: Any, params: Any, context: Any
    ) -> ElicitResult[Any]:
        prompts.append(message)
        if answer == "decline":
            return ElicitResult(action="decline")
        if answer == "cancel":
            return ElicitResult(action="cancel")
        return ElicitResult(action="accept", content={"value": answer == "accept_true"})

    mock = MosyleMock({"/v1/devices": mosyle_ok([])})
    async with Client(build_server(mock), elicitation_handler=handler, mode="legacy") as client:
        # confirm is not needed, and confirm=true cannot bypass the human
        args = {"deviceudids": ["U1"], "confirm": answer != "accept_true"}
        if answer == "accept_true":
            await client.call_tool("wipe_devices", args)
        else:
            with pytest.raises(ToolError, match="did not approve"):
                await client.call_tool("wipe_devices", args)
    assert len(prompts) == 1 and "1 device" in prompts[0]
    assert len(mock.requests) == (1 if answer == "accept_true" else 0)


@pytest.mark.parametrize("answer", ["yes", "no", "decline"])
async def test_modern_protocol_elicits_via_input_required(answer: str) -> None:
    prompts: list[str] = []

    async def handler(
        message: str, response_type: Any, params: Any, context: Any
    ) -> ElicitResult[Any]:
        prompts.append(message)
        if answer == "decline":
            return ElicitResult(action="decline")
        return ElicitResult(action="accept", content={"approve": answer == "yes"})

    mock = MosyleMock({"/v1/devices": mosyle_ok([])})
    async with Client(build_server(mock), elicitation_handler=handler) as client:
        assert client.protocol_version != "legacy" and "2026" in str(client.protocol_version)
        args = {"deviceudids": ["U1"], "confirm": answer != "yes"}  # confirm cannot bypass
        if answer == "yes":
            await client.call_tool("wipe_devices", args)
        else:
            with pytest.raises(ToolError, match="did not approve"):
                await client.call_tool("wipe_devices", args)
    assert len(prompts) == 1
    assert len(mock.requests) == (1 if answer == "yes" else 0)


@pytest.mark.parametrize(
    ("tool", "args", "path"),
    [
        ("lock_device", {"deviceudids": ["U1"]}, "/v1/devices"),
        ("restart_devices", {"deviceudids": ["U1"]}, "/v1/devices"),
        ("shutdown_devices", {"deviceudids": ["U1"]}, "/v1/devices"),
        (
            "lost_mode",
            {"action": "enable", "message": "m", "deviceudids": ["U1"]},
            "/v1/lostmode",
        ),
    ],
)
async def test_disruptive_tools_require_approval(
    tool: str, args: dict[str, object], path: str, caplog: pytest.LogCaptureFixture
) -> None:
    mock = MosyleMock({path: mosyle_ok([])})
    async with Client(build_server(mock)) as client:
        with pytest.raises(ToolError, match="confirm=true"):
            await client.call_tool(tool, args)
        assert mock.requests == []
        await client.call_tool(tool, {**args, "confirm": True})
    assert len(mock.requests) == 1
    # audit trail: decisions are logged with counts, never target ids
    audit = [r.getMessage() for r in caplog.records if r.name == "mosyle_mcp.audit"]
    assert [("denied" in m, "approved" in m) for m in audit] == [(True, False), (False, True)]
    assert all("U1" not in m for m in audit)


async def test_lost_mode_non_enable_actions_need_no_approval() -> None:
    mock = MosyleMock({"/v1/lostmode": mosyle_ok([])})
    async with Client(build_server(mock)) as client:
        await client.call_tool(
            "lost_mode", {"action": "request_location", "message": "m", "deviceudids": ["U1"]}
        )
    assert len(mock.requests) == 1
