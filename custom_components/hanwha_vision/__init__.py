"""The Hanwha Vision integration."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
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
from .entity_migration import (
    ensure_server_device,
    migrate_profile_control_ids,
    migrate_serial_entities,
    remember_server,
    retire_extra_wave_channels,
)
from .hanwha_wave.client import WaveServer
from .hanwha_wave.facade import WaveCameraClient, open_sunapi, sunapi_login
from .wave_names import camera_record, matching_resources, normalise_mac, server_registry_id, shared_addresses

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

__all__ = ["CONFIG_SCHEMA", "DOMAIN", "HanwhaConfigEntry"]

_LOGGER = logging.getLogger(__name__)
_NO_CONTROLS = "no_camera_controls"
_STREAM_BALANCE = "secondary_not_lower"


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register the clip proxy and the export action."""
    from homeassistant.exceptions import HomeAssistantError
    from homeassistant.util import dt as dt_util

    from homeassistant.components.frontend import async_register_built_in_panel

    from .clip_view import RecordingClipView, export_clip_file
    from .proxy import CameraProxyView, CameraUiView

    hass.http.register_view(RecordingClipView())
    hass.http.register_view(CameraUiView())
    hass.http.register_view(CameraProxyView())
    async_register_built_in_panel(
        hass,
        "iframe",
        sidebar_title="Hanwha cameras",
        sidebar_icon="mdi:cctv",
        frontend_url_path="hanwha-vision",
        config={"url": "/api/hanwha_vision/ui"},
        require_admin=True,
    )

    async def _export(call) -> None:
        start = dt_util.as_utc(call.data["start"])
        end = dt_util.as_utc(call.data["end"])
        if end <= start:
            raise HomeAssistantError("The clip end must be after the start.")
        path = await export_clip_file(hass, call.data["entity_id"], start, end)
        _LOGGER.info("Saved a Hanwha Vision clip to the media folder")
        _LOGGER.debug("Clip path %s", path)

    async def _sync_time(call) -> None:
        from homeassistant.helpers import entity_registry as er

        from .button import sync_camera_clock

        entity = er.async_get(hass).async_get(call.data["entity_id"])
        if entity is None or not entity.config_entry_id:
            raise HomeAssistantError("Choose a Hanwha Vision camera.")
        entry = hass.config_entries.async_get_entry(entity.config_entry_id)
        runtime = getattr(entry, "runtime_data", None)
        if runtime is None:
            raise HomeAssistantError("That camera is not connected.")
        unique = entity.unique_id or ""
        for binding in runtime.cameras:
            from .entity import _identifier

            ident = _identifier(binding.coordinator.data, entry)
            if unique.startswith(ident):
                snapshot = binding.coordinator.data
                name = snapshot.device.device_name or snapshot.device.model or "Camera"
                await sync_camera_clock(
                    hass,
                    binding.client,
                    call.data.get("ntp_server") or None,
                    entry=entry,
                    camera_name=name,
                )
                binding.listener.clock_out_of_sync = False
                binding.listener._clock_issue(False)
                return
        raise HomeAssistantError("That entity is not a Hanwha Vision camera.")

    from .fisheye import async_register_dewarp_card

    await async_register_dewarp_card(hass)
    hass.services.async_register(DOMAIN, "export_clip", _export)
    hass.services.async_register(DOMAIN, "sync_time", _sync_time)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: HanwhaConfigEntry) -> bool:
    """Connect to a camera and start the event stream."""
    if entry.data.get(CONF_CONNECTION) == CONNECTION_WAVE:
        cameras, wave = await _async_wave_cameras(hass, entry)
    else:
        cameras = [await _async_sunapi_camera(hass, entry)]
        wave = None
    entry.runtime_data = HanwhaRuntimeData(cameras=cameras, wave=wave)
    migrate_profile_control_ids(hass, entry)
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
    _report_stream_balance(hass, entry)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HanwhaConfigEntry) -> bool:
    """Stop the stream and unload entities."""
    ir.async_delete_issue(hass, DOMAIN, f"{_NO_CONTROLS}_{entry.entry_id}")
    _clear_stream_balance(hass, entry)
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        for binding in entry.runtime_data.cameras:
            await binding.listener.async_stop()
            await binding.client.close()
        if entry.runtime_data.wave is not None:
            await entry.runtime_data.wave.close()
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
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
    _shared_hosts, shared_macs = shared_addresses(devices)
    via = server_registry_id(getattr(wave, "server_id", None) or data["host"])
    for device in devices:
        login_user, login_password, prefer_given = sunapi_login(entry, device)
        sunapi = await open_sunapi(
            device,
            login_user or camera_user,
            login_password or camera_password,
            verify,
            prefer_given=prefer_given,
        )
        client = WaveCameraClient(wave, device, sunapi)
        client.via_registry_id = via
        client.publish_mac = normalise_mac(device.mac) not in shared_macs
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
    for binding in bindings:
        snapshot = binding.coordinator.data
        wave_id = snapshot.registry_id or binding.client.device.device_id
        serial = snapshot.device.serial_number
        migrate_serial_entities(hass, entry, wave_id, serial)
        if not snapshot.device.is_nvr:
            retire_extra_wave_channels(hass, entry, wave_id)
    await _retire_direct_entries(hass, entry, devices)
    server_name = getattr(wave, "system_name", None) or entry.data.get("server_name") or entry.title
    server_key = getattr(wave, "server_id", None) or data["host"]
    configuration_url = getattr(wave, "base", None) or (
        f"https://{data['host']}:{data['port']}"
    )
    ensure_server_device(hass, entry, server_key, server_name, configuration_url)
    records = []
    for binding in bindings:
        snapshot = binding.coordinator.data
        records.append(
            camera_record(binding.client.device, snapshot.device.serial_number)
        )
    remember_server(hass, entry, getattr(wave, "system_name", None), records)
    wave.start_events(hass, entry)
    return bindings, wave


async def _retire_direct_entries(hass, entry, devices) -> None:
    """A Wave server replaces a direct camera it lists.

    One matching resource keeps that camera's entity ids. Several resources
    on the same address are left as separate Wave cameras, and the direct
    entry is disabled so it is not a third copy. Its history is not assigned
    to one of them.
    """
    registry = er.async_get(hass)
    dev_reg = dr.async_get(hass)
    for direct in list(hass.config_entries.async_entries(DOMAIN)):
        if direct.entry_id == entry.entry_id or direct.data.get(CONF_CONNECTION) == CONNECTION_WAVE:
            continue
        matched = matching_resources(direct, devices)
        if not matched:
            continue
        if len(matched) > 1:
            _LOGGER.info(
                "Disabling %s because %s Wave resources share its address",
                direct.title,
                len(matched),
            )
            if direct.disabled_by is None:
                await hass.config_entries.async_set_disabled_by(
                    direct.entry_id, ConfigEntryDisabler.INTEGRATION
                )
            continue
        device = matched[0]
        migrate_serial_entities(hass, direct, device.device_id, direct.unique_id)
        for entity in list(er.async_entries_for_config_entry(registry, direct.entry_id)):
            registry.async_update_entity(entity.entity_id, config_entry_id=entry.entry_id)
        previous = (
            dev_reg.async_get_device(identifiers={(DOMAIN, direct.unique_id)})
            if direct.unique_id
            else None
        )
        if previous is not None:
            dev_reg.async_update_device(
                previous.id,
                add_config_entry_id=entry.entry_id,
                new_identifiers={(DOMAIN, device.device_id)},
            )
        await hass.config_entries.async_remove(direct.entry_id)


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


def _report_stream_balance(hass: HomeAssistant, entry: HanwhaConfigEntry) -> None:
    """Hint when Wave's secondary is not a smaller picture. Do not swap it."""
    from .hanwha_wave.streams import stream_balance_warning

    for binding in entry.runtime_data.cameras:
        snapshot = binding.coordinator.data
        if snapshot is None:
            continue
        by_channel: dict[int, dict[str, object]] = {}
        for stream in snapshot.streams:
            by_channel.setdefault(stream.channel, {})[stream.role] = stream
        camera_key = (
            getattr(snapshot, "registry_id", None)
            or snapshot.device.unique_id
            or "camera"
        )
        name = snapshot.device.device_name or snapshot.device.model or "Camera"
        for channel, roles in by_channel.items():
            issue_id = f"{_STREAM_BALANCE}_{entry.entry_id}_{camera_key}_{channel}"
            main = roles.get("main")
            sub = roles.get("sub")
            if main is None or sub is None or not stream_balance_warning(
                getattr(main, "resolution", None), getattr(sub, "resolution", None)
            ):
                ir.async_delete_issue(hass, DOMAIN, issue_id)
                continue
            ir.async_create_issue(
                hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=_STREAM_BALANCE,
                translation_placeholders={
                    "name": name,
                    "primary": getattr(main, "resolution", None) or "unknown",
                    "secondary": getattr(sub, "resolution", None) or "unknown",
                },
            )


def _clear_stream_balance(hass: HomeAssistant, entry: HanwhaConfigEntry) -> None:
    runtime = getattr(entry, "runtime_data", None)
    if runtime is None:
        return
    for binding in runtime.cameras:
        snapshot = binding.coordinator.data
        if snapshot is None:
            continue
        camera_key = (
            getattr(snapshot, "registry_id", None)
            or snapshot.device.unique_id
            or "camera"
        )
        channels = {stream.channel for stream in snapshot.streams}
        for channel in channels:
            ir.async_delete_issue(
                hass,
                DOMAIN,
                f"{_STREAM_BALANCE}_{entry.entry_id}_{camera_key}_{channel}",
            )


async def _async_reload(hass: HomeAssistant, entry: HanwhaConfigEntry) -> None:
    """Reload when options or connection details change."""
    await hass.config_entries.async_reload(entry.entry_id)
