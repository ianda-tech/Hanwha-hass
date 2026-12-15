"""Buttons that set a camera clock or start a stopped WiseAI app."""

from __future__ import annotations

from datetime import timezone

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .clock import posix_timezone
from .entity import HanwhaEntity
from .camera_rights import report_camera_admin_issue
from .hanwha_sunapi.errors import SunapiError, SunapiPermissionError
from .hanwha_sunapi.parse import wiseai_install_state
from .runtime import HanwhaConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HanwhaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add a clock button for each camera we can sign in to."""
    entities: list[ButtonEntity] = []
    for binding in entry.runtime_data.cameras:
        if sunapi_of(binding.client) is None:
            continue
        entities.append(HanwhaSyncTimeButton(entry, binding))
        snapshot = binding.coordinator.data
        if wiseai_install_state(snapshot.device.model, snapshot.wiseai) == "stopped":
            entities.append(HanwhaWiseAiButton(entry, binding))
    async_add_entities(entities)


def sunapi_of(client):
    """The SUNAPI client for a direct camera or a Wave camera, if there is one."""
    if hasattr(client, "set_clock") and hasattr(client, "control_app"):
        return client
    inner = getattr(client, "sunapi", None)
    if inner is not None and hasattr(inner, "set_clock"):
        return inner
    return None


def ntp_server_for(client, override: str | None = None) -> str:
    """Prefer an explicit server, then the Wave server, then the public pool."""
    if override:
        return override
    wave = getattr(client, "wave", None)
    host = getattr(wave, "host", None)
    if host:
        return str(host)
    return "pool.ntp.org"


async def sync_camera_clock(
    hass: HomeAssistant,
    client,
    ntp_server: str | None = None,
    *,
    entry=None,
    camera_name: str = "Camera",
) -> None:
    """Set one camera's clock. A Wave server is left alone."""
    target = sunapi_of(client)
    if target is None:
        raise HomeAssistantError("This camera has no SUNAPI account to set the clock.")
    moment = dt_util.now()
    try:
        await target.set_clock(
            utc_time=moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            posix_tz=posix_timezone(hass.config.time_zone or "UTC", moment),
            ntp_server=ntp_server_for(client, ntp_server),
        )
    except SunapiPermissionError as err:
        if entry is not None:
            report_camera_admin_issue(hass, entry, camera_name, failed=True)
        raise HomeAssistantError(
            "Camera account lacks admin rights for settings. "
            "Add a camera admin account in the integration options."
        ) from err
    except SunapiError as err:
        raise HomeAssistantError("The camera did not accept the clock.") from err
    if entry is not None:
        report_camera_admin_issue(hass, entry, camera_name, failed=False)


class HanwhaSyncTimeButton(HanwhaEntity, ButtonEntity):
    """Set this camera's clock from Home Assistant and enable NTP."""

    _attr_translation_key = "sync_time"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry, binding) -> None:
        super().__init__(entry, channel=None, channel_device=False, binding=binding)
        self._client = binding.client
        self._attr_unique_id = f"{self._identifier}_sync_time"

    async def async_press(self) -> None:
        snapshot = self._coordinator.data
        name = snapshot.device.device_name or snapshot.device.model or "Camera"
        await sync_camera_clock(
            self.hass, self._client, entry=self._entry, camera_name=name
        )
        self._listener.clock_out_of_sync = False
        self._listener.clock_drift = None
        self._listener._clock_issue(False)


class HanwhaWiseAiButton(HanwhaEntity, ButtonEntity):
    """Start a WiseAI Open SDK app that is installed but stopped."""

    _attr_translation_key = "start_wiseai"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry, binding) -> None:
        super().__init__(entry, channel=None, channel_device=False, binding=binding)
        self._client = binding.client
        self._attr_unique_id = f"{self._identifier}_start_wiseai"

    async def async_press(self) -> None:
        target = sunapi_of(self._client)
        if target is None:
            raise HomeAssistantError("This camera has no SUNAPI account.")
        wiseai = self._coordinator.data.wiseai or {}
        app_id = wiseai.get("app_id") or "WiseAI"
        try:
            await target.control_app(app_id, "Start")
        except SunapiError as err:
            raise HomeAssistantError(f"WiseAI did not start: {err}") from err
        await self._coordinator.async_request_refresh()
