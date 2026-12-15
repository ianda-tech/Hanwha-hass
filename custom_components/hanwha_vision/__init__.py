"""The Hanwha Vision integration."""

from __future__ import annotations

import logging

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import issue_registry as ir

from .const import (
    CONF_CONNECTION,
    CONF_USE_SSL,
    CONNECTION_WAVE,
    DOMAIN,
    OPT_ALLOW_CONFIG,
    PLATFORMS,
)
from .controls import prepare_controls
from .coordinator import HanwhaCoordinator
from .hanwha_sunapi.client import SunapiClient
from .listener import HanwhaEventListener
from .runtime import CameraBinding, HanwhaConfigEntry, HanwhaRuntimeData
from .hanwha_wave.client import WaveServer
from .hanwha_wave.facade import WaveCameraClient, open_sunapi

__all__ = ["DOMAIN", "HanwhaConfigEntry"]

_LOGGER = logging.getLogger(__name__)
_NO_CONTROLS = "no_camera_controls"


async def async_setup_entry(hass: HomeAssistant, entry: HanwhaConfigEntry) -> bool:
    """Connect to a camera and start the event stream."""
    if entry.data.get(CONF_CONNECTION) == CONNECTION_WAVE:
        cameras, wave = await _async_wave_cameras(hass, entry)
    else:
        cameras = [await _async_sunapi_camera(hass, entry)]
        wave = None
    entry.runtime_data = HanwhaRuntimeData(cameras=cameras, wave=wave)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        for binding in cameras:
            await binding.client.close()
        if wave is not None:
            await wave.close()
        raise
    for binding in cameras:
        binding.listener.async_start()
    _report_controls(hass, entry)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HanwhaConfigEntry) -> bool:
    """Stop the stream and unload entities."""
    ir.async_delete_issue(hass, DOMAIN, f"{_NO_CONTROLS}_{entry.entry_id}")
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        for binding in entry.runtime_data.cameras:
            await binding.listener.async_stop()
            await binding.client.close()
        if entry.runtime_data.wave is not None:
            await entry.runtime_data.wave.close()
    return unload_ok


async def _async_sunapi_camera(hass: HomeAssistant, entry: HanwhaConfigEntry) -> CameraBinding:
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
    return CameraBinding(client=client, coordinator=coordinator, listener=listener)


async def _async_wave_cameras(hass: HomeAssistant, entry: HanwhaConfigEntry):
    """Pull every Wave camera and attach SUNAPI when the camera answers."""
    data = entry.data
    wave = WaveServer(
        data["host"],
        port=int(data["port"]),
        username=data["username"],
        password=data["password"],
        use_ssl=bool(data.get(CONF_USE_SSL, True)),
        verify_ssl=bool(data.get("verify_ssl", False)),
    )
    try:
        await wave.login()
        devices = await wave.cameras()
    except Exception:
        await wave.close()
        raise ConfigEntryNotReady(f"Cannot sign in to Wisenet Wave at {data['host']}")
    if not devices:
        await wave.close()
        raise ConfigEntryNotReady("Wisenet Wave did not list any cameras")
    bindings: list[CameraBinding] = []
    camera_user = data.get("camera_username") or None
    camera_password = data.get("camera_password") or None
    verify = bool(data.get("verify_ssl", False))
    for device in devices:
        sunapi = await open_sunapi(device, camera_user, camera_password, verify)
        client = WaveCameraClient(wave, device, sunapi)
        coordinator = HanwhaCoordinator(hass, entry, client)
        try:
            await coordinator.async_config_entry_first_refresh()
        except Exception:
            _LOGGER.warning("Skipping Wave camera %s after a failed refresh", device.name)
            await client.close()
            continue
        listener = HanwhaEventListener(hass, entry, client, coordinator)
        bindings.append(
            CameraBinding(client=client, coordinator=coordinator, listener=listener)
        )
    if not bindings:
        await wave.close()
        raise ConfigEntryNotReady("None of the Wave cameras could be read")
    wave.start_events(hass)
    return bindings, wave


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
