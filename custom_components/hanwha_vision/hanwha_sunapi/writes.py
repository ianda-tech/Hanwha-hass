"""The only SUNAPI writes this client will send.

Image changes use ``action=set``. An existing video profile is changed with
``action=update`` (SUNAPI does not use ``set`` for that submenu). ``add``,
``remove``, ``control``, and every other CGI stay refused.
"""

from __future__ import annotations

import re

from .errors import SunapiReadOnlyError

READ_ACTIONS = frozenset({"view", "check", "monitor", "monitordiff"})

# Parameters that may be sent, besides Channel and Profile.
_IMAGE_CAMERA = frozenset(
    {
        "DayNightMode",
        "CompensationMode",
        "WDRLevel",
        "WDRMode",
        "Brightness",
        "Contrast",
        "Sharpness",
        "Saturation",
        "DefogMode",
        "DefogLevel",
        "IRLEDMode",
        "ExposureMode",
        "AGCMode",
        "AGCLevel",
        "Shutter",
        "ShutterSpeed",
        "Iris",
        "IrisMode",
        "SSNRMode",
        "SSNRLevel",
    }
)
_IMAGE_ENHANCEMENTS = frozenset(
    {
        "Brightness",
        "Contrast",
        "Sharpness",
        "Saturation",
        "HorizontalFlip",
        "VerticalFlip",
        "DNRMode",
        "DNRLevel",
        "SSNRMode",
        "SSNRLevel",
        "NoiseReduction",
        "NoiseReductionMode",
        "NoiseReductionLevel",
    }
)
_IMAGE_MODE_LEVEL = frozenset({"Mode", "Level", "IRMode", "LEDMode"})
_IMAGE_FLIP = frozenset({"HorizontalFlip", "VerticalFlip", "Rotate"})
_PROFILE_PLAIN = frozenset(
    {"EncodingType", "Resolution", "FrameRate", "Bitrate", "WiseStreamMode"}
)
_WISESTREAM = frozenset({"Mode"})

_DATE = frozenset(
    {"SyncType", "LocalTime", "UTCTime", "NTPURLList", "POSIXTimeZone", "DSTEnable"}
)
_APP_CONTROL = frozenset({"AppID", "Mode"})

WRITABLE: dict[tuple[str, str, str], frozenset[str]] = {
    ("image.cgi", "camera", "set"): _IMAGE_CAMERA,
    ("image.cgi", "imageenhancements", "set"): _IMAGE_ENHANCEMENTS,
    ("image.cgi", "irled", "set"): _IMAGE_MODE_LEVEL,
    ("image.cgi", "defog", "set"): _IMAGE_MODE_LEVEL | frozenset(
        {"DefogMode", "DefogLevel"}
    ),
    ("image.cgi", "flip", "set"): _IMAGE_FLIP,
    ("media.cgi", "videoprofile", "update"): _PROFILE_PLAIN,
    ("media.cgi", "wisestream", "set"): _WISESTREAM,
    ("system.cgi", "date", "set"): _DATE,
    ("opensdk.cgi", "apps", "control"): _APP_CONTROL,
}

_ADDRESSING = frozenset({"Channel", "Profile"})
_PROFILE_CODEC = re.compile(
    r"^(H264|H265|MJPEG|MPEG4)\.(BitrateControlType|GOVLength|WiseStream)$"
)
_FORBIDDEN = re.compile(
    r"password|passwd|username|userid|firmware|reboot|reset|"
    r"network|ipaddress|hostname|gateway|dns|port|certificate|ssl",
    re.IGNORECASE,
)


def ensure_allowed(
    cgi: str,
    submenu: str | None,
    action: str | None,
    params: dict | None,
) -> None:
    """Raise when a call is not a read or a listed image/profile write."""
    if action is None or action in READ_ACTIONS:
        return
    allowed = WRITABLE.get((cgi, submenu or "", action))
    if allowed is None:
        raise SunapiReadOnlyError(
            f"Refusing {cgi} {submenu} action {action!r}. "
            "Only listed image settings and video-profile updates are writable."
        )
    names = list((params or {}).keys())
    blocked = [name for name in names if _FORBIDDEN.search(str(name))]
    if blocked:
        raise SunapiReadOnlyError(
            "Refusing a write that touches accounts, network, or system control."
        )
    unknown = [
        name
        for name in names
        if name not in _ADDRESSING and name not in allowed and not _codec_param(name)
    ]
    if unknown:
        raise SunapiReadOnlyError(
            "Refusing unsupported setting " + ", ".join(unknown)
        )
    if not any(name not in _ADDRESSING for name in names):
        raise SunapiReadOnlyError("Refusing a write that does not change a setting.")


def _codec_param(name: str) -> bool:
    return _PROFILE_CODEC.match(str(name)) is not None
