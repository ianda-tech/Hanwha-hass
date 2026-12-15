"""Clock repair sets NTP only after the form is submitted."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hanwha_vision.clock import default_ntp_server
from custom_components.hanwha_vision.const import DOMAIN
from custom_components.hanwha_vision.panel import panel_config
from custom_components.hanwha_vision.repairs import ClockNtpRepairFlow

from .common import patch_sunapi
from .test_config_flow import _user_input

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


def test_ntp_default_is_the_gateway_or_the_australian_pool() -> None:
    """A gateway in the routing table wins. Otherwise au.pool.ntp.org."""
    route = "Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT\n"
    route += "eth0 00000000 0101A8C0 0003 0 0 0 00000000 0 0 0\n"
    assert default_ntp_server(route) == "192.168.1.1"
    assert default_ntp_server("Iface Destination Gateway\n") == "au.pool.ntp.org"


async def test_clock_repair_waits_for_submit(hass: HomeAssistant, monkeypatch) -> None:
    """Opening the repair does not change the camera. Submitting sets NTP."""
    patch_sunapi(monkeypatch)
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="SYNTHETIC0001", data=_user_input(), title="Front gate"
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    panel = panel_config(hass)
    assert panel is not None
    assert panel["component_name"] == "custom"
    assert panel["config"]["_panel_custom"]["embed_iframe"] is False
    binding = entry.runtime_data.cameras[0]
    calls: list[dict] = []

    async def _set_clock(**kwargs):
        calls.append(kwargs)

    binding.client.set_clock = _set_clock
    binding.client.control_app = lambda *_args, **_kwargs: None
    snapshot = binding.coordinator.data
    name = snapshot.device.device_name or snapshot.device.model or "Camera"
    ident = str(getattr(snapshot, "registry_id", None) or name)
    flow = ClockNtpRepairFlow({"entry_id": entry.entry_id, "registry_id": ident})
    flow.hass = hass
    opened = await flow.async_step_init()
    assert opened["type"] is FlowResultType.FORM
    assert calls == []
    finished = await flow.async_step_init({"ntp_server": "au.pool.ntp.org"})
    assert finished["type"] is FlowResultType.CREATE_ENTRY
    assert calls[0]["ntp_server"] == "au.pool.ntp.org"

    del binding.client.set_clock
    blocked = ClockNtpRepairFlow({"entry_id": entry.entry_id, "registry_id": ident})
    blocked.hass = hass
    aborted = await blocked.async_step_init()
    assert aborted["type"] is FlowResultType.ABORT
    assert aborted["reason"] == "no_sunapi"
