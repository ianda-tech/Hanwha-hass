"""One Wave camera that can also speak SUNAPI when the camera is reachable."""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any
from urllib.parse import urlparse, urlunparse

from ..hanwha_sunapi.client import SunapiClient
from ..hanwha_sunapi.errors import (
    SunapiAccountLocked,
    SunapiAuthError,
    SunapiError,
)
from ..hanwha_sunapi.fallback import fallback_capabilities
from ..hanwha_sunapi.models import AnalyticsRule, DeviceInfo, DeviceSnapshot, StreamEndpoint, VideoProfile
from .client import WaveDevice, WaveServer
from .events import events_from_wave_records, rules_from_analytics
from .settings import advanced_to_capabilities
from ..wave_names import camera_name, usable_model, wave_registry_id

_LOGGER = logging.getLogger(__name__)


class WaveCameraClient:
    """SUNAPI-shaped client for one camera behind Wave."""

    def __init__(
        self,
        wave: WaveServer,
        device: WaveDevice,
        sunapi: SunapiClient | None,
    ) -> None:
        self.wave = wave
        self.device = device
        self.sunapi = sunapi
        self.host = device.host or wave.host
        self.via_registry_id: str | None = None
        self.publish_mac = True
        self.collection_warnings: list[str] = []
        self.attributes_report: list[dict[str, Any]] = []
        self.parsed_attributes: dict = {}
        self.parsed_attribute_flags: dict[str, str] = {}

    @property
    def auth_blocked(self) -> bool:
        return bool(self.sunapi and self.sunapi.auth_blocked)

    async def close(self) -> None:
        if self.sunapi is not None:
            await self.sunapi.close()

    async def collect_snapshot(self) -> DeviceSnapshot:
        """Prefer the camera's own SUNAPI snapshot, with Wave streams and names."""
        await self._refresh_device()
        extra_rules = await self._wave_rules()
        shared_host = await self._shares_host()
        if self.sunapi is not None:
            snapshot = await self.sunapi.collect_snapshot()
            self.collection_warnings = list(getattr(self.sunapi, "collection_warnings", []))
            self.attributes_report = list(getattr(self.sunapi, "attributes_report", []))
            return self._as_wave_camera(
                snapshot,
                streams=_wave_streams(
                    self.wave,
                    self.device,
                    snapshot,
                    self.sunapi,
                    shared_host=shared_host,
                ),
                extra_rules=extra_rules,
            )
        views, capabilities = {}, {}
        try:
            document = await self.wave.advanced(self.device.device_id)
        except (ConnectionError, TimeoutError):
            document = None
        if document:
            views, capabilities = advanced_to_capabilities(document)
        if not capabilities and views:
            capabilities = fallback_capabilities(views)
            source = "fallback"
        else:
            source = "attributes" if capabilities else "wave"
        if not capabilities:
            self.collection_warnings.append(
                "Wave did not return image ranges for this camera"
            )
        return self._as_wave_camera(
            DeviceSnapshot(
                device=DeviceInfo(
                    model=self.device.model,
                    mac_address=self.device.mac,
                    device_name=self.device.name,
                    device_type="Camera",
                    serial_number=None,
                ),
                streams=_wave_streams(self.wave, self.device),
                views=views,
                capabilities=capabilities,
                capability_source=source,
            ),
            extra_rules=extra_rules,
            streams=_wave_streams(self.wave, self.device),
        )

    async def _shares_host(self) -> bool:
        """True when another Wave camera uses this camera's address."""
        cameras = getattr(self.wave, "cameras", None)
        host = self.device.host
        if cameras is None or not host:
            return False
        try:
            devices = await cameras()
        except (ConnectionError, TimeoutError, OSError):
            return False
        return sum(1 for item in devices if item.host == host) > 1

    async def _wave_rules(self) -> list:
        analytics = getattr(self.wave, "analytics", None)
        if analytics is None:
            return []
        try:
            payload = await analytics(self.device.device_id)
        except (ConnectionError, TimeoutError, OSError):
            return []
        from ..hanwha_sunapi.models import AnalyticsRule

        return [
            AnalyticsRule(channel=0, kind=kind, rule_id=rule_id, name=name)
            for kind, rule_id, name in rules_from_analytics(payload)
        ]

    async def _refresh_device(self) -> None:
        refresh = getattr(self.wave, "refresh_device", None)
        if refresh is None:
            return
        try:
            updated = await refresh(self.device.device_id)
        except (ConnectionError, TimeoutError, OSError):
            return
        if updated is not None:
            self.device = updated
            self.host = updated.host or self.host

    def _as_wave_camera(
        self,
        snapshot: DeviceSnapshot,
        streams: list[StreamEndpoint] | None = None,
        extra_rules: list | None = None,
    ) -> DeviceSnapshot:
        """Name and identify the camera from the Wave resource, not the camera."""
        device = snapshot.device
        model = usable_model(self.device.model, device.model)
        name = camera_name(self.device.name, model, device.device_name)
        url = _camera_url(self.device, self.wave)
        profiles = snapshot.profiles
        rules = list(snapshot.rules)
        seen = {(rule.channel, rule.kind, rule.rule_id) for rule in rules}
        for rule in extra_rules or []:
            key = (rule.channel, rule.kind, rule.rule_id)
            if key in seen:
                continue
            seen.add(key)
            rules.append(rule)
        if not device.is_nvr:
            profiles = [_on_channel_zero(profile) for profile in profiles]
            rules = [_rule_on_channel_zero(rule) for rule in rules]
        return replace(
            snapshot,
            device=replace(
                device,
                device_name=name,
                model=model,
                mac_address=device.mac_address or self.device.mac,
            ),
            profiles=profiles,
            rules=rules,
            streams=streams if streams is not None else snapshot.streams,
            registry_id=wave_registry_id(self.device.device_id),
            via_registry_id=self.via_registry_id,
            publish_mac=self.publish_mac,
            configuration_url=url,
        )

    async def check_events(self) -> list:
        if self.sunapi is not None:
            return await self.sunapi.check_events()
        return []

    async def iter_events(self) -> AsyncIterator:
        if self.sunapi is not None:
            async for event in self.sunapi.iter_events():
                yield event
            return
        async for record in self.wave.iter_device_events(self.device.device_id):
            for event in events_from_wave_records([record]):
                yield event

    async def get_snapshot(self, channel: int, profile: int | None = None) -> bytes:
        if self.sunapi is not None:
            try:
                return await self.sunapi.get_snapshot(channel, profile)
            except SunapiError:
                pass
        return await self.wave.thumbnail(self.device.device_id)

    async def apply_setting(
        self,
        cgi: str,
        submenu: str,
        action: str,
        params: dict[str, Any],
        **kwargs: Any,
    ) -> dict[str, str]:
        """Write through SUNAPI when the camera is reachable, else through Wave."""
        if self.sunapi is not None:
            return await self.sunapi.apply_setting(
                cgi, submenu, action, params, **kwargs
            )
        setting = next(
            (key, value)
            for key, value in params.items()
            if key not in {"Channel", "Profile"}
        )
        await self.wave.write_advanced(
            self.device.device_id, setting[0], str(setting[1])
        )
        return {f"Channel.0.{setting[0]}": str(setting[1])}


async def open_sunapi(device: WaveDevice, username: str | None, password: str | None, verify_ssl: bool) -> SunapiClient | None:
    """Return a SUNAPI client when the camera URL answers, else None.

    A locked or rejected camera account is left alone. Wave streams still work.
    """
    user = device.username or username
    secret = device.password or password
    if not device.host or not user or not secret:
        return None
    client = SunapiClient(
        device.host,
        port=device.port,
        username=user,
        password=secret,
        use_ssl=device.use_ssl,
        verify_ssl=verify_ssl,
    )
    try:
        await client.get_device_info()
    except (SunapiAccountLocked, SunapiAuthError):
        await client.close()
        _LOGGER.warning(
            "Wave camera %s rejected SUNAPI credentials. Events and settings stay on Wave.",
            device.name,
        )
        return None
    except (SunapiError, OSError, TimeoutError):
        await client.close()
        return None
    return client


def _wave_streams(
    wave: WaveServer,
    device: WaveDevice,
    snapshot: DeviceSnapshot | None = None,
    sunapi: SunapiClient | None = None,
    *,
    shared_host: bool = False,
) -> list[StreamEndpoint]:
    """Main stays the Wave primary stream. Sub uses the camera profile when we know it.

    The entity stays on channel 0, so the entity id does not change. The URL
    can still name sensor 1 or 2. A Wave-only camera keeps ``?stream=1`` and
    the session token, which is sent as a header rather than in the URL.
    """
    token = getattr(wave, "token", None)
    main = StreamEndpoint(
        channel=0,
        role="main",
        profile_id=1,
        uri=wave.rtsp(device, secondary=False),
    )
    camera_sub = _camera_sub_stream(snapshot, device, sunapi, shared_host=shared_host)
    if camera_sub is not None:
        return [main, camera_sub]
    return [
        main,
        StreamEndpoint(
            channel=0,
            role="sub",
            profile_id=2,
            uri=wave.rtsp(device, secondary=True),
            token=token,
        ),
    ]


def _camera_sub_stream(
    snapshot: DeviceSnapshot | None,
    device: WaveDevice,
    sunapi: SunapiClient | None,
    *,
    shared_host: bool,
) -> StreamEndpoint | None:
    """The camera's own low-resolution profile, with that camera's account."""
    if snapshot is None or sunapi is None:
        return None
    username = getattr(sunapi, "username", None)
    password = getattr(sunapi, "password", None)
    if not username or not password:
        return None
    channel = _channel_hint(device, snapshot)
    if channel is None:
        sub_channels = {
            stream.channel for stream in snapshot.streams if stream.role == "sub"
        }
        if len(sub_channels) == 1:
            channel = next(iter(sub_channels))
        elif not shared_host and 0 in sub_channels:
            channel = 0
        else:
            return None
    found = snapshot.stream_for(channel, "sub")
    if found is None:
        return None
    return StreamEndpoint(
        channel=0,
        role="sub",
        profile_id=found.profile_id,
        uri=found.uri,
        username=username,
        password=password,
    )


def _channel_hint(device: WaveDevice, snapshot: DeviceSnapshot) -> int | None:
    """Sensor number from the URL Wave stored, or from a numeric logical id."""
    channels = {stream.channel for stream in snapshot.streams}
    channels.update(profile.channel for profile in snapshot.profiles)
    path = urlparse(device.url or "").path
    match = re.search(r"/(\d+)(?:/|$)", path)
    if match and int(match.group(1)) in channels:
        return int(match.group(1))
    logical = device.logical_id or ""
    if logical.isdigit() and int(logical) in channels:
        return int(logical)
    return None


def _on_channel_zero(profile: VideoProfile) -> VideoProfile:
    if profile.channel == 0:
        return profile
    return replace(profile, channel=0)


def _rule_on_channel_zero(rule: AnalyticsRule) -> AnalyticsRule:
    if rule.channel == 0:
        return rule
    return replace(rule, channel=0, rule_id=f"ch{rule.channel}:{rule.rule_id}")


def _camera_url(device: WaveDevice, wave: WaveServer | None = None) -> str | None:
    """Return an http(s) web page for the camera.

    Wave often stores the RTSP stream in the device URL. Home Assistant
    rejects that as a device link. The stream stays on the snapshot.
    """
    parsed = urlparse(device.url) if device.url else None
    if parsed is not None and parsed.scheme in {"http", "https"} and parsed.hostname:
        if parsed.username or parsed.password:
            return _without_credentials(parsed)
        return device.url
    host = parsed.hostname if parsed is not None else None
    if not host:
        return None
    wave_host = getattr(wave, "host", None) if wave is not None else None
    if wave_host and host == wave_host:
        return None
    return f"http://{host}:80"


def _without_credentials(parsed) -> str:
    """Drop a user and password. The device page must not publish them."""
    host = parsed.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    netloc = host if parsed.port is None else f"{host}:{parsed.port}"
    return urlunparse(
        (
            parsed.scheme,
            netloc,
            parsed.path,
            parsed.params,
            parsed.query,
            parsed.fragment,
        )
    )


def camera_host_from_url(url: str | None) -> str | None:
    if not url:
        return None
    return urlparse(url).hostname
