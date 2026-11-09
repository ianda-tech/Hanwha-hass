"""Multipart event-stream parsing and event normalisation.

Unknown event names are kept (``kind="unknown"``) so the integration can
publish them. Sensitive fields such as plate text are removed first.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Iterable
from datetime import datetime, timezone
from typing import Any

from .models import HanwhaEvent
from .parse import parse_body
from .redact import is_sensitive_key

_CHANNEL = re.compile(r"^Channel\.(\d+)\.(.+)$", re.IGNORECASE)
_SYSTEM = re.compile(r"^SystemEvent\.(.+)$", re.IGNORECASE)
_RULE = re.compile(
    r"^(?P<head>.+?)\.(?:RegionID|LineID|DefinedAreaID|ROIID)\.(?P<id>\d+)$",
    re.IGNORECASE,
)
_ALARM = re.compile(r"^Alarm(Input|Output)\.(\d+)$", re.IGNORECASE)
_BOUNDARY = re.compile(r'boundary="?([^";]+)"?', re.IGNORECASE)

_DIRECT = {
    "motiondetection": "motion",
    "tampering": "tamper",
    "tamperingdetection": "tamper",
    "defocusdetection": "defocus",
    "fogdetection": "fog",
    "audiodetection": "audio",
    "shockdetection": "shock",
    "facedetection": "face",
    "maskdetection": "mask",
    "parkingdetection": "parking",
    "videoloss": "video_loss",
    "sdfail": "sd_fail",
    "sdfull": "sd_full",
    "tracking": "tracking",
    "changedconfiguri": "config_change",
    "attributeupdate": "attribute_update",
    "configchange": "config_change",
    "casetampering": "case_tamper",
    "powerreboot": "system_reboot",
    "fwupdate": "system_firmware",
}

_OBJECT = {
    "person": "person",
    "human": "person",
    "vehicle": "vehicle",
    "face": "face",
    "licenseplate": "license_plate",
    "licenceplate": "license_plate",
}

_VEHICLE = {
    "bicycle": "vehicle_bicycle",
    "car": "vehicle_car",
    "motorcycle": "vehicle_motorcycle",
    "bus": "vehicle_bus",
    "truck": "vehicle_truck",
}

_AUDIO = {
    "scream": "audio_scream",
    "gunshot": "audio_gunshot",
    "explosion": "audio_explosion",
    "glassbreak": "audio_glass_break",
}

_VIDEO = {
    "passing": "line_crossing",
    "linecrossing": "line_crossing",
    "intrusion": "intrusion",
    "entering": "enter",
    "enter": "enter",
    "exiting": "exit",
    "exit": "exit",
    "appearing": "appear",
    "appear": "appear",
    "disappearing": "disappear",
    "disappear": "disappear",
    "loitering": "loitering",
}

_APP_EVENT = {
    "objectdetection": "object_detection",
    "ivaarea": "intrusion",
    "linecrossing": "line_crossing",
    "slipandfalldetection": "slip_and_fall",
    "crowdcountchanged": "crowd",
}

# One-shot analytics may repeat state=true for a new occurrence.
ONE_SHOT_KINDS = frozenset(
    {
        "line_crossing",
        "enter",
        "exit",
        "appear",
        "disappear",
        "intrusion",
        "loitering",
        "slip_and_fall",
        "crowd",
    }
)


class EventDeduper:
    """Drop repeated states while keeping a new one-shot occurrence."""

    def __init__(self) -> None:
        self._last: dict[tuple[Any, ...], tuple[bool | None, str | None]] = {}

    def allow(self, event: HanwhaEvent) -> bool:
        """Return True when the event should be forwarded."""
        stamp = event.occurred_at.isoformat() if event.occurred_at else None
        signature = (event.state, stamp)
        previous = self._last.get(event.dedupe_key)
        self._last[event.dedupe_key] = signature
        if previous is None:
            return True
        if event.kind in ONE_SHOT_KINDS:
            return previous != signature
        return previous[0] != event.state


def boundary_from_content_type(content_type: str) -> bytes | None:
    """Read the multipart boundary token from a Content-Type header."""
    match = _BOUNDARY.search(content_type)
    if not match:
        return None
    token = match.group(1).strip().strip('"')
    if not token:
        return None
    return token.encode("ascii", "ignore")


def parse_event_document(body: bytes, content_type: str = "") -> list[HanwhaEvent]:
    """Parse one event part, either SchemaBased JSON or key=value text."""
    if not body or not body.strip():
        return []
    payload, _text, flat = parse_body(body, content_type)
    if isinstance(payload, dict) and "EventStatus" in payload:
        items = payload["EventStatus"]
        if isinstance(items, dict):
            items = [items]
        events: list[HanwhaEvent] = []
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    events.extend(events_from_schema_item(item))
        return events
    if isinstance(payload, dict) and (
        "EventName" in payload or "eventName" in payload
    ):
        return events_from_schema_item(payload)
    if flat:
        return events_from_flat(flat)
    return []


def events_from_schema_item(item: dict[str, Any]) -> list[HanwhaEvent]:
    """Normalise one object from an ``EventStatus`` array."""
    name = str(item.get("EventName") or item.get("eventName") or "Unknown")
    source = item.get("Source") if isinstance(item.get("Source"), dict) else {}
    data = item.get("Data") if isinstance(item.get("Data"), dict) else {}
    if not isinstance(source, dict):
        source = {}
    if not isinstance(data, dict):
        data = {}
    channel = _optional_int(source.get("Channel"))
    occurred = _parse_time(item.get("Time") or data.get("Time"))
    state = _as_bool(data.get("State"))
    if state is None and "Status" in data:
        state = _as_bool(data.get("Status"))
    attributes, redacted = _public_attributes(source, data)
    if redacted:
        attributes = {**attributes, "sensitive_redacted": True}
    rule_id = _schema_rule_id(source, data)
    kinds = _kinds_for_schema(name, source, data)
    if not kinds:
        kinds = [("unknown", name, None)]
    return [
        HanwhaEvent(
            event_name=name,
            kind=kind,
            channel=channel,
            state=state,
            rule_id=item_rule if item_rule is not None else rule_id,
            sub_type=sub_type,
            occurred_at=occurred,
            attributes=dict(attributes),
        )
        for kind, sub_type, item_rule in kinds
    ]


def events_from_flat(flat: dict[str, str]) -> list[HanwhaEvent]:
    """Normalise a key=value event part."""
    occurred = _parse_time(flat.get("Timestamp") or flat.get("Time"))
    rows: list[tuple[int | None, str, str]] = []
    for key, value in flat.items():
        channel_match = _CHANNEL.match(key)
        if channel_match:
            rows.append((int(channel_match.group(1)), channel_match.group(2), value))
            continue
        system_match = _SYSTEM.match(key)
        if system_match:
            rows.append((None, "SystemEvent." + system_match.group(1), value))
            continue
        leaf = key.rsplit(".", 1)[-1]
        if leaf.lower() in {"changedconfiguri", "attributeupdate"}:
            rows.append((None, leaf, value))

    specific_heads = set()
    parsed: list[tuple[int | None, str, str | None, str | None, str]] = []
    for channel, path, value in rows:
        rule = _RULE.match(path)
        if rule:
            specific_heads.add((channel, rule.group("head").lower()))
            parsed.append(
                (channel, rule.group("head"), rule.group("id"), None, value)
            )
        else:
            parsed.append((channel, path, None, None, value))

    events: list[HanwhaEvent] = []
    for channel, path, rule_id, _unused, value in parsed:
        if rule_id is None and (channel, path.lower()) in specific_heads:
            continue
        if path.lower().endswith(".level"):
            continue
        state = _as_bool(value)
        if state is None:
            continue
        kind, sub_type, alarm_rule = _kind_from_path(path)
        events.append(
            HanwhaEvent(
                event_name=path,
                kind=kind,
                channel=channel,
                state=state,
                rule_id=rule_id or alarm_rule,
                sub_type=sub_type,
                occurred_at=occurred,
                attributes={},
            )
        )
    return events


async def iter_multipart(
    chunks: AsyncIterator[bytes], boundary: bytes
) -> AsyncIterator[tuple[dict[str, str], bytes]]:
    """Yield ``(headers, body)`` for a multipart SUNAPI stream.

    Empty keep-alive parts are still yielded; callers skip blank bodies.
    Parts split across chunks are buffered until the next boundary arrives.
    """
    delimiter = b"--" + boundary
    buffer = bytearray()
    async for chunk in chunks:
        if not chunk:
            continue
        buffer.extend(chunk)
        parts, ended = pop_parts(buffer, delimiter)
        for headers, body in parts:
            yield headers, body
        if ended:
            return
        if len(buffer) > 8_000_000:
            raise ValueError("SUNAPI event part exceeded 8 MB")


def pop_parts(
    buffer: bytearray, delimiter: bytes
) -> tuple[list[tuple[dict[str, str], bytes]], bool]:
    """Remove complete parts from ``buffer``. The bool is the closing boundary."""
    parts: list[tuple[dict[str, str], bytes]] = []
    ended = False
    while True:
        start = buffer.find(delimiter)
        if start < 0:
            keep = max(len(delimiter) - 1, 0)
            if keep and len(buffer) > keep:
                del buffer[:-keep]
            elif not keep:
                buffer.clear()
            break
        if start > 0:
            del buffer[:start]
        after = len(delimiter)
        if len(buffer) < after + 2:
            break
        if buffer[after : after + 2] == b"--":
            del buffer[: after + 2]
            ended = True
            break
        line_end = _line_break(buffer, after)
        if line_end is None:
            break
        header_end, header_sep = _header_end(buffer, line_end)
        if header_end is None or header_sep is None:
            break
        next_boundary = buffer.find(delimiter, header_end + header_sep)
        if next_boundary < 0:
            break
        header_blob = bytes(buffer[line_end:header_end])
        body = bytes(buffer[header_end + header_sep : next_boundary])
        if body.endswith(b"\r\n"):
            body = body[:-2]
        elif body.endswith(b"\n"):
            body = body[:-1]
        parts.append((_parse_headers(header_blob), body))
        del buffer[:next_boundary]
    return parts, ended


def _kinds_for_schema(
    name: str, source: dict[str, Any], data: dict[str, Any]
) -> list[tuple[str, str | None, str | None]]:
    """Return ``(kind, sub_type, rule_id)`` entries for one schema event."""
    normalized = _compact(name)
    if normalized == "opensdk" or name.lower() == "opensdk":
        return _opensdk_kinds(source, data)
    if normalized == "opensdkappstatus":
        return [("wiseai_status", str(source.get("AppID") or "WiseAI"), None)]
    if name.lower().startswith("objectdetection"):
        return _object_kinds(name, data)
    if name.lower().startswith("audioanalytics"):
        suffix = name.split(".", 1)[1] if "." in name else ""
        kind = _AUDIO.get(_compact(suffix))
        return [(kind or "audio", suffix or None, None)]
    if name.lower().startswith("videoanalytics"):
        suffix = name.split(".", 1)[1] if "." in name else ""
        kind = _VIDEO.get(_compact(suffix), "unknown")
        return [(kind, suffix or None, None)]
    alarm = _ALARM.match(name)
    if alarm:
        kind = "alarm_input" if alarm.group(1).lower() == "input" else "alarm_output"
        return [(kind, None, alarm.group(2))]
    if name.lower().startswith("systemevent."):
        suffix = name.split(".", 1)[1]
        mapped = _DIRECT.get(_compact(suffix))
        return [(mapped or "unknown", suffix, None)]
    mapped = _DIRECT.get(normalized)
    if mapped:
        return [(mapped, None, None)]
    return [("unknown", name, None)]


def _opensdk_kinds(
    source: dict[str, Any], data: dict[str, Any]
) -> list[tuple[str, str | None, str | None]]:
    app_event = str(source.get("AppEvent") or data.get("AppEvent") or "")
    mapped = _APP_EVENT.get(_compact(app_event))
    object_kinds = _object_type_kinds(data)
    results: list[tuple[str, str | None, str | None]] = []
    if mapped == "object_detection" and object_kinds:
        results.extend((kind, app_event or kind, None) for kind in object_kinds)
    elif mapped:
        results.append((mapped, app_event or None, None))
        results.extend((kind, app_event or kind, None) for kind in object_kinds)
    elif object_kinds:
        results.extend((kind, app_event or kind, None) for kind in object_kinds)
    elif app_event:
        results.append(("unknown", app_event, None))
    else:
        results.append(("unknown", "OpenSDK", None))
    return results


def _object_kinds(
    name: str, data: dict[str, Any]
) -> list[tuple[str, str | None, str | None]]:
    suffix = ""
    if "." in name:
        suffix = name.split(".", 1)[1]
    direct = _OBJECT.get(_compact(suffix))
    if direct:
        return [(direct, suffix, None)]
    kinds = _object_type_kinds(data)
    if kinds:
        return [(kind, kind, None) for kind in kinds]
    return [("object_detection", None, None)]


def _object_type_kinds(data: dict[str, Any]) -> list[str]:
    kinds: list[str] = []
    raw_types = data.get("ObjectTypes") or data.get("ObjectType") or ""
    if isinstance(raw_types, (list, tuple)):
        parts = [str(item) for item in raw_types]
    else:
        parts = [part.strip() for part in str(raw_types).split(",")]
    for part in parts:
        kind = _OBJECT.get(_compact(part))
        if kind and kind not in kinds:
            kinds.append(kind)
    details = data.get("ObjectTypeDetails") or ""
    detail_text = details if isinstance(details, str) else ",".join(
        str(item) for item in details
    )
    for part in detail_text.split(","):
        leaf = part.strip().rsplit(".", 1)[-1]
        kind = _VEHICLE.get(_compact(leaf))
        if kind and kind not in kinds:
            kinds.append(kind)
    return kinds


def _kind_from_path(path: str) -> tuple[str, str | None, str | None]:
    alarm = _ALARM.match(path)
    if alarm:
        kind = "alarm_input" if alarm.group(1).lower() == "input" else "alarm_output"
        return kind, None, alarm.group(2)
    lowered = path.lower()
    if lowered.startswith("objectdetection"):
        suffix = path.split(".", 1)[1] if "." in path else ""
        kind = _OBJECT.get(_compact(suffix))
        if kind:
            return kind, suffix, None
        return "object_detection", suffix or None, None
    if lowered.startswith("videoanalytics."):
        suffix = path.split(".", 1)[1]
        head = suffix.split(".", 1)[0]
        return _VIDEO.get(_compact(head), "unknown"), head, None
    if lowered.startswith("audioanalytics."):
        suffix = path.split(".", 1)[1]
        head = suffix.split(".", 1)[0]
        return _AUDIO.get(_compact(head), "audio"), head, None
    if lowered.startswith("opensdk."):
        leaf = path.rsplit(".", 1)[-1]
        mapped = _APP_EVENT.get(_compact(leaf))
        return (mapped or "unknown"), leaf, None
    if lowered.startswith("systemevent."):
        suffix = path.split(".", 1)[1]
        mapped = _DIRECT.get(_compact(suffix))
        return (mapped or "unknown"), suffix, None
    head = path.split(".", 1)[0]
    mapped = _DIRECT.get(_compact(head))
    if mapped:
        return mapped, None, None
    mapped = _DIRECT.get(_compact(path))
    if mapped:
        return mapped, None, None
    return "unknown", path, None


def _schema_rule_id(source: dict[str, Any], data: dict[str, Any]) -> str | None:
    for key in ("ROIID", "LineID", "DefinedAreaID", "RegionID", "RuleID", "AreaID"):
        if key in source and source[key] not in (None, ""):
            return str(source[key])
        if key in data and data[key] not in (None, ""):
            return str(data[key])
    return None


def _public_attributes(
    source: dict[str, Any], data: dict[str, Any]
) -> tuple[dict[str, Any], bool]:
    attributes: dict[str, Any] = {}
    redacted = False
    for bucket in (source, data):
        for key, value in bucket.items():
            if is_sensitive_key(str(key)):
                redacted = True
                continue
            if key in {"Channel", "State", "Time"}:
                continue
            attributes[str(key)] = value
    return attributes, redacted


def _parse_headers(blob: bytes) -> dict[str, str]:
    headers: dict[str, str] = {}
    for line in blob.decode("utf-8", errors="replace").splitlines():
        if ":" not in line:
            continue
        name, value = line.split(":", 1)
        headers[name.strip().lower()] = value.strip()
    return headers


def _line_break(buffer: bytearray, start: int) -> int | None:
    if buffer[start : start + 2] == b"\r\n":
        return start + 2
    if buffer[start : start + 1] == b"\n":
        return start + 1
    return None


def _header_end(buffer: bytearray, start: int) -> tuple[int | None, int | None]:
    windows = buffer.find(b"\r\n\r\n", start)
    if windows >= 0:
        return windows, 4
    unix = buffer.find(b"\n\n", start)
    if unix >= 0:
        return unix, 2
    return None, None


def _parse_time(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _as_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    text = str(value).strip().lower()
    if text in {"true", "1", "on", "active", "running"}:
        return True
    if text in {"false", "0", "off", "idle", "normal", "inactive", "clear"}:
        return False
    return None


def _optional_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _compact(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def dedupe_events(events: Iterable[HanwhaEvent]) -> list[HanwhaEvent]:
    """Apply :class:`EventDeduper` to a finite list."""
    deduper = EventDeduper()
    return [event for event in events if deduper.allow(event)]
