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
    assert state.state == "auto"
    assert state.attributes["options"] == ["auto", "color", "bw"]
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.front_gate_day_night_mode", "option": "color"},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert fake.writes[-1]["params"]["DayNightMode"] == "Color"
    assert fake.writes[-1]["action"] == "set"
    assert hass.states.get("select.front_gate_day_night_mode").state == "color"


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
            {"entity_id": "select.front_gate_day_night_mode", "option": "bw"},
            blocking=True,
        )
    assert hass.states.get("select.front_gate_day_night_mode").state == "auto"


def test_every_control_key_has_a_name_on_each_platform() -> None:
    """A select, number, or switch never loses its name if the camera's type differs."""
    import json

    from custom_components.hanwha_vision.controls import IMAGE_CANDIDATES, PROFILE_FIELDS

    strings = json.loads(
        Path("custom_components/hanwha_vision/strings.json").read_text()
    )
    english = json.loads(
        Path("custom_components/hanwha_vision/translations/en.json").read_text()
    )
    assert strings == english
    keys = {candidate.translation_key for candidate in IMAGE_CANDIDATES}
    keys.update(f"profile_{control_id}" for control_id, _parameter, _codec in PROFILE_FIELDS)
    keys.add("wisestream")
    for platform in ("select", "number", "switch"):
        block = strings["entity"][platform]
        missing = [key for key in keys if not block.get(key, {}).get("name")]
        assert not missing, platform
    assert strings["entity"]["select"]["wdr_level"]["name"] == "WDR level"
    assert set(strings["entity"]["select"]["day_night"]["state"]) == {
        "auto",
        "color",
        "bw",
    }


async def test_wdr_level_select_keeps_its_name(
    hass: HomeAssistant, monkeypatch
) -> None:
    """An enumerated WDR level is still named, and the unique id is unchanged."""
    from homeassistant.helpers import entity_registry as er

    from custom_components.hanwha_vision.hanwha_sunapi.capabilities import (
        ParameterCapability,
    )

    fake = patch_sunapi(monkeypatch)
    _seed(fake)
    fake.seed_capabilities["camera:WDRLevel"] = ParameterCapability(
        submenu="camera",
        name="WDRLevel",
        options=("Low", "Medium", "High"),
    )
    fake.seed_views["camera"]["Channel.0.WDRLevel"] = "Medium"
    entry = _entry(**{OPT_ALLOW_CONFIG: True})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "select", DOMAIN, "SYNTHETIC0001_ch0_wdr_level"
    )
    assert entity_id is not None
    state = hass.states.get(entity_id)
    assert state is not None
    assert "WDR level" in state.attributes["friendly_name"]
    assert entity_id != "select.front_gate"
