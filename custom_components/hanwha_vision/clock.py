"""Event times and setting a camera clock.

A Hanwha camera with no NTP starts at 2000-01-01 when it boots and then
runs. The time of day in a year-2000 event is real; the year is the
camera's unset clock, not a parser that dropped the date.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .hanwha_sunapi.timeparse import parse_event_time

__all__ = ["assess_clock", "parse_event_time", "posix_timezone"]

_EARLIEST = datetime(2020, 1, 1, tzinfo=timezone.utc)
_DRIFT = timedelta(minutes=5)


def assess_clock(
    reported: datetime | None, received: datetime
) -> tuple[datetime, timedelta | None, bool]:
    """Return the time to store, the drift, and whether the clock is wrong.

    An implausible device time (before 2020, or more than five minutes from
    Home Assistant) is replaced with the time the event was received.
    """
    if reported is None:
        return received, None, False
    moment = reported if reported.tzinfo else reported.replace(tzinfo=received.tzinfo)
    drift = moment - received
    if moment.astimezone(timezone.utc) < _EARLIEST or abs(drift) > _DRIFT:
        return received, drift, True
    return moment, drift, False


def posix_timezone(zone_name: str, moment: datetime) -> str:
    """POSIX offset for the current local time. ``GMT-11`` means UTC+11."""
    try:
        offset = moment.astimezone(ZoneInfo(zone_name)).utcoffset()
    except Exception:
        offset = None
    minutes = int((offset or timedelta(0)).total_seconds() // 60)
    hours = -(minutes // 60)
    if hours < 0:
        return f"GMT{hours}"
    return f"GMT+{hours}"

