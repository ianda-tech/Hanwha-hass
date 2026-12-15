"""Shared device info for Hanwha Vision entities."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import (
    CONNECTION_NETWORK_MAC,
    DeviceInfo,
    format_mac,
)
from homeassistant.helpers.entity import Entity

from .const import CONF_USE_SSL, DOMAIN, MANUFACTURER
from .names import entity_object_id
from .hanwha_sunapi.models import DeviceSnapshot
from .runtime import HanwhaConfigEntry

_MAC = re.compile(r"^([0-9a-f]{2}:){5}[0-9a-f]{2}$")


class HanwhaEntity(Entity):
    """Base entity attached to a camera or to one NVR channel."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        entry: HanwhaConfigEntry,
        *,
        channel: int | None,
        channel_device: bool,
        binding: Any | None = None,
    ) -> None:
        """Attach the entity to one camera."""
        self._entry = entry
        self._channel = channel
        runtime = binding or entry.runtime_data
        self._coordinator = runtime.coordinator
        self._listener = runtime.listener
        self._client = runtime.client
        snapshot = runtime.coordinator.data
        identifier = _identifier(snapshot, entry)
        self._identifier = identifier
        self._attr_device_info = build_device_info(
            snapshot,
            entry,
            channel=channel,
            channel_device=channel_device,
            hass=runtime.coordinator.hass,
        )

    async def async_added_to_hass(self) -> None:
        """Point the device page at the proxied web UI."""
        await super().async_added_to_hass()
        _set_proxy_configuration_url(self.hass, self._identifier)

    def _suggest(self, domain: str, thing: str) -> None:
        """Suggest an entity id. Does not change the unique id."""
        data = self._coordinator.data
        name = data.device.device_name if data is not None else None
        suggest_entity_id(self, domain, name, thing)

    @property
    def available(self) -> bool:
        """Entities follow the last coordinator refresh."""
        return self._coordinator.last_update_success


def build_device_info(
    snapshot: DeviceSnapshot,
    entry: HanwhaConfigEntry,
    *,
    channel: int | None,
    channel_device: bool,
    hass: Any = None,
) -> DeviceInfo:
    """Build the device registry entry for a camera, NVR, or NVR channel."""
    device = snapshot.device
    parent = _identifier(snapshot, entry)
    host = entry.data["host"]
    port = entry.data["port"]
    scheme = "https" if entry.data.get(CONF_USE_SSL) else "http"
    name = device.device_name or device.model or "Hanwha Vision"
    if hass is None:
        hass = getattr(entry, "hass", None)
    if channel_device and channel is not None:
        fields: dict[str, Any] = {
            "identifiers": {(DOMAIN, f"{parent}:{channel}")},
            "name": f"{name} channel {channel}",
            "manufacturer": MANUFACTURER,
            "model": device.model,
        }
        _attach_via(fields, hass, parent)
        return DeviceInfo(**fields)
    connections: set[tuple[str, str]] = set()
    mac = _normalise_mac(device.mac_address) if snapshot.publish_mac else None
    if mac:
        connections.add((CONNECTION_NETWORK_MAC, mac))
    configuration_url = _http_configuration_url(snapshot.configuration_url)
    if configuration_url is None:
        configuration_url = _http_configuration_url(f"{scheme}://{host}:{port}")
    fields = {
        "identifiers": {(DOMAIN, parent)},
        "connections": connections,
        "manufacturer": MANUFACTURER,
        "model": device.model,
        "sw_version": device.firmware_version,
        "name": name,
        "configuration_url": configuration_url,
    }
    if snapshot.via_registry_id:
        _attach_via(fields, hass, snapshot.via_registry_id)
    return DeviceInfo(**fields)


def _device_info_has_via_device_id() -> bool:
    """Home Assistant 2026 stores the link as a device id, not a tuple."""
    dataclass_fields = getattr(DeviceInfo, "__dataclass_fields__", None)
    return bool(dataclass_fields and "via_device_id" in dataclass_fields)


def _attach_via(fields: dict[str, Any], hass: Any, identifier: str) -> None:
    """Link to a device that is already in the registry.

    Passing ``via_device`` for a device that is not registered yet raises
    on Home Assistant 2026.12. The parameter is deprecated; use the device
    id when this core accepts it. Skip the link rather than fail the entity.
    """
    if hass is None:
        return
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, identifier)})
    if device is None:
        return
    if _device_info_has_via_device_id():
        fields["via_device_id"] = device.id
        return
    fields["via_device"] = (DOMAIN, identifier)


def _set_proxy_configuration_url(hass, device_id: str) -> None:
    """Use a full Home Assistant URL. A bare path is rejected by the registry."""
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers.network import NoURLAvailableError, get_url

    try:
        base = get_url(hass, allow_internal=True, allow_ip=True)
    except NoURLAvailableError:
        return
    url = f"{base}/api/hanwha_vision/proxy/{device_id}/"
    dev_reg = dr.async_get(hass)
    device = dev_reg.async_get_device(identifiers={(DOMAIN, device_id)})
    if device is not None and device.configuration_url != url:
        dev_reg.async_update_device(device.id, configuration_url=url)
def _http_configuration_url(value: str | None) -> str | None:
    """Keep a device link only when Home Assistant will accept it.

    The device registry allows http and https URLs that have a host. An
    RTSP stream, or a URL with no host, raises ValueError while the entity
    id is still unset and the entity is never added.
    """
    if not value:
        return None
    parsed = urlparse(value)
    if parsed.scheme in {"http", "https"} and parsed.hostname:
        return value
    return None


def suggest_entity_id(
    entity: Entity, domain: str, device_name: str | None, thing: str
) -> None:
    """Suggest ``<camera_slug>_<thing>`` for a new entity.

    The unique id is left alone. An entity that is already in the registry
    keeps the id and name set there. Only the first registration uses this
    suggestion.
    """
    entity.entity_id = f"{domain}.{entity_object_id(device_name, thing)}"


def _identifier(snapshot: DeviceSnapshot, entry: HanwhaConfigEntry) -> str:
    return snapshot.registry_id or snapshot.device.unique_id or entry.unique_id or entry.entry_id


def _normalise_mac(value: str | None) -> str | None:
    if not value:
        return None
    formatted = format_mac(value)
    if _MAC.match(formatted):
        return formatted
    return None
