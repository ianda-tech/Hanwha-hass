"""One Wave camera that can also speak SUNAPI when the camera is reachable."""

from __future__ import annotations

import logging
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
from ..hanwha_sunapi.models import (
    AnalyticsRule,
    DeviceInfo,
    DeviceSnapshot,
    StreamEndpoint,
    VideoProfile,
    select_main_and_sub,
)
from .client import WaveDevice, WaveServer
from .events import events_from_wave_records, rules_from_analytics
from .settings import advanced_to_capabilities
from .streams import MappedStream, channel_and_profile, streams_from_wave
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
        mapped = await self._wave_stream_map()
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
                    mapped=mapped,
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
                streams=_wave_streams(self.wave, self.device, mapped=mapped),
                views=views,
                capabilities=capabilities,
                capability_source=source,
            ),
            extra_rules=extra_rules,
            streams=_wave_streams(self.wave, self.device, mapped=mapped),
        )

    async def _wave_stream_map(self) -> list[MappedStream]:
        reader = getattr(self.wave, "media_document", None)
        if reader is None:
            return []
        try:
            document = await reader(self.device.device_id)
        except (ConnectionError, TimeoutError, OSError):
            return []
        return streams_from_wave(document)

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


def sunapi_login(entry, device: WaveDevice) -> tuple[str | None, str | None, bool]:
    """Account for one camera. An admin override wins over the Wave-stored user.

    The password stays in the config entry. Callers must not log the tuple.
    """
    options = getattr(entry, "options", None) or {}
    admins = options.get("camera_admins") if isinstance(options.get("camera_admins"), dict) else {}
    row = admins.get(device.device_id) if device.device_id else None
    if isinstance(row, dict) and row.get("username") and row.get("password"):
        return str(row["username"]), str(row["password"]), True
    admin_user = str(options.get("camera_admin_username") or "")
    admin_password = str(options.get("camera_admin_password") or "")
    if admin_user and admin_password:
        return admin_user, admin_password, True
    data = getattr(entry, "data", None) or {}
    user = device.username or data.get("camera_username") or None
    secret = device.password or data.get("camera_password") or None
    return user, secret, False


async def open_sunapi(
    device: WaveDevice,
    username: str | None,
    password: str | None,
    verify_ssl: bool,
    *,
    prefer_given: bool = False,
) -> SunapiClient | None:
    """Return a SUNAPI client when the camera URL answers, else None.

    A locked or rejected camera account is left alone. Wave streams still work.
    ``prefer_given`` uses the admin override instead of the account Wave stored.
    """
    if prefer_given and username and password:
        user, secret = username, password
    else:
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
    mapped: list[MappedStream] | None = None,
) -> list[StreamEndpoint]:
    """Primary and secondary from Wave's stream list, else by picture size.

    Roles stay ``main`` and ``sub`` so existing entity ids do not change.
    The visible names are Primary and Secondary.
    """
    del shared_host
    by_role = {item.role: item for item in mapped or []}
    ranked_ids = _resolution_profile_ids(snapshot)
    token = getattr(wave, "token", None)
    username = getattr(sunapi, "username", None) if sunapi else None
    password = getattr(sunapi, "password", None) if sunapi else None
    endpoints: list[StreamEndpoint] = []
    for role in ("main", "sub"):
        item = by_role.get(role)
        source_channel, profile_id = _mapped_profile(item)
        if profile_id is None:
            profile_id = ranked_ids.get(role, 0)
        resolution = item.resolution if item and item.resolution else None
        if resolution is None:
            resolution = _profile_resolution(snapshot, profile_id, source_channel)
        camera_url = bool(item and item.url and not _hosted_by_wave(item.url, wave))
        if camera_url and item is not None:
            endpoints.append(
                StreamEndpoint(
                    channel=0,
                    role=role,
                    profile_id=profile_id,
                    uri=item.url or "",
                    username=username,
                    password=password if username else None,
                    resolution=resolution,
                    source_channel=source_channel,
                )
            )
            continue
        endpoints.append(
            StreamEndpoint(
                channel=0,
                role=role,
                profile_id=profile_id,
                uri=wave.rtsp(device, secondary=role == "sub"),
                token=token,
                resolution=resolution,
                source_channel=source_channel,
            )
        )
    return endpoints


def _mapped_profile(item: MappedStream | None) -> tuple[int | None, int | None]:
    """Sensor and profile from Wave's URL. Missing numbers are not guessed."""
    if item is None:
        return None, None
    source_channel = item.source_channel
    profile_id = item.profile_id
    if item.url and (source_channel is None or profile_id is None):
        parsed_channel, parsed_profile = channel_and_profile(item.url)
        if source_channel is None:
            source_channel = parsed_channel
        if profile_id is None:
            profile_id = parsed_profile
    return source_channel, profile_id


def _resolution_profile_ids(snapshot: DeviceSnapshot | None) -> dict[str, int]:
    """Largest picture as primary and smallest H.264 as secondary, per channel 0."""
    if snapshot is None or not snapshot.profiles:
        return {}
    found: dict[str, int] = {}
    for channel, role, profile_id in select_main_and_sub(
        snapshot.profiles, snapshot.policies
    ):
        if channel == 0:
            found[role] = profile_id
    return found


def _profile_resolution(
    snapshot: DeviceSnapshot | None,
    profile_id: int | None,
    source_channel: int | None,
) -> str | None:
    """Resolution of the profile Wave named, not the role a size sort would pick."""
    if snapshot is None or not profile_id:
        return None
    matches = [
        profile for profile in snapshot.profiles if profile.profile_id == profile_id
    ]
    if source_channel is not None:
        for profile in matches:
            if profile.channel == source_channel:
                return profile.resolution
    for profile in matches:
        if profile.channel == 0:
            return profile.resolution
    if matches:
        return matches[0].resolution
    return None


def _hosted_by_wave(url: str, wave: WaveServer) -> bool:
    host = urlparse(url).hostname
    return bool(host and host == wave.host)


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
