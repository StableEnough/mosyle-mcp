"""Typed, async client for the Mosyle Business API.

The Mosyle Business API (https://businessapi.mosyle.com/v1) is a POST-per-
operation JSON API. Official docs exist only in the Business admin UI; the
Markdown mirror (github.com/StableEnough/mosyle-business-api-docs) is the
primary source for the shapes encoded here. Third-party clients
(terraform-provider-mosyle, PS-Mosyle, community scripts) fill gaps.

Auth: the API token (a JWT since 2024-02) goes in the ``accesstoken`` HTTP
header. ``POST /login`` with the token plus admin email/password returns a
24-hour session bearer token in the ``Authorization`` response header; the
official docs require that bearer on every other endpoint. HTTP Basic
(``base64(email:password)``) is deprecated by Mosyle and kept only as a
fallback for tenants whose login returns no bearer.
"""

from __future__ import annotations

import asyncio
import base64
import logging
from importlib.metadata import version
from typing import Any

import httpx2
from pydantic import BaseModel

from .errors import MosyleAPIError, MosyleAuthError, raise_for_response
from .models import (
    Device,
    DeviceGroup,
    LoginResult,
    OperationResult,
    OSFamily,
    User,
    UserGroup,
)

DEFAULT_BASE_URL = "https://businessapi.mosyle.com/v1"
VERSION = version("mosyle-mcp")
_USER_AGENT = f"mosyle-mcp/{VERSION}"
# Hard stop for the paginating walk; defense in depth, not reached in practice.
_MAX_WALK_PAGES = 20000


class MosyleClient:
    """Async client for one Mosyle Business tenant.

    Parameters
    ----------
    access_token:
        The API token (JWT) from the Mosyle Business admin console
        (Organization > Integrations > Mosyle API Integration).
    email / password:
        Optional admin account credentials. When provided, the client logs in
        via ``POST /login`` and uses the returned session bearer token for
        operations; when omitted, requests rely on token-only auth.
    base_url:
        Override for regional or self-hosted deployments.
    timeout:
        Per-request timeout in seconds.
    """

    def __init__(
        self,
        access_token: str,
        *,
        email: str | None = None,
        password: str | None = None,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 30.0,
        client: httpx2.AsyncClient | None = None,
    ) -> None:
        if not access_token:
            raise MosyleAuthError("A Mosyle API access token is required")
        self._access_token = access_token
        self._email = email
        self._password = password
        self._base_url = base_url.rstrip("/")
        self._session_bearer: str | None = None
        # Sentinel: /login attempted at least once, even without a session
        # token in the response (Basic-auth fallback tenants).
        self._login_attempted = False
        self._login_lock = asyncio.Lock()
        self._client = client or httpx2.AsyncClient(
            base_url=self._base_url,
            timeout=timeout,
            headers={"User-Agent": _USER_AGENT, "Accept": "application/json"},
            # Pin the redirect posture: following redirects could leak the
            # accesstoken header to a redirect target (httpx2 only strips
            # Authorization on cross-origin redirects). trust_env=False so
            # ambient HTTP(S)_PROXY variables cannot route credentials
            # through an unknown proxy.
            follow_redirects=False,
            trust_env=False,
        )
        if client is not None:
            # Injected clients (tests) keep the redirect invariant; httpx2's
            # trust_env is a read-only property, so env-proxy posture is the
            # caller's responsibility there.
            client.follow_redirects = False
        self._owns_client = client is None

    async def __aenter__(self) -> MosyleClient:
        await self.ensure_session()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def ensure_session(self) -> None:
        """Log in if admin credentials are configured and no session exists.

        Called automatically before the first operation so tools work without
        the caller managing the context manager. Serialized with a lock:
        concurrent first calls must not double-POST /login. The sentinel is
        set only after a successful login, so a transient /login failure is
        retried on the next call instead of wedging session auth; a login
        that succeeds without a session token (Basic-fallback tenants) is
        not retried by this method, though the 401 retry path in ``_post``
        re-arms the sentinel if a later re-login drops the bearer.
        """
        if self._email and self._password and not self._login_attempted:
            async with self._login_lock:
                if not self._login_attempted:
                    await self.login()
                    self._login_attempted = True

    # ------------------------------------------------------------------ auth

    async def login(self) -> LoginResult:
        """Exchange the API token (+ admin credentials) for a session token.

        POST /login with the accesstoken header and an email/password body.
        The session token arrives in the ``Authorization`` response header
        (``Bearer <token>``, valid 24 hours); it is stored and attached to
        subsequent operation requests.
        """
        if not self._email or not self._password:
            raise MosyleAuthError("login requires admin email and password")
        response = await self._send(
            "/login",
            {"accesstoken": self._access_token},
            {"email": self._email, "password": self._password},
        )
        raise_for_response(response)
        auth_header = response.headers.get("Authorization") or response.headers.get("authorization")
        if auth_header:
            self._session_bearer = auth_header.removeprefix("Bearer ").strip()
        body = _json_or_empty(response)
        try:
            return LoginResult.model_validate(body)
        except Exception:  # noqa: BLE001 - lenient by design
            return LoginResult()

    def _auth_headers(self) -> dict[str, str]:
        headers = {"accesstoken": self._access_token}
        if self._session_bearer:
            headers["Authorization"] = f"Bearer {self._session_bearer}"
        elif self._email and self._password:
            basic = base64.b64encode(f"{self._email}:{self._password}".encode()).decode()
            headers["Authorization"] = f"Basic {basic}"
        return headers

    # ------------------------------------------------------------- operations

    async def _send(
        self, path: str, headers: dict[str, str], payload: dict[str, Any]
    ) -> httpx2.Response:
        # Transport errors are not MosyleErrors; the server would mask them to a bare failure.
        try:
            return await self._client.post(path, headers=headers, json=payload)
        except httpx2.TimeoutException:
            raise MosyleAPIError(
                "Mosyle API request timed out; retry, or raise MOSYLE_TIMEOUT"
            ) from None
        except httpx2.TransportError as exc:
            raise MosyleAPIError(f"Could not reach Mosyle API ({type(exc).__name__})") from None

    async def _post(self, path: str, payload: dict[str, Any]) -> Any:
        await self.ensure_session()
        sent_bearer = self._session_bearer
        response = await self._send(path, self._auth_headers(), payload)
        if response.status_code == 401 and sent_bearer is not None:
            # Session token expired: re-login once and retry the operation.
            await self._relogin(sent_bearer)
            response = await self._send(path, self._auth_headers(), payload)
        raise_for_response(response)
        return _json_or_empty(response)

    async def _relogin(self, stale_bearer: str) -> None:
        """Replace an expired session bearer, once across concurrent callers.

        Calls that 401'd on the same bearer queue on the lock; only the first
        logs in, the rest reuse its new bearer. If the re-login yields no
        bearer (or fails), the sentinel stays unset so the next call tries the
        session flow again instead of 401ing forever on Basic auth.
        """
        async with self._login_lock:
            if self._session_bearer != stale_bearer:
                return
            self._session_bearer = None
            self._login_attempted = False
            await self.login()
            self._login_attempted = self._session_bearer is not None

    async def list_devices(
        self,
        *,
        os: OSFamily,
        serial_numbers: list[str] | None = None,
        deviceudids: list[str] | None = None,
        tags: list[str] | None = None,
        models: list[str] | None = None,
        osversions: list[str] | None = None,
        page: int | None = None,
        page_size: int | None = None,
        specific_columns: list[str] | None = None,
    ) -> list[Device]:
        """List one page of devices (``operation: list`` on ``/devices``).

        ``os`` is required by the API (it answers ``Missing key: os``
        otherwise). Pages are 1-based; the server default page size is 50.
        ``specific_columns`` limits each row to those attributes (default all).
        """
        options: dict[str, Any] = {"os": os}
        if serial_numbers:
            options["serial_numbers"] = serial_numbers
        if deviceudids:
            options["deviceudids"] = deviceudids
        if tags:
            options["tags"] = tags
        if models:
            options["models"] = models
        if osversions:
            options["osversions"] = osversions
        if page is not None:
            options["page"] = page
        if page_size is not None:
            options["page_size"] = page_size
        if specific_columns:
            options["specific_columns"] = specific_columns
        body = await self._post("/devices", {"operation": "list", "options": options})
        return _extract_rows(body, "devices", Device)

    async def list_all_devices(
        self,
        *,
        os: OSFamily,
        page_size: int = 500,
        specific_columns: list[str] | None = None,
        limit: int | None = None,
    ) -> list[Device]:
        """Every device of an OS family, walking 1-based pages until an empty one.

        With ``limit``, the walk stops as soon as more than ``limit`` devices
        are collected, so callers can detect an oversized result cheaply.
        """
        options: dict[str, Any] = {"os": os, "page_size": page_size}
        if specific_columns:
            options["specific_columns"] = specific_columns
        return await self._walk_pages("/devices", "list", "devices", Device, options, limit=limit)

    async def _walk_pages[T: BaseModel](
        self,
        path: str,
        operation: str,
        key: str,
        model: type[T],
        options: dict[str, Any],
        *,
        limit: int | None = None,
    ) -> list[T]:
        """Collect all pages of a list operation.

        Mosyle reports no reliable total, so the walk ends on a page with no
        raw rows; a page whose rows all fail validation must not end it, or
        the result is silently truncated. A page identical to the previous
        one (server not advancing) also ends it rather than looping forever.
        """
        collected: list[T] = []
        previous: list[Any] | None = None
        for page in range(1, _MAX_WALK_PAGES + 1):
            body = await self._post(
                path, {"operation": operation, "options": {**options, "page": page}}
            )
            raw = _raw_rows(body, key)
            if not raw or raw == previous:
                return collected
            collected.extend(_validate_rows(raw, key, model))
            if limit is not None and len(collected) > limit:
                return collected
            previous = raw
        _logger.warning(
            "%s %s: hit %d-page walk cap; returning %d rows",
            path,
            operation,
            _MAX_WALK_PAGES,
            len(collected),
        )
        return collected

    async def update_device(
        self,
        serial_number: str,
        *,
        asset_tag: str | None = None,
        notes: str | None = None,
    ) -> OperationResult:
        """Update device fields (``operation: update_device`` on ``/devices``).

        Official docs type ``asset_tag`` as array[string]; one tag is sent.
        """
        payload: dict[str, Any] = {"operation": "update_device", "serialnumber": serial_number}
        if asset_tag is not None:
            payload["asset_tag"] = [asset_tag]
        if notes is not None:
            payload["notes"] = notes
        body = await self._post("/devices", payload)
        return _operation_result(body)

    async def lock_device(
        self, deviceudids: list[str], pin_code: str | None = None, message: str | None = None
    ) -> OperationResult:
        """Lock devices (``operation: lock_device`` on ``/devices``).

        ``pin_code`` is a 6-digit macOS passcode; iOS ignores it and Mosyle
        reuses the last PIN when it is omitted.
        """
        if not deviceudids:
            raise MosyleAPIError("lock_device requires at least one device UDID")
        payload: dict[str, Any] = {"operation": "lock_device", "devices": deviceudids}
        if pin_code is not None:
            payload["pincode"] = pin_code
        if message:
            payload["lockmessage"] = message
        body = await self._post("/devices", payload)
        return _operation_result(body)

    async def restart_devices(
        self, deviceudids: list[str] | None = None, groups: list[str] | None = None
    ) -> OperationResult:
        """Restart devices (``operation: restart_devices`` on ``/devices``).

        Targets come from ``deviceudids``, ``groups`` (device group IDs), or
        both; at least one is required.
        """
        return await self._device_command("restart_devices", deviceudids, groups)

    async def shutdown_devices(
        self, deviceudids: list[str] | None = None, groups: list[str] | None = None
    ) -> OperationResult:
        """Shut down devices (``operation: shutdown_devices`` on ``/devices``).

        Targets come from ``deviceudids``, ``groups`` (device group IDs), or
        both; at least one is required.
        """
        return await self._device_command("shutdown_devices", deviceudids, groups)

    async def wipe_devices(
        self, deviceudids: list[str] | None = None, groups: list[str] | None = None
    ) -> OperationResult:
        """Wipe devices (``operation: wipe_devices`` on ``/devices``).

        Destructive: this erases the device. Requires explicit opt-in by the
        caller (the MCP layer gates this behind a confirm flag). Targets come
        from ``deviceudids``, ``groups`` (device group IDs), or both; at least
        one is required.
        """
        return await self._device_command("wipe_devices", deviceudids, groups)

    async def change_to_limbo(
        self, deviceudids: list[str] | None = None, groups: list[str] | None = None
    ) -> OperationResult:
        """Move devices to limbo (``operation: change_to_limbo`` on ``/devices``).

        Targets come from ``deviceudids``, ``groups`` (device group IDs), or
        both; at least one is required.
        """
        return await self._device_command("change_to_limbo", deviceudids, groups)

    async def _device_command(
        self,
        operation: str,
        deviceudids: list[str] | None,
        groups: list[str] | None,
    ) -> OperationResult:
        if not deviceudids and not groups:
            raise MosyleAPIError(f"{operation} requires device UDIDs or group IDs")
        payload: dict[str, Any] = {"operation": operation}
        if deviceudids:
            payload["devices"] = deviceudids
        if groups:
            payload["groups"] = groups
        body = await self._post("/devices", payload)
        return _operation_result(body)

    async def assign_device_user(self, assignments: list[dict[str, str]]) -> OperationResult:
        """Assign users to devices (``operation: assign_device_user``).

        Each assignment is ``{"iduser": <user id>, "serialnumber": <serial>}``
        per terraform-provider-mosyle.
        """
        if not assignments:
            raise MosyleAPIError("assign_device_user requires at least one assignment")
        body = await self._post(
            "/devices", {"operation": "assign_device_user", "assign": assignments}
        )
        return _operation_result(body)

    async def list_users(self, *, iduser: int | None = None) -> list[User]:
        """All users (``operation: list_users`` on ``/users``), every page."""
        options: dict[str, Any] = {} if iduser is None else {"idusers": [iduser]}
        return await self._walk_pages("/users", "list_users", "users", User, options)

    async def create_user(
        self, *, user_id: str, name: str, email: str | None = None
    ) -> OperationResult:
        """Create an end user (``operation: create_user`` on ``/users``).

        Official docs allow only ``type: ENDUSER``.
        """
        payload: dict[str, Any] = {
            "operation": "create_user",
            "user_id": user_id,
            "type": "ENDUSER",
            "name": name,
        }
        if email:
            payload["email"] = email
        body = await self._post("/users", payload)
        return _operation_result(body)

    async def list_device_groups(self, *, os: OSFamily) -> list[DeviceGroup]:
        """All device groups of an OS family (``list_devicegroup``), every page."""
        return await self._walk_pages(
            "/devicegroups", "list_devicegroup", "devicegroups", DeviceGroup, {"os": os}
        )

    async def list_user_groups(self) -> list[UserGroup]:
        """All user groups (``operation: list_usergroup``), every page."""
        return await self._walk_pages("/usergroups", "list_usergroup", "usergroups", UserGroup, {})


# ------------------------------------------------------------------- helpers


_logger = logging.getLogger(__name__)


def _json_or_empty(response: httpx2.Response) -> Any:
    try:
        return response.json()
    except (ValueError, UnicodeDecodeError):
        if response.content:
            # A 2xx with a non-empty but unparseable body is not a normal
            # empty response; surface it instead of pretending success.
            raise MosyleAPIError(
                f"Mosyle returned a non-JSON response (HTTP {response.status_code})",
                status_code=response.status_code,
            ) from None
        return {}


# Per-entry failure codes from the official docs. Mosyle reports these inside an
# envelope whose top-level status is still "OK"; success codes vary
# (COMMAND_SENT, COMMAND_SENDED, DEVICE_UPDATED, ...), so failures are listed.
_FAILED_STATUSES = frozenset(
    {
        "ERROR",
        "MISSING_DATA",
        "INVALID_DATA",
        "WRONG_DATA",
        "UNKNOWN_COLUMNS",
        "DEVICES_NOTFOUND",
        "NO_DEVICE_UPDATED",
        "USERS_NOTFOUND",
        "USERID_EXISTS",
        "IDUSER_INVALID",
        "USERGROUP_NOTFOUND",
        "USERGROUP_EXISTS",
        "USERGROUPPARENT_NOTFOUND",
    }
)
# For list operations "not found" just means no rows.
_NOT_FOUND_STATUSES = frozenset({"DEVICES_NOTFOUND", "USERS_NOTFOUND", "USERGROUP_NOTFOUND"})


def _raise_for_entries(body: Any, entries: list[dict[str, Any]], *, listing: bool) -> None:
    failed = any(
        entry.get("status") in _FAILED_STATUSES
        and not (listing and entry.get("status") in _NOT_FOUND_STATUSES)
        for entry in entries
    )
    if failed:
        # Describe every entry: a failure may sit beside commands that were sent.
        raise MosyleAPIError(
            "; ".join(_describe_entry(e) for e in entries if "status" in e), payload=body
        )


def _describe_entry(entry: dict[str, Any]) -> str:
    text = str(entry["status"])
    if entry.get("info"):
        text += f": {entry['info']}"
    if entry.get("devices_notfound"):
        text += f" (not found: {', '.join(map(str, entry['devices_notfound']))})"
    return text


def _response_entries(body: Any) -> list[dict[str, Any]]:
    """Flatten Mosyle's ``{"response": [ {...}, ... ]}`` envelope."""
    if not isinstance(body, dict):
        return []
    response = body.get("response")
    entries: list[dict[str, Any]] = []
    if isinstance(response, list):
        for item in response:
            if isinstance(item, dict):
                entries.append(item)
    elif isinstance(response, dict):
        entries.append(response)
    return entries


def _raw_rows(body: Any, key: str) -> list[Any]:
    """Pull unvalidated ``response[*][key]`` items out of the envelope."""
    entries = _response_entries(body)
    _raise_for_entries(body, entries, listing=True)
    raw: list[Any] = []
    for entry in entries:
        candidates = entry.get(key)
        if isinstance(candidates, list):
            raw.extend(candidates)
    return raw


def _validate_rows[T: BaseModel](raw: list[Any], key: str, model: type[T]) -> list[T]:
    """Validate rows, skipping bad ones.

    One malformed row must not abort a tenant-wide inventory. A total skip
    (items present, zero rows parsed) is logged so a renamed key is
    diagnosable instead of looking like an empty fleet.
    """
    rows: list[T] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            rows.append(model.model_validate(item))
        except Exception:  # noqa: BLE001 - lenient by design
            continue
    if raw and not rows:
        _logger.warning(
            "Mosyle response key %r present with %d item(s) but none validated as %s",
            key,
            len(raw),
            model.__name__,
        )
    return rows


def _extract_rows[T: BaseModel](body: Any, key: str, model: type[T]) -> list[T]:
    return _validate_rows(_raw_rows(body, key), key, model)


def _operation_result(body: Any) -> OperationResult:
    entries = _response_entries(body)
    _raise_for_entries(body, entries, listing=False)
    status = body.get("status", "OK") if isinstance(body, dict) else "OK"
    first = entries[0] if entries else {}
    return OperationResult(
        status=str(status),
        rows=first.get("rows"),
        page=first.get("page"),
        page_size=first.get("page_size"),
        entries=entries,
    )
