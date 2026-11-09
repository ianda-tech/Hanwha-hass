"""Binary sensors fed by the SUNAPI event stream."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import HanwhaEntity
from .runtime import HanwhaConfigEntry


@dataclass(frozen=True)
class BinarySpec:
    """One binary sensor kind."""

    kind: str
    key: str
    device_class: BinarySensorDeviceClass | None
    enabled: bool = True
    diagnostic: bool = False
    parent_device: bool = False


SPECS: tuple[BinarySpec, ...] = (
    BinarySpec("motion", "motion", BinarySensorDeviceClass.MOTION),
    BinarySpec("tamper", "tamper", BinarySensorDeviceClass.TAMPER),
    BinarySpec("audio", "audio", BinarySensorDeviceClass.SOUND),
    BinarySpec("person", "person", BinarySensorDeviceClass.OCCUPANCY),
    BinarySpec("vehicle", "vehicle", BinarySensorDeviceClass.OCCUPANCY),
    BinarySpec("face", "face", BinarySensorDeviceClass.OCCUPANCY),
    BinarySpec("license_plate", "license_plate", BinarySensorDeviceClass.OCCUPANCY),
    BinarySpec("line_crossing", "line_crossing", BinarySensorDeviceClass.MOTION),
    BinarySpec("tailgating", "tailgating", BinarySensorDeviceClass.MOTION),
    BinarySpec("intrusion", "intrusion", BinarySensorDeviceClass.MOTION),
    BinarySpec("loitering", "loitering", BinarySensorDeviceClass.MOTION),
    BinarySpec("enter", "enter", BinarySensorDeviceClass.MOTION),
    BinarySpec("exit", "exit", BinarySensorDeviceClass.MOTION),
    BinarySpec("appear", "appear", BinarySensorDeviceClass.MOTION),
    BinarySpec("disappear", "disappear", BinarySensorDeviceClass.MOTION, enabled=False),
    BinarySpec("defocus", "defocus", BinarySensorDeviceClass.PROBLEM, enabled=False),
    BinarySpec("fog", "fog", BinarySensorDeviceClass.PROBLEM, enabled=False),
    BinarySpec(
        "audio_scream", "audio_scream", BinarySensorDeviceClass.SOUND, enabled=False
    ),
    BinarySpec(
        "audio_gunshot", "audio_gunshot", BinarySensorDeviceClass.SOUND, enabled=False
    ),
    BinarySpec(
        "audio_explosion",
        "audio_explosion",
        BinarySensorDeviceClass.SOUND,
        enabled=False,
    ),
    BinarySpec(
        "audio_glass_break",
        "audio_glass_break",
        BinarySensorDeviceClass.SOUND,
        enabled=False,
    ),
    BinarySpec(
        "vehicle_bicycle",
        "vehicle_bicycle",
        BinarySensorDeviceClass.OCCUPANCY,
        enabled=False,
    ),
    BinarySpec(
        "vehicle_car", "vehicle_car", BinarySensorDeviceClass.OCCUPANCY, enabled=False
    ),
    BinarySpec(
        "vehicle_motorcycle",
        "vehicle_motorcycle",
        BinarySensorDeviceClass.OCCUPANCY,
        enabled=False,
    ),
    BinarySpec(
        "vehicle_bus", "vehicle_bus", BinarySensorDeviceClass.OCCUPANCY, enabled=False
    ),
    BinarySpec(
        "vehicle_truck",
        "vehicle_truck",
        BinarySensorDeviceClass.OCCUPANCY,
        enabled=False,
    ),
    BinarySpec(
        "slip_and_fall", "slip_and_fall", BinarySensorDeviceClass.SAFETY, enabled=False
    ),
    BinarySpec("crowd", "crowd", BinarySensorDeviceClass.OCCUPANCY, enabled=False),
    BinarySpec(
        "social_distancing",
        "social_distancing",
        BinarySensorDeviceClass.OCCUPANCY,
        enabled=False,
    ),
    BinarySpec("mask", "mask", BinarySensorDeviceClass.OCCUPANCY, enabled=False),
    BinarySpec(
        "sd_fail",
        "sd_fail",
        BinarySensorDeviceClass.PROBLEM,
        enabled=False,
        diagnostic=True,
        parent_device=True,
    ),
    BinarySpec(
        "sd_full",
        "sd_full",
        BinarySensorDeviceClass.PROBLEM,
        enabled=False,
        diagnostic=True,
        parent_device=True,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HanwhaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create event binary sensors for each channel."""
    snapshot = entry.runtime_data.coordinator.data
    channel_device = snapshot.device.is_nvr
    entities: list[HanwhaBinarySensor] = []
    parent_done: set[str] = set()
    for channel in snapshot.channels:
        for spec in SPECS:
            if spec.parent_device:
                if spec.kind in parent_done:
                    continue
                parent_done.add(spec.kind)
                entities.append(
                    HanwhaBinarySensor(
                        entry,
                        spec,
                        channel=channel,
                        channel_device=False,
                    )
                )
                continue
            entities.append(
                HanwhaBinarySensor(
                    entry,
                    spec,
                    channel=channel,
                    channel_device=channel_device,
                )
            )
        for rule in snapshot.rules:
            if rule.channel != channel:
                continue
            entities.append(
                HanwhaRuleBinarySensor(
                    entry,
                    channel=channel,
                    channel_device=channel_device,
                    kind=rule.kind,
                    rule_id=rule.rule_id,
                    name=rule.name,
                )
            )
    for index in snapshot.alarm_inputs:
        entities.append(
            HanwhaAlarmBinarySensor(
                entry,
                kind="alarm_input",
                index=index,
                channel=snapshot.channels[0],
                channel_device=channel_device,
            )
        )
    for index in snapshot.alarm_outputs:
        entities.append(
            HanwhaAlarmBinarySensor(
                entry,
                kind="alarm_output",
                index=index,
                channel=snapshot.channels[0],
                channel_device=channel_device,
            )
        )
    if snapshot.wiseai is not None:
        entities.append(HanwhaWiseAiBinarySensor(entry))
    known_rules = {
        (rule.channel, rule.kind, rule.rule_id) for rule in snapshot.rules
    }

    def _discover(event) -> None:
        """Add a per-rule sensor the first time a WiseAI rule is seen."""
        rule_name = event.attributes.get("rule_name")
        if (
            event.channel is None
            or not event.rule_id
            or not isinstance(rule_name, str)
            or not rule_name
            or event.kind not in _RULE_LABELS
        ):
            return
        key = (event.channel, event.kind, str(event.rule_id))
        if key in known_rules:
            return
        known_rules.add(key)
        async_add_entities(
            [
                HanwhaRuleBinarySensor(
                    entry,
                    channel=event.channel,
                    channel_device=channel_device,
                    kind=event.kind,
                    rule_id=str(event.rule_id),
                    name=f"{_RULE_LABELS[event.kind]} {rule_name}",
                )
            ]
        )

    entry.runtime_data.listener.async_add_discovery(_discover)
    async_add_entities(entities)


def _device_class_for(kind: str) -> BinarySensorDeviceClass:
    """Device class for a dynamically created rule sensor."""
    if kind in {"person", "vehicle", "face", "license_plate"}:
        return BinarySensorDeviceClass.OCCUPANCY
    if kind in {
        "audio",
        "audio_scream",
        "audio_gunshot",
        "audio_explosion",
        "audio_glass_break",
    }:
        return BinarySensorDeviceClass.SOUND
    if kind == "tamper":
        return BinarySensorDeviceClass.TAMPER
    return BinarySensorDeviceClass.MOTION


_RULE_LABELS = {
    "line_crossing": "Line crossing",
    "intrusion": "Intrusion",
    "loitering": "Loitering",
    "tailgating": "Tailgating",
    "motion": "Motion",
    "person": "Person",
    "vehicle": "Vehicle",
    "enter": "Enter",
    "exit": "Exit",
    "appear": "Appear",
}


class HanwhaBinarySensor(HanwhaEntity, BinarySensorEntity):
    """A state mirrored from the event stream."""

    def __init__(
        self,
        entry: HanwhaConfigEntry,
        spec: BinarySpec,
        *,
        channel: int,
        channel_device: bool,
    ) -> None:
        """Create a sensor for one event kind."""
        super().__init__(entry, channel=channel, channel_device=channel_device)
        self._kind = spec.kind
        self._rule_id: str | None = None
        self._attr_translation_key = spec.key
        self._attr_device_class = spec.device_class
        self._attr_entity_registry_enabled_default = spec.enabled
        if spec.diagnostic:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
        suffix = spec.kind
        self._attr_unique_id = f"{self._identifier}_ch{channel}_{suffix}"

    @property
    def available(self) -> bool:
        """Event sensors are unavailable while the stream is down."""
        return super().available and self._listener.connected

    @property
    def is_on(self) -> bool:
        """Return the latest event state."""
        return self._listener.is_on(self._channel, self._kind, self._rule_id)

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        """Expose the WiseAI or IVA rule id and name when the event has them."""
        event = self._listener.latest(self._channel, self._kind, self._rule_id)
        if event is None:
            return {}
        attributes: dict[str, str] = {}
        if event.rule_id:
            attributes["rule_id"] = event.rule_id
        rule_name = event.attributes.get("rule_name")
        if isinstance(rule_name, str) and rule_name:
            attributes["rule_name"] = rule_name
        return attributes

    async def async_added_to_hass(self) -> None:
        """Subscribe to the event listener."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._listener.async_add_listener(self.async_write_ha_state)
        )


class HanwhaRuleBinarySensor(HanwhaBinarySensor):
    """A line or area sensor named by the camera."""

    def __init__(
        self,
        entry: HanwhaConfigEntry,
        *,
        channel: int,
        channel_device: bool,
        kind: str,
        rule_id: str,
        name: str,
    ) -> None:
        """Create a sensor for one configured rule."""
        spec = BinarySpec(kind, kind, _device_class_for(kind))
        super().__init__(
            entry, spec, channel=channel, channel_device=channel_device
        )
        self._rule_id = rule_id
        self._attr_translation_key = None
        self._attr_name = name
        self._attr_unique_id = f"{self._identifier}_ch{channel}_{kind}_{rule_id}"


class HanwhaAlarmBinarySensor(HanwhaEntity, BinarySensorEntity):
    """Alarm input or output state."""

    def __init__(
        self,
        entry: HanwhaConfigEntry,
        *,
        kind: str,
        index: int,
        channel: int,
        channel_device: bool,
    ) -> None:
        """Create one alarm sensor."""
        super().__init__(entry, channel=channel, channel_device=channel_device)
        self._kind = kind
        self._rule_id = str(index)
        self._attr_translation_key = kind
        self._attr_translation_placeholders = {"number": str(index)}
        self._attr_unique_id = f"{self._identifier}_{kind}_{index}"

    @property
    def available(self) -> bool:
        """Unavailable while the event stream is down."""
        return (
            self._coordinator.last_update_success and self._listener.connected
        )

    @property
    def is_on(self) -> bool:
        """Return the alarm state reported by the event stream."""
        return self._listener.is_on(self._channel, self._kind, self._rule_id) or (
            self._listener.is_on(None, self._kind, self._rule_id)
        )

    async def async_added_to_hass(self) -> None:
        """Subscribe to the event listener."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._listener.async_add_listener(self.async_write_ha_state)
        )


class HanwhaWiseAiBinarySensor(HanwhaEntity, BinarySensorEntity):
    """Whether the WiseAI Open Platform app is running."""

    _attr_translation_key = "wiseai"
    _attr_device_class = BinarySensorDeviceClass.RUNNING
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: HanwhaConfigEntry) -> None:
        """Create the WiseAI status sensor on the parent device."""
        super().__init__(entry, channel=None, channel_device=False)
        self._attr_unique_id = f"{self._identifier}_wiseai"

    @property
    def is_on(self) -> bool:
        """Prefer a live app-status event, otherwise the last polled status."""
        live = self._listener.kind_state("wiseai_status")
        if live is not None:
            return live
        status = (self._coordinator.data.wiseai or {}).get("status", "")
        return status.lower() in {"running", "active"}

    async def async_added_to_hass(self) -> None:
        """Refresh when either the poll or the event stream changes."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._coordinator.async_add_listener(self._handle_update)
        )
        self.async_on_remove(
            self._listener.async_add_listener(self.async_write_ha_state)
        )

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()
