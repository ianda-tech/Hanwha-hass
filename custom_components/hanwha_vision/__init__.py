"""The Hanwha Vision integration."""

from __future__ import annotations

import logging

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .const import (
    CONF_USE_SSL,
    DOMAIN,
    OPT_ALLOW_CONFIG,
    PLATFORMS,
)
from .controls import prepare_controls
from .coordinator import HanwhaCoordinator
from .hanwha_sunapi.client import SunapiClient
from .listener import HanwhaEventListener
from .runtime import HanwhaConfigEntry, HanwhaRuntimeData

__all__ = ["DOMAIN", "HanwhaConfigEntry"]

_LOGGER = logging.getLogger(__name__)
_NO_CONTROLS = "no_camera_controls"


async def async_setup_entry(hass: HomeAssistant, entry: HanwhaConfigEntry) -> bool:
    """Connect to a camera and start the event stream."""
    data = entry.data
    client = SunapiClient(
        data["host"],
        port=int(data["port"]),
        username=data["username"],
        password=data["password"],
        use_ssl=bool(data.get(CONF_USE_SSL, False)),
        verify_ssl=bool(data.get("verify_ssl", True)),
    )
    coordinator = HanwhaCoordinator(hass, entry, client)
    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        await client.close()
        raise

    listener = HanwhaEventListener(hass, entry, client, coordinator)
    entry.runtime_data = HanwhaRuntimeData(
        client=client, coordinator=coordinator, listener=listener
    )
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        await listener.async_stop()
        await client.close()
        raise
    listener.async_start()
    _report_controls(hass, entry)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HanwhaConfigEntry) -> bool:
    """Stop the stream and unload entities."""
    ir.async_delete_issue(hass, DOMAIN, f"{_NO_CONTROLS}_{entry.entry_id}")
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        await entry.runtime_data.listener.async_stop()
        await entry.runtime_data.client.close()
    return unload_ok


def _report_controls(hass: HomeAssistant, entry: HanwhaConfigEntry) -> None:
    """Warn when the option is on but the camera described no settings."""
    snapshot = entry.runtime_data.coordinator.data
    warnings = list(getattr(entry.runtime_data.client, "collection_warnings", []))
    for note in warnings:
        _LOGGER.warning("Hanwha Vision at %s: %s", entry.data.get("host"), note)
    controls = prepare_controls(snapshot)
    issue_id = f"{_NO_CONTROLS}_{entry.entry_id}"
    if entry.options.get(OPT_ALLOW_CONFIG, False) and not controls:
        _LOGGER.warning(
            "Allow configuration changes is on for %s, but no image or video "
            "controls could be built (profiles=%s, capabilities=%s, views=%s)",
            snapshot.device.model or entry.title,
            len(snapshot.profiles),
            len(snapshot.capabilities),
            sorted(snapshot.views),
        )
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=_NO_CONTROLS,
            translation_placeholders={
                "model": snapshot.device.model or "the camera",
            },
        )
        return
    ir.async_delete_issue(hass, DOMAIN, issue_id)


async def _async_reload(hass: HomeAssistant, entry: HanwhaConfigEntry) -> None:
    """Reload when options or connection details change."""
    await hass.config_entries.async_reload(entry.entry_id)
