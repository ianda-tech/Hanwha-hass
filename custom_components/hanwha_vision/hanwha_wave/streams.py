"""Which camera profile Wave uses for primary and secondary.

Encoder index 0 is Wave's primary stream and index 1 is the secondary.
The profile number is read from the stream URL. Wave's order is kept even
when the secondary picture is not smaller than the primary.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

_PROFILE = re.compile(r"profile(?:=)?(\d+)", re.IGNORECASE)
_CHANNEL_PROFILE = re.compile(r"/(\d+)/profile(\d+)", re.IGNORECASE)
_RESOLUTION = re.compile(r"(\d+)\s*[xX*]\s*(\d+)")


@dataclass(frozen=True)
class MappedStream:
    """One stream Wave listed for a camera."""

    role: str
    resolution: str | None
    url: str | None
    profile_id: int | None
    pixels: int
    source_channel: int | None = None


def streams_from_wave(payload: Any) -> list[MappedStream]:
    """Read primary and secondary streams from a device or ec2 document."""
    found: dict[str, MappedStream] = {}
    for node in _documents(payload):
        for item in _stream_rows(node):
            mapped = _row(item)
            if mapped is None:
                continue
            current = found.get(mapped.role)
            if current is None:
                found[mapped.role] = mapped
                continue
            # A later row can add the picture size or the profile the first row missed.
            # The profile already chosen is kept.
            if (current.profile_id is None and mapped.profile_id is not None) or (
                not current.resolution and mapped.resolution
            ) or (not current.url and mapped.url):
                found[mapped.role] = MappedStream(
                    role=mapped.role,
                    resolution=current.resolution or mapped.resolution,
                    url=current.url or mapped.url,
                    profile_id=current.profile_id
                    if current.profile_id is not None
                    else mapped.profile_id,
                    pixels=current.pixels or mapped.pixels,
                    source_channel=current.source_channel
                    if current.source_channel is not None
                    else mapped.source_channel,
                )
        for role, url in _named_urls(node).items():
            current = found.get(role)
            source_channel, parsed_profile = channel_and_profile(url)
            if current and current.profile_id is not None and parsed_profile is None:
                continue
            if current and current.url and parsed_profile is None:
                continue
            # A URL that names profile2 replaces a profile-less Wave proxy URL.
            found[role] = MappedStream(
                role=role,
                resolution=current.resolution if current else None,
                url=url,
                profile_id=parsed_profile if parsed_profile is not None else (
                    current.profile_id if current else None
                ),
                pixels=current.pixels if current else 0,
                source_channel=source_channel if source_channel is not None else (
                    current.source_channel if current else None
                ),
            )
    return [found[role] for role in ("main", "sub") if role in found]


def channel_and_profile(url: str | None) -> tuple[int | None, int | None]:
    """Sensor and profile from ``/0/profile2/media.smp``. Wave's order is kept."""
    if not url:
        return None, None
    match = _CHANNEL_PROFILE.search(url)
    if match:
        return int(match.group(1)), int(match.group(2))
    return None, profile_from_url(url)


def profile_from_url(url: str | None) -> int | None:
    """Profile number in a Hanwha RTSP path, when the URL contains one."""
    if not url:
        return None
    match = _PROFILE.search(url)
    if not match:
        return None
    return int(match.group(1))


def resolution_pixels(value: str | None) -> int:
    """Pixel count of ``3840x2160``. Unknown text is 0."""
    if not value:
        return 0
    match = _RESOLUTION.search(value)
    if not match:
        return 0
    return int(match.group(1)) * int(match.group(2))


def secondary_not_lower(streams: list[MappedStream]) -> bool:
    """True when Wave's secondary is not a smaller picture than its primary.

    The streams are not reordered. Wave's primary and secondary names win.
    """
    main = next((item for item in streams if item.role == "main"), None)
    sub = next((item for item in streams if item.role == "sub"), None)
    if main is None or sub is None:
        return False
    return stream_balance_warning(main.resolution, sub.resolution) or (
        bool(main.pixels and sub.pixels) and sub.pixels >= main.pixels
    )


def stream_balance_warning(
    main_resolution: str | None, sub_resolution: str | None
) -> bool:
    """True when both sizes are known and secondary is not the smaller one."""
    main_pixels = resolution_pixels(main_resolution)
    sub_pixels = resolution_pixels(sub_resolution)
    if not main_pixels or not sub_pixels:
        return False
    return sub_pixels >= main_pixels


def _documents(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []
    docs = [payload]
    for key in ("reply", "parameters", "resourceParams"):
        child = payload.get(key)
        if isinstance(child, str):
            child = _json_object(child)
        if isinstance(child, dict):
            docs.append(child)
        elif isinstance(child, list):
            docs.extend(item for item in child if isinstance(item, dict))
    return docs


def _stream_rows(node: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for key in ("mediaStreams", "streams", "videoStreams"):
        value = node.get(key)
        if isinstance(value, str):
            value = _json_object(value)
        if isinstance(value, list):
            rows.extend(item for item in value if isinstance(item, dict))
        elif isinstance(value, dict):
            for index, item in value.items():
                if isinstance(item, dict):
                    rows.append({**item, "encoderIndex": item.get("encoderIndex", index)})
                elif isinstance(item, str):
                    rows.append({"encoderIndex": index, "url": item})
    return rows


def _named_urls(node: dict[str, Any]) -> dict[str, str]:
    found: dict[str, str] = {}
    for key, role in (
        ("primaryStream", "main"),
        ("secondaryStream", "sub"),
        ("primary", "main"),
        ("secondary", "sub"),
    ):
        value = node.get(key)
        if isinstance(value, str) and value.startswith("rtsp:"):
            found[role] = value
        elif isinstance(value, dict):
            url = value.get("url") or value.get("streamUrl")
            if isinstance(url, str):
                found[role] = url
    raw = node.get("streamUrls") or node.get("streamUrl")
    if isinstance(raw, str):
        raw = _json_object(raw)
    if isinstance(raw, dict):
        keys = {str(index) for index in raw}
        for index, url in raw.items():
            if not isinstance(url, str) or not url.startswith("rtsp:"):
                continue
            role = _stream_url_role(str(index), keys)
            if role is not None:
                found.setdefault(role, url)
    # Wave also stores the primary RTSP address on the device itself.
    device_url = node.get("url")
    if (
        isinstance(device_url, str)
        and device_url.startswith("rtsp:")
        and "main" not in found
    ):
        found["main"] = device_url
    return found


def _stream_url_role(index: str, keys: set[str]) -> str | None:
    """Map a Wave streamUrls key to primary or secondary.

    NX REST uses ``1`` for primary and ``2`` for secondary. A zero-based
    list uses ``0`` for primary and ``1`` for secondary. ``1`` is secondary
    only when ``0`` is also present.
    """
    lowered = index.lower()
    if lowered in {"0", "primary", "main", "high"}:
        return "main"
    if lowered in {"secondary", "sub", "low"}:
        return "sub"
    if lowered == "1":
        return "sub" if "0" in keys else "main"
    if lowered == "2":
        return "sub"
    return None


def _row(item: dict[str, Any]) -> MappedStream | None:
    index = item.get("encoderIndex", item.get("index", item.get("streamIndex")))
    name = str(item.get("role") or item.get("name") or item.get("stream") or "").lower()
    if name in {"primary", "main", "high"} or str(index) in {"0", "primary"}:
        role = "main"
    elif name in {"secondary", "sub", "low"} or str(index) in {"1", "secondary"}:
        role = "sub"
    else:
        return None
    resolution = item.get("resolution") or item.get("actualResolution")
    if not isinstance(resolution, str):
        resolution = None
    url = item.get("url") or item.get("streamUrl") or item.get("rtspUrl")
    if not isinstance(url, str):
        url = None
    source_channel, parsed_profile = channel_and_profile(url)
    profile_id = parsed_profile
    if profile_id is None and str(item.get("profile") or item.get("profileId") or "").isdigit():
        profile_id = int(item.get("profile") or item.get("profileId"))
    return MappedStream(
        role,
        resolution,
        url,
        profile_id,
        resolution_pixels(resolution),
        source_channel,
    )


def _json_object(value: str) -> Any:
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return None
