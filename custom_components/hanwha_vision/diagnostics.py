"""Diagnostics download with credentials, serials and stream secrets removed."""

from __future__ import annotations

from typing import Any
from yarl import URL

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_MAC
from .controls import prepare_controls
from .runtime import HanwhaConfigEntry

TO_REDACT = {
    "password",
    "username",
    "token",
    "access_token",
    "mac",
    "mac_address",
    "serial",
    "serial_number",
    "unique_id",
    CONF_MAC,
    "uri",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: HanwhaConfigEntry
) -> dict[str, Any]:
    """Return redacted diagnostics for a config entry."""
    runtime = entry.runtime_data
    snapshot = runtime.coordinator.data
    device = snapshot.device
    return {
        "entry": async_redact_data(entry.as_dict(), TO_REDACT),
        "device": {
            "model": device.model,
            "firmware_version": device.firmware_version,
            "device_type": device.device_type,
            "device_name": device.device_name,
            "cgi_version": device.cgi_version,
            "onvif_version": device.onvif_version,
            "opensdk_version": device.opensdk_version,
            "is_nvr": device.is_nvr,
            "serial_number": "**REDACTED**",
            "mac_address": "**REDACTED**",
        },
        "channels": snapshot.channels,
        "profiles": [
            {
                "channel": profile.channel,
                "profile_id": profile.profile_id,
                "name": profile.name,
                "encoding": profile.encoding,
                "resolution": profile.resolution,
                "frame_rate": profile.frame_rate,
            }
            for profile in snapshot.profiles
        ],
        "streams": [
            {
                "channel": stream.channel,
                "role": stream.role,
                "profile_id": stream.profile_id,
                "path": _path_only(stream.uri),
            }
            for stream in snapshot.streams
        ],
        "wiseai": snapshot.wiseai,
        "rules": [
            {
                "channel": rule.channel,
                "kind": rule.kind,
                "rule_id": rule.rule_id,
                "name": rule.name,
            }
            for rule in snapshot.rules
        ],
        "alarm_inputs": snapshot.alarm_inputs,
        "alarm_outputs": snapshot.alarm_outputs,
        "object_types": snapshot.object_types,
        "attribute_flags": snapshot.attribute_flags,
        "collection": {
            "profile_count": len(snapshot.profiles),
            "capability_count": len(snapshot.capabilities),
            "control_count": len(prepare_controls(snapshot)),
            "view_keys": {
                name: len(values) for name, values in sorted(snapshot.views.items())
            },
            "warnings": list(getattr(runtime.client, "collection_warnings", [])),
        },
        "listener": {
            "connected": runtime.listener.connected,
            "last_error": runtime.listener.last_error,
            "auth_failure": runtime.listener.auth_failure,
            "last_event_name": runtime.listener.last_event_name,
            "unknown_events": runtime.listener.unknown_events,
        },
    }


def _path_only(uri: str) -> str:
    """Keep the RTSP path and drop the host and any embedded credentials."""
    try:
        url = URL(uri)
    except ValueError:
        return ""
    return url.path
