"""Recording clips and the Media panel hierarchy.

Identifiers carry entry ids, camera ids, and times. They never carry passwords
or session tokens.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

_STAMP = re.compile(r"^\d{8}T\d{6}Z$")
_TIMELINE = re.compile(
    r"^channel\.(\d+)\.(?:result|results)\.(\d+)\.(starttime|endtime|fromdate|todate|type)$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class RecordingClip:
    """One playable span."""

    start: datetime
    end: datetime
    kind: str
    rule_name: str | None = None

    @property
    def duration_seconds(self) -> int:
        return max(0, int((self.end - self.start).total_seconds()))

    def label(self) -> str:
        """Time, zone name, and duration for the Media panel."""
        from .names import human_rule_name

        clock = self.start.astimezone(timezone.utc).strftime("%H:%M")
        if self.kind == "recording" and not self.rule_name:
            title = "Recording"
        else:
            title = human_rule_name(self.kind, self.rule_name)
        return f"{clock} · {title} · {_duration_label(self.duration_seconds)}"


@dataclass(frozen=True)
class CameraRef:
    """One camera under a server, NVR, or on its own."""

    entry_id: str
    camera_id: str
    name: str


@dataclass(frozen=True)
class LibraryRoot:
    """A Wave server, an NVR, or a standalone camera."""

    entry_id: str
    title: str
    cameras: tuple[CameraRef, ...]
    group_cameras: bool = True

    @property
    def single_camera(self) -> bool:
        """A direct camera skips the extra camera folder."""
        return not self.group_cameras and len(self.cameras) == 1


def play_identifier(entry_id: str, camera_id: str, start: datetime, end: datetime) -> str:
    """Identifier for one clip. Safe to put in a media-source URI."""
    return "/".join(
        (
            entry_id,
            camera_id,
            _stamp(start),
            _stamp(end),
        )
    )


def media_uri(entry_id: str, camera_id: str, start: datetime, end: datetime) -> str:
    """Media-source URI for the last-event attribute and the Media panel."""
    return f"media-source://hanwha_vision/{play_identifier(entry_id, camera_id, start, end)}"


def parse_play_identifier(identifier: str) -> tuple[str, str, datetime, datetime] | None:
    """Return entry, camera, start, and end when the identifier is a clip."""
    parts = [part for part in identifier.split("/") if part]
    if len(parts) != 4 or not _STAMP.match(parts[2]) or not _STAMP.match(parts[3]):
        return None
    start = _parse_stamp(parts[2])
    end = _parse_stamp(parts[3])
    if end <= start:
        return None
    return parts[0], parts[1], start, end


def clip_api_path(entry_id: str, camera_id: str, start: datetime, end: datetime) -> str:
    """Home Assistant path that proxies the clip. The browser session authorises it."""
    return f"/api/hanwha_vision/clip/{play_identifier(entry_id, camera_id, start, end)}"


def dates_for(clips: list[RecordingClip]) -> list[str]:
    """Sorted YYYY-MM-DD values, newest first."""
    found = sorted({clip.start.astimezone(timezone.utc).date().isoformat() for clip in clips})
    return list(reversed(found))


def clips_on(clips: list[RecordingClip], day: str) -> list[RecordingClip]:
    """Clips whose start falls on a UTC date, earliest first."""
    selected = [
        clip
        for clip in clips
        if clip.start.astimezone(timezone.utc).date().isoformat() == day
    ]
    return sorted(selected, key=lambda clip: clip.start)


def clips_from_wave_footage(payload: Any) -> list[RecordingClip]:
    """Normalise a Wave ``/footage`` document into recording spans."""
    rows = _rows(payload, ("footage", "periods", "reply", "items"))
    clips: list[RecordingClip] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        start = _epoch_ms(row.get("startTimeMs") or row.get("startTime"))
        if start is None:
            start = _parse_time(row.get("start") or row.get("from"))
        if start is None:
            continue
        duration_ms = row.get("durationMs") or row.get("duration")
        end = _epoch_ms(row.get("endTimeMs") or row.get("endTime"))
        if end is None:
            end = _parse_time(row.get("end") or row.get("to"))
        if end is None and duration_ms not in (None, ""):
            try:
                end = start + timedelta(milliseconds=float(duration_ms))
            except (TypeError, ValueError):
                end = None
        if end is None or end <= start:
            continue
        clips.append(RecordingClip(start=start, end=end, kind="recording"))
    return clips


def clips_from_wave_events(records: list[Any]) -> list[RecordingClip]:
    """Turn Wave analytics or bookmark records into short clips."""
    from .hanwha_wave.events import events_from_wave_records

    clips: list[RecordingClip] = []
    for event in events_from_wave_records(records):
        if event.kind == "unknown" or event.occurred_at is None:
            continue
        start = event.occurred_at
        rule_name = event.attributes.get("rule_name")
        clips.append(
            RecordingClip(
                start=start,
                end=start + timedelta(seconds=15),
                kind=event.kind,
                rule_name=rule_name if isinstance(rule_name, str) else None,
            )
        )
    return clips


def clips_from_sunapi_timeline(flat: dict[str, str]) -> list[RecordingClip]:
    """Normalise ``recording.cgi?msubmenu=timeline`` into spans."""
    grouped: dict[tuple[str, str], dict[str, str]] = {}
    for key, value in flat.items():
        match = _TIMELINE.match(key)
        if match is None:
            continue
        grouped.setdefault((match.group(1), match.group(2)), {})[match.group(3).lower()] = value
    clips: list[RecordingClip] = []
    for fields in grouped.values():
        start = _parse_time(fields.get("starttime") or fields.get("fromdate"))
        end = _parse_time(fields.get("endtime") or fields.get("todate"))
        if start is None or end is None or end <= start:
            continue
        kind = (fields.get("type") or "recording").strip().lower().replace(" ", "_") or "recording"
        clips.append(RecordingClip(start=start, end=end, kind=kind))
    return clips


def _rows(payload: Any, keys: tuple[str, ...]) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in keys:
            if isinstance(payload.get(key), list):
                return payload[key]
    return []


def _epoch_ms(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        millis = float(value)
    except (TypeError, ValueError):
        return _parse_time(value)
    if millis > 10_000_000_000:
        millis = millis / 1000.0
    return datetime.fromtimestamp(millis, tz=timezone.utc)


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _parse_stamp(value: str) -> datetime:
    return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)


def _duration_label(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds}s"
    minutes, remain = divmod(seconds, 60)
    if remain == 0:
        return f"{minutes}m"
    return f"{minutes}m {remain}s"
