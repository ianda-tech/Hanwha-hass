"""Wave names, shared addresses, and stable entity ids across a reload."""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hanwha_vision.const import CONF_CONNECTION, CONNECTION_WAVE, DOMAIN
from custom_components.hanwha_vision.hanwha_sunapi.models import VideoProfile
from custom_components.hanwha_vision.hanwha_wave.client import WaveDevice

from .common import load_snapshot
from .test_config_flow import _user_input

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


def _devices() -> list[WaveDevice]:
    shared = "http://192.0.2.213"
    return [
        WaveDevice(
            "cam-inside",
            "3. Front Gate - Inside",
            "http://192.0.2.199",
            "E4:30:22:00:00:03",
            "IPCAM",
            "Hanwha",
            "srv-1",
            None,
            None,
            None,
        ),
        WaveDevice(
            "cam-masked",
            "6. Alfresco MASKED",
            shared,
            "E4:30:22:00:00:0D",
            "media.smp",
            "Hanwha",
            "srv-1",
            None,
            None,
            None,
        ),
        WaveDevice(
            "cam-alf",
            "6. Alfressco",
            shared,
            "E4:30:22:00:00:0D",
            "XNF-A9014R",
            "Hanwha",
            "srv-1",
            None,
            None,
            None,
        ),
    ]


class _Server:
    system_name = "DARSO-KSDE-WAVE"
    server_id = "srv-1"
    base = "https://192.0.2.5:7001"

    def __init__(self, *args, **kwargs) -> None:
        self._devices = _devices()

    async def login(self) -> str:
        return self.server_id

    async def cameras(self):
        return list(self._devices)

    async def refresh_device(self, device_id: str):
        for device in self._devices:
            if device.device_id == device_id:
                return device
        return None

    async def close(self) -> None:
        return None

    async def advanced(self, device_id: str):
        return None

    def start_events(self, hass) -> None:
        return None

    def rtsp(self, device, secondary: bool = False) -> str:
        suffix = "?stream=1" if secondary else ""
        return f"rtsp://192.0.2.5:7001/{device.device_id}{suffix}"

    async def iter_device_events(self, device_id: str):
        await asyncio.Event().wait()
        yield None


class _Sunapi:
    def __init__(self, device: WaveDevice) -> None:
        self.device = device
        self.auth_blocked = False
        self.host = device.host
        self.collection_warnings = []
        self.attributes_report = []

    async def close(self) -> None:
        return None

    async def collect_snapshot(self):
        snapshot = load_snapshot()
        extra = VideoProfile(
            channel=1,
            profile_id=9,
            name="extra",
            encoding="H264",
            resolution="640x360",
        )
        return replace(
            snapshot,
            profiles=[*snapshot.profiles, extra],
            device=replace(
                snapshot.device,
                device_name="Camera",
                model="IPCAM",
                serial_number=f"SERIAL-{self.device.device_id}",
                mac_address=self.device.mac,
            ),
        )

    async def check_events(self):
        return []

    async def iter_events(self):
        await asyncio.Event().wait()
        yield None


async def _open(device, username, password, verify_ssl):
    return _Sunapi(device)


async def test_wave_names_survive_reload_without_new_entities(
    hass: HomeAssistant, monkeypatch
) -> None:
    """Server and camera names come from Wave, and a reload adds no entities."""
    monkeypatch.setattr("custom_components.hanwha_vision.WaveServer", _Server)
    monkeypatch.setattr("custom_components.hanwha_vision.open_sunapi", _open)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="wave:srv-1",
        title="Wisenet Wave",
        data={**_user_input(host="192.0.2.5", port=7001, use_ssl=True), CONF_CONNECTION: CONNECTION_WAVE},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.title == "DARSO-KSDE-WAVE"
    dev_reg = dr.async_get(hass)
    names = sorted(
        device.name
        for device in dr.async_entries_for_config_entry(dev_reg, entry.entry_id)
    )
    assert names == [
        "3. Front Gate - Inside",
        "6. Alfresco MASKED",
        "6. Alfressco",
        "DARSO-KSDE-WAVE",
    ]

    registry = er.async_get(hass)
    unique_ids = [
        entity.unique_id
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
        if entity.unique_id
    ]
    assert unique_ids
    assert all(not uid.startswith("SERIAL-") for uid in unique_ids)
    assert any(uid.startswith("cam-masked_") for uid in unique_ids)
    assert any(uid.startswith("cam-alf_") for uid in unique_ids)
    assert not any("_ch1_" in uid for uid in unique_ids)
    before = sorted(unique_ids)

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    after = sorted(
        entity.unique_id
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
        if entity.unique_id
    )
    assert after == before
