"""Typed errors for the Mosyle Business API client.

The API returns plain JSON error objects, not RFC 9457 problem+json. Two
envelope shapes are known from live probes and third-party clients:

- ``{"error": "..."}`` (auth failures, e.g. 401 ``accessToken Required``)
- ``{"status": <code>, "message": "..."}`` (method/routing failures)

Plus an application-level envelope: HTTP 200 with ``{"status": "OK"|"ERROR", ...}``.
"""

from __future__ import annotations

from typing import Any

import httpx2


class MosyleError(Exception):
    """Base error for everything this package raises on purpose.

    ``payload`` keeps the raw decoded JSON body when one was available, so
    callers (and the MCP layer) can surface Mosyle's own error fields.
    """

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        payload: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.payload = payload


class MosyleAuthError(MosyleError):
    """The access token is missing, invalid, expired, or IP-blocked."""


class MosyleAPIError(MosyleError):
    """The API rejected the request or returned a non-OK application status."""


def raise_for_response(response: httpx2.Response) -> None:
    """Map HTTP and application-level failures onto typed errors.

    Mosyle signals auth failures with HTTP 401 and a JSON ``error`` field;
    other non-2xx responses may carry ``message`` or ``error``. A 2xx body
    whose ``status`` field is not ``"OK"`` is an application-level failure
    and also raises :class:`MosyleAPIError`.
    """
    if response.status_code >= 400:
        payload = _safe_json(response)
        message = _error_message(payload) or f"HTTP {response.status_code}"
        if response.status_code == 401:
            raise MosyleAuthError(message, status_code=401, payload=payload) from None
        raise MosyleAPIError(message, status_code=response.status_code, payload=payload) from None

    payload = _safe_json(response)
    if isinstance(payload, dict):
        status = payload.get("status")
        if isinstance(status, str) and status != "OK":
            message = _app_error_message(payload)
            raise MosyleAPIError(
                message, status_code=response.status_code, payload=payload
            ) from None


def _app_error_message(payload: dict[str, Any]) -> str:
    """Best diagnosis for an app-level failure envelope.

    Mosyle puts the real reason in ``response[0].info`` for application-level
    failures (HTTP 200 with ``status: "ERROR"``); fall back to top-level
    ``message``/``error``/``status``.
    """
    response = payload.get("response")
    if isinstance(response, list):
        for entry in response:
            if isinstance(entry, dict):
                info = entry.get("info")
                if isinstance(info, str) and info:
                    return info
    elif isinstance(response, dict):
        info = response.get("info")
        if isinstance(info, str) and info:
            return info
    return str(payload.get("message") or payload.get("error") or payload.get("status"))


def _safe_json(response: httpx2.Response) -> Any:
    try:
        return response.json()
    except (ValueError, UnicodeDecodeError):
        return None


def _error_message(payload: Any) -> str | None:
    if isinstance(payload, dict):
        for key in ("error", "message", "msg"):
            value = payload.get(key)
            if isinstance(value, str) and value:
                return value
    return None
