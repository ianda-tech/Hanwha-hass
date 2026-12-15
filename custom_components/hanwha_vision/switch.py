"""Switch entities for two-value settings such as flip and mirror."""

from __future__ import annotations

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .config_entity import HanwhaConfigEntity
from .const import OPT_ALLOW_CONFIG
from .controls import prepare_controls
from .runtime import HanwhaConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HanwhaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create switch entities when configuration changes are allowed."""
    if not entry.options.get(OPT_ALLOW_CONFIG, False):
        return
    async_add_entities(
        HanwhaSwitch(entry, control, binding)
        for binding in entry.runtime_data.cameras
        for control in prepare_controls(binding.coordinator.data)
        if control.kind == "switch"
    )


class HanwhaSwitch(HanwhaConfigEntity, SwitchEntity):
    """A two-value camera setting, using the camera's own on and off strings."""

    _entity_domain = "switch"

    @property
    def is_on(self) -> bool | None:
        current = self._current()
        if current is None or self._control.on_value is None:
            return None
        return current.strip().lower() == self._control.on_value.strip().lower()

    async def async_turn_on(self, **kwargs: object) -> None:
        if self._control.on_value is not None:
            await self._async_write(self._control.on_value)

    async def async_turn_off(self, **kwargs: object) -> None:
        if self._control.off_value is not None:
            await self._async_write(self._control.off_value)
