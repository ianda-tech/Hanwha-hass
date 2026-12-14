"""Per-entry objects stored on ``ConfigEntry.runtime_data``."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry

from typing import Any

from .coordinator import HanwhaCoordinator
from .listener import HanwhaEventListener


@dataclass
class CameraBinding:
    """One camera's client, poll and event stream."""

    client: Any
    coordinator: HanwhaCoordinator
    listener: HanwhaEventListener


@dataclass
class HanwhaRuntimeData:
    """One direct camera, or every camera pulled from a Wave server."""

    cameras: list[CameraBinding]
    wave: Any = None

    @property
    def client(self) -> Any:
        return self.cameras[0].client

    @property
    def coordinator(self) -> HanwhaCoordinator:
        return self.cameras[0].coordinator

    @property
    def listener(self) -> HanwhaEventListener:
        return self.cameras[0].listener


type HanwhaConfigEntry = ConfigEntry[HanwhaRuntimeData]
