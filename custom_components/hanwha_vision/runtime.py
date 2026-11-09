"""Per-entry objects stored on ``ConfigEntry.runtime_data``."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry

from .coordinator import HanwhaCoordinator
from .hanwha_sunapi.client import SunapiClient
from .listener import HanwhaEventListener


@dataclass
class HanwhaRuntimeData:
    """Client, coordinator and event stream for one camera or NVR."""

    client: SunapiClient
    coordinator: HanwhaCoordinator
    listener: HanwhaEventListener


type HanwhaConfigEntry = ConfigEntry[HanwhaRuntimeData]
