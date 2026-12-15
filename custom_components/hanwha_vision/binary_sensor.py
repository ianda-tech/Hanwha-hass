"""Binary sensors fed by the SUNAPI event stream."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .entity import HanwhaEntity, _identifier
from .hanwha_sunapi.events import ONE_SHOT_KINDS, TRANSIENT_KINDS
from .names import (
    RULE_LABELS,
    canonical_rule_id,
    human_rule_name,
    parse_rule_unique_id,
)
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
    icon: str | None = None


SPECS: tuple[BinarySpec, ...] = (
    BinarySpec("motion", "motion", BinarySensorDeviceClass.MOTION),
    BinarySpec("tamper", "tamper", BinarySensorDeviceClass.TAMPER),
    BinarySpec("audio", "audio", BinarySensorDeviceClass.SOUND),
    BinarySpec("person", "person", None, icon="mdi:account"),
    BinarySpec("vehicle", "vehicle", None, icon="mdi:car"),
    BinarySpec("face", "face", None, icon="mdi:face-recognition"),
    BinarySpec("license_plate", "license_plate", None, icon="mdi:card-text"),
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
        None,
        enabled=False,
        icon="mdi:bicycle",
    ),
    BinarySpec("vehicle_car", "vehicle_car", None, enabled=False, icon="mdi:car"),
    BinarySpec(
        "vehicle_motorcycle",
        "vehicle_motorcycle",
        None,
        enabled=False,
        icon="mdi:motorbike",
    ),
    BinarySpec("vehicle_bus", "vehicle_bus", None, enabled=False, icon="mdi:bus"),
    BinarySpec("vehicle_truck", "vehicle_truck", None, enabled=False, icon="mdi:truck"),
    BinarySpec(
        "slip_and_fall", "slip_and_fall", BinarySensorDeviceClass.SAFETY, enabled=False
    ),
    BinarySpec("crowd", "crowd", None, enabled=False, icon="mdi:account-group"),
    BinarySpec(
        "social_distancing",
        "social_distancing",
        None,
        enabled=False,
        icon="mdi:account-multiple-outline",
    ),
    BinarySpec("mask", "mask", None, enabled=False, icon="mdi:face-mask"),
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
    """Create event binary sensors for every camera on the entry."""
    entities: list = []
    for binding in entry.runtime_data.cameras:
        entities.extend(await _setup_camera(hass, entry, binding, async_add_entities))
    async_add_entities(entities)


async def _setup_camera(hass, entry, binding, async_add_entities):
    """Create sensors for one camera."""
    snapshot = binding.coordinator.data
    channel_device = snapshot.device.is_nvr
    entities: list[HanwhaBinarySensor] = []
    holders: dict[tuple, HanwhaRuleBinarySensor] = {}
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
                        binding=binding,
                    )
                )
                continue
            entities.append(
                HanwhaBinarySensor(
                    entry,
                    spec,
                    channel=channel,
                    channel_device=channel_device,
                    binding=binding,
                )
            )
        for rule in snapshot.rules:
            if rule.channel != channel:
                continue
            stable_rule = canonical_rule_id(rule.rule_id)
            if stable_rule is None:
                continue
            entities.append(
                _rule_sensor(
                    entry,
                    channel=channel,
                    channel_device=channel_device,
                    kind=rule.kind,
                    rule_id=stable_rule,
                    rule_name=rule.name,
                    sub_type=None,
                    holders=holders,
                    binding=binding,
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
                binding=binding,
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
                binding=binding,
            )
        )
    if snapshot.wiseai is not None:
        entities.append(HanwhaWiseAiBinarySensor(entry, binding=binding))
    entities.append(HanwhaClockBinarySensor(entry, binding=binding))
    known_rules = set(holders)
    remembered = await _load_rules(hass, entry, _identifier(snapshot, entry))
    for record in remembered:
        key = (record["channel"], record["kind"], record["rule_id"])
        if key in known_rules or record["kind"] not in RULE_LABELS:
            continue
        if record["channel"] not in snapshot.channels:
            continue
        entities.append(
            _rule_sensor(
                entry,
                channel=int(record["channel"]),
                channel_device=channel_device,
                kind=str(record["kind"]),
                rule_id=str(record["rule_id"]),
                rule_name=record.get("rule_name"),
                sub_type=record.get("sub_type"),
                holders=holders,
                binding=binding,
            )
        )
        known_rules.add(key)
    store = Store(
        hass, 1, f"{DOMAIN}.rules.{entry.entry_id}.{_identifier(snapshot, entry)}"
    )

    def _persist() -> None:
        records = [
            sensor.as_record()
            for sensor in holders.values()
        ]

        async def _save() -> None:
            await store.async_save({"rules": records})

        hass.async_create_task(_save())

    def _discover(event) -> None:
        """Add a per-rule sensor the first time a WiseAI rule is seen."""
        rule_name = _named_rule(
            snapshot, event.channel, event.kind, event.rule_id, event.attributes.get("rule_name")
        )
        stable_rule = canonical_rule_id(event.rule_id)
        if (
            event.channel is None
            or stable_rule is None
            or not isinstance(rule_name, str)
            or not rule_name
            or event.kind not in RULE_LABELS
        ):
            return
        key = (event.channel, event.kind, stable_rule)
        name = human_rule_name(
            event.kind, rule_name, sub_type=event.sub_type
        )
        existing = holders.get(key)
        if existing is not None:
            existing.note(rule_name=rule_name, sub_type=event.sub_type, name=name)
            _persist()
            return
        if key in known_rules:
            return
        known_rules.add(key)
        sensor = _rule_sensor(
            entry,
            channel=event.channel,
            channel_device=channel_device,
            kind=event.kind,
            rule_id=stable_rule,
            rule_name=rule_name,
            sub_type=event.sub_type,
            holders=holders,
            binding=binding,
        )
        async_add_entities([sensor])
        _persist()

    binding.listener.async_add_discovery(_discover)
    if remembered:
        _persist()
    return entities


def _named_rule(snapshot, channel, kind, rule_id, event_name) -> str | None:
    """Prefer the name stored in the camera configuration over a placeholder."""
    suffix = "" if rule_id is None else str(rule_id).split(":")[-1]
    for rule in getattr(snapshot, "rules", []) or []:
        if channel is not None and rule.channel not in {channel, 0}:
            continue
        if str(rule.rule_id) not in {str(rule_id), suffix}:
            continue
        if not rule.name:
            continue
        if rule.kind == kind:
            return rule.name.strip()
    if isinstance(event_name, str) and event_name.strip():
        return event_name.strip()
    return None


def _rule_sensor(
    entry: HanwhaConfigEntry,
    *,
    channel: int,
    channel_device: bool,
    kind: str,
    rule_id: str,
    rule_name: str | None,
    sub_type: str | None,
    holders: dict[tuple, HanwhaRuleBinarySensor],
    binding=None,
    camera_name: str | None = None,
) -> HanwhaRuleBinarySensor:
    sensor = HanwhaRuleBinarySensor(
        entry,
        channel=channel,
        channel_device=channel_device,
        kind=kind,
        rule_id=rule_id,
        name=human_rule_name(
            kind,
            rule_name,
            sub_type=sub_type,
            camera_name=camera_name,
            rule_id=rule_id,
        ),
        sub_type=sub_type,
        rule_name=rule_name,
        binding=binding,
    )
    holders[(channel, kind, rule_id)] = sensor
    return sensor


async def _load_rules(
    hass: HomeAssistant, entry: HanwhaConfigEntry, identifier: str
) -> list[dict]:
    """Rules seen before, plus entity-registry leftovers from 0.2.0."""
    store = Store(
        hass, 1, f"{DOMAIN}.rules.{entry.entry_id}.{identifier}"
    )
    stored = await store.async_load()
    found: dict[tuple, dict] = {}
    if isinstance(stored, dict):
        for item in stored.get("rules") or []:
            if not isinstance(item, dict):
                continue
            if item.get("channel") is None or not item.get("kind") or not item.get("rule_id"):
                continue
            found[(item["channel"], item["kind"], item["rule_id"])] = item
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.domain != "binary_sensor" or not entity.unique_id:
            continue
        parsed = parse_rule_unique_id(entity.unique_id, identifier)
        if parsed is None:
            continue
        key = (parsed["channel"], parsed["kind"], parsed["rule_id"])
        found.setdefault(key, parsed)
    return list(found.values())


def _device_class_for(kind: str) -> BinarySensorDeviceClass | None:
    """Device class for a dynamically created rule sensor."""
    if kind in _ICONS:
        return None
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


_ICONS = {
    "person": "mdi:account",
    "vehicle": "mdi:car",
    "vehicle_car": "mdi:car",
    "vehicle_truck": "mdi:truck",
    "vehicle_bus": "mdi:bus",
    "vehicle_bicycle": "mdi:bicycle",
    "vehicle_motorcycle": "mdi:motorbike",
    "face": "mdi:face-recognition",
    "license_plate": "mdi:card-text",
    "crowd": "mdi:account-group",
    "mask": "mdi:face-mask",
    "social_distancing": "mdi:account-multiple-outline",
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
        binding=None,
    ) -> None:
        """Create a sensor for one event kind."""
        super().__init__(
            entry, channel=channel, channel_device=channel_device, binding=binding
        )
        self._kind = spec.kind
        self._rule_id: str | None = None
        self._attr_translation_key = spec.key
        self._attr_device_class = spec.device_class
        if spec.icon:
            self._attr_icon = spec.icon
        self._attr_entity_registry_enabled_default = spec.enabled
        if spec.diagnostic:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
        suffix = spec.kind
        self._attr_unique_id = f"{self._identifier}_ch{channel}_{suffix}"
        self._suggest("binary_sensor", spec.kind)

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
        sub_type: str | None = None,
        rule_name: str | None = None,
        binding=None,
    ) -> None:
        """Create a sensor for one configured rule."""
        spec = BinarySpec(
            kind, kind, _device_class_for(kind), icon=_ICONS.get(kind)
        )
        super().__init__(
            entry,
            spec,
            channel=channel,
            channel_device=channel_device,
            binding=binding,
        )
        self._rule_id = rule_id
        self._sub_type = sub_type
        self._rule_name = rule_name
        self._attr_translation_key = None
        self._attr_name = name
        self._attr_unique_id = f"{self._identifier}_ch{channel}_{kind}_{rule_id}"
        self._suggest("binary_sensor", name)

    def note(self, *, rule_name: str, sub_type: str | None, name: str) -> None:
        """Keep the stored rule name in step with the latest event."""
        self._rule_name = rule_name
        if sub_type:
            self._sub_type = sub_type
        self.apply_name(name)

    def apply_name(self, name: str) -> None:
        """Refresh the visible name without touching the unique id."""
        if self._attr_name == name:
            return
        self._attr_name = name
        if self.hass is not None:
            self.async_write_ha_state()

    def as_record(self) -> dict[str, object]:
        """Persist enough to recreate this sensor after a reload."""
        return {
            "channel": self._channel,
            "kind": self._kind,
            "rule_id": self._rule_id,
            "rule_name": self._rule_name,
            "sub_type": self._sub_type,
        }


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
        binding=None,
    ) -> None:
        """Create one alarm sensor."""
        super().__init__(
            entry, channel=channel, channel_device=channel_device, binding=binding
        )
        self._kind = kind
        self._rule_id = str(index)
        self._attr_translation_key = kind
        self._attr_translation_placeholders = {"number": str(index)}
        self._attr_unique_id = f"{self._identifier}_{kind}_{index}"
        self._suggest("binary_sensor", f"{kind}_{index}")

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


# Detections the WiseAI sensor summarises. App-running status is not included:
# the camera reports that as Active the whole time the app is loaded.
_AI_AGGREGATE_KINDS = TRANSIENT_KINDS | ONE_SHOT_KINDS | frozenset(
    {"mask", "social_distancing"}
)


class HanwhaWiseAiBinarySensor(HanwhaEntity, BinarySensorEntity):
    """On while any WiseAI detection sensor is on.

    This is not the app status. A running device class made a quiet scene
    read as Not running while WiseAI was still sending events.
    """

    _attr_translation_key = "wiseai_detection"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: HanwhaConfigEntry, binding=None) -> None:
        """Create the WiseAI aggregate on the parent device."""
        super().__init__(entry, channel=None, channel_device=False, binding=binding)
        self._attr_unique_id = f"{self._identifier}_wiseai"
        self._suggest("binary_sensor", "wiseai")

    @property
    def is_on(self) -> bool:
        """True when any child detection is on, including after auto-off."""
        return any(
            self._listener.is_on(None, kind) for kind in _AI_AGGREGATE_KINDS
        )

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


class HanwhaClockBinarySensor(HanwhaEntity, BinarySensorEntity):
    """On when the camera's event time is not the time Home Assistant has."""

    _attr_translation_key = "clock"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry, binding=None) -> None:
        super().__init__(entry, channel=None, channel_device=False, binding=binding)
        self._attr_unique_id = f"{self._identifier}_clock"
        self._suggest("binary_sensor", "clock")

    @property
    def is_on(self) -> bool:
        return bool(self._listener.clock_out_of_sync)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._listener.async_add_listener(self.async_write_ha_state))
