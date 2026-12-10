"""Unit tests for the Mosyle client against a mocked transport."""

from __future__ import annotations

import base64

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
        devices = await client.list_devices(os="mac", page=0, page_size=100)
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
    assert body["options"]["page"] == 0
    assert body["options"]["page_size"] == 100
    # auth header
    assert mock.requests[0].headers["accesstoken"] == "tok***"


async def test_list_devices_skips_invalid_rows() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([{"devices": [DEVICE_ROW, "not-a-dict", None]}])})
    async with make_client(mock) as client:
        devices = await client.list_devices()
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
        devices = await client.list_all_devices(page_size=500)
    assert [d.identifier for d in devices] == ["U1", "U2"]
    assert call_count["n"] == 3


async def test_list_all_devices_stops_on_repeated_page() -> None:
    row = {**DEVICE_ROW}

    def route(req: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json=mosyle_ok([{"devices": [row]}]))

    mock = MosyleMock({"/v1/devices": route})
    async with make_client(mock) as client:
        devices = await client.list_all_devices()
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
        await client.list_devices()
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
        await client.list_devices()


async def test_401_raises_auth_error() -> None:
    mock = MosyleMock({"/v1/devices": (401, {"error": "accessToken Required"})})
    async with make_client(mock) as client:
        with pytest.raises(MosyleAuthError) as exc_info:
            await client.list_devices()
    assert "accessToken Required" in str(exc_info.value)


async def test_http_error_raises_api_error_with_payload() -> None:
    mock = MosyleMock({"/v1/devices": (500, {"message": "boom"})})
    async with make_client(mock) as client:
        with pytest.raises(MosyleAPIError) as exc_info:
            await client.list_devices()
    assert exc_info.value.status_code == 500
    assert exc_info.value.payload == {"message": "boom"}


async def test_app_level_error_status_raises() -> None:
    mock = MosyleMock(
        {"/v1/devices": (200, {"status": "ERROR", "response": [{"info": "bad token"}]})}
    )
    async with make_client(mock) as client:
        with pytest.raises(MosyleAPIError):
            await client.list_devices()


async def test_lock_device_payload() -> None:
    mock = MosyleMock({"/v1/devices": mosyle_ok([])})
    async with make_client(mock) as client:
        await client.lock_device(["UDID-1"], "123456", message="hold")
    body = mock.bodies[0]
    assert body["operation"] == "lock_device"
    assert body["devices"] == ["UDID-1"]
    assert body["pincode"] == "123456"
    assert body["lockmessage"] == "hold"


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
        "asset_tag": "A-002",
    }


async def test_create_user_payload() -> None:
    mock = MosyleMock({"/v1/users": mosyle_ok([])})
    async with make_client(mock) as client:
        await client.create_user(
            user_id="jane", name="Jane Doe", user_type="ADMIN", email="j@x.com"
        )
    assert mock.bodies[0] == {
        "operation": "create_user",
        "user_id": "jane",
        "type": "ADMIN",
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
        groups = await client.list_device_groups()
        ugroups = await client.list_user_groups()
    assert groups[0].name == "Labs"
    assert ugroups[0].name == "Staff"


async def test_missing_token_raises() -> None:
    with pytest.raises(MosyleAuthError):
        MosyleClient("")


async def test_list_all_devices_handles_one_based_pages() -> None:
    """Page 0 empty but page 1 populated => server is 1-based; walk must restart."""
    call_pages: list[int] = []

    def route(req: httpx2.Request) -> httpx2.Response:
        import json

        body = json.loads(req.content) if req.content else {}
        page = body.get("options", {}).get("page", 0)
        call_pages.append(page)
        if page == 0:
            return httpx2.Response(200, json=mosyle_ok([{"devices": []}]))
        if page >= 3:  # walk terminates once the server reports no more rows
            return httpx2.Response(200, json=mosyle_ok([{"devices": []}]))
        row = {**DEVICE_ROW, "deviceudid": f"U{page}", "serial_number": f"S{page}"}
        return httpx2.Response(200, json=mosyle_ok([{"devices": [row]}]))

    mock = MosyleMock({"/v1/devices": route})
    async with make_client(mock) as client:
        devices = await client.list_all_devices()
    assert [d.identifier for d in devices] == ["U1", "U2"]
    assert call_pages == [0, 1, 1, 2, 3]  # probed 0, probed 1, walk restarted at 1 to empty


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
            await client.list_devices()


async def test_non_json_success_body_raises() -> None:
    mock = MosyleMock({"/v1/devices": lambda req: httpx2.Response(200, text="<html>oops</html>")})
    async with make_client(mock) as client:
        with pytest.raises(MosyleAPIError, match="non-JSON"):
            await client.list_devices()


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
        await asyncio.gather(client.list_devices(), client.list_devices(), client.list_devices())
    assert login_calls["n"] == 1


async def test_login_without_session_token_not_retried() -> None:
    """A 200 /login with no Authorization header must not trigger a login per request."""
    login_calls = {"n": 0}

    def login_route(req: httpx2.Request) -> httpx2.Response:
        login_calls["n"] += 1
        return httpx2.Response(200, json={})  # no Authorization header

    mock = MosyleMock({"/v1/login": login_route, "/v1/devices": mosyle_ok([{"devices": []}])})
    async with make_client(mock, email="admin@example.com", password="pw") as client:
        await client.list_devices()
        await client.list_devices()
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
        devices = await client.list_devices()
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
        await client.list_devices()
    devices = await client.list_devices()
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
        await client.list_devices()  # retry with Basic-style headers 401s again
    devices = await client.list_devices()  # sentinel re-armed: fresh login
    assert devices == []
    assert login_calls["n"] == 3
    await client.aclose()


async def test_device_row_with_int_userid_is_not_dropped() -> None:
    """Mosyle emits some ids as ints; a strict str field would drop the row."""
    row = {**DEVICE_ROW, "userid": 4837209}
    mock = MosyleMock({"/v1/devices": mosyle_ok([{"devices": [row]}])})
    async with make_client(mock) as client:
        devices = await client.list_devices()
    assert len(devices) == 1
    assert devices[0].userid == "4837209"


async def test_device_row_with_overflow_epoch_is_not_dropped() -> None:
    """Out-of-range date_* values degrade to None instead of dropping the row."""
    row = {**DEVICE_ROW, "date_enroll": "99999999999999999999"}
    mock = MosyleMock({"/v1/devices": mosyle_ok([{"devices": [row]}])})
    async with make_client(mock) as client:
        devices = await client.list_devices()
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
