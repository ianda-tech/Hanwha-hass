"""Diagnostic sensors for firmware and the event stream."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import OPT_DIAGNOSTICS
from .coordinator import HanwhaCoordinator
from .entity import build_device_info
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
            ]
        )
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
    async_add_entities(entities)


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
        identifier = snapshot.device.unique_id or entry.unique_id or entry.entry_id
        self._attr_translation_key = key
        self._attr_unique_id = f"{identifier}_{key}"
        self._attr_device_info = build_device_info(
            snapshot, entry, channel=None, channel_device=False
        )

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
        """Expose the last event name without the raw payload."""
        return {"event_name": self._listener.last_event_name}
