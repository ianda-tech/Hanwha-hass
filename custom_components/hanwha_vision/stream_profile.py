"""One profile for the picture a camera entity plays.

The sub camera, the secondary controls, and the secondary resolution
sensor all ask this module. The profile number is the one in the RTSP
URL that entity plays. The resolution is that profile's configured size.
"""

from __future__ import annotations

from dataclasses import dataclass

from .hanwha_sunapi.models import DeviceSnapshot, StreamEndpoint
from .hanwha_wave.streams import channel_and_profile


@dataclass(frozen=True)
class ResolvedStream:
    """Profile and configured resolution for one played stream."""

    profile_id: int | None
    source_channel: int | None
    resolution: str | None
    bound: bool


def resolve_played_stream(
    endpoint: StreamEndpoint,
    snapshot: DeviceSnapshot | None = None,
) -> ResolvedStream:
    """Profile in the URL this camera plays, and that profile's configured size.

    Wave's own picture size is not used once the URL names a profile. A
    secondary URL with no profile number stays unbound, so controls are not
    pointed at the primary profile.
    """
    source_channel, profile_id = channel_and_profile(endpoint.uri)
    if source_channel is None:
        source_channel = endpoint.source_channel
    from_url = profile_id is not None
    if profile_id is None and endpoint.profile_bound and endpoint.profile_id:
        profile_id = endpoint.profile_id
    if not profile_id:
        return ResolvedStream(
            None,
            source_channel,
            None if endpoint.profile_bound else endpoint.resolution,
            False,
        )
    read_channel = source_channel if source_channel is not None else endpoint.channel
    resolution = configured_resolution(snapshot, profile_id, read_channel)
    if resolution is None:
        resolution = endpoint.resolution
    return ResolvedStream(profile_id, source_channel, resolution, from_url or endpoint.profile_bound)


def played_resolution(
    snapshot: DeviceSnapshot | None, channel: int, role: str
) -> str | None:
    """Configured resolution of the profile the camera entity for this role plays."""
    if snapshot is None:
        return None
    stream = snapshot.stream_for(channel, role)
    if stream is None:
        return None
    return resolve_played_stream(stream, snapshot).resolution


def configured_resolution(
    snapshot: DeviceSnapshot | None,
    profile_id: int | None,
    channel: int | None,
) -> str | None:
    """Resolution stored on the camera for this profile."""
    if snapshot is None or not profile_id:
        return None
    flat = snapshot.views.get("videoprofile", {})
    channels = [channel] if channel is not None else []
    if 0 not in channels:
        channels.append(0)
    folded = {key.lower(): value for key, value in flat.items() if value}
    for read_channel in channels:
        key = f"channel.{read_channel}.profile.{profile_id}.resolution"
        if key in folded:
            return folded[key]
    matches = [
        profile for profile in snapshot.profiles if profile.profile_id == profile_id
    ]
    if channel is not None:
        for profile in matches:
            if profile.channel == channel and profile.resolution:
                return profile.resolution
    for profile in matches:
        if profile.resolution:
            return profile.resolution
    return None
