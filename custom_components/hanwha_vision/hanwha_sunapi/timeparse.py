"""Event timestamps that do not depend on the Home Assistant package."""

from __future__ import annotations

import re
from datetime import datetime, timezone

_COMPACT = re.compile(
    r"^(\d{4})(\d{2})(\d{2})[T ](\d{2})(\d{2})(\d{2})(?:\.(\d+))?$"
)
_TIME_ONLY = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?$")


def parse_event_time(value: object) -> datetime | None:
    """Parse a SUNAPI or Wave event time. A time with no date is ignored."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return _from_epoch(float(value))
    text = str(value).strip()
    if not text or _TIME_ONLY.match(text):
        return None
    if text.isdigit():
        return _from_epoch(float(text))
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    if " " in text and "T" not in text:
        text = text.replace(" ", "T", 1)
    compact = _COMPACT.match(text)
    if compact:
        fraction = compact.group(7) or "0"
        text = (
            f"{compact.group(1)}-{compact.group(2)}-{compact.group(3)}T"
            f"{compact.group(4)}:{compact.group(5)}:{compact.group(6)}.{fraction}"
        )
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed


def _from_epoch(number: float) -> datetime | None:
    if number > 10_000_000_000_000:
        number = number / 1_000_000
    elif number > 10_000_000_000:
        number = number / 1000
    if number < 0:
        return None
    try:
        return datetime.fromtimestamp(number, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None
