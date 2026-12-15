"""Event entities for analytics occurrences."""

from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import HanwhaEntity
from .hanwha_sunapi.models import HanwhaEvent
from .runtime import HanwhaConfigEntry

EVENT_TYPES = [
    "person",
    "vehicle",
    "face",
    "license_plate",
    "line_crossing",
    "tailgating",
    "social_distancing",
    "mask",
    "intrusion",
    "enter",
    "exit",
    "appear",
    "disappear",
    "loitering",
    "motion",
    "tamper",
    "audio",
    "audio_scream",
    "audio_gunshot",
    "audio_explosion",
    "audio_glass_break",
    "vehicle_bicycle",
    "vehicle_car",
    "vehicle_motorcycle",
    "vehicle_bus",
    "vehicle_truck",
    "slip_and_fall",
    "crowd",
    "object_detection",
]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HanwhaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create one analytics event entity per channel."""
    entities = []
    for binding in entry.runtime_data.cameras:
        snapshot = binding.coordinator.data
        channel_device = snapshot.device.is_nvr
        entities.extend(
            HanwhaAnalyticsEvent(
                entry, channel=channel, channel_device=channel_device, binding=binding
            )
            for channel in snapshot.channels
        )
    async_add_entities(entities)


class HanwhaAnalyticsEvent(HanwhaEntity, EventEntity):
    """Fires once per detection or IVA occurrence.

    The initial event snapshot updates binary sensors only. Occurrences that
    arrive later on the stream trigger this entity.
    """

    _attr_translation_key = "analytics"
    _attr_event_types = EVENT_TYPES

    def __init__(
        self,
        entry: HanwhaConfigEntry,
        *,
        channel: int,
        channel_device: bool,
        binding=None,
    ) -> None:
        """Create the analytics event entity."""
        super().__init__(
            entry, channel=channel, channel_device=channel_device, binding=binding
        )
        self._attr_unique_id = f"{self._identifier}_ch{channel}_analytics"
        self._suggest("event", "analytics")

    @property
    def available(self) -> bool:
        """Unavailable while the event stream is down."""
        return super().available and self._listener.connected

    async def async_added_to_hass(self) -> None:
        """Subscribe to occurrences and to connection changes."""
        await super().async_added_to_hass()
        self.async_on_remove(self._listener.async_add_event_callback(self._on_event))
        self.async_on_remove(
            self._listener.async_add_listener(self.async_write_ha_state)
        )

    def _on_event(self, event: HanwhaEvent) -> None:
        if event.channel not in (self._channel, None):
            return
        if event.kind not in self.event_types:
            return
        attributes = {
            "event_name": event.event_name,
            "rule_id": event.rule_id,
            "sub_type": event.sub_type,
        }
        rule_name = event.attributes.get("rule_name")
        if isinstance(rule_name, str) and rule_name:
            attributes["rule_name"] = rule_name
        self._trigger_event(event.kind, attributes)
        self.async_write_ha_state()
