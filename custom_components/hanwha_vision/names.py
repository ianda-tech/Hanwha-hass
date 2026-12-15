"""Display names for per-rule binary sensors.

Unique ids stay ``{serial}_ch{channel}_{kind}_{rule_id}``. Only the visible
name is rewritten, so an existing entity id does not change.
"""

from __future__ import annotations

import re

RULE_LABELS = {
    "line_crossing": "Line crossing",
    "intrusion": "Intrusion",
    "loitering": "Loitering",
    "tailgating": "Tailgating",
    "motion": "Motion",
    "person": "Person",
    "vehicle": "Vehicle",
    "vehicle_car": "Car",
    "vehicle_truck": "Truck",
    "vehicle_bus": "Bus",
    "vehicle_bicycle": "Bicycle",
    "vehicle_motorcycle": "Motorcycle",
    "face": "Face",
    "license_plate": "Licence plate",
    "enter": "Enter",
    "exit": "Exit",
    "appear": "Appear",
}

_PLACEHOLDER_WORD = re.compile(r"^(name|rule|area|zone|line)\d+$")


def human_rule_name(
    kind: str, rule_name: str | None, *, sub_type: str | None = None
) -> str:
    """Turn a camera rule name into a sensor name.

    ``Motion`` plus a rule also called Motion becomes ``Motion zone``.
    ``name1`` and ``ObjectDetectionRule-0`` become a short fallback such as
    ``zone`` or ``object detection``. A real name such as FrontYard is split
    and title-cased.
    """
    label = RULE_LABELS.get(kind, kind.replace("_", " ").title())
    raw = (rule_name or "").strip()
    if _is_placeholder(raw) or not raw or _same(raw, label):
        fallback = _fallback(kind, sub_type, raw)
        if _same(fallback, label):
            return label
        return f"{label} {fallback}"
    pretty = _pretty(raw)
    if _same(pretty, label):
        return f"{label} zone"
    if (sub_type or "") == "ObjectCounting":
        return f"{label} count {pretty}"
    return f"{label} {pretty}"


def canonical_rule_id(rule_id: str | None) -> str | None:
    """Return a stable rule id, or None when the value would mint a new entity.

    Object trackers sometimes send a fresh UUID or a long token per detection.
    Those stay on the aggregate sensor. A numeric area index is normalised so
    ``01`` and ``1`` are the same sensor.
    """
    if rule_id is None:
        return None
    text = str(rule_id).strip()
    if not text or len(text) > 64:
        return None
    if re.fullmatch(r"[0-9a-fA-F-]{32,}", text):
        return None
    if text.isdigit():
        return str(int(text))
    return text


def parse_rule_unique_id(unique_id: str, identifier: str) -> dict[str, object] | None:
    """Recover channel, kind and rule id from a dynamic sensor unique id."""
    prefix = f"{identifier}_ch"
    if not unique_id.startswith(prefix) or ":" not in unique_id:
        return None
    rest = unique_id[len(prefix) :]
    channel_text, separator, remainder = rest.partition("_")
    if not separator or not channel_text.isdigit():
        return None
    parts = remainder.split("_")
    for index, part in enumerate(parts):
        if ":" not in part or index == 0:
            continue
        rule_id = "_".join(parts[index:])
        return {
            "channel": int(channel_text),
            "kind": "_".join(parts[:index]),
            "rule_id": rule_id,
            "rule_name": None,
            "sub_type": part.split(":", 1)[0],
        }
    return None


def _is_placeholder(name: str) -> bool:
    compact = re.sub(r"[^a-z0-9]", "", name.lower())
    if not compact:
        return True
    if _PLACEHOLDER_WORD.match(compact):
        return True
    return compact.endswith("rule") or bool(re.search(r"rule\d+$", compact))


def _pretty(name: str) -> str:
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name)
    spaced = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", spaced)
    spaced = spaced.replace("_", " ").replace("-", " ")
    return " ".join(part.title() for part in spaced.split())


def _fallback(kind: str, sub_type: str | None, raw: str) -> str:
    compact = re.sub(r"[^a-z0-9]", "", f"{sub_type or ''}{raw}".lower())
    if "objectcounting" in compact:
        return "count"
    if "objectdetection" in compact:
        return "object detection"
    if "facedetection" in compact or kind == "face":
        return "detection"
    if "mask" in compact:
        return "mask"
    if "social" in compact:
        return "social distancing"
    return "zone"


def _same(left: str, right: str) -> bool:
    return re.sub(r"[^a-z0-9]", "", left.lower()) == re.sub(
        r"[^a-z0-9]", "", right.lower()
    )
