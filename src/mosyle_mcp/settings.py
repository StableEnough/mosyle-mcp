"""Configuration for the Mosyle MCP server, from environment variables.

Required:
    MOSYLE_ACCESS_TOKEN  API token (JWT) from the Mosyle Business admin
                         console (Organization > Integrations > Mosyle API
                         Integration).

Optional:
    MOSYLE_EMAIL         Admin account email. When set together with
                         MOSYLE_PASSWORD, the server logs in via POST /login
                         and uses the session bearer token.
    MOSYLE_PASSWORD      Admin account password.
    MOSYLE_BASE_URL      API base URL (default https://businessapi.mosyle.com/v1).
    MOSYLE_TIMEOUT       Per-request timeout in seconds (default 30).
    MOSYLE_LOGS_ACCESS_TOKEN
                         Separate token for the Logs API (businessapilogs.mosyle.com);
                         enables the logs_stream tool.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass

from .client import DEFAULT_BASE_URL
from .errors import MosyleAuthError


@dataclass(frozen=True, repr=False)
class Settings:
    """Validated server configuration.

    Custom ``__repr__``: the default dataclass repr would print the access
    token and password, so any future logging of this object would leak them.
    """

    access_token: str
    email: str | None = None
    password: str | None = None
    base_url: str = DEFAULT_BASE_URL
    timeout: float = 30.0
    logs_access_token: str | None = None

    def __repr__(self) -> str:
        return (
            f"Settings(base_url={self.base_url!r}, timeout={self.timeout}, "
            f"token_configured={bool(self.access_token)}, "
            f"session_auth={bool(self.email and self.password)})"
        )

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        """Build settings from environment variables (or an override mapping)."""
        source = env if env is not None else os.environ
        token = (source.get("MOSYLE_ACCESS_TOKEN") or "").strip()
        if not token:
            raise MosyleAuthError(
                "MOSYLE_ACCESS_TOKEN is not set. Create an API token in the "
                "Mosyle Business admin console under Organization > Integrations "
                "> Mosyle API Integration, then export it before starting the server."
            )
        # An embedded newline makes h11 echo the whole header value in its error text.
        if not (token.isascii() and token.isprintable()):
            raise MosyleAuthError(
                "MOSYLE_ACCESS_TOKEN contains control or non-ASCII characters; re-copy the token."
            )
        email = (source.get("MOSYLE_EMAIL") or "").strip() or None
        password = source.get("MOSYLE_PASSWORD") or None
        if bool(email) != bool(password):
            raise MosyleAuthError(
                "MOSYLE_EMAIL and MOSYLE_PASSWORD must be set together "
                "(session-based authentication), or both omitted (token-only auth)."
            )
        base_url = (source.get("MOSYLE_BASE_URL") or "").strip() or DEFAULT_BASE_URL
        if not base_url.lower().startswith("https://"):
            raise MosyleAuthError("MOSYLE_BASE_URL must be an https:// URL")
        try:
            timeout = float(source.get("MOSYLE_TIMEOUT") or "30")
        except ValueError as exc:
            raise MosyleAuthError(f"MOSYLE_TIMEOUT must be a number: {exc}") from exc
        if not math.isfinite(timeout) or timeout <= 0:
            raise MosyleAuthError("MOSYLE_TIMEOUT must be a positive finite number")
        logs_token = (source.get("MOSYLE_LOGS_ACCESS_TOKEN") or "").strip() or None
        if logs_token and not (logs_token.isascii() and logs_token.isprintable()):
            raise MosyleAuthError(
                "MOSYLE_LOGS_ACCESS_TOKEN contains control or non-ASCII characters; re-copy it."
            )
        return cls(
            access_token=token,
            email=email,
            password=password,
            base_url=base_url,
            timeout=timeout,
            logs_access_token=logs_token,
        )
