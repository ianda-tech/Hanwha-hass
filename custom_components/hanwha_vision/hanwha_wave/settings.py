"""Turn Wave advanced camera parameters into the same controls as SUNAPI."""

from __future__ import annotations

from typing import Any

from ..hanwha_sunapi.capabilities import ParameterCapability

# Wave parameter ids we will write. Anything else is ignored.
_NAMES = {
    "daynightmode": ("camera", "DayNightMode"),
    "daynight": ("camera", "DayNightMode"),
    "compensationmode": ("camera", "CompensationMode"),
    "wdrmode": ("camera", "WDRMode"),
    "wdrlevel": ("camera", "WDRLevel"),
    "wdr": ("camera", "WDRMode"),
    "brightness": ("camera", "Brightness"),
    "contrast": ("camera", "Contrast"),
    "sharpness": ("camera", "Sharpness"),
    "saturation": ("camera", "Saturation"),
    "exposuremode": ("camera", "ExposureMode"),
    "defogmode": ("camera", "DefogMode"),
    "defog": ("defog", "Mode"),
    "irmode": ("irled", "Mode"),
    "irledmode": ("camera", "IRLEDMode"),
    "horizontalflip": ("flip", "HorizontalFlip"),
    "verticalflip": ("flip", "VerticalFlip"),
    "encodingtype": ("videoprofile", "EncodingType"),
    "codec": ("videoprofile", "EncodingType"),
    "resolution": ("videoprofile", "Resolution"),
    "framerate": ("videoprofile", "FrameRate"),
    "fps": ("videoprofile", "FrameRate"),
    "bitrate": ("videoprofile", "Bitrate"),
}


def advanced_to_capabilities(
    payload: Any,
) -> tuple[dict[str, dict[str, str]], dict[str, ParameterCapability]]:
    """Read current values and ranges from a Wave advanced-parameter document."""
    views: dict[str, dict[str, str]] = {}
    capabilities: dict[str, ParameterCapability] = {}
    for item in _rows(payload):
        raw_name = str(item.get("id") or item.get("name") or "")
        compact = "".join(character for character in raw_name.lower() if character.isalnum())
        mapped = _NAMES.get(compact)
        if mapped is None:
            continue
        submenu, parameter = mapped
        value = item.get("value", item.get("current"))
        if value in (None, ""):
            continue
        views.setdefault(submenu, {})[f"Channel.0.{parameter}"] = str(value)
        options = _options(item)
        minimum, maximum = _limits(item)
        if not options and minimum is None:
            continue
        spec = ParameterCapability(
            submenu=submenu,
            name=parameter,
            options=tuple(options),
            minimum=minimum,
            maximum=maximum,
        )
        capabilities[spec.key] = spec
    return views, capabilities


def _rows(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []
    rows: list[dict[str, Any]] = []
    groups = payload.get("groups") or payload.get("sections") or []
    if isinstance(groups, list):
        for group in groups:
            if isinstance(group, dict):
                children = group.get("parameters") or group.get("items") or []
                if isinstance(children, list):
                    rows.extend(item for item in children if isinstance(item, dict))
    parameters = payload.get("parameters")
    if isinstance(parameters, list):
        rows.extend(item for item in parameters if isinstance(item, dict))
    elif isinstance(parameters, dict):
        for key, value in parameters.items():
            if isinstance(value, dict):
                rows.append({"id": key, **value})
            else:
                rows.append({"id": key, "value": value})
    return rows


def _options(item: dict[str, Any]) -> list[str]:
    raw = item.get("range") or item.get("options") or item.get("enum") or item.get("values")
    if isinstance(raw, list):
        return [str(part) for part in raw if str(part) != ""]
    if isinstance(raw, str) and raw:
        return [part.strip() for part in raw.replace("|", ",").split(",") if part.strip()]
    return []


def _limits(item: dict[str, Any]) -> tuple[float | None, float | None]:
    minimum = _number(item.get("min", item.get("minimum")))
    maximum = _number(item.get("max", item.get("maximum")))
    return minimum, maximum


def _number(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
