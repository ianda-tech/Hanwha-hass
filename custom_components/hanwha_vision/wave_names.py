"""Wave resource names, models, and which cameras a server already manages.

A Wave resource id is the identity of a camera in Home Assistant. Two resources
can share an IP and a MAC, so those are not identities.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from homeassistant.const import CONF_HOST
from homeassistant.helpers.device_registry import format_mac

from .const import (
    CONF_CONNECTION,
    CONF_MAC,
    CONF_MANAGED_CAMERAS,
    CONF_SERVER_NAME,
    CONNECTION_WAVE,
    DOMAIN,
    FALLBACK_ENTRY_TITLE,
)
from .hanwha_wave.client import WaveDevice

_PLACEHOLDER_MODELS = {
    "ipcam",
    "camera",
    "nvr",
    "encoder",
    "video",
    "unknown",
    "hanwha",
    "hanwha vision",
    "wisenet",
    "wisenet wave",
}
_GENERIC_NAMES = {"wave", "wisenet", "wisenet wave", "hanwha", "hanwha vision"}


def wave_registry_id(device_id: str) -> str:
    """Home Assistant id for one Wave camera resource.

    This is the Wave id itself. Wave-only cameras already used it as their
    serial, so a reload does not mint a second set of entities.
    """
    return device_id


def server_registry_id(server_id: str) -> str:
    """Home Assistant id for the Wave server device."""
    return f"wave-server:{server_id}"


def normalise_mac(value: str | None) -> str | None:
    """Return a colon-separated MAC, or None when the value is not one."""
    if not value:
        return None
    try:
        formatted = format_mac(value)
    except ValueError:
        return None
    if len(formatted) == 17 and formatted.count(":") == 5:
        return formatted
    return None


def normalise_host(value: str | None) -> str | None:
    """Return a comparable host, ignoring a URL wrapper and an empty string."""
    if not value:
        return None
    text = value.strip().strip("[]")
    if "://" in text:
        text = urlparse(text).hostname or ""
    text = text.lower()
    return text or None


def usable_model(*candidates: str | None) -> str | None:
    """Return the first model that is a real product name.

    Wave and some cameras report placeholders such as ``IPCAM`` or a stream
    path such as ``media.smp``. Those are not shown.
    """
    for candidate in candidates:
        if not candidate:
            continue
        text = candidate.strip()
        lowered = text.lower()
        if lowered in _PLACEHOLDER_MODELS or lowered.endswith(".smp"):
            continue
        if "://" in text or "/" in text:
            continue
        return text
    return None


def camera_name(wave_name: str | None, *fallbacks: str | None) -> str:
    """Prefer the name stored on the Wave server."""
    if wave_name and not _is_urlish(wave_name):
        return wave_name.strip()
    for fallback in fallbacks:
        if fallback and not _is_urlish(fallback):
            text = fallback.strip()
            if text.lower() not in _GENERIC_NAMES:
                return text
    return (wave_name or "Camera").strip()


def name_from_system_info(info: Any) -> str | None:
    """Read the Wave site name from a system info document."""
    if not isinstance(info, dict):
        return None
    for key in ("name", "systemName", "siteName"):
        value = info.get(key)
        if isinstance(value, str) and value.strip() and value.strip().lower() not in _GENERIC_NAMES:
            return value.strip()
    return None


def name_from_servers(payload: Any, server_id: str | None) -> str | None:
    """Read one server's name from a servers document."""
    rows: Any = payload
    if isinstance(payload, dict):
        rows = payload.get("servers") or payload.get("items") or payload.get("reply") or []
    if not isinstance(rows, list):
        return None
    fallback: str | None = None
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = row.get("name")
        if not isinstance(name, str) or not name.strip() or name.strip().lower() in _GENERIC_NAMES:
            continue
        row_id = str(row.get("id") or "")
        if server_id and row_id == server_id:
            return name.strip()
        fallback = fallback or name.strip()
    if server_id:
        return None
    return fallback


def shared_addresses(devices: list[WaveDevice]) -> tuple[set[str], set[str]]:
    """Hosts and MACs that belong to more than one Wave resource."""
    hosts: dict[str, int] = {}
    macs: dict[str, int] = {}
    for device in devices:
        host = normalise_host(device.host)
        mac = normalise_mac(device.mac)
        if host:
            hosts[host] = hosts.get(host, 0) + 1
        if mac:
            macs[mac] = macs.get(mac, 0) + 1
    return (
        {host for host, count in hosts.items() if count > 1},
        {mac for mac, count in macs.items() if count > 1},
    )


def camera_record(device: WaveDevice, serial: str | None = None) -> dict[str, str]:
    """Identity stored on the config entry so discovery can see this camera."""
    record = {"id": device.device_id, "name": device.name}
    mac = normalise_mac(device.mac)
    host = normalise_host(device.host)
    if mac:
        record["mac"] = mac
    if host:
        record["host"] = host
    if serial:
        record["serial"] = serial
    return record


def iter_managed(hass) -> list[dict[str, str]]:
    """Cameras listed by configured Wave servers, from memory or the entry."""
    found: list[dict[str, str]] = []
    cached = hass.data.get(DOMAIN, {})
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.data.get(CONF_CONNECTION) != CONNECTION_WAVE:
            continue
        records = cached.get(entry.entry_id) or entry.data.get(CONF_MANAGED_CAMERAS) or []
        found.extend(records)
    return found


def managed_match(records: list[dict[str, str]], *, mac: str | None, host: str | None, serial: str | None) -> bool:
    """Whether a discovered camera is already one of these Wave resources."""
    mac = normalise_mac(mac)
    host = normalise_host(host)
    for record in records:
        if mac and record.get("mac") and record["mac"] == mac:
            return True
        if serial and record.get("serial") and record["serial"] == serial:
            return True
        if host and record.get("host") and record["host"] == host:
            return True
    return False


def matching_resources(entry, devices: list[WaveDevice]) -> list[WaveDevice]:
    """Wave resources that are the same physical camera as a direct entry.

    A shared IP matches every resource on that address. The caller decides
    whether that is one camera or several.
    """
    if entry.data.get(CONF_CONNECTION) == CONNECTION_WAVE:
        return []
    mac = normalise_mac(entry.data.get(CONF_MAC))
    host = normalise_host(entry.data.get(CONF_HOST))
    serial = entry.unique_id
    matched: list[WaveDevice] = []
    seen: set[str] = set()
    for device in devices:
        if device.device_id in seen:
            continue
        device_mac = normalise_mac(device.mac)
        device_host = normalise_host(device.host)
        if mac and device_mac and mac == device_mac:
            matched.append(device)
        elif serial and serial == device.device_id:
            matched.append(device)
        elif host and device_host and host == device_host:
            matched.append(device)
        else:
            continue
        seen.add(device.device_id)
    return matched


def title_follows_server(entry, server_name: str) -> bool:
    """True when Home Assistant is still showing a name we chose."""
    if not server_name:
        return False
    previous = entry.data.get(CONF_SERVER_NAME)
    return entry.title in {previous, FALLBACK_ENTRY_TITLE, None, ""}


def _is_urlish(value: str) -> bool:
    text = value.strip().lower()
    return "://" in text or text.endswith(".smp") or text.startswith("/")
