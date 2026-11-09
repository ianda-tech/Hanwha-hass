"""Conservative ranges used when attributes.cgi yields nothing.

These match the published SUNAPI values for WiseNet X and P cameras
(XNO/PNO and the same image CGI). A control is still created only when the
live view has that setting. Diagnostics mark the set as ``fallback``.
"""

from __future__ import annotations

import re

from .capabilities import ParameterCapability

_RESOLUTION = re.compile(r"^\d{2,5}x\d{2,5}$", re.IGNORECASE)
_LIST_LEAVES = frozenset(
    {
        "supportedresolutions",
        "resolutionlist",
        "availableresolutions",
        "supportedresolution",
        "resolutionoptions",
        "possibleresolutions",
    }
)


def _enum(submenu: str, name: str, options: tuple[str, ...]) -> ParameterCapability:
    return ParameterCapability(submenu=submenu, name=name, options=options)


def _span(
    submenu: str, name: str, minimum: float, maximum: float
) -> ParameterCapability:
    return ParameterCapability(
        submenu=submenu, name=name, minimum=minimum, maximum=maximum
    )


# Documented X/P image and profile limits. Not guessed per serial.
_CATALOG: tuple[ParameterCapability, ...] = (
    _enum("camera", "DayNightMode", ("Auto", "Color", "BW")),
    _enum("camera", "CompensationMode", ("Off", "BLC", "HLC", "WDR")),
    _enum("camera", "WDRMode", ("Off", "On")),
    _span("camera", "WDRLevel", 1, 5),
    _span("camera", "Brightness", 1, 100),
    _span("camera", "Contrast", 1, 100),
    _span("camera", "Sharpness", 1, 32),
    _span("camera", "Saturation", 1, 100),
    _enum("camera", "DefogMode", ("Off", "Auto", "Manual")),
    _enum("camera", "ExposureMode", ("Auto", "Manual")),
    _enum("camera", "IRLEDMode", ("Off", "On", "Auto")),
    _span("imageenhancements", "Brightness", 1, 100),
    _span("imageenhancements", "Contrast", 1, 100),
    _span("imageenhancements", "Sharpness", 1, 32),
    _span("imageenhancements", "Saturation", 1, 100),
    _enum("imageenhancements", "HorizontalFlip", ("True", "False")),
    _enum("imageenhancements", "VerticalFlip", ("True", "False")),
    _enum("imageenhancements", "DNRMode", ("Off", "Auto", "Manual")),
    _span("imageenhancements", "DNRLevel", 1, 32),
    _enum("imageenhancements", "SSNRMode", ("Off", "Auto", "Manual")),
    _span("imageenhancements", "SSNRLevel", 1, 32),
    _enum("flip", "HorizontalFlip", ("True", "False")),
    _enum("flip", "VerticalFlip", ("True", "False")),
    _enum("irled", "Mode", ("Off", "On", "Auto")),
    _enum("defog", "Mode", ("Off", "Auto", "Manual")),
    _span("defog", "Level", 1, 10),
    _enum("videoprofile", "EncodingType", ("H264", "H265", "MJPEG")),
    _span("videoprofile", "FrameRate", 1, 30),
    _span("videoprofile", "Bitrate", 256, 20480),
    _enum("videoprofile", "BitrateControlType", ("CBR", "VBR")),
    _span("videoprofile", "GOVLength", 1, 120),
    _enum("videoprofile", "WiseStream", ("Off", "Low", "Medium", "High")),
    _enum("videoprofile", "H264.BitrateControlType", ("CBR", "VBR")),
    _enum("videoprofile", "H265.BitrateControlType", ("CBR", "VBR")),
    _span("videoprofile", "H264.GOVLength", 1, 120),
    _span("videoprofile", "H265.GOVLength", 1, 120),
    _enum("videoprofile", "H264.WiseStream", ("Off", "Low", "Medium", "High")),
    _enum("videoprofile", "H265.WiseStream", ("Off", "Low", "Medium", "High")),
    _enum("wisestream", "Mode", ("Off", "Low", "Medium", "High")),
)


def fallback_capabilities(
    views: dict[str, dict[str, str]],
) -> dict[str, ParameterCapability]:
    """Return built-in ranges for settings the live view actually contains."""
    found: dict[str, ParameterCapability] = {}
    for spec in _CATALOG:
        values = _values_for(views.get(spec.submenu, {}), spec.name)
        if not values:
            continue
        found[spec.key] = _fit(spec, values)
    resolutions = _resolution_options(views.get("videoprofile", {}))
    if resolutions:
        spec = ParameterCapability(
            submenu="videoprofile", name="Resolution", options=resolutions
        )
        found[spec.key] = spec
    return found


def _values_for(flat: dict[str, str], parameter: str) -> list[str]:
    suffix = "." + parameter.lower()
    wanted = parameter.lower()
    values: list[str] = []
    for key, value in flat.items():
        lowered = key.lower()
        if lowered == wanted or lowered.endswith(suffix):
            if value != "":
                values.append(value)
    return values


def _fit(spec: ParameterCapability, values: list[str]) -> ParameterCapability:
    if spec.options:
        return spec
    numbers: list[float] = []
    for value in values:
        try:
            numbers.append(float(value))
        except ValueError:
            continue
    if not numbers or spec.minimum is None or spec.maximum is None:
        return spec
    return ParameterCapability(
        submenu=spec.submenu,
        name=spec.name,
        minimum=min(spec.minimum, min(numbers)),
        maximum=max(spec.maximum, max(numbers)),
    )


def _resolution_options(flat: dict[str, str]) -> tuple[str, ...]:
    """Resolutions the profile view already lists, including a support list."""
    found: list[str] = []
    for key, value in flat.items():
        leaf = key.rsplit(".", 1)[-1].lower()
        if leaf not in _LIST_LEAVES and leaf != "resolution":
            continue
        for part in re.split(r"[\s,;/|]+", value):
            token = part.strip()
            if _RESOLUTION.match(token) and token not in found:
                found.append(token)
    return tuple(found)
