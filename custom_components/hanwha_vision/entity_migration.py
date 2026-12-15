"""Keep one set of entities when a Wave camera used to be keyed by its serial."""

from __future__ import annotations

import logging
import re

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import CONF_SERVER_NAME, DOMAIN, FALLBACK_ENTRY_TITLE
from .wave_names import server_registry_id, title_follows_server

_LOGGER = logging.getLogger(__name__)
_PROFILE_IN_UNIQUE_ID = re.compile(
    r"^(?P<head>.+_ch\d+_(?:main|sub))_p\d+_(?P<tail>profile_[a-z0-9_]+)$"
)


def stable_profile_unique_id(unique_id: str) -> str | None:
    """Drop the SUNAPI profile number so a rebound control keeps its entity id.

    ``cam_ch0_main_p1_profile_codec`` becomes ``cam_ch0_main_profile_codec``.
    """
    match = _PROFILE_IN_UNIQUE_ID.match(unique_id)
    if not match:
        return None
    return f"{match.group('head')}_{match.group('tail')}"


def migrate_profile_control_ids(hass, entry) -> None:
    """Point profile controls at the role-based id before platforms reload them."""
    registry = er.async_get(hass)
    for entity in list(er.async_entries_for_config_entry(registry, entry.entry_id)):
        updated = stable_profile_unique_id(entity.unique_id or "")
        if updated is None:
            continue
        _retarget(registry, entity, updated)


def migrate_serial_entities(hass, entry, wave_id: str, serial: str | None) -> None:
    """Point serial-keyed entities at the Wave resource id without a second copy."""
    if not serial or serial == wave_id:
        return
    registry = er.async_get(hass)
    old_prefix = f"{serial}_"
    new_prefix = f"{wave_id}_"
    for entity in list(er.async_entries_for_config_entry(registry, entry.entry_id)):
        unique_id = entity.unique_id or ""
        if not unique_id.startswith(old_prefix):
            continue
        migrated = new_prefix + unique_id[len(old_prefix) :]
        _retarget(registry, entity, migrated)


def retire_extra_wave_channels(hass, entry, wave_id: str) -> None:
    """Drop channel 1+ entities left from a multi-profile SUNAPI snapshot.

    A Wave resource is one camera. Extra channels were a second set of the
    same sensors and made the entity count grow on the next reload.
    """
    registry = er.async_get(hass)
    prefix = f"{wave_id}_ch"
    for entity in list(er.async_entries_for_config_entry(registry, entry.entry_id)):
        unique_id = entity.unique_id or ""
        if not unique_id.startswith(prefix):
            continue
        channel = unique_id[len(prefix) :].split("_", 1)[0]
        if channel.isdigit() and channel != "0":
            registry.async_remove(entity.entity_id)


def _retarget(registry, entity, migrated: str) -> None:
    conflict = registry.async_get_entity_id(entity.domain, entity.platform, migrated)
    if conflict == entity.entity_id:
        return
    if conflict:
        registry.async_remove(conflict)
    registry.async_update_entity(entity.entity_id, new_unique_id=migrated)


def remember_server(hass, entry, server_name: str | None, records: list[dict[str, str]]) -> None:
    """Publish the camera list for discovery, and rename the entry when we still own the title."""
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = records
    data = dict(entry.data)
    changed = data.get("managed_cameras") != records
    title = None
    if server_name and server_name != data.get(CONF_SERVER_NAME):
        if title_follows_server(entry, server_name):
            title = server_name
        data[CONF_SERVER_NAME] = server_name
        changed = True
    elif server_name and entry.title == FALLBACK_ENTRY_TITLE:
        title = server_name
        changed = True
    if not changed and title is None:
        return
    hass.config_entries.async_update_entry(
        entry,
        data=data,
        **({"title": title} if title else {}),
    )


def ensure_server_device(hass, entry, server_id: str, name: str, configuration_url: str) -> None:
    """Create or rename the Wave server device. A user rename is left alone."""
    dev_reg = dr.async_get(hass)
    identifier = (DOMAIN, server_registry_id(server_id))
    device = dev_reg.async_get_device(identifiers={identifier})
    if device is None:
        dev_reg.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={identifier},
            name=name,
            manufacturer="Hanwha Vision",
            model="Wisenet Wave",
        )
    else:
        dev_reg.async_update_device(device.id, add_config_entry_id=entry.entry_id)
        if device.name != name:
            dev_reg.async_update_device(device.id, name=name)
    from .entity import _set_proxy_configuration_url

    _set_proxy_configuration_url(hass, server_registry_id(server_id))


def sync_camera_device(hass, snapshot) -> None:
    """Follow a Wave rename. Home Assistant keeps a name the user set."""
    if not snapshot.registry_id or not snapshot.device.device_name:
        return
    dev_reg = dr.async_get(hass)
    device = dev_reg.async_get_device(identifiers={(DOMAIN, snapshot.registry_id)})
    if device is None:
        return
    changes = {}
    if device.name != snapshot.device.device_name:
        changes["name"] = snapshot.device.device_name
    if snapshot.device.model and device.model != snapshot.device.model:
        changes["model"] = snapshot.device.model
    if changes:
        dev_reg.async_update_device(device.id, **changes)
        _LOGGER.debug("Updated Wave device %s", snapshot.registry_id)
