"""Shared test helpers: a Mosyle API mock via httpx2.MockTransport."""

from __future__ import annotations

from typing import Any

import httpx2

DEVICE_ROW: dict[str, Any] = {
    "deviceudid": "UDID-1",
    "serial_number": "SERIAL-1",
    "device_name": "Lab Mac mini",
    "hostname": "lab-mac-mini",
    "os": "mac",
    "osversion": "15.2",
    "buildversion": "24C101",
    "device_model_name": "Mac mini",
    "userid": "4837209",
    "tags": "lab,macos",
    "asset_tag": "A-001",
    "wifi_mac_address": "aa:bb:cc:dd:ee:ff",
    "ethernet_mac_address": "11:22:33:44:55:66",
    "last_lan_ip": "10.0.0.5",
    "date_last_beat": "1733788800",
    "date_enroll": "1700000000",
    "is_supervised": False,
    "some_future_field": {"nested": True},
}

USER_ROW: dict[str, Any] = {
    "iduser": "4837209",
    "identifier": "jdoe",
    "email": "jdoe@example.com",
    "name": "Jane Doe",
    "type": "ENDUSER",
    "code": "ABC123",
    "is_removed": False,
}


def mosyle_ok(entries: list[dict[str, Any]]) -> dict[str, Any]:
    return {"status": "OK", "response": entries}


class MosyleMock:
    """Routes POST requests to canned responses, recording what was sent."""

    def __init__(self, routes: dict[str, Any] | None = None) -> None:
        self.routes: dict[str, Any] = routes or {}
        self.requests: list[httpx2.Request] = []
        self.bodies: list[dict[str, Any]] = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        try:
            import json

            self.bodies.append(json.loads(request.content) if request.content else {})
        except ValueError:
            self.bodies.append({})
        route = self.routes.get(request.url.path)
        if route is None:
            return httpx2.Response(404, json={"error": "not-found"})
        if callable(route):
            return route(request)
        if isinstance(route, tuple):
            status, payload = route
            return httpx2.Response(status, json=payload)
        return httpx2.Response(200, json=route)

    def client(self) -> httpx2.MockTransport:
        return httpx2.MockTransport(self.handler)
