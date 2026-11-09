"""Configuration entities appear only when the option and the camera allow them."""

from __future__ import annotations

from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hanwha_vision.const import DOMAIN, OPT_ALLOW_CONFIG
from custom_components.hanwha_vision.hanwha_sunapi.capabilities import parse_capabilities
from custom_components.hanwha_vision.hanwha_sunapi.parse import parse_key_value

from .common import PASSWORD, patch_sunapi

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _entry(**options) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id="SYNTHETIC0001",
        title="Front gate",
        data={
            "host": "192.0.2.10",
            "port": 80,
            "username": "ha",
            "password": PASSWORD,
            "use_ssl": False,
            "verify_ssl": True,
            "mac": "e4:30:22:00:00:01",
        },
        options=options,
    )


def _seed(fake) -> None:
    caps = parse_capabilities((FIXTURES / "attributes_config.xml").read_text())
    fake.seed_capabilities = caps
    fake.seed_views = {
        "camera": parse_key_value((FIXTURES / "image_views.txt").read_text()),
        "flip": {
            "Channel.0.HorizontalFlip": "False",
            "Channel.0.VerticalFlip": "False",
        },
        "videoprofile": {
            "Channel.0.Profile.2.EncodingType": "H265",
            "Channel.0.Profile.2.Resolution": "3840x2160",
            "Channel.0.Profile.2.FrameRate": "20",
            "Channel.0.Profile.2.Bitrate": "8192",
            "Channel.0.Profile.2.H265.BitrateControlType": "VBR",
            "Channel.0.Profile.2.H265.GOVLength": "60",
        },
    }


async def test_config_entities_stay_hidden_until_enabled(
    hass: HomeAssistant, monkeypatch
) -> None:
    """The default option does not create write entities."""
    fake = patch_sunapi(monkeypatch)
    _seed(fake)
    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("select.front_gate_day_night_mode") is None


async def test_day_night_select_writes_and_reads_back(
    hass: HomeAssistant, monkeypatch
) -> None:
    """Choosing Colour sends DayNightMode and keeps the read-back value."""
    fake = patch_sunapi(monkeypatch)
    _seed(fake)
    entry = _entry(**{OPT_ALLOW_CONFIG: True})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get("select.front_gate_day_night_mode")
    assert state is not None
    assert state.state in {"Auto", "auto"}
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.front_gate_day_night_mode", "option": "Color"},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert fake.writes[-1]["params"]["DayNightMode"] == "Color"
    assert fake.writes[-1]["action"] == "set"
    assert hass.states.get("select.front_gate_day_night_mode").state in {
        "Color",
        "Colour",
    }


async def test_rejected_write_keeps_the_previous_state(
    hass: HomeAssistant, monkeypatch
) -> None:
    """A failed readback raises and the select stays on the old option."""
    fake = patch_sunapi(monkeypatch)
    _seed(fake)

    async def reject(self, cgi, submenu, action, params):
        raise fake_error()

    from custom_components.hanwha_vision.hanwha_sunapi.errors import SunapiResponseError

    def fake_error():
        return SunapiResponseError("no")

    fake.apply_setting = reject
    entry = _entry(**{OPT_ALLOW_CONFIG: True})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": "select.front_gate_day_night_mode", "option": "BW"},
            blocking=True,
        )
    assert hass.states.get("select.front_gate_day_night_mode").state in {"Auto", "auto"}
