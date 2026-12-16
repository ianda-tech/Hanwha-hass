"""Repair flow that sets NTP only after the user submits."""

from __future__ import annotations

import voluptuous as vol

from homeassistant import data_entry_flow
from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from homeassistant.helpers import issue_registry as ir

from .button import sunapi_of, sync_camera_clock
from .clock import default_ntp_server
from .const import DOMAIN


class ClockNtpRepairFlow(RepairsFlow):
    """Ask for an NTP server, then set the camera clock."""

    def __init__(self, issue_data: dict | None) -> None:
        self._issue_data = issue_data or {}

    async def async_step_init(
        self, user_input: dict[str, str] | None = None
    ) -> data_entry_flow.FlowResult:
        """Show the NTP server. Nothing is written until this form is submitted."""
        binding = _binding(self.hass, self._issue_data)
        if binding is None or sunapi_of(binding.client) is None:
            return self.async_abort(reason="no_sunapi")
        suggested = default_ntp_server()
        if user_input is not None:
            try:
                await sync_camera_clock(
                    self.hass, binding.client, user_input.get("ntp_server") or suggested
                )
            except HomeAssistantError:
                return self.async_show_form(
                    step_id="init",
                    data_schema=_schema(user_input.get("ntp_server") or suggested),
                    errors={"base": "clock_rejected"},
                    description_placeholders=self._placeholders(suggested),
                )
            binding.listener.clock_out_of_sync = False
            binding.listener.clock_drift = None
            binding.listener._clock_issue(False)
            return self.async_create_entry(data={})
        return self.async_show_form(
            step_id="init",
            data_schema=_schema(suggested),
            description_placeholders=self._placeholders(suggested),
        )

    def _placeholders(self, server: str) -> dict[str, str]:
        placeholders = {
            "name": "This camera",
            "device_time": "an unset time",
            "ntp_server": server,
            "time_zone": self.hass.config.time_zone or "UTC",
        }
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, getattr(self, "issue_id", ""))
        if issue is not None and issue.translation_placeholders:
            placeholders.update(issue.translation_placeholders)
        return placeholders


def _schema(server: str) -> vol.Schema:
    return vol.Schema({vol.Required("ntp_server", default=server): str})


def _binding(hass: HomeAssistant, data: dict):
    entry_id = data.get("entry_id")
    registry_id = data.get("registry_id")
    if not isinstance(entry_id, str):
        return None
    entry = hass.config_entries.async_get_entry(entry_id)
    runtime = getattr(entry, "runtime_data", None) if entry else None
    if runtime is None:
        return None
    for binding in runtime.cameras:
        snapshot = binding.coordinator.data
        if snapshot is None:
            continue
        name = snapshot.device.device_name or snapshot.device.model or "Camera"
        ident = str(getattr(snapshot, "registry_id", None) or name)
        if registry_id is None or ident == str(registry_id):
            return binding
    return None


async def async_create_fix_flow(
    hass: HomeAssistant,
    issue_id: str,
    data: dict[str, str | int | float | None] | None,
) -> RepairsFlow:
    """Open the NTP form for a clock issue."""
    del hass
    if issue_id.startswith("clock_") or (data or {}).get("entry_id"):
        return ClockNtpRepairFlow(dict(data or {}))
    raise ValueError(f"unknown repair {issue_id}")
