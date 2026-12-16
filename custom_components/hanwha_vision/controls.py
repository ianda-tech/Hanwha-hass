"""Decide which configuration entities the camera's own data supports.

A control is created only when the live view has a value and attributes.cgi
states the choices or the numeric range. Ranges are never filled in here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .hanwha_sunapi.capabilities import ParameterCapability
from .hanwha_sunapi.models import DeviceSnapshot
from .stream_profile import resolve_played_stream

_ON = {"true", "on", "enable", "enabled", "yes", "1"}
_OFF = {"false", "off", "disable", "disabled", "no", "0"}
_CODEC_PREFIX = {"h264": "H264", "h265": "H265", "mjpeg": "MJPEG", "mpeg4": "MPEG4"}


@dataclass(frozen=True)
class ControlCandidate:
    """One SUNAPI field we are willing to expose, if the camera describes it."""

    control_id: str
    translation_key: str
    submenu: str
    parameter: str
    per_profile: bool = False
    refresh_stream: bool = False
    cgi: str = "image.cgi"
    action: str = "set"


@dataclass(frozen=True)
class PreparedControl:
    """A control that has both a current value and a camera-defined range."""

    control_id: str
    translation_key: str
    kind: str
    cgi: str
    submenu: str
    action: str
    parameter: str
    channel: int
    profile_id: int | None
    role: str | None
    options: tuple[str, ...]
    minimum: float | None
    maximum: float | None
    current: str
    on_value: str | None
    off_value: str | None
    refresh_stream: bool
    sunapi_channel: int | None = None

    @property
    def read_channel(self) -> int:
        """Channel the camera uses for this profile. The entity channel stays put."""
        if self.sunapi_channel is not None:
            return self.sunapi_channel
        return self.channel

    @property
    def role_label(self) -> str:
        if self.role == "sub":
            return "Secondary"
        if self.role == "main":
            return "Primary"
        return ""


# Order is the preference when the same idea exists on more than one submenu.
IMAGE_CANDIDATES: tuple[ControlCandidate, ...] = (
    ControlCandidate("day_night", "day_night", "camera", "DayNightMode"),
    ControlCandidate("exposure_mode", "exposure_mode", "camera", "ExposureMode"),
    ControlCandidate("agc_mode", "agc_mode", "camera", "AGCMode"),
    ControlCandidate("agc_level", "agc_level", "camera", "AGCLevel"),
    ControlCandidate("shutter", "shutter", "camera", "ShutterSpeed"),
    ControlCandidate("shutter", "shutter", "camera", "Shutter"),
    ControlCandidate("iris", "iris", "camera", "Iris"),
    ControlCandidate("compensation", "compensation", "camera", "CompensationMode"),
    ControlCandidate("wdr_mode", "wdr_mode", "camera", "WDRMode"),
    ControlCandidate("wdr_level", "wdr_level", "camera", "WDRLevel"),
    ControlCandidate("brightness", "brightness", "camera", "Brightness"),
    ControlCandidate(
        "brightness", "brightness", "imageenhancements", "Brightness"
    ),
    ControlCandidate("contrast", "contrast", "camera", "Contrast"),
    ControlCandidate("contrast", "contrast", "imageenhancements", "Contrast"),
    ControlCandidate("sharpness", "sharpness", "camera", "Sharpness"),
    ControlCandidate("sharpness", "sharpness", "imageenhancements", "Sharpness"),
    ControlCandidate("saturation", "saturation", "camera", "Saturation"),
    ControlCandidate(
        "saturation", "saturation", "imageenhancements", "Saturation"
    ),
    ControlCandidate("ir_mode", "ir_mode", "irled", "Mode"),
    ControlCandidate("ir_mode", "ir_mode", "irled", "IRMode"),
    ControlCandidate("ir_mode", "ir_mode", "camera", "IRLEDMode"),
    ControlCandidate("defog_mode", "defog_mode", "defog", "Mode"),
    ControlCandidate("defog_mode", "defog_mode", "defog", "DefogMode"),
    ControlCandidate("defog_mode", "defog_mode", "camera", "DefogMode"),
    ControlCandidate("defog_level", "defog_level", "defog", "Level"),
    ControlCandidate("defog_level", "defog_level", "defog", "DefogLevel"),
    ControlCandidate("dnr_mode", "dnr_mode", "imageenhancements", "DNRMode"),
    ControlCandidate("dnr_mode", "dnr_mode", "imageenhancements", "SSNRMode"),
    ControlCandidate(
        "dnr_mode", "dnr_mode", "imageenhancements", "NoiseReductionMode"
    ),
    ControlCandidate("dnr_level", "dnr_level", "imageenhancements", "DNRLevel"),
    ControlCandidate("dnr_level", "dnr_level", "imageenhancements", "SSNRLevel"),
    ControlCandidate(
        "dnr_level", "dnr_level", "imageenhancements", "NoiseReductionLevel"
    ),
    ControlCandidate("flip", "flip", "flip", "HorizontalFlip"),
    ControlCandidate("flip", "flip", "imageenhancements", "HorizontalFlip"),
    ControlCandidate("mirror", "mirror", "flip", "VerticalFlip"),
    ControlCandidate("mirror", "mirror", "imageenhancements", "VerticalFlip"),
)

PROFILE_FIELDS: tuple[tuple[str, str, bool], ...] = (
    ("codec", "EncodingType", False),
    ("resolution", "Resolution", False),
    ("frame_rate", "FrameRate", False),
    ("bitrate", "Bitrate", False),
    ("bitrate_control", "BitrateControlType", True),
    ("gop", "GOVLength", True),
    ("wisestream", "WiseStream", True),
)


def prepare_controls(snapshot: DeviceSnapshot) -> list[PreparedControl]:
    """Return every config control the snapshot can support."""
    prepared: list[PreparedControl] = []
    seen: set[tuple] = set()
    for channel in snapshot.channels:
        for candidate in IMAGE_CANDIDATES:
            identity = (channel, candidate.control_id)
            if identity in seen:
                continue
            control = _image_control(snapshot, candidate, channel)
            if control is None:
                continue
            prepared.append(control)
            seen.add(identity)
        for stream in snapshot.streams:
            if stream.channel != channel:
                continue
            resolved = resolve_played_stream(stream, snapshot)
            if not resolved.bound or resolved.profile_id is None:
                continue
            prepared.extend(
                _profile_controls(
                    snapshot,
                    stream.channel,
                    resolved.profile_id,
                    stream.role,
                    resolved.source_channel,
                )
            )
        wisestream = _wisestream_control(snapshot, channel)
        if wisestream is not None:
            prepared.append(wisestream)
    return prepared


def lookup_value(
    flat: dict[str, str],
    channel: int,
    parameter: str,
    profile_id: int | None = None,
) -> str | None:
    """Find a current value for a channel, and a profile when given."""
    if profile_id is None:
        candidates = (f"Channel.{channel}.{parameter}", parameter)
    else:
        candidates = (
            f"Channel.{channel}.Profile.{profile_id}.{parameter}",
            f"Profile.{profile_id}.{parameter}",
        )
    folded = {key.lower(): value for key, value in flat.items() if value != ""}
    for candidate in candidates:
        value = folded.get(candidate.lower())
        if value is not None:
            return value
    suffix = f".{parameter.lower()}"
    if profile_id is None:
        prefix = f"channel.{channel}."
        matches = [
            key
            for key in folded
            if key.startswith(prefix) and key.endswith(suffix) and ".profile." not in key
        ]
    else:
        prefix = f"channel.{channel}.profile.{profile_id}."
        matches = [
            key for key in folded if key.startswith(prefix) and key.endswith(suffix)
        ]
    if not matches:
        return None
    return folded[min(matches, key=len)]


def _image_control(
    snapshot: DeviceSnapshot, candidate: ControlCandidate, channel: int
) -> PreparedControl | None:
    flat = snapshot.views.get(candidate.submenu, {})
    current = lookup_value(flat, channel, candidate.parameter)
    capability = snapshot.capabilities.get(f"{candidate.submenu}:{candidate.parameter}")
    if current is None or capability is None:
        return None
    return _from_capability(
        candidate.control_id,
        candidate.translation_key,
        candidate.cgi,
        candidate.submenu,
        candidate.action,
        candidate.parameter,
        channel,
        None,
        None,
        capability,
        current,
        candidate.refresh_stream,
    )


def _profile_controls(
    snapshot: DeviceSnapshot,
    channel: int,
    profile_id: int,
    role: str,
    sunapi_channel: int | None = None,
) -> list[PreparedControl]:
    read_channel = channel if sunapi_channel is None else sunapi_channel
    flat = snapshot.views.get("videoprofile", {})
    encoding = lookup_value(flat, read_channel, "EncodingType", profile_id)
    prefix = _codec_prefix(encoding) if encoding else None
    controls: list[PreparedControl] = []
    for control_id, parameter, codec_specific in PROFILE_FIELDS:
        sunapi_name = parameter
        if codec_specific:
            if not prefix:
                continue
            sunapi_name = f"{prefix}.{parameter}"
        current = lookup_value(flat, read_channel, sunapi_name, profile_id)
        if current is None and not codec_specific:
            current = lookup_value(flat, read_channel, parameter, profile_id)
        capability = _profile_capability(snapshot, sunapi_name, parameter, prefix)
        if current is None or capability is None:
            continue
        control = _from_capability(
            f"profile_{control_id}",
            f"profile_{control_id}",
            "media.cgi",
            "videoprofile",
            "update",
            sunapi_name,
            channel,
            profile_id,
            role,
            capability,
            current,
            True,
            sunapi_channel=read_channel,
        )
        if control is not None:
            controls.append(control)
    return controls


def _profile_has_wisestream(snapshot: DeviceSnapshot, channel: int) -> bool:
    flat = snapshot.views.get("videoprofile", {})
    for stream in snapshot.streams:
        if stream.channel != channel:
            continue
        resolved = resolve_played_stream(stream, snapshot)
        if not resolved.bound or resolved.profile_id is None:
            continue
        read_channel = (
            stream.channel
            if resolved.source_channel is None
            else resolved.source_channel
        )
        encoding = lookup_value(flat, read_channel, "EncodingType", resolved.profile_id)
        prefix = _codec_prefix(encoding)
        if prefix and lookup_value(
            flat, read_channel, f"{prefix}.WiseStream", resolved.profile_id
        ):
            return True
        if lookup_value(flat, read_channel, "WiseStream", resolved.profile_id):
            return True
    return False


def _wisestream_control(
    snapshot: DeviceSnapshot, channel: int
) -> PreparedControl | None:
    if _profile_has_wisestream(snapshot, channel):
        return None
    flat = snapshot.views.get("wisestream", {})
    current = lookup_value(flat, channel, "Mode")
    capability = snapshot.capabilities.get("wisestream:Mode")
    if current is None or capability is None:
        return None
    return _from_capability(
        "wisestream",
        "wisestream",
        "media.cgi",
        "wisestream",
        "set",
        "Mode",
        channel,
        None,
        None,
        capability,
        current,
        True,
    )


def _profile_capability(
    snapshot: DeviceSnapshot, sunapi_name: str, generic: str, prefix: str | None
) -> ParameterCapability | None:
    capabilities = snapshot.capabilities
    for key in (
        f"videoprofile:{sunapi_name}",
        f"videoprofile:{generic}",
        f"videoprofile:{prefix}.{generic}" if prefix else "",
    ):
        if key and key in capabilities:
            return capabilities[key]
    return None


def _from_capability(
    control_id: str,
    translation_key: str,
    cgi: str,
    submenu: str,
    action: str,
    parameter: str,
    channel: int,
    profile_id: int | None,
    role: str | None,
    capability: ParameterCapability,
    current: str,
    refresh_stream: bool,
    sunapi_channel: int | None = None,
) -> PreparedControl | None:
    options = tuple(capability.options)
    if current not in options and options:
        options = options + (current,)
    on_off = _boolean_pair(options)
    if on_off is not None:
        kind = "switch"
        on_value, off_value = on_off
    elif options:
        kind = "select"
        on_value = off_value = None
    elif capability.is_numeric:
        kind = "number"
        on_value = off_value = None
        options = ()
    else:
        return None
    return PreparedControl(
        control_id=control_id,
        translation_key=translation_key,
        kind=kind,
        cgi=cgi,
        submenu=submenu,
        action=action,
        parameter=parameter,
        channel=channel,
        profile_id=profile_id,
        role=role,
        options=options,
        minimum=capability.minimum,
        maximum=capability.maximum,
        current=current,
        on_value=on_value,
        off_value=off_value,
        refresh_stream=refresh_stream,
        sunapi_channel=sunapi_channel,
    )


def _boolean_pair(options: tuple[str, ...]) -> tuple[str, str] | None:
    if len(options) != 2:
        return None
    on_value = off_value = None
    for option in options:
        token = option.strip().lower()
        if token in _ON:
            on_value = option
        elif token in _OFF:
            off_value = option
    if on_value and off_value:
        return on_value, off_value
    return None


def _codec_prefix(encoding: str | None) -> str | None:
    if not encoding:
        return None
    compact = re.sub(r"[^a-z0-9]", "", encoding.lower())
    return _CODEC_PREFIX.get(compact)
