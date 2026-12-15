"""Display names for per-rule binary sensors.

Unique ids stay ``{serial}_ch{channel}_{kind}_{rule_id}``. Only the visible
name is rewritten, so an existing entity id does not change.
"""

from __future__ import annotations

import re

from homeassistant.util import slugify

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


_LEADING_NUMBER = re.compile(r"^\d+\s*[\.\-:)]\s*")
_ZONE_PREFIX = re.compile(r"^(?:front_yard|alfresco)_\d+_")


def camera_object_slug(name: str | None) -> str:
    """Slug for a new entity id.

    The device name keeps its leading number (``5. Garage Entry``). The
    entity id drops that number, and a Wave zone prefix such as
    ``front_yard_2_`` or ``alfresco_3_``, so the id is ``garage_entry`` or
    ``driveway``.
    """
    text = _LEADING_NUMBER.sub("", (name or "").strip())
    slug = slugify(text) or "camera"
    trimmed = _ZONE_PREFIX.sub("", slug)
    return trimmed or slug


def entity_object_id(device_name: str | None, thing: str) -> str:
    """``<camera_slug>_<thing>`` for a newly created entity."""
    thing_slug = slugify(thing) or "entity"
    camera = camera_object_slug(device_name)
    if thing_slug == camera or thing_slug.startswith(f"{camera}_"):
        return thing_slug
    return f"{camera}_{thing_slug}"


_INDEX_NOUN = {
    "line_crossing": "Line",
    "intrusion": "Area",
    "loitering": "Area",
    "enter": "Area",
    "exit": "Area",
    "appear": "Area",
    "tailgating": "Line",
    "motion": "Zone",
    "person": "Area",
    "vehicle": "Area",
    "face": "Area",
}


def human_rule_name(
    kind: str,
    rule_name: str | None,
    *,
    sub_type: str | None = None,
    camera_name: str | None = None,
    rule_id: str | None = None,
) -> str:
    """Turn a configured zone name into the sensor name.

    A camera called Driveway and a line called Gate Line becomes
    ``Driveway Line Crossing - Gate Line``. A line with no name becomes
    ``Line 1``. The unique id is not part of this string.
    """
    label = _kind_label(kind)
    camera = (camera_name or "").strip()
    raw = (rule_name or "").strip()
    pretty = None
    if raw and not _is_placeholder(raw) and not _same(raw, label):
        pretty = _pretty(raw)
        if _same(pretty, label):
            pretty = None
    if (sub_type or "") == "ObjectCounting" and pretty:
        label = f"{label} count"
    index = _index_label(kind, rule_id)
    if pretty:
        tail = pretty
    elif index and camera:
        tail = index
    elif index:
        return f"{label} - {index}"
    else:
        fallback = _fallback(kind, sub_type, raw)
        if fallback == "zone" or _same(fallback, label):
            tail = None
        else:
            tail = " ".join(part.capitalize() for part in fallback.split())
    head = f"{camera} {label}".strip() if camera else label
    if tail:
        return f"{head} - {tail}"
    return head


def _kind_label(kind: str) -> str:
    label = RULE_LABELS.get(kind, kind.replace("_", " ").title())
    return " ".join(part.capitalize() for part in label.split())


def _index_label(kind: str, rule_id: str | None) -> str | None:
    if not rule_id:
        return None
    suffix = str(rule_id).split(":")[-1]
    if not suffix.isdigit():
        return None
    noun = _INDEX_NOUN.get(kind, "Rule")
    return f"{noun} {int(suffix)}"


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
