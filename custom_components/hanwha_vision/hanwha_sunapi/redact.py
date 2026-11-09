"""Redact credentials, serials and sensitive analytics fields."""

from __future__ import annotations

import re
from typing import Any

REDACTED = "**REDACTED**"

_SENSITIVE_COMPACT = (
    "password",
    "passwd",
    "secret",
    "token",
    "licenseplate",
    "licenceplate",
    "platenumber",
    "platetext",
    "plateascii",
    "faceimage",
)

_EXACT = {"info", "image", "snapshot", "serialnumber", "connectedmacaddress"}


def is_sensitive_key(key: str) -> bool:
    """Whether a SUNAPI field should be dropped from events and diagnostics."""
    compact = re.sub(r"[^a-z0-9]", "", key.lower())
    if compact in _EXACT:
        return True
    return any(fragment in compact for fragment in _SENSITIVE_COMPACT)


def redact_tree(value: Any, replacements: dict[str, str] | None = None) -> Any:
    """Recursively redact sensitive keys and exact secret values."""
    replacements = replacements or {}
    if isinstance(value, dict):
        redacted: dict[str, Any] = {}
        for key, item in value.items():
            if is_sensitive_key(str(key)) or str(key).lower() in {
                "password",
                "username",
                "serial",
                "serial_number",
                "mac",
                "mac_address",
                "unique_id",
            }:
                redacted[str(key)] = REDACTED
            else:
                redacted[str(key)] = redact_tree(item, replacements)
        return redacted
    if isinstance(value, list):
        return [redact_tree(item, replacements) for item in value]
    if isinstance(value, str):
        text = value
        for secret, replacement in replacements.items():
            if secret and secret in text:
                text = text.replace(secret, replacement)
        return text
    return value
