"""Event times and setting a camera clock.

A Hanwha camera with no NTP starts at 2000-01-01 when it boots and then
runs. The time of day in a year-2000 event is real; the year is the
camera's unset clock, not a parser that dropped the date.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .hanwha_sunapi.timeparse import parse_event_time

__all__ = ["assess_clock", "default_ntp_server", "parse_event_time", "posix_timezone"]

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


def default_ntp_server(route_text: str | None = None) -> str:
    """NTP server the camera can reach.

    The Home Assistant host's gateway is used when the routing table names
    one. Otherwise the Australian pool. The Wave server address is not an
    NTP server, so a camera pointed at it returns to 2000-01-01 after a reboot.
    """
    gateway = _gateway(route_text)
    if gateway and gateway != "0.0.0.0":
        return gateway
    return "au.pool.ntp.org"


def _gateway(route_text: str | None) -> str | None:
    if route_text is None:
        try:
            with open("/proc/net/route", encoding="ascii") as handle:
                route_text = handle.read()
        except OSError:
            return None
    for line in route_text.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 3 or fields[1] != "00000000":
            continue
        try:
            raw = int(fields[2], 16)
        except ValueError:
            continue
        return ".".join(str((raw >> (8 * index)) & 0xFF) for index in range(4))
    return None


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

