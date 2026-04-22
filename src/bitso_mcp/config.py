"""Global configuration and safety mode for the Bitso MCP server."""

from __future__ import annotations

import os
from typing import Literal

Mode = Literal["readonly", "paper", "live"]

_VALID_MODES: tuple[str, ...] = ("readonly", "paper", "live")


def get_mode() -> Mode:
    """Return the current Bitso MCP operating mode.

    Controlled by the BITSO_MODE environment variable. Defaults to
    "readonly" when unset or invalid to fail safe.
    """
    raw = (os.environ.get("BITSO_MODE") or "readonly").strip().lower()
    if raw not in _VALID_MODES:
        return "readonly"
    return raw  # type: ignore[return-value]


def is_readonly() -> bool:
    return get_mode() == "readonly"


def is_paper() -> bool:
    return get_mode() == "paper"


def is_live() -> bool:
    return get_mode() == "live"


_TRUE_VALUES: frozenset[str] = frozenset({"1", "true", "yes", "on"})


def is_live_enabled() -> bool:
    """Second safety switch for real trading execution.

    Even when ``BITSO_MODE=live``, any real write/trading call must also
    pass this gate. Controlled by ``BITSO_ENABLE_LIVE``; defaults to False.
    Accepted truthy values (case-insensitive): 1, true, yes, on.
    """
    raw = (os.environ.get("BITSO_ENABLE_LIVE") or "").strip().lower()
    return raw in _TRUE_VALUES


def get_api_key() -> str | None:
    return os.environ.get("BITSO_API_KEY")


def get_api_secret() -> str | None:
    return os.environ.get("BITSO_API_SECRET")


def get_base_url() -> str:
    return os.environ.get("BITSO_BASE_URL", "https://api.bitso.com").rstrip("/")
