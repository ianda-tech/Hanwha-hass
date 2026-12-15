"""Diagnostic sensors for firmware and the event stream."""

from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import OPT_DIAGNOSTICS
from .hanwha_sunapi.parse import wiseai_install_state
from .coordinator import HanwhaCoordinator
from .entity import _identifier, build_device_info, suggest_entity_id
from .recordings import media_uri
from .runtime import HanwhaConfigEntry

_STREAM_OPTIONS = ["connected", "disconnected", "reauth_required"]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HanwhaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create diagnostic sensors."""
    entities: list[SensorEntity] = []
    for binding in entry.runtime_data.cameras:
        entities.extend(
            [
                HanwhaEventStreamSensor(entry, binding),
                HanwhaLastEventSensor(entry, binding),
                HanwhaClockDriftSensor(entry, binding),
            ]
        )
        if _has_sunapi(binding.client) or binding.coordinator.data.wiseai:
            entities.append(HanwhaWiseAiStatusSensor(entry, binding))
        if entry.options.get(OPT_DIAGNOSTICS, True):
            entities.extend(
                [
                    HanwhaTextSensor(
                        entry, "model", lambda data: data.device.model, binding=binding
                    ),
                    HanwhaTextSensor(
                        entry,
                        "firmware",
                        lambda data: data.device.firmware_version,
                        binding=binding,
                    ),
                    HanwhaTextSensor(
                        entry,
                        "cgi_version",
                        lambda data: data.device.cgi_version,
                        binding=binding,
                    ),
                    HanwhaTextSensor(
                        entry,
                        "opensdk_version",
                        lambda data: data.device.opensdk_version,
                        binding=binding,
                    ),
                ]
            )
            snapshot = binding.coordinator.data
            for channel in snapshot.channels:
                for role in ("main", "sub"):
                    entities.append(
                        HanwhaResolutionSensor(entry, channel, role, binding)
                    )
    async_add_entities(entities)


def _has_sunapi(client) -> bool:
    if hasattr(client, "set_clock"):
        return True
    inner = getattr(client, "sunapi", None)
    return inner is not None and hasattr(inner, "set_clock")


class _HanwhaSensor(CoordinatorEntity[HanwhaCoordinator], SensorEntity):
    """A diagnostic sensor on the parent device."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: HanwhaConfigEntry, key: str, binding=None) -> None:
        runtime = binding or entry.runtime_data
        coordinator = runtime.coordinator
        super().__init__(coordinator)
        self._entry = entry
        self._listener = runtime.listener
        snapshot = coordinator.data
        identifier = _identifier(snapshot, entry)
        self._attr_translation_key = key
        self._attr_unique_id = f"{identifier}_{key}"
        self._attr_device_info = build_device_info(
            snapshot, entry, channel=None, channel_device=False, hass=coordinator.hass
        )
        suggest_entity_id(self, "sensor", snapshot.device.device_name, key)

    async def async_added_to_hass(self) -> None:
        """Also refresh when the event stream connects or drops."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._listener.async_add_listener(self.async_write_ha_state)
        )


class HanwhaTextSensor(_HanwhaSensor):
    """A string copied from device info."""

    def __init__(self, entry: HanwhaConfigEntry, key: str, reader, binding=None) -> None:
        super().__init__(entry, key, binding)
        self._reader = reader

    @property
    def native_value(self) -> str | None:
        """Return the device-info field."""
        if self.coordinator.data is None:
            return None
        return self._reader(self.coordinator.data)


class HanwhaEventStreamSensor(_HanwhaSensor):
    """Whether the monitordiff stream is up."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = _STREAM_OPTIONS

    def __init__(self, entry: HanwhaConfigEntry, binding=None) -> None:
        super().__init__(entry, "event_stream", binding)

    @property
    def native_value(self) -> str:
        """Return connected, disconnected, or reauth_required."""
        if self._listener.auth_failure:
            return "reauth_required"
        if self._listener.connected:
            return "connected"
        return "disconnected"


class HanwhaClockDriftSensor(_HanwhaSensor):
    """How far the camera clock is from Home Assistant, in seconds."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_suggested_display_precision = 0

    def __init__(self, entry: HanwhaConfigEntry, binding=None) -> None:
        super().__init__(entry, "clock_drift", binding)

    @property
    def native_value(self) -> float | None:
        drift = self._listener.clock_drift
        if drift is None:
            return None
        return abs(drift.total_seconds())


class HanwhaWiseAiStatusSensor(_HanwhaSensor):
    """Whether WiseAI is a running app, stopped, missing, or built in."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["running", "stopped", "not_installed", "built_in"]

    def __init__(self, entry: HanwhaConfigEntry, binding=None) -> None:
        super().__init__(entry, "wiseai", binding)

    @property
    def native_value(self) -> str:
        data = self.coordinator.data
        return wiseai_install_state(data.device.model, data.wiseai)


class HanwhaResolutionSensor(_HanwhaSensor):
    """Resolution of the primary or secondary stream. The entity id keeps main or sub."""

    def __init__(self, entry: HanwhaConfigEntry, channel: int, role: str, binding=None) -> None:
        super().__init__(entry, f"ch{channel}_{role}_resolution", binding)
        self._channel = channel
        self._role = role
        self._attr_translation_key = "stream_resolution"
        label = "primary" if role == "main" else "secondary"
        self._attr_translation_placeholders = {
            "role": "Primary" if role == "main" else "Secondary",
        }
        suggest_entity_id(
            self,
            "sensor",
            self.coordinator.data.device.device_name,
            f"{label}_resolution",
        )

    @property
    def native_value(self) -> str | None:
        data = self.coordinator.data
        if data is None:
            return None
        stream = data.stream_for(self._channel, self._role)
        if stream is None:
            return None
        if stream.resolution:
            return stream.resolution
        for profile in data.profiles:
            if profile.channel == self._channel and profile.profile_id == stream.profile_id:
                return profile.resolution
        return None


class HanwhaLastEventSensor(_HanwhaSensor):
    """Timestamp of the newest event, including unknown ones."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, entry: HanwhaConfigEntry, binding=None) -> None:
        super().__init__(entry, "last_event", binding)

    @property
    def native_value(self) -> datetime | None:
        """Return the time of the last event."""
        return self._listener.last_event_at

    @property
    def extra_state_attributes(self) -> dict[str, str | None]:
        """Expose the last event name and a short recording around it."""
        attributes: dict[str, str | None] = {"event_name": self._listener.last_event_name}
        moment = self._listener.last_event_at
        snapshot = self.coordinator.data
        if moment is None or snapshot is None:
            return attributes
        client = self.coordinator.client
        device = getattr(client, "device", None)
        camera_id = device.device_id if device is not None else None
        if camera_id is None:
            camera_id = getattr(snapshot, "registry_id", None) or snapshot.device.unique_id
        if camera_id:
            attributes["recording"] = media_uri(
                self._entry.entry_id,
                camera_id,
                moment - timedelta(seconds=15),
                moment + timedelta(seconds=30),
            )
        return attributes
