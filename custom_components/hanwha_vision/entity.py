"""Shared device info for Hanwha Vision entities."""

from __future__ import annotations

import re
from typing import Any

from homeassistant.helpers.device_registry import (
    CONNECTION_NETWORK_MAC,
    DeviceInfo,
    format_mac,
)
from homeassistant.helpers.entity import Entity

from .const import CONF_USE_SSL, DOMAIN, MANUFACTURER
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
        )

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
) -> DeviceInfo:
    """Build the device registry entry for a camera, NVR, or NVR channel."""
    device = snapshot.device
    parent = _identifier(snapshot, entry)
    host = entry.data["host"]
    port = entry.data["port"]
    scheme = "https" if entry.data.get(CONF_USE_SSL) else "http"
    name = device.device_name or device.model or "Hanwha Vision"
    if channel_device and channel is not None:
        return DeviceInfo(
            identifiers={(DOMAIN, f"{parent}:{channel}")},
            name=f"{name} channel {channel}",
            manufacturer=MANUFACTURER,
            model=device.model,
            via_device=(DOMAIN, parent),
        )
    connections: set[tuple[str, str]] = set()
    mac = _normalise_mac(device.mac_address) if snapshot.publish_mac else None
    if mac:
        connections.add((CONNECTION_NETWORK_MAC, mac))
    via = (DOMAIN, snapshot.via_registry_id) if snapshot.via_registry_id else None
    return DeviceInfo(
        identifiers={(DOMAIN, parent)},
        connections=connections,
        manufacturer=MANUFACTURER,
        model=device.model,
        sw_version=device.firmware_version,
        name=name,
        configuration_url=snapshot.configuration_url or f"{scheme}://{host}:{port}",
        via_device=via,
    )


def _identifier(snapshot: DeviceSnapshot, entry: HanwhaConfigEntry) -> str:
    return snapshot.registry_id or snapshot.device.unique_id or entry.unique_id or entry.entry_id


def _normalise_mac(value: str | None) -> str | None:
    if not value:
        return None
    formatted = format_mac(value)
    if _MAC.match(formatted):
        return formatted
    return None
