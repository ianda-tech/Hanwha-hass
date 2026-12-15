"""Map a Wave event-log record onto the same kinds as a SUNAPI event."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from ..hanwha_sunapi.events import _classify_analytic
from ..hanwha_sunapi.models import HanwhaEvent
from ..names import canonical_rule_id

_DIRECT = {
    "cameramotionevent": "motion",
    "motion": "motion",
    "camerainputevent": "alarm_input",
    "alarminput": "alarm_input",
    "audioanalytics": "audio",
    "sound": "audio",
}


def rules_from_analytics(payload: Any) -> list[tuple[str, str, str]]:
    """Return kind, rule id and configured name from a Wave analytics document."""
    rows = payload if isinstance(payload, list) else []
    if isinstance(payload, dict):
        rows = payload.get("rules") or payload.get("items") or payload.get("reply") or []
    found: list[tuple[str, str, str]] = []
    if not isinstance(rows, list):
        return found
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = row.get("name") or row.get("ruleName")
        if not isinstance(name, str) or not name.strip():
            continue
        rule_id = str(row.get("id") or row.get("ruleId") or row.get("index") or "")
        if not rule_id:
            continue
        kind_text = str(row.get("type") or row.get("eventType") or name)
        kinds = _kinds(
            "".join(character for character in kind_text.lower() if character.isalnum()),
            kind_text,
        )
        kind = next((item for item in kinds if item != "unknown"), "line_crossing")
        found.append((kind, rule_id, name.strip()))
    return found


def events_from_wave_records(
    records: list[Any], *, channel: int = 0
) -> list[HanwhaEvent]:
    """Convert Wave event records for one camera."""
    events: list[HanwhaEvent] = []
    for record in records:
        if isinstance(record, dict):
            events.extend(_one(record, channel))
    return events


def _one(record: dict[str, Any], channel: int) -> list[HanwhaEvent]:
    params = _params(record.get("eventParams") or record.get("params") or {})
    event_type = str(record.get("eventType") or record.get("type") or "wave")
    compact = "".join(character for character in event_type.lower() if character.isalnum())
    state = _state(record, params)
    occurred = _time(record)
    text_bits = [
        str(params.get(key) or "")
        for key in ("objectType", "caption", "description", "eventType", "analyticsEventType", "ruleName")
    ]
    text_bits.append(event_type)
    kinds = _kinds(compact, " ".join(text_bits))
    rule_name = params.get("ruleName") or params.get("rule") or params.get("caption")
    attributes: dict[str, Any] = {"wave_event_type": event_type}
    if isinstance(rule_name, str) and rule_name and rule_name not in kinds:
        attributes["rule_name"] = rule_name
    explicit_off = _explicit_off(record, params)
    pulse = state is True and not explicit_off
    return [
        HanwhaEvent(
            event_name=f"Wave.{event_type}",
            kind=kind,
            channel=channel,
            state=state,
            rule_id=_rule_id(params),
            sub_type=event_type,
            occurred_at=occurred,
            attributes=attributes,
            pulse=pulse,
        )
        for kind in kinds
    ]


def _kinds(compact: str, text: str) -> list[str]:
    direct = _DIRECT.get(compact)
    found: list[str] = []
    if direct:
        found.append(direct)
    for token in text.replace("/", " ").replace("_", " ").replace(".", " ").split():
        kind = _classify_analytic(token)
        if kind and kind not in found and kind != "object_detection":
            found.append(kind)
    if not found:
        found.append("unknown")
    return found


def _rule_id(params: dict[str, Any]) -> str | None:
    raw = params.get("ruleId") or params.get("ruleIndex") or params.get("ruleID")
    if raw in (None, ""):
        return None
    return canonical_rule_id(str(raw))


def _params(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip().startswith("{"):
        try:
            parsed = json.loads(value)
        except ValueError:
            return {"caption": value}
        if isinstance(parsed, dict):
            return parsed
    if isinstance(value, str) and value:
        return {"caption": value}
    return {}


def _state(record: dict[str, Any], params: dict[str, Any]) -> bool:
    raw = record.get("eventState", params.get("state", params.get("eventState", "active")))
    return str(raw).strip().lower() not in {"inactive", "stopped", "stop", "off", "0", "false"}


def _explicit_off(record: dict[str, Any], params: dict[str, Any]) -> bool:
    raw = record.get("eventState", params.get("state", params.get("eventState")))
    if raw in (None, ""):
        return False
    return str(raw).strip().lower() in {"inactive", "stopped", "stop", "off", "0", "false"}


def _time(record: dict[str, Any]) -> datetime | None:
    raw = record.get("eventTimestampUsec") or record.get("timestamp") or record.get("eventTimestamp")
    if raw in (None, ""):
        return None
    try:
        number = float(raw)
    except (TypeError, ValueError):
        return None
    if number > 10_000_000_000_000:
        number = number / 1_000_000
    elif number > 10_000_000_000:
        number = number / 1000
    return datetime.fromtimestamp(number, tz=timezone.utc)
