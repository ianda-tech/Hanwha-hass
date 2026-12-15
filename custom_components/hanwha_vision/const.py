"""Constants for the Hanwha Vision integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

from homeassistant.const import Platform

DOMAIN: Final = "hanwha_vision"
MANUFACTURER: Final = "Hanwha Vision"

CONF_USE_SSL: Final = "use_ssl"
CONF_MAC: Final = "mac"
CONF_CONNECTION: Final = "connection"
CONF_SERVER_NAME: Final = "server_name"
CONF_MANAGED_CAMERAS: Final = "managed_cameras"
CONNECTION_SUNAPI: Final = "sunapi"
CONNECTION_WAVE: Final = "wave"
FALLBACK_ENTRY_TITLE: Final = "Wisenet Wave"

OPT_SUB_STREAM: Final = "enable_sub_stream"
OPT_DIAGNOSTICS: Final = "enable_diagnostic_sensors"
OPT_ALLOW_CONFIG: Final = "allow_configuration_changes"
OPT_AI_AUTO_OFF: Final = "ai_auto_off_seconds"
OPT_CAMERA_ADMIN_ID: Final = "camera_admin_id"
OPT_CAMERA_ADMIN_USER: Final = "camera_admin_username"
OPT_CAMERA_ADMIN_PASSWORD: Final = "camera_admin_password"
DEFAULT_AI_AUTO_OFF: Final = 10

DEFAULT_PORT: Final = 80
DEFAULT_WAVE_PORT: Final = 7001
UPDATE_INTERVAL: Final = timedelta(minutes=12)

EVENT_HANWHA_VISION: Final = "hanwha_vision_event"

PLATFORMS: Final = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CAMERA,
    Platform.EVENT,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]
