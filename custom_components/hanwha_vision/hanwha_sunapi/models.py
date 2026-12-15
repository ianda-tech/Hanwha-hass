"""Typed SUNAPI values used by the integration."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class DeviceInfo:
    """Identity returned by ``system.cgi?msubmenu=deviceinfo``."""

    model: str | None = None
    serial_number: str | None = None
    firmware_version: str | None = None
    device_type: str | None = None
    mac_address: str | None = None
    cgi_version: str | None = None
    onvif_version: str | None = None
    opensdk_version: str | None = None
    device_name: str | None = None

    def __repr__(self) -> str:
        return (
            "DeviceInfo("
            f"model={self.model!r}, device_type={self.device_type!r}, "
            f"firmware_version={self.firmware_version!r}, "
            f"device_name={self.device_name!r})"
        )

    @property
    def is_nvr(self) -> bool:
        """Whether the device is a recorder rather than a camera."""
        kind = (self.device_type or "").upper()
        return any(token in kind for token in ("NVR", "DVR", "XRN", "APPLIANCE"))

    @property
    def unique_id(self) -> str | None:
        """Stable id: serial, otherwise the MAC without separators."""
        if self.serial_number:
            return self.serial_number
        if self.mac_address:
            compact = (
                self.mac_address.replace(":", "").replace("-", "").replace(".", "")
            )
            return compact.lower() or None
        return None


@dataclass(frozen=True)
class VideoProfile:
    """One video profile on a channel."""

    channel: int
    profile_id: int
    name: str | None = None
    encoding: str | None = None
    resolution: str | None = None
    frame_rate: str | None = None
    bitrate: str | None = None

    @property
    def pixels(self) -> int:
        """Pixel count used to pick the main stream, or 0 if unknown."""
        text = self.resolution or ""
        parts = text.lower().replace(" ", "").split("x")
        if len(parts) != 2:
            return 0
        try:
            return int(parts[0]) * int(parts[1])
        except ValueError:
            return 0


@dataclass(frozen=True)
class ProfilePolicy:
    """Which profile the camera uses for live, record and events."""

    channel: int
    default_profile: int | None = None
    record_profile: int | None = None
    event_profile: int | None = None
    live_profile: int | None = None
    network_profile: int | None = None


@dataclass(frozen=True)
class StreamEndpoint:
    """An RTSP URI returned by ``media.cgi?msubmenu=streamuri``."""

    channel: int
    role: str
    profile_id: int
    uri: str
    username: str | None = None
    password: str | None = None
    token: str | None = None


@dataclass(frozen=True)
class AnalyticsRule:
    """A named IVA line or area, when the camera lists one."""

    channel: int
    kind: str
    rule_id: str
    name: str


@dataclass
class DeviceSnapshot:
    """Read-only picture of a device, refreshed by the coordinator."""

    device: DeviceInfo
    profiles: list[VideoProfile] = field(default_factory=list)
    policies: list[ProfilePolicy] = field(default_factory=list)
    streams: list[StreamEndpoint] = field(default_factory=list)
    attribute_flags: dict[str, str] = field(default_factory=dict)
    wiseai: dict[str, str] | None = None
    rules: list[AnalyticsRule] = field(default_factory=list)
    alarm_inputs: list[int] = field(default_factory=list)
    alarm_outputs: list[int] = field(default_factory=list)
    object_types: list[str] = field(default_factory=list)
    views: dict[str, dict[str, str]] = field(default_factory=dict)
    capabilities: dict = field(default_factory=dict)
    capability_source: str = "attributes"
    registry_id: str | None = None
    via_registry_id: str | None = None
    publish_mac: bool = True
    configuration_url: str | None = None

    @property
    def channels(self) -> list[int]:
        """Video channels discovered from profiles and streams."""
        found = {profile.channel for profile in self.profiles}
        found.update(stream.channel for stream in self.streams)
        if not found:
            return [0]
        return sorted(found)

    def stream_for(self, channel: int, role: str) -> StreamEndpoint | None:
        """Return the main or sub stream for a channel."""
        for stream in self.streams:
            if stream.channel == channel and stream.role == role:
                return stream
        return None


@dataclass(frozen=True)
class HanwhaEvent:
    """One normalised event from check or monitordiff."""

    event_name: str
    kind: str
    channel: int | None
    state: bool | None
    rule_id: str | None = None
    sub_type: str | None = None
    occurred_at: datetime | None = None
    attributes: dict[str, Any] = field(default_factory=dict)
    snapshot: bool = False
    pulse: bool = False

    @property
    def dedupe_key(self) -> tuple[Any, ...]:
        """Identity of the signal, ignoring the timestamp."""
        return (self.channel, self.kind, self.rule_id, self.sub_type)


def select_main_and_sub(
    profiles: list[VideoProfile],
    policies: list[ProfilePolicy],
) -> list[tuple[int, str, int]]:
    """Choose ``(channel, role, profile_id)`` for main and sub streams.

    Main is the highest-resolution H.264 or H.265 profile. Sub prefers the
    network profile, then the live profile, when that profile is a different
    H.264 stream. MJPEG is skipped when a real video profile exists, because
    Home Assistant cannot play it as the camera stream.
    """
    by_channel: dict[int, list[VideoProfile]] = {}
    for profile in profiles:
        by_channel.setdefault(profile.channel, []).append(profile)
    policy_by_channel = {item.channel: item for item in policies}
    if not by_channel:
        return [(0, "main", 1), (0, "sub", 2)]

    chosen: list[tuple[int, str, int]] = []
    for channel, items in sorted(by_channel.items()):
        playable = [profile for profile in items if _playable(profile)] or list(items)
        ranked = sorted(
            playable,
            key=lambda profile: (
                profile.pixels,
                _as_int(profile.bitrate),
                profile.profile_id,
            ),
            reverse=True,
        )
        main = ranked[0]
        h264 = [profile for profile in ranked if _codec(profile) == "h264"]
        sub: VideoProfile | None = None
        policy = policy_by_channel.get(channel)
        for profile_id in (
            policy.network_profile if policy else None,
            policy.live_profile if policy else None,
        ):
            if profile_id is None or profile_id == main.profile_id:
                continue
            sub = next(
                (
                    profile
                    for profile in h264 or playable
                    if profile.profile_id == profile_id
                ),
                None,
            )
            if sub is not None:
                break
        if sub is None:
            for candidate in reversed(h264 or ranked):
                if candidate.profile_id != main.profile_id:
                    sub = candidate
                    break
        chosen.append((channel, "main", main.profile_id))
        if sub is not None:
            chosen.append((channel, "sub", sub.profile_id))
    return chosen


def _codec(profile: VideoProfile) -> str:
    return (profile.encoding or "").lower().replace(".", "").replace("-", "")


def _playable(profile: VideoProfile) -> bool:
    codec = _codec(profile)
    return codec in {"h264", "h265", "hevc"}


def _as_int(value: str | None) -> int:
    if not value:
        return 0
    try:
        return int(str(value).strip())
    except ValueError:
        return 0
