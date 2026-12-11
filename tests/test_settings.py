"""Tests for settings and error mapping."""

from __future__ import annotations

import httpx2
import pytest

from mosyle_mcp.errors import MosyleAPIError, MosyleAuthError, raise_for_response
from mosyle_mcp.settings import Settings


def test_settings_from_env_requires_token() -> None:
    with pytest.raises(MosyleAuthError, match="MOSYLE_ACCESS_TOKEN"):
        Settings.from_env({})


def test_settings_from_env_minimal() -> None:
    settings = Settings.from_env({"MOSYLE_ACCESS_TOKEN": "tok"})
    assert settings.access_token == "tok"
    assert settings.email is None
    assert settings.base_url == "https://businessapi.mosyle.com/v1"
    assert settings.timeout == 30.0


def test_settings_rejects_half_session_creds() -> None:
    with pytest.raises(MosyleAuthError, match="together"):
        Settings.from_env({"MOSYLE_ACCESS_TOKEN": "tok", "MOSYLE_EMAIL": "a@b.c"})


def test_settings_full() -> None:
    settings = Settings.from_env(
        {
            "MOSYLE_ACCESS_TOKEN": "tok",
            "MOSYLE_EMAIL": "a@b.c",
            "MOSYLE_PASSWORD": "pw",
            "MOSYLE_BASE_URL": "https://example.com/v1",
            "MOSYLE_TIMEOUT": "5",
        }
    )
    assert settings.email == "a@b.c"
    assert settings.base_url == "https://example.com/v1"
    assert settings.timeout == 5.0


def test_settings_rejects_bad_timeout() -> None:
    with pytest.raises(MosyleAuthError, match="MOSYLE_TIMEOUT"):
        Settings.from_env({"MOSYLE_ACCESS_TOKEN": "tok", "MOSYLE_TIMEOUT": "fast"})
    with pytest.raises(MosyleAuthError, match="positive"):
        Settings.from_env({"MOSYLE_ACCESS_TOKEN": "tok", "MOSYLE_TIMEOUT": "-1"})
    with pytest.raises(MosyleAuthError, match="positive"):
        Settings.from_env({"MOSYLE_ACCESS_TOKEN": "tok", "MOSYLE_TIMEOUT": "nan"})


def test_password_whitespace_preserved() -> None:
    settings = Settings.from_env(
        {"MOSYLE_ACCESS_TOKEN": "tok", "MOSYLE_EMAIL": "a@b.c", "MOSYLE_PASSWORD": " pw "},
    )
    assert settings.password == " pw "


def test_settings_rejects_token_with_control_chars() -> None:
    with pytest.raises(MosyleAuthError, match="control") as excinfo:
        Settings.from_env({"MOSYLE_ACCESS_TOKEN": "FAKE-A\nFAKE-B"})
    assert "FAKE" not in str(excinfo.value)


def test_settings_rejects_plain_http_base_url() -> None:
    with pytest.raises(MosyleAuthError, match="https"):
        Settings.from_env({"MOSYLE_ACCESS_TOKEN": "tok", "MOSYLE_BASE_URL": "http://x/v1"})


def test_settings_repr_redacts_secrets() -> None:
    settings = Settings.from_env(
        {"MOSYLE_ACCESS_TOKEN": "sec***", "MOSYLE_EMAIL": "a@b.c", "MOSYLE_PASSWORD": "pw"},
    )
    text = repr(settings)
    assert "sec***" not in text
    assert "pw" not in text
    assert "token_configured=True" in text
    assert "session_auth=True" in text


def test_raise_for_response_non_json_2xx() -> None:
    response = httpx2.Response(200, text="not json")
    raise_for_response(response)  # must not raise


def test_raise_for_response_405_envelope() -> None:
    response = httpx2.Response(405, json={"status": 405, "message": "INVALID_METHOD"})
    with pytest.raises(MosyleAPIError) as exc_info:
        raise_for_response(response)
    assert "INVALID_METHOD" in str(exc_info.value)


def test_settings_empty_timeout_uses_default() -> None:
    settings = Settings.from_env({"MOSYLE_ACCESS_TOKEN": "tok", "MOSYLE_TIMEOUT": ""})
    assert settings.timeout == 30.0
