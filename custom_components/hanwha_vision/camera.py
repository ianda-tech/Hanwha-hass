"""Camera entities using RTSP URIs from SUNAPI streamuri."""

from __future__ import annotations

import asyncio

from yarl import URL

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import OPT_SUB_STREAM
from .coordinator import HanwhaCoordinator
from .entity import _identifier, build_device_info, suggest_entity_id
from .hanwha_sunapi.errors import SunapiAccountLocked, SunapiAuthError, SunapiError
from .hanwha_sunapi.models import StreamEndpoint
from .runtime import HanwhaConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HanwhaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create main and sub cameras for each channel."""
    include_sub = entry.options.get(OPT_SUB_STREAM, True)
    entities: list[HanwhaCamera] = []
    for binding in entry.runtime_data.cameras:
        snapshot = binding.coordinator.data
        channel_device = snapshot.device.is_nvr
        entities.extend(
            _cameras_for(entry, binding, snapshot, include_sub, channel_device)
        )
    async_add_entities(entities)


def authorized_stream_url(
    endpoint: StreamEndpoint,
    *,
    username: str | None,
    password: str | None,
) -> str | None:
    """Return the URL ffmpeg opens.

    A stream that carries a Wave session token uses RTSPS and does not embed
    the password. The token itself is sent as a header. A camera profile uses
    that camera's account when the endpoint has one, otherwise the config
    entry account. ``?stream=1`` is preserved.
    """
    try:
        url = URL(endpoint.uri)
    except ValueError:
        return None
    if endpoint.token:
        if url.scheme == "rtsp":
            url = url.with_scheme("rtsps")
        return str(url)
    user = endpoint.username or username
    secret = endpoint.password if endpoint.username else password
    if user:
        url = url.with_user(user)
    if secret:
        url = url.with_password(secret)
    return str(url)


def stream_auth_header(endpoint: StreamEndpoint | None) -> str | None:
    """Bearer header for a Wave stream. None when the stream has no token."""
    if endpoint is None or not endpoint.token:
        return None
    return f"Authorization: Bearer {endpoint.token}\r\n"


def _cameras_for(entry, binding, snapshot, include_sub, channel_device):
    entities: list[HanwhaCamera] = []
    for channel in snapshot.channels:
        for role in ("main", "sub"):
            if role == "sub" and not include_sub:
                continue
            endpoint = snapshot.stream_for(channel, role)
            if endpoint is None and role == "sub":
                continue
            entities.append(
                HanwhaCamera(
                    entry,
                    channel=channel,
                    role=role,
                    channel_device=channel_device,
                    endpoint=endpoint,
                    binding=binding,
                )
            )
    return entities


class HanwhaCamera(CoordinatorEntity[HanwhaCoordinator], Camera):
    """A main or sub stream.

    Credentials are added to the RTSP URL only when Home Assistant asks for
    the stream source. They are not stored on the entity state.
    """

    _attr_has_entity_name = True
    _attr_supported_features = CameraEntityFeature.STREAM
    _attr_brand = "Hanwha Vision"

    def __init__(
        self,
        entry: HanwhaConfigEntry,
        *,
        channel: int,
        role: str,
        channel_device: bool,
        endpoint: StreamEndpoint | None,
        binding=None,
    ) -> None:
        """Create a camera for one profile role."""
        coordinator = (binding or entry.runtime_data).coordinator
        CoordinatorEntity.__init__(self, coordinator)
        Camera.__init__(self)
        self._entry = entry
        self._channel = channel
        self._role = role
        self._endpoint = endpoint
        snapshot = coordinator.data
        self._identifier = _identifier(snapshot, entry)
        self._attr_device_info = build_device_info(
            snapshot,
            entry,
            channel=channel,
            channel_device=channel_device,
            hass=coordinator.hass,
        )
        self._attr_model = snapshot.device.model
        self._attr_translation_key = "primary" if role == "main" else "secondary"
        suggest_entity_id(self, "camera", snapshot.device.device_name, role)
        self._attr_unique_id = f"{self._identifier}_ch{channel}_{role}"

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        """Tell the dewarp card which cameras are fisheye and how they are mounted."""
        from .fisheye import fisheye_attributes

        data = self.coordinator.data
        if data is None:
            return {}
        return fisheye_attributes(data.device.model, data.views)

    async def stream_source(self) -> str | None:
        """Return the RTSP URI with credentials for ffmpeg."""
        endpoint = self._current_endpoint()
        if endpoint is None:
            return None
        return authorized_stream_url(
            endpoint,
            username=self._entry.data.get("username"),
            password=self._entry.data.get("password"),
        )

    async def async_create_stream(self):
        """Open the stream, adding the Wave session token as a header.

        The token is not placed in the URL, so it does not end up in a log
        line or an entity attribute. Digest credentials, when this stream
        uses them, stay in the URL ffmpeg already expects.
        """
        endpoint = self._current_endpoint()
        header = stream_auth_header(endpoint)
        if not header:
            return await super().async_create_stream()
        from homeassistant.components.camera.prefs import DATA_CAMERA_PREFS
        from homeassistant.components.stream import ATTR_SETTINGS, ATTR_STREAMS
        from homeassistant.components.stream import DOMAIN as STREAM_DOMAIN
        from homeassistant.components.stream import Stream

        if STREAM_DOMAIN not in self.hass.config.components:
            return await super().async_create_stream()
        if not self._create_stream_lock:
            self._create_stream_lock = asyncio.Lock()
        async with self._create_stream_lock:
            if self.stream:
                return self.stream
            source = await self.stream_source()
            if not source:
                return None
            self.stream = Stream(
                self.hass,
                source,
                pyav_options={
                    "rtsp_flags": "prefer_tcp",
                    "stimeout": "5000000",
                    "headers": header,
                },
                stream_settings=self.hass.data[STREAM_DOMAIN][ATTR_SETTINGS],
                dynamic_stream_settings=await self.hass.data[
                    DATA_CAMERA_PREFS
                ].get_dynamic_stream_settings(self.entity_id),
                stream_label=self.entity_id,
            )
            self.hass.data[STREAM_DOMAIN][ATTR_STREAMS].append(self.stream)
            self.stream.set_update_callback(self.async_write_ha_state)
            return self.stream

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        """Return a JPEG from ``video.cgi`` snapshot. Width and height are ignored."""
        endpoint = self._current_endpoint()
        profile = None
        if endpoint is not None and endpoint.username:
            profile = endpoint.profile_id
        try:
            return await self._snapshot(profile)
        except (SunapiAuthError, SunapiAccountLocked):
            self._entry.async_start_reauth(self.hass)
            return None
        except SunapiError:
            return None

    async def _snapshot(self, profile: int | None) -> bytes | None:
        client = self.coordinator.client
        try:
            return await client.get_snapshot(self._channel, profile)
        except (SunapiAuthError, SunapiAccountLocked):
            raise
        except SunapiError:
            if profile is None:
                raise
            return await client.get_snapshot(self._channel, None)

    def _current_endpoint(self) -> StreamEndpoint | None:
        data = self.coordinator.data
        if data is None:
            return self._endpoint
        return data.stream_for(self._channel, self._role) or self._endpoint
