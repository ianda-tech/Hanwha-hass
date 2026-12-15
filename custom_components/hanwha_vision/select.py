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

    _entity_domain = "select"

    def __init__(self, entry: HanwhaConfigEntry, control, binding=None) -> None:
        super().__init__(entry, control, binding)
        options = list(control.options)
        if control.translation_key == "day_night":
            # Hassfest requires lowercase state keys. SUNAPI still uses Auto, Color, BW.
            options = [option.lower() for option in options]
        self._attr_options = options

    @property
    def current_option(self) -> str | None:
        current = self._current()
        if current is None:
            return None
        if self._control.translation_key == "day_night":
            return current.lower()
        return current

    async def async_select_option(self, option: str) -> None:
        if option not in self._attr_options:
            return
        await self._async_write(self._device_value(option))

    def _device_value(self, option: str) -> str:
        """Map a Home Assistant option back to the camera's spelling."""
        if self._control.translation_key != "day_night":
            return option
        for raw in self._control.options:
            if raw.lower() == option:
                return raw
        return option
