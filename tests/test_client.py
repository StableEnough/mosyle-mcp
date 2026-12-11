"""Unit tests for the Mosyle client against a mocked transport."""

from __future__ import annotations

import asyncio
import base64
import json

import httpx2
import pytest
from conftest import DEVICE_ROW, USER_ROW, MosyleMock, mosyle_ok

from mosyle_mcp.client import MosyleClient
from mosyle_mcp.errors import MosyleAPIError, MosyleAuthError
from mosyle_mcp.models import Device, User


def make_client(mock: MosyleMock, **kwargs: object) -> MosyleClient:
    return MosyleClient(
        "tok***",
        client=httpx2.AsyncClient(
            base_url="https://businessapi.mosyle.com/v1", transport=mock.client()
        ),  # type: ignore[arg-type]
        **kwargs,  # type: ignore[arg-type]
    )


async def test_list_devices_sends_operation_and_parses_rows() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([{"devices": [DEVICE_ROW]}])})
    async with make_client(mock) as client:
        devices = await client.list_devices(os="mac", page=1, page_size=100)
    assert len(devices) == 1
    device = devices[0]
    assert isinstance(device, Device)
    assert device.serial_number == "SERIAL-1"
    assert device.display_name == "Lab Mac mini"
    assert device.identifier == "UDID-1"
    # epoch converted to ISO
    assert device.date_last_beat is not None and device.date_last_beat.startswith("2024")
    # unknown fields preserved
    extra = device.model_extra or {}
    assert extra.get("some_future_field") == {"nested": True}
    # request shape
    body = mock.bodies[0]
    assert body["operation"] == "list"
    assert body["options"]["os"] == "mac"
    assert body["options"]["page"] == 1
    assert body["options"]["page_size"] == 100
    # auth header
    assert mock.requests[0].headers["accesstoken"] == "tok***"


async def test_list_devices_skips_invalid_rows() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([{"devices": [DEVICE_ROW, "not-a-dict", None]}])})
    async with make_client(mock) as client:
        devices = await client.list_devices(os="mac")
    assert len(devices) == 1


async def test_list_all_devices_pages_until_empty() -> None:
    call_count = {"n": 0}

    def route(req: httpx2.Request) -> httpx2.Response:
        call_count["n"] += 1
        if call_count["n"] <= 2:
            row = {
                **DEVICE_ROW,
                "deviceudid": f"U{call_count['n']}",
                "serial_number": f"S{call_count['n']}",
            }
            return httpx2.Response(200, json=mosyle_ok([{"devices": [row]}]))
        return httpx2.Response(200, json=mosyle_ok([{"devices": []}]))

    mock = MosyleMock({"/v1/devices": route})
    async with make_client(mock) as client:
        devices = await client.list_all_devices(os="mac", page_size=500)
    assert [d.identifier for d in devices] == ["U1", "U2"]
    assert call_count["n"] == 3


async def test_list_all_devices_stops_on_repeated_page() -> None:
    row = {**DEVICE_ROW}

    def route(req: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json=mosyle_ok([{"devices": [row]}]))

    mock = MosyleMock({"/v1/devices": route})
    async with make_client(mock) as client:
        devices = await client.list_all_devices(os="mac")
    assert len(devices) == 1  # second identical page stops the walk


async def test_list_users() -> None:
    mock = MosyleMock({"/v1/users": mosyle_ok([{"users": [USER_ROW]}])})
    async with make_client(mock) as client:
        users = await client.list_users()
    assert len(users) == 1
    assert isinstance(users[0], User)
    assert users[0].display_name == "Jane Doe"
    assert mock.bodies[0]["operation"] == "list_users"


async def test_login_captures_bearer_and_uses_it() -> None:
    def login_route(req: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            json={"email": "admin@example.com", "UserID": 42},
            headers={
                "Authorization": "Bearer SESSION-TOKEN",
                "Expires": "Wed, 10 Dec 2026 04:00:00 GMT",
            },
        )

    def devices_route(req: httpx2.Request) -> httpx2.Response:
        assert req.headers.get("Authorization") == "Bearer SESSION-TOKEN"
        return httpx2.Response(200, json=mosyle_ok([{"devices": []}]))

    mock = MosyleMock({"/v1/login": login_route, "/v1/devices": devices_route})
    async with make_client(mock, email="admin@example.com", password="pw") as client:
        result = await client.login()
        assert result.email == "admin@example.com"
        assert result.userid == "42"
        await client.list_devices(os="mac")
    assert mock.bodies[0] == {"email": "admin@example.com", "password": "pw"}


async def test_basic_auth_fallback_without_login() -> None:
    def devices_route(req: httpx2.Request) -> httpx2.Response:
        expected = "Basic " + base64.b64encode(b"admin@example.com:pw").decode()
        assert req.headers.get("Authorization") == expected
        return httpx2.Response(200, json=mosyle_ok([{"devices": []}]))

    mock = MosyleMock(
        {"/v1/login": lambda req: httpx2.Response(200, json={}), "/v1/devices": devices_route}
    )
    async with make_client(mock, email="admin@example.com", password="pw") as client:
        await client.list_devices(os="mac")


async def test_401_raises_auth_error() -> None:
    mock = MosyleMock({"/v1/devices": (401, {"error": "accessToken Required"})})
    async with make_client(mock) as client:
        with pytest.raises(MosyleAuthError) as exc_info:
            await client.list_devices(os="mac")
    assert "accessToken Required" in str(exc_info.value)


async def test_http_error_raises_api_error_with_payload() -> None:
    mock = MosyleMock({"/v1/devices": (500, {"message": "boom"})})
    async with make_client(mock) as client:
        with pytest.raises(MosyleAPIError) as exc_info:
            await client.list_devices(os="mac")
    assert exc_info.value.status_code == 500
    assert exc_info.value.payload == {"message": "boom"}


async def test_app_level_error_status_raises() -> None:
    mock = MosyleMock(
        {"/v1/devices": (200, {"status": "ERROR", "response": [{"info": "bad token"}]})}
    )
    async with make_client(mock) as client:
        with pytest.raises(MosyleAPIError):
            await client.list_devices(os="mac")


async def test_lock_device_payload() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([])})
    async with make_client(mock) as client:
        await client.lock_device(["UDID-1"], "123456", message="hold")
    body = mock.bodies[0]
    assert body["operation"] == "lock_device"
    assert body["devices"] == ["UDID-1"]
    assert body["pincode"] == "123456"
    assert body["lockmessage"] == "hold"


async def test_lock_device_omits_pin_when_not_given() -> None:
    """iOS ignores the PIN and Mosyle reuses the last one, so none must be invented."""
    mock = MosyleMock({"/v1/devices": mosyle_ok([])})
    async with make_client(mock) as client:
        await client.lock_device(["UDID-1"])
    assert mock.bodies[0] == {"operation": "lock_device", "devices": ["UDID-1"]}


async def test_empty_device_list_for_lock_raises() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([])})
    async with make_client(mock) as client:
        with pytest.raises(MosyleAPIError):
            await client.lock_device([], "123456")


async def test_update_device_payload() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([])})
    async with make_client(mock) as client:
        await client.update_device("SERIAL-1", asset_tag="A-002")
    assert mock.bodies[0] == {
        "operation": "update_device",
        "serialnumber": "SERIAL-1",
        "asset_tag": ["A-002"],
    }


async def test_create_user_payload() -> None:
    mock = MosyleMock({"/v1/users": mosyle_ok([])})
    async with make_client(mock) as client:
        await client.create_user(user_id="jane", name="Jane Doe", email="j@x.com")
    assert mock.bodies[0] == {
        "operation": "create_user",
        "user_id": "jane",
        "type": "ENDUSER",
        "name": "Jane Doe",
        "email": "j@x.com",
    }


async def test_device_groups_and_user_groups() -> None:
    mock = MosyleMock(
        {
            "/v1/devicegroups": mosyle_ok(
                [{"devicegroups": [{"id": "g1", "name": "Labs", "os": "mac"}]}]
            ),
            "/v1/usergroups": mosyle_ok([{"usergroups": [{"id": "ug1", "name": "Staff"}]}]),
        }
    )
    async with make_client(mock) as client:
        groups = await client.list_device_groups(os="mac")
        ugroups = await client.list_user_groups()
    assert groups[0].name == "Labs"
    assert ugroups[0].name == "Staff"


async def test_missing_token_raises() -> None:
    with pytest.raises(MosyleAuthError):
        MosyleClient("")


async def test_list_users_walks_all_pages_from_one() -> None:
    """Directory lists page like devices: 1-based, until an empty page."""
    pages: list[int] = []

    def route(req: httpx2.Request) -> httpx2.Response:
        page = json.loads(req.content)["options"]["page"]
        pages.append(page)
        if page >= 3:
            return httpx2.Response(200, json=mosyle_ok([{"users": []}]))
        return httpx2.Response(
            200, json=mosyle_ok([{"users": [{**USER_ROW, "iduser": str(page)}]}])
        )

    mock = MosyleMock({"/v1/users": route})
    async with make_client(mock) as client:
        users = await client.list_users(iduser=7)
    assert [u.iduser for u in users] == ["1", "2"]
    assert pages == [1, 2, 3]
    assert mock.bodies[0]["options"] == {"idusers": [7], "page": 1}


async def test_command_failure_entry_raises_with_detail() -> None:
    """Mosyle wraps command failures in a top-level OK; they must not read as success."""
    failure = {
        "devices_notfound": ["TYPO"],
        "status": "DEVICES_NOTFOUND",
        "info": "No devices found",
    }
    mock = MosyleMock({"/v1/devices": mosyle_ok([{"status": "COMMAND_SENT"}, failure])})
    async with make_client(mock) as client:
        with pytest.raises(MosyleAPIError) as excinfo:
            await client.wipe_devices(["U1", "TYPO"])
    # The sent part of a partial failure stays visible.
    assert (
        str(excinfo.value) == "COMMAND_SENT; DEVICES_NOTFOUND: No devices found (not found: TYPO)"
    )


async def test_command_success_codes_pass() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([{"status": "COMMAND_SENDED"}])})
    async with make_client(mock) as client:
        result = await client.restart_devices(["U1"])
    assert result.entries == [{"status": "COMMAND_SENDED"}]


async def test_list_missing_data_raises_but_not_found_is_empty() -> None:
    missing = {"status": "MISSING_DATA", "info": "Missing key: os"}
    mock = MosyleMock({"/v1/devicegroups": mosyle_ok([missing])})
    async with make_client(mock) as client:
        with pytest.raises(MosyleAPIError, match="Missing key: os"):
            await client.list_device_groups(os="mac")
    mock = MosyleMock({"/v1/devices": mosyle_ok([{"status": "DEVICES_NOTFOUND"}])})
    async with make_client(mock) as client:
        assert await client.list_devices(os="ios", serial_numbers=["NOPE"]) == []


async def test_redirect_is_not_success() -> None:
    mock = MosyleMock({"/v1/devices": lambda req: httpx2.Response(301)})
    async with make_client(mock) as client:
        with pytest.raises(MosyleAPIError, match="HTTP 301"):
            await client.wipe_devices(["U1"])


async def test_official_doc_field_spellings_populate_models() -> None:
    lowercase = {"hostname", "buildversion"}
    row = {k: v for k, v in DEVICE_ROW.items() if k not in lowercase}
    row |= {"device_name": None, "HostName": "lab-mac", "BuildVersion": "20D67"}
    mock = MosyleMock(
        {
            "/v1/devices": mosyle_ok([{"devices": [row]}]),
            "/v1/devicegroups": lambda req: httpx2.Response(
                200,
                json=mosyle_ok(
                    [{"devicegroups": [{"id": "13", "name": "G", "device_numbers": "4"}]}]
                    if json.loads(req.content)["options"]["page"] == 1
                    else []
                ),
            ),
        }
    )
    async with make_client(mock) as client:
        device = (await client.list_devices(os="mac"))[0]
        groups = await client.list_device_groups(os="mac")
    assert device.hostname == "lab-mac"
    assert device.buildversion == "20D67"
    assert device.display_name == "lab-mac"
    assert groups[0].device_count == 4


async def test_login_failure_surfaces_as_auth_error() -> None:
    mock = MosyleMock(
        {
            "/v1/login": (401, {"error": "Invalid accessToken"}),
            "/v1/devices": mosyle_ok([{"devices": []}]),
        }
    )
    client = make_client(mock, email="admin@example.com", password="pw")
    with pytest.raises(MosyleAuthError, match="Invalid accessToken"):
        await client.__aenter__()
    await client.aclose()


async def test_app_level_error_surfaces_info_field() -> None:
    mock = MosyleMock(
        {
            "/v1/devices": (
                200,
                {"status": "ERROR", "response": [{"status": "ERROR", "info": "device not found"}]},
            )
        }
    )
    async with make_client(mock) as client:
        with pytest.raises(MosyleAPIError, match="device not found"):
            await client.list_devices(os="mac")


async def test_non_json_success_body_raises() -> None:
    mock = MosyleMock({"/v1/devices": lambda req: httpx2.Response(200, text="<html>oops</html>")})
    async with make_client(mock) as client:
        with pytest.raises(MosyleAPIError, match="non-JSON"):
            await client.list_devices(os="mac")


async def test_operation_result_parses_paging_metadata() -> None:
    mock = MosyleMock(
        {"/v1/devices": {"status": "OK", "response": [{"rows": 42, "page": 0, "page_size": 500}]}}
    )
    async with make_client(mock) as client:
        result = await client.update_device("SERIAL-1", asset_tag="A-1")
    assert result.rows == 42
    assert result.page == 0
    assert result.page_size == 500


async def test_concurrent_first_calls_login_once() -> None:
    import asyncio

    login_calls = {"n": 0}

    def login_route(req: httpx2.Request) -> httpx2.Response:
        login_calls["n"] += 1
        return httpx2.Response(200, json={}, headers={"Authorization": "Bearer SESSION-TOKEN"})

    mock = MosyleMock({"/v1/login": login_route, "/v1/devices": mosyle_ok([{"devices": []}])})
    async with make_client(mock, email="admin@example.com", password="pw") as client:
        await asyncio.gather(
            client.list_devices(os="mac"),
            client.list_devices(os="mac"),
            client.list_devices(os="mac"),
        )
    assert login_calls["n"] == 1


async def test_login_without_session_token_not_retried() -> None:
    """A 200 /login with no Authorization header must not trigger a login per request."""
    login_calls = {"n": 0}

    def login_route(req: httpx2.Request) -> httpx2.Response:
        login_calls["n"] += 1
        return httpx2.Response(200, json={})  # no Authorization header

    mock = MosyleMock({"/v1/login": login_route, "/v1/devices": mosyle_ok([{"devices": []}])})
    async with make_client(mock, email="admin@example.com", password="pw") as client:
        await client.list_devices(os="mac")
        await client.list_devices(os="mac")
    assert login_calls["n"] == 1
    # Falls back to Basic auth on operation requests
    assert mock.requests[1].headers["Authorization"].startswith("Basic ")


async def test_expired_session_relogin_retries_once() -> None:
    """A 401 with a session bearer means the session expired: re-login, retry."""
    login_calls = {"n": 0}

    def login_route(req: httpx2.Request) -> httpx2.Response:
        login_calls["n"] += 1
        return httpx2.Response(200, json={}, headers={"Authorization": "Bearer S2"})

    op_calls = {"n": 0}

    def op_route(req: httpx2.Request) -> httpx2.Response:
        op_calls["n"] += 1
        if op_calls["n"] == 1:
            return httpx2.Response(401, json={"error": "session expired"})
        return httpx2.Response(200, json=mosyle_ok([{"devices": []}]))

    mock = MosyleMock({"/v1/login": login_route, "/v1/devices": op_route})
    async with make_client(mock, email="admin@example.com", password="pw") as client:
        devices = await client.list_devices(os="mac")
    assert devices == []
    assert login_calls["n"] == 2  # initial login + one re-login after expiry
    assert op_calls["n"] == 2


async def test_transient_login_failure_retried_next_call() -> None:
    """A failed /login must not wedge session auth: the next call retries."""
    login_calls = {"n": 0}

    def login_route(req: httpx2.Request) -> httpx2.Response:
        login_calls["n"] += 1
        if login_calls["n"] == 1:
            return httpx2.Response(503, json={"error": "temporarily down"})
        return httpx2.Response(200, json={}, headers={"Authorization": "Bearer S1"})

    mock = MosyleMock({"/v1/login": login_route, "/v1/devices": mosyle_ok([{"devices": []}])})
    client = make_client(mock, email="admin@example.com", password="pw")
    with pytest.raises(MosyleAPIError):
        await client.list_devices(os="mac")
    devices = await client.list_devices(os="mac")
    assert devices == []
    assert login_calls["n"] == 2
    await client.aclose()


async def test_relogin_without_bearer_rearms_for_next_call() -> None:
    """After an expiry re-login that drops the bearer, the next call retries login."""
    login_calls = {"n": 0}

    def login_route(req: httpx2.Request) -> httpx2.Response:
        login_calls["n"] += 1
        if login_calls["n"] == 1:
            return httpx2.Response(200, json={}, headers={"Authorization": "Bearer S1"})
        # Re-login after expiry: 200 but no Authorization header.
        return httpx2.Response(200, json={})

    op_calls = {"n": 0}

    def op_route(req: httpx2.Request) -> httpx2.Response:
        op_calls["n"] += 1
        if op_calls["n"] == 1:
            return httpx2.Response(401, json={"error": "session expired"})
        if op_calls["n"] == 2:
            return httpx2.Response(401, json={"error": "session expired"})
        return httpx2.Response(200, json=mosyle_ok([{"devices": []}]))

    mock = MosyleMock({"/v1/login": login_route, "/v1/devices": op_route})
    client = make_client(mock, email="admin@example.com", password="pw")
    with pytest.raises(MosyleAuthError):
        await client.list_devices(os="mac")  # retry with Basic-style headers 401s again
    devices = await client.list_devices(os="mac")  # sentinel re-armed: fresh login
    assert devices == []
    assert login_calls["n"] == 3
    await client.aclose()


async def test_device_row_with_int_userid_is_not_dropped() -> None:
    """Mosyle emits some ids as ints; a strict str field would drop the row."""
    row = {**DEVICE_ROW, "userid": 4837209}
    mock = MosyleMock({"/v1/devices": mosyle_ok([{"devices": [row]}])})
    async with make_client(mock) as client:
        devices = await client.list_devices(os="mac")
    assert len(devices) == 1
    assert devices[0].userid == "4837209"


async def test_device_row_with_overflow_epoch_is_not_dropped() -> None:
    """Out-of-range date_* values degrade to None instead of dropping the row."""
    row = {**DEVICE_ROW, "date_enroll": "99999999999999999999"}
    mock = MosyleMock({"/v1/devices": mosyle_ok([{"devices": [row]}])})
    async with make_client(mock) as client:
        devices = await client.list_devices(os="mac")
    assert len(devices) == 1
    assert devices[0].date_enroll is None


async def test_operation_result_tolerates_non_int_paging_metadata() -> None:
    """Write ops with object-valued metadata must not raise after success."""
    from mosyle_mcp.models import OperationResult

    body = {"status": "OK", "response": [{"rows": {"affected": 1}, "page": None}]}
    mock = MosyleMock({"/v1/devices": (200, body)})
    async with make_client(mock) as client:
        result = await client.wipe_devices(["U1"])
    assert isinstance(result, OperationResult)
    assert result.rows is None
    assert result.status == "OK"


async def test_concurrent_expiry_relogins_once() -> None:
    """Calls that 401 together on one expired bearer share a single re-login."""
    login_calls = {"n": 0}

    def login_route(req: httpx2.Request) -> httpx2.Response:
        login_calls["n"] += 1
        return httpx2.Response(
            200, json={}, headers={"Authorization": f"Bearer S{login_calls['n']}"}
        )

    stale_seen = {"n": 0}
    all_stale = asyncio.Event()

    async def op_route(req: httpx2.Request) -> httpx2.Response:
        if req.headers["Authorization"] == "Bearer S1":
            stale_seen["n"] += 1
            if stale_seen["n"] == 3:
                all_stale.set()
            await all_stale.wait()  # every call is in flight on the stale bearer
            return httpx2.Response(401, json={"error": "session expired"})
        return httpx2.Response(200, json=mosyle_ok([{"devices": []}]))

    mock = MosyleMock({"/v1/login": login_route, "/v1/devices": op_route})
    async with make_client(mock, email="admin@example.com", password="pw") as client:
        results = await asyncio.gather(*(client.list_devices(os="mac") for _ in range(3)))
    assert results == [[], [], []]
    assert login_calls["n"] == 2


async def test_walk_continues_past_page_of_invalid_rows() -> None:
    pages = [
        [{**DEVICE_ROW, "deviceudid": "U1"}],
        ["not-a-row"],
        [{**DEVICE_ROW, "deviceudid": "U3"}],
        [],
    ]

    def route(req: httpx2.Request) -> httpx2.Response:
        page = json.loads(req.content)["options"]["page"]
        return httpx2.Response(200, json=mosyle_ok([{"devices": pages[page - 1]}]))

    mock = MosyleMock({"/v1/devices": route})
    async with make_client(mock) as client:
        devices = await client.list_all_devices(os="mac")
    assert [d.identifier for d in devices] == ["U1", "U3"]


async def test_walk_limit_stops_early() -> None:
    def route(req: httpx2.Request) -> httpx2.Response:
        page = json.loads(req.content)["options"]["page"]
        row = {**DEVICE_ROW, "deviceudid": f"U{page}"}
        return httpx2.Response(200, json=mosyle_ok([{"devices": [row]}]))

    mock = MosyleMock({"/v1/devices": route})
    async with make_client(mock) as client:
        devices = await client.list_all_devices(os="mac", limit=2)
    assert len(devices) == 3  # one past the limit so callers can detect overflow
    assert len(mock.requests) == 3


async def test_specific_columns_sent() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([{"devices": [DEVICE_ROW]}])})
    async with make_client(mock) as client:
        await client.list_all_devices(os="mac", specific_columns=["serial_number"])
    assert mock.bodies[0]["options"]["specific_columns"] == ["serial_number"]


async def test_transport_error_maps_to_api_error() -> None:
    def route(req: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("connection refused")

    mock = MosyleMock({"/v1/devices": route})
    async with make_client(mock) as client:
        with pytest.raises(MosyleAPIError, match=r"Could not reach Mosyle API \(ConnectError\)"):
            await client.list_devices(os="mac")


async def test_list_users_sends_filters() -> None:
    mock = MosyleMock({"/v1/users": mosyle_ok([{"users": [USER_ROW]}])})
    async with make_client(mock) as client:
        await client.list_users(types=["ENDUSER"], name_like="Ja", assigned_devices=True)
    assert mock.bodies[0]["options"] == {
        "types": ["ENDUSER"],
        "name_like": "Ja",
        "assigned_devices": True,
        "page": 1,
    }


async def test_user_and_group_write_payloads() -> None:
    mock = MosyleMock({"/v1/users": mosyle_ok([]), "/v1/usergroups": mosyle_ok([])})
    async with make_client(mock) as client:
        await client.update_user("9", email="a@b.c")
        await client.create_user_group(name="G", identifier="g", id_parent=2, endusers=[5])
        await client.update_user_group("3", name="H")
        await client.add_users_to_group(3, admins=[1])
        await client.remove_users_from_group(3, endusers=[5])
        with pytest.raises(MosyleAPIError):
            await client.add_users_to_group(3)
    assert mock.bodies == [
        {"operation": "update_user", "iduser": "9", "email": "a@b.c"},
        {
            "operation": "create_usergroup",
            "name": "G",
            "identifier": "g",
            "id_parent": 2,
            "endusers": [5],
        },
        {"operation": "update_usergroup", "idusergroup": "3", "name": "H"},
        {"operation": "insert_users", "idusergroup": 3, "admins": [1]},
        {"operation": "remove_users", "idusergroup": 3, "endusers": [5]},
    ]


async def test_device_group_info_and_update() -> None:
    mock = MosyleMock(
        {"/v1/devicegroups": mosyle_ok([{"devicegroup": {"name": "Lab", "udids": ["U1", "U2"]}}])}
    )
    async with make_client(mock) as client:
        info = await client.get_device_group_info(4, security_compliance_status="compliant")
        await client.update_device_group_devices(4, add=["U3"])
        with pytest.raises(MosyleAPIError):
            await client.update_device_group_devices(4)
    assert info.name == "Lab" and info.udids == ["U1", "U2"]
    assert mock.bodies[0] == {
        "operation": "get_info",
        "options": {"iddevicegroup": 4, "security_compliance_status": "compliant"},
    }
    assert mock.bodies[1] == {"operation": "update_devices", "iddevicegroup": 4, "add": ["U3"]}


async def test_lost_mode_and_activation_lock_payloads() -> None:
    mock = MosyleMock({"/v1/lostmode": mosyle_ok([]), "/v1/devices": mosyle_ok([])})
    async with make_client(mock) as client:
        await client.lost_mode("enable", message="Call me", deviceudids=["U1"], phone_number="1")
        await client.set_activation_lock(["U1"], enable=True, lost_message="hi")
        await client.set_activation_lock(["U1"], enable=False, lost_message="ignored")
        with pytest.raises(MosyleAPIError):
            await client.lost_mode("enable", message="x")
    assert mock.bodies == [
        {"operation": "enable", "message": "Call me", "devices": ["U1"], "phone_number": "1"},
        {"operation": "enable_activationlock", "devices": ["U1"], "lost_message": "hi"},
        {"operation": "disable_activationlock", "devices": ["U1"]},
    ]


async def test_custom_attributes_payloads_and_listing() -> None:
    row = {"Name": "Dept", "UniqueID": "dept", "Value": "IT", "LastUpdate": "1733788800"}
    mock = MosyleMock({"/v1/devices": mosyle_ok([{"info": [row]}])})
    async with make_client(mock) as client:
        rows = await client.list_custom_device_attributes(os="mac", name="Dept")
        await client.create_custom_device_attribute(
            os="mac", unique_id="dept", name="Dept", value="IT", deviceudids=["U1"]
        )
        await client.assign_custom_device_attribute(
            os="mac", unique_id="dept", value="HR", deviceudids=["U1"]
        )
        await client.update_custom_device_attribute(
            os="mac", old_unique_id="dept", unique_id="d2", name="Dept", value="IT"
        )
        await client.remove_custom_device_attribute(os="mac", unique_id="dept", deviceudids=["U1"])
        await client.delete_custom_device_attribute(os="mac", unique_id="dept")
    assert rows[0].unique_id == "dept" and rows[0].value == "IT"
    assert rows[0].last_update is not None and rows[0].last_update.startswith("2024")
    assert [b["operation"] for b in mock.bodies] == [
        "list_custom_device_attributes",
        "create_custom_device_attributes",
        "assign_custom_device_attributes",
        "update_custom_device_attributes",
        "remove_custom_device_attributes",
        "delete_custom_device_attribute",
    ]
    assert mock.bodies[0] == {
        "operation": "list_custom_device_attributes",
        "os": "mac",
        "name": "Dept",
    }
    assert mock.bodies[3]["old_unique_id"] == "dept"


async def test_variables_logs_and_cisco_payloads() -> None:
    log = {"action": "login", "username": "a", "action_date": "1", "ip": "1.2.3.4"}
    mock = MosyleMock(
        {
            "/v1/variables": mosyle_ok([]),
            "/v1/adminlogs": mosyle_ok([{"logs": [log]}]),
            "/v1/logsstream": {"status": "OK", "response": {"Login": {"rows": []}}},
            "/v1/ciscoise": mosyle_ok([]),
            "/v1/getciscoise": mosyle_ok([{"x": 1}]),
        }
    )
    async with make_client(mock) as client:
        await client.save_custom_variable(name="V", value="1")
        await client.delete_custom_variable(name="V")
        logs = await client.list_action_logs(page=2, start_date=10, idusers=[1])
        stream = await client.logs_stream(["Login"])
        await client.cisco_ise_update("add", wifimac="aa", serialnumber="S", model="Mac")
        await client.list_cisco_ise()
    assert mock.bodies[0] == {"operation": "save", "name": "V", "value": "1"}
    assert mock.bodies[1] == {"operation": "delete", "name": "V"}
    assert mock.bodies[2] == {
        "page": "2",
        "filter_options": {"start_date": "10", "idusers": [1]},
    }
    assert logs[0].action == "login" and logs[0].ip == "1.2.3.4"
    assert mock.bodies[3] == {"LogType": ["Login"], "page": 1}
    assert stream == {"Login": {"rows": []}}
    assert mock.bodies[4] == {
        "action": "add",
        "wifimac": "aa",
        "serialnumber": "S",
        "model": "Mac",
    }
    assert mock.bodies[5] == {"paging": "0"}


async def test_user_summary_operations_send_flags_and_parse() -> None:
    replies = iter(
        [
            mosyle_ok([{"users": 7}]),
            mosyle_ok([{"types": {"ADMIN": "1", "ENDUSER": "6"}}]),
            mosyle_ok([{"users": [1, 2]}]),
            mosyle_ok([{"users": []}]),
        ]
    )
    mock = MosyleMock(
        {
            "/v1/users": lambda _req: httpx2.Response(200, json=next(replies)),
            "/v1/usergroups": mosyle_ok([{"usergroups": 3}]),
        }
    )
    async with make_client(mock) as client:
        assert await client.count_users(types=["ENDUSER"], name_like="a") == 7
        assert await client.count_users_by_type() == {"ADMIN": 1, "ENDUSER": 6}
        assert await client.list_user_ids() == [1, 2]
        assert await client.count_user_groups() == 3
    assert mock.bodies[0]["options"] == {
        "return_count": True,
        "types": ["ENDUSER"],
        "name_like": "a",
    }
    assert mock.bodies[1]["options"] == {"group_by_types": True}
    assert mock.bodies[2]["options"] == {"return_only_ids": True, "page": 1}
    assert mock.bodies[-1]["operation"] == "list_usergroup"
