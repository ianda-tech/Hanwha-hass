"""Number entities for levels such as WDR, bitrate, and frame rate."""

from __future__ import annotations

import asyncio

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .config_entity import NUMBER_WRITE_DELAY, HanwhaConfigEntity
from .const import OPT_ALLOW_CONFIG
from .controls import prepare_controls
from .runtime import HanwhaConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HanwhaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create number entities when configuration changes are allowed."""
    if not entry.options.get(OPT_ALLOW_CONFIG, False):
        return
    async_add_entities(
        HanwhaNumber(entry, control, binding)
        for binding in entry.runtime_data.cameras
        for control in prepare_controls(binding.coordinator.data)
        if control.kind == "number"
    )


class HanwhaNumber(HanwhaConfigEntity, NumberEntity):
    """A numeric camera setting. Slider moves are debounced."""

    _entity_domain = "number"

    _attr_mode = NumberMode.SLIDER
    _attr_native_step = 1

    def __init__(self, entry: HanwhaConfigEntry, control, binding=None) -> None:
        super().__init__(entry, control, binding)
        self._attr_native_min_value = float(control.minimum or 0)
        self._attr_native_max_value = float(control.maximum or 0)
        self._pending: float | None = None
        self._sequence = 0

    @property
    def native_value(self) -> float | None:
        current = self._current()
        if current is None:
            return None
        try:
            return float(current)
        except ValueError:
            return None

    async def async_set_native_value(self, value: float) -> None:
        """Remember the slider value and write it once the drag settles."""
        self._pending = value
        self._sequence += 1
        sequence = self._sequence
        await asyncio.sleep(NUMBER_WRITE_DELAY)
        if sequence != self._sequence or self._pending is None:
            return
        await self._commit(self._pending)

    async def _commit(self, value: float) -> None:
        sent = str(int(value)) if float(value).is_integer() else str(value)
        await self._async_write(sent)
