"""The Hanwha Vision integration."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from .const import (
    CONF_USE_SSL,
    DOMAIN,
    PLATFORMS,
)
from .coordinator import HanwhaCoordinator
from .hanwha_sunapi.client import SunapiClient
from .listener import HanwhaEventListener
from .runtime import HanwhaConfigEntry, HanwhaRuntimeData

__all__ = ["DOMAIN", "HanwhaConfigEntry"]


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
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HanwhaConfigEntry) -> bool:
    """Stop the stream and unload entities."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        await entry.runtime_data.listener.async_stop()
        await entry.runtime_data.client.close()
    return unload_ok


async def _async_reload(hass: HomeAssistant, entry: HanwhaConfigEntry) -> None:
    """Reload when options or connection details change."""
    await hass.config_entries.async_reload(entry.entry_id)
