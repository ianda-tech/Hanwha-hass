"""Wave names, shared addresses, and stable entity ids across a reload."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import replace
from types import SimpleNamespace

import pytest

from homeassistant.components.camera import async_get_stream_source
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hanwha_vision.const import CONF_CONNECTION, CONNECTION_WAVE, DOMAIN
from custom_components.hanwha_vision.entity import build_device_info
from custom_components.hanwha_vision.hanwha_sunapi.models import VideoProfile
from custom_components.hanwha_vision.hanwha_wave.client import WaveDevice, WaveServer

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
        WaveDevice(
            "cam-rtsp",
            "Gate RTSP",
            "rtsp://192.0.2.50:554/0/profile4/media.smp",
            "E4:30:22:00:00:50",
            "XNO-A9084R",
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

    def start_events(self, hass, entry=None) -> None:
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
    er.async_get(hass).async_get_or_create(
        "binary_sensor",
        DOMAIN,
        "cam-inside_ch0_motion",
        suggested_object_id="3_front_gate_inside_any_motion",
        config_entry=entry,
    )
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
        "Gate RTSP",
    ]
    by_name = {
        device.name: device
        for device in dr.async_entries_for_config_entry(dev_reg, entry.entry_id)
    }
    assert by_name["Gate RTSP"].configuration_url == "http://192.0.2.50:80"
    assert by_name["3. Front Gate - Inside"].configuration_url == "http://192.0.2.199"
    server_url = by_name["DARSO-KSDE-WAVE"].configuration_url
    assert server_url is not None
    assert server_url.startswith("http")
    assert "wave-server:srv-1" in server_url
    assert not server_url.startswith("rtsp")
    assert by_name["Gate RTSP"].via_device_id == by_name["DARSO-KSDE-WAVE"].id
    registry = er.async_get(hass)
    kept = registry.async_get_entity_id(
        "binary_sensor", DOMAIN, "cam-inside_ch0_motion"
    )
    assert kept == "binary_sensor.3_front_gate_inside_any_motion"
    created = registry.async_get_entity_id("camera", DOMAIN, "cam-inside_ch0_main")
    assert created == "camera.front_gate_inside_main"
    main = registry.async_get_entity_id("camera", DOMAIN, "cam-rtsp_ch0_main")
    assert main is not None
    assert hass.states.get(main) is not None
    source = await async_get_stream_source(hass, main)
    assert source is not None
    assert source.startswith("rtsp://")
    assert "192.0.2.5:7001/cam-rtsp" in source
    assert "profile4" not in source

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


def test_device_info_drops_a_stream_url() -> None:
    """A stream address never reaches DeviceInfo, for Wave or a direct camera."""
    from .common import load_snapshot

    snapshot = replace(
        load_snapshot(),
        configuration_url="rtsp://192.0.2.50/0/profile4/media.smp",
    )
    entry = SimpleNamespace(
        data={"host": "192.0.2.5", "port": 7001, "use_ssl": True},
    )
    info = build_device_info(snapshot, entry, channel=0, channel_device=False)
    assert info["configuration_url"] == "https://192.0.2.5:7001"

    direct = replace(load_snapshot(), configuration_url=None)
    sunapi = SimpleNamespace(
        data={"host": "192.0.2.10", "port": 80, "use_ssl": False},
    )
    direct_info = build_device_info(direct, sunapi, channel=0, channel_device=False)
    assert direct_info["configuration_url"] == "http://192.0.2.10:80"

    broken = SimpleNamespace(data={"host": "", "port": 80, "use_ssl": False})
    broken_info = build_device_info(snapshot, broken, channel=0, channel_device=False)
    assert broken_info["configuration_url"] is None


async def test_setup_does_not_wait_for_the_event_poll(hass: HomeAssistant) -> None:
    """Boot returns while the Wave poll is still unstarted, then the poll begins."""
    from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
    from homeassistant.core import CoreState

    entry = MockConfigEntry(domain=DOMAIN, data={"host": "192.0.2.5"})
    entry.add_to_hass(hass)
    server = WaveServer("192.0.2.5", port=7001, username="wave", password="secret")
    entered = asyncio.Event()
    hold = hass.loop.create_future()

    async def _poll() -> None:
        entered.set()
        await hold

    server._poll_events = _poll  # type: ignore[method-assign]
    hass.set_state(CoreState.starting)
    server.start_events(hass, entry)
    await asyncio.wait_for(hass.async_block_till_done(), timeout=2)
    assert not entered.is_set()
    assert server._task is None
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()
    await asyncio.wait_for(entered.wait(), timeout=2)
    task = server._task
    try:
        assert task is not None
        assert not task.done()
    finally:
        await server.close()
        if task is not None:
            with suppress(asyncio.CancelledError):
                await task


async def test_wave_event_poll_does_not_block_startup(hass: HomeAssistant) -> None:
    """The event poll is a config-entry background task, so startup does not wait."""
    server = WaveServer("192.0.2.5", port=7001, username="wave", password="secret")
    seen: list[str] = []

    class _Entry:
        def async_on_unload(self, func):
            return func

        def async_create_background_task(self, hass_arg, target, name, eager_start=True):
            seen.append(name)
            return hass_arg.async_create_background_task(
                target, name, eager_start=eager_start
            )

    async def _poll() -> None:
        await asyncio.Event().wait()

    server._poll_events = _poll  # type: ignore[method-assign]
    server.start_events(hass, _Entry())
    task = server._task
    try:
        await asyncio.wait_for(hass.async_block_till_done(), timeout=2)
        assert seen == ["hanwha_vision_wave_events"]
        assert task is not None
        assert not task.done()
    finally:
        await server.close()
        if task is not None:
            with suppress(asyncio.CancelledError):
                await task


async def test_unverified_ssl_context_is_built_off_the_loop() -> None:
    """Loading the CA store for a Wave server does not run on the event loop."""
    import ssl

    server = WaveServer(
        "192.0.2.5",
        port=7001,
        username="wave",
        password="secret",
        use_ssl=True,
        verify_ssl=False,
    )
    loop = asyncio.get_running_loop()
    calls: list[object] = []
    original = loop.run_in_executor

    def _spy(executor, func, *args):
        calls.append(func)
        return original(executor, func, *args)

    loop.run_in_executor = _spy  # type: ignore[method-assign]
    try:
        context = await server._connector_ssl()
        again = await server._connector_ssl()
    finally:
        loop.run_in_executor = original  # type: ignore[method-assign]
    assert calls
    assert isinstance(context, ssl.SSLContext)
    assert again is context
    assert await WaveServer(
        "192.0.2.5", username="wave", password="secret", use_ssl=False
    )._connector_ssl() is False
