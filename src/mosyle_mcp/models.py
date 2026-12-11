"""Pydantic models for the Mosyle Business API.

Field shapes come from the Markdown mirror of Mosyle's admin-console API
docs. Consequences:

- Models are *lenient by design*: unknown fields are kept in ``extra`` rather
  than dropped or rejected, and field types are ``str | None`` where the docs
  only show examples. A strict model would turn a schema guess into a runtime
  crash on real tenant data.
- Device rows are a flat dict with dozens of keys whose names vary by OS
  family; :class:`Device` exposes a documented subset and preserves
  everything else under ``extra``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
)

OSFamily = Literal["mac", "ios", "tvos", "visionos"]


class _Lenient(BaseModel):
    """Base model: tolerate unknown keys and null-heavy payloads."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    @model_serializer(mode="wrap")
    def _drop_none(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        # Unset fields would otherwise bloat every row of a large inventory with nulls.
        return {k: v for k, v in handler(self).items() if v is not None}


def _epoch_to_iso(value: Any) -> str | None:
    """Mosyle date_* fields are unix epoch seconds (as str or int)."""
    if value is None or value == "":
        return None
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        return None
    if seconds <= 0:
        return None
    try:
        return datetime.fromtimestamp(seconds, tz=UTC).isoformat()
    except (OverflowError, OSError, ValueError):
        # Out-of-range epochs degrade to None like every other bad input;
        # raising here would silently drop the whole device row.
        return None


class Device(_Lenient):
    """A managed Apple device row from the ``list`` operation.

    Only documented fields are declared; every other key the API returned is
    preserved in ``extra`` (``model_extra``).
    """

    deviceudid: str | None = None
    serial_number: str | None = None
    device_name: str | None = None
    # Official docs spell these HostName/LocalHostName/BuildVersion; accept lowercase too.
    hostname: str | None = Field(
        default=None, validation_alias=AliasChoices("hostname", "HostName")
    )
    localhostname: str | None = Field(
        default=None, validation_alias=AliasChoices("localhostname", "LocalHostName")
    )
    os: str | None = None
    osversion: str | None = None
    buildversion: str | None = Field(
        default=None, validation_alias=AliasChoices("buildversion", "BuildVersion")
    )
    device_model: str | None = None
    device_model_name: str | None = None
    model_name: str | None = None
    userid: str | None = None

    status: str | None = None
    device_type: str | None = None
    tags: str | None = None
    asset_tag: str | None = None
    wifi_mac_address: str | None = None
    ethernet_mac_address: str | None = None
    bluetooth_mac_address: str | None = None
    last_lan_ip: str | None = None
    last_ip_beat: str | None = None
    imei: str | None = None
    meid: str | None = None
    carrier: str | None = None
    total_disk: str | None = None
    available_disk: str | None = None
    battery: str | None = None
    is_supervised: bool | None = None
    is_deleted: bool | None = None
    is_muted: bool | None = None
    needosupdate: str | None = None
    lostmode_status: str | None = None
    vpn_status: str | None = None
    # Activation Lock bypass codes unlock stolen devices: parsed, never sent to the model.
    activation_bypass: str | None = Field(default=None, exclude=True)
    activation_bypass_mdm: str | None = Field(default=None, exclude=True)

    date_enroll: str | None = None
    date_last_beat: str | None = None
    date_last_push: str | None = None
    date_lastlogin: str | None = None
    date_info: str | None = None

    @field_validator("deviceudid", "serial_number", "userid", mode="before")
    @classmethod
    def _stringify_ids(cls, value: Any) -> str | None:
        # Mosyle emits some ids (notably userid) as ints; strict str fields
        # would drop the entire row, so coerce instead.
        return None if value is None else str(value)

    @field_validator(
        "date_enroll",
        "date_last_beat",
        "date_last_push",
        "date_lastlogin",
        "date_info",
        mode="before",
    )
    @classmethod
    def _convert_epoch(cls, value: Any) -> str | None:
        return _epoch_to_iso(value)

    @property
    def display_name(self) -> str:
        return (
            self.device_name
            or self.hostname
            or self.serial_number
            or self.deviceudid
            or "(unknown)"
        )

    @property
    def identifier(self) -> str | None:
        """Best available unique id (deviceudid preferred, serial fallback)."""
        return self.deviceudid or self.serial_number


class User(_Lenient):
    """A Mosyle user row from the ``list_users`` operation."""

    iduser: str | None = None
    identifier: str | None = None
    email: str | None = None
    name: str | None = None
    type: str | None = None
    code: str | None = None
    is_removed: bool | None = None

    @property
    def display_name(self) -> str:
        return self.name or self.email or self.identifier or self.iduser or "(unknown)"


class DeviceGroup(_Lenient):
    """A device group row from the ``list_devicegroup`` operation."""

    id: str | None = None
    name: str | None = None
    os: str | None = None
    device_count: int | None = Field(
        default=None, validation_alias=AliasChoices("device_count", "device_numbers")
    )


class UserGroup(_Lenient):
    """A user group row from the ``list_usergroup`` operation."""

    id: str | None = Field(default=None, validation_alias=AliasChoices("id", "idusergroup"))
    name: str | None = None


class LoginResult(_Lenient):
    """Body of ``POST /login``; the session token itself rides in headers."""

    email: str | None = None
    userid: str | None = Field(default=None, validation_alias=AliasChoices("userid", "UserID"))

    @field_validator("userid", mode="before")
    @classmethod
    def _stringify_userid(cls, value: Any) -> str | None:
        # Official docs show a string; accept an int too.
        return None if value is None else str(value)


class OperationResult(_Lenient):
    """Generic result for write operations (update/lock/restart/assign/...).

    Mosyle write operations return ``{"status": "OK", "response": [...]}``
    with shape-dependent content; we surface the raw response entries and
    paging metadata rather than guessing a schema.
    """

    status: str = "OK"
    rows: int | None = None
    page: int | None = None
    page_size: int | None = None
    entries: list[dict[str, Any]] = Field(default_factory=list)

    @field_validator("rows", "page", "page_size", mode="before")
    @classmethod
    def _lenient_int(cls, value: Any) -> int | None:
        # Undocumented write-op envelopes sometimes carry non-int metadata;
        # degrade to None rather than failing a successful API call.
        if isinstance(value, bool) or value is None:
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None


class ServerStatus(_Lenient):
    """Result of the ``mosyle_status`` tool; never contains the token."""

    base_url: str
    session_auth: bool
    token_configured: bool
    timeout: float


class DeviceGroupInfo(_Lenient):
    """Membership of one device group (``get_info``)."""

    name: str | None = None
    udids: list[str] = Field(default_factory=list)


class CustomAttribute(_Lenient):
    """A custom device attribute row (``list_custom_device_attributes``)."""

    name: str | None = Field(default=None, validation_alias=AliasChoices("name", "Name"))
    unique_id: str | None = Field(
        default=None, validation_alias=AliasChoices("unique_id", "UniqueID")
    )
    value: str | None = Field(default=None, validation_alias=AliasChoices("value", "Value"))
    last_update: str | None = Field(
        default=None, validation_alias=AliasChoices("last_update", "LastUpdate")
    )
    source: str | None = Field(default=None, validation_alias=AliasChoices("source", "Source"))
    os: str | None = Field(default=None, validation_alias=AliasChoices("os", "OS"))
    is_deleted: bool | None = Field(
        default=None, validation_alias=AliasChoices("is_deleted", "IsDeleted")
    )

    @field_validator("last_update", mode="before")
    @classmethod
    def _convert_epoch(cls, value: Any) -> str | None:
        return _epoch_to_iso(value)


class ActionLog(_Lenient):
    """One administrative action log row (``/adminlogs``)."""

    action: str | None = None
    details: dict[str, Any] | None = None
    username: str | None = None
    action_date: str | None = None
    ip: str | None = None
