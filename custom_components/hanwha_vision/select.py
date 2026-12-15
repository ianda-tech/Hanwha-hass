"""Select entities for camera enumerations such as day/night and codec."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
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
    """Create select entities when configuration changes are allowed."""
    if not entry.options.get(OPT_ALLOW_CONFIG, False):
        return
    async_add_entities(
        HanwhaSelect(entry, control, binding)
        for binding in entry.runtime_data.cameras
        for control in prepare_controls(binding.coordinator.data)
        if control.kind == "select"
    )


class HanwhaSelect(HanwhaConfigEntity, SelectEntity):
    """One camera enumeration."""

    def __init__(self, entry: HanwhaConfigEntry, control, binding=None) -> None:
        super().__init__(entry, control, binding)
        self._attr_options = list(control.options)

    @property
    def current_option(self) -> str | None:
        return self._current()

    async def async_select_option(self, option: str) -> None:
        if option not in self._attr_options:
            return
        await self._async_write(option)
