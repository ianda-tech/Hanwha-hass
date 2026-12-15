"""Slow refresh of device info, profiles and stream URIs."""

from __future__ import annotations

import logging

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN, UPDATE_INTERVAL
from .entity_migration import sync_camera_device
from .hanwha_sunapi.client import SunapiClient
from .hanwha_sunapi.errors import (
    SunapiAccountLocked,
    SunapiAuthError,
    SunapiConnectionError,
    SunapiError,
)
from .hanwha_sunapi.models import DeviceSnapshot

_LOGGER = logging.getLogger(__name__)


class HanwhaCoordinator(DataUpdateCoordinator[DeviceSnapshot]):
    """Poll identity and stream metadata every 12 minutes.

    Events themselves are push. This coordinator only refreshes the
    description of the device, and reloads early when the camera reports
    a configuration change.
    """

    def __init__(self, hass, entry, client: SunapiClient) -> None:
        """Set up the coordinator for one config entry."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self.client = client

    async def _async_update_data(self) -> DeviceSnapshot:
        """Fetch a read-only snapshot."""
        try:
            snapshot = await self.client.collect_snapshot()
        except SunapiAccountLocked as err:
            raise ConfigEntryAuthFailed(
                "The camera blocked this account (HTTP 490). "
                "Sign-in attempts have been stopped."
            ) from err
        except SunapiAuthError as err:
            raise ConfigEntryAuthFailed(
                "The camera rejected the credentials. "
                "Sign-in attempts have been stopped."
            ) from err
        except SunapiConnectionError as err:
            raise UpdateFailed(f"Cannot reach {self.client.host}") from err
        except SunapiError as err:
            raise UpdateFailed("The camera returned an unexpected response") from err
        sync_camera_device(self.hass, snapshot)
        return snapshot
