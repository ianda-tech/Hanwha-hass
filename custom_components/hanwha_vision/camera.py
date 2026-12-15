"""Camera entities using RTSP URIs from SUNAPI streamuri."""

from __future__ import annotations

from yarl import URL

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import OPT_SUB_STREAM
from .coordinator import HanwhaCoordinator
from .entity import _identifier, build_device_info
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
        self._attr_translation_key = role
        self._attr_unique_id = f"{self._identifier}_ch{channel}_{role}"

    async def stream_source(self) -> str | None:
        """Return the RTSP URI with credentials for ffmpeg."""
        endpoint = self._current_endpoint()
        if endpoint is None:
            return None
        username = self._entry.data["username"]
        password = self._entry.data["password"]
        try:
            url = URL(endpoint.uri)
        except ValueError:
            return None
        return str(url.with_user(username).with_password(password))

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        """Return a JPEG from ``video.cgi`` snapshot. Width and height are ignored."""
        endpoint = self._current_endpoint()
        profile = endpoint.profile_id if endpoint else None
        try:
            return await self.coordinator.client.get_snapshot(
                self._channel, profile
            )
        except (SunapiAuthError, SunapiAccountLocked):
            self._entry.async_start_reauth(self.hass)
            return None
        except SunapiError:
            return None

    def _current_endpoint(self) -> StreamEndpoint | None:
        data = self.coordinator.data
        if data is None:
            return self._endpoint
        return data.stream_for(self._channel, self._role) or self._endpoint
