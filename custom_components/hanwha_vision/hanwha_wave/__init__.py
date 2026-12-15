"""Wisenet Wave (Nx) server client.

Wave lists cameras and serves their video. When a camera answers SUNAPI,
events and two-way image settings use that connection. Otherwise events
come from the Wave event log.
"""

from .client import WaveDevice, WaveServer, devices_from_payload
from .events import events_from_wave_records
from .settings import advanced_to_capabilities

__all__ = [
    "WaveDevice",
    "WaveServer",
    "advanced_to_capabilities",
    "devices_from_payload",
    "events_from_wave_records",
]
