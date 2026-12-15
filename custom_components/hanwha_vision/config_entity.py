"""Shared write path for configuration entities."""

from __future__ import annotations

import logging

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .controls import PreparedControl, lookup_value
from .coordinator import HanwhaCoordinator
from .entity import _identifier, build_device_info, suggest_entity_id
from .hanwha_sunapi.errors import SunapiError
from .runtime import HanwhaConfigEntry

_LOGGER = logging.getLogger(__name__)

# Slider drags call set once per step. Wait until the value settles.
NUMBER_WRITE_DELAY = 0.8


class HanwhaConfigEntity(CoordinatorEntity[HanwhaCoordinator]):
    """A configuration entity backed by one SUNAPI setting."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_has_entity_name = True

    def __init__(
        self, entry: HanwhaConfigEntry, control: PreparedControl, binding=None
    ) -> None:
        runtime = binding or entry.runtime_data
        super().__init__(runtime.coordinator)
        self._client = runtime.client
        self._entry = entry
        self._control = control
        snapshot = self.coordinator.data
        identifier = _identifier(snapshot, entry)
        role = "" if not control.role else f"_{control.role}"
        # Role, not the SUNAPI profile number. Rebinding primary from profile 1
        # to profile 2 must not create a second entity.
        self._attr_unique_id = (
            f"{identifier}_ch{control.channel}{role}_{control.control_id}"
        )
        self._attr_translation_key = control.translation_key
        if control.role:
            self._attr_translation_placeholders = {"role": control.role_label}
        self._attr_device_info = build_device_info(
            snapshot,
            entry,
            channel=control.channel,
            channel_device=snapshot.device.is_nvr,
            hass=self.coordinator.hass,
        )
        domain = getattr(self, "_entity_domain", None)
        if domain:
            thing = control.translation_key or control.control_id
            if control.role:
                thing = f"{control.role}_{thing}"
            suggest_entity_id(self, domain, snapshot.device.device_name, thing)

    def _current(self) -> str | None:
        data = self.coordinator.data
        if data is None:
            return None
        flat = data.views.get(self._control.submenu, {})
        return lookup_value(
            flat,
            self._control.read_channel,
            self._control.parameter,
            self._control.profile_id,
        )

    async def _async_write(self, value: str) -> None:
        """Send one setting, require the readback to match, then refresh."""
        params: dict[str, object] = {
            "Channel": self._control.read_channel,
            self._control.parameter: value,
        }
        if self._control.profile_id is not None:
            params["Profile"] = self._control.profile_id
        try:
            flat = await self.coordinator.client.apply_setting(
                self._control.cgi,
                self._control.submenu,
                self._control.action,
                params,
            )
        except SunapiError as err:
            _LOGGER.debug("Configuration write failed: %s", type(err).__name__)
            self.async_write_ha_state()
            raise HomeAssistantError(
                "The camera did not accept the configuration change."
            ) from err
        readback = lookup_value(
            flat,
            self._control.read_channel,
            self._control.parameter,
            self._control.profile_id,
        )
        if readback is None or readback.strip() != str(value).strip():
            self.async_write_ha_state()
            raise HomeAssistantError(
                "The camera did not keep the new value. The previous value remains."
            )
        await self.coordinator.async_request_refresh()
        self.async_write_ha_state()
