"""Config, reauth, reconfigure, options and DHCP flows."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
import voluptuous as vol
from homeassistant.config_entries import (
    SOURCE_DHCP,
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    SOURCE_ZEROCONF,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hanwha_vision.const import (
    CONF_CONNECTION,
    CONF_MAC,
    CONF_USE_SSL,
    CONNECTION_WAVE,
    DOMAIN,
    OPT_DIAGNOSTICS,
    OPT_SUB_STREAM,
)
from custom_components.hanwha_vision.hanwha_sunapi.errors import (
    SunapiAccountLocked,
    SunapiAuthError,
    SunapiConnectionError,
)

from .common import PASSWORD, patch_sunapi

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


def _user_input(**overrides):
    data = {
        CONF_HOST: "192.0.2.10",
        CONF_PORT: 80,
        CONF_USERNAME: "ha",
        CONF_PASSWORD: PASSWORD,
        CONF_USE_SSL: False,
        "verify_ssl": True,
    }
    data.update(overrides)
    return data


async def test_wave_flow_creates_one_server_entry(
    hass: HomeAssistant, monkeypatch
) -> None:
    """A Wave login that lists cameras creates one server entry."""

    class _Server:
        def __init__(self, *args, **kwargs) -> None:
            return None

        async def login(self) -> str:
            return "srv-1"

        async def cameras(self):
            from custom_components.hanwha_vision.hanwha_wave.client import WaveDevice

            return [
                WaveDevice(
                    "cam-1",
                    "Driveway",
                    "http://192.0.2.20",
                    None,
                    "XNO-A9084R",
                    "Hanwha",
                    "srv-1",
                    None,
                    None,
                    None,
                )
            ]

        async def close(self) -> None:
            return None

        async def advanced(self, device_id: str):
            return None

        def start_events(self, hass, entry=None) -> None:
            return None

        async def iter_device_events(self, device_id: str):
            await asyncio.Event().wait()
            yield None

    monkeypatch.setattr(
        "custom_components.hanwha_vision.config_flow.WaveServer", _Server
    )
    monkeypatch.setattr("custom_components.hanwha_vision.WaveServer", _Server)

    async def _no_sunapi(*_args, **_kwargs):
        return None

    monkeypatch.setattr("custom_components.hanwha_vision.open_sunapi", _no_sunapi)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {**_user_input(port=7001, use_ssl=True), CONF_CONNECTION: CONNECTION_WAVE},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Wisenet Wave"
    assert result["result"].unique_id == "wave:srv-1"
    assert result["data"][CONF_CONNECTION] == CONNECTION_WAVE
    await hass.async_block_till_done()


async def test_user_flow_creates_entry(hass: HomeAssistant, monkeypatch) -> None:
    """A successful deviceinfo read creates one entry."""
    patch_sunapi(monkeypatch)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], _user_input()
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Front gate"
    assert result["result"].unique_id == "SYNTHETIC0001"
    assert result["data"][CONF_MAC] == "e4:30:22:00:00:01"
    await hass.async_block_till_done()
    assert result["result"].state.name == "LOADED"


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (SunapiAuthError("no"), "invalid_auth"),
        (SunapiAccountLocked("locked"), "account_locked"),
        (SunapiConnectionError("down"), "cannot_connect"),
    ],
)
async def test_user_flow_errors(hass: HomeAssistant, monkeypatch, error, code) -> None:
    """Auth, lockout and connection failures stay on the form."""
    fake = patch_sunapi(monkeypatch)
    fake.probe_error = error
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], _user_input()
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"]["base"] == code
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_already_configured(hass: HomeAssistant, monkeypatch) -> None:
    """The same serial cannot be added twice."""
    patch_sunapi(monkeypatch)
    first = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    await hass.config_entries.flow.async_configure(first["flow_id"], _user_input())
    await hass.async_block_till_done()
    second = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    result = await hass.config_entries.flow.async_configure(
        second["flow_id"], _user_input(host="192.0.2.11")
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth_updates_password(hass: HomeAssistant, monkeypatch) -> None:
    """Reauth replaces the password after a successful probe."""
    patch_sunapi(monkeypatch)
    created = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    created = await hass.config_entries.flow.async_configure(
        created["flow_id"], _user_input()
    )
    await hass.async_block_till_done()
    entry = created["result"]
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": SOURCE_REAUTH,
            "entry_id": entry.entry_id,
            "unique_id": entry.unique_id,
        },
        data=entry.data,
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_USERNAME: "ha", CONF_PASSWORD: "new-secret"},
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_PASSWORD] == "new-secret"


async def test_reconfigure_keeps_blank_password(
    hass: HomeAssistant, monkeypatch
) -> None:
    """A blank password on reconfigure keeps the stored one."""
    patch_sunapi(monkeypatch)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="SYNTHETIC0001",
        data=_user_input(),
        title="Front gate",
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
            "unique_id": entry.unique_id,
        },
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        _user_input(host="192.0.2.20", password=""),
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_HOST] == "192.0.2.20"
    assert entry.data[CONF_PASSWORD] == PASSWORD


async def test_reconfigure_wave_keeps_blank_passwords_and_its_connection(
    hass: HomeAssistant, monkeypatch
) -> None:
    """A Wave entry stays on Wave, and blank passwords keep the stored ones."""
    seen: dict[str, object] = {}

    class _Server:
        def __init__(self, *args, **kwargs) -> None:
            seen["password"] = kwargs.get("password")

        async def login(self) -> str:
            return "srv-1"

        async def close(self) -> None:
            return None

    monkeypatch.setattr(
        "custom_components.hanwha_vision.config_flow.WaveServer", _Server
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="wave:srv-1",
        title="Wave",
        data={
            CONF_CONNECTION: CONNECTION_WAVE,
            CONF_HOST: "192.168.1.10",
            CONF_PORT: 7001,
            CONF_USERNAME: "wave",
            CONF_PASSWORD: "wave-secret",
            CONF_USE_SSL: True,
            "verify_ssl": False,
            "camera_username": "admin",
            "camera_password": "cam-secret",
        },
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
            "unique_id": entry.unique_id,
        },
    )
    markers = {
        key.schema: key
        for key in result["data_schema"].schema
        if isinstance(key, vol.Marker)
    }
    assert isinstance(markers[CONF_PASSWORD], vol.Optional)
    assert isinstance(markers["camera_password"], vol.Optional)
    assert markers[CONF_CONNECTION].description["suggested_value"] == CONNECTION_WAVE
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_HOST: "192.168.1.10",
            CONF_PORT: 7001,
            CONF_USERNAME: "wave",
            CONF_PASSWORD: "",
            CONF_USE_SSL: True,
            "verify_ssl": False,
            CONF_CONNECTION: CONNECTION_WAVE,
            "camera_username": "admin",
            "camera_password": "",
        },
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_PASSWORD] == "wave-secret"
    assert entry.data["camera_password"] == "cam-secret"
    assert entry.data[CONF_CONNECTION] == CONNECTION_WAVE
    assert seen["password"] == "wave-secret"


async def test_reconfigure_rejects_sunapi_on_a_wave_port(hass: HomeAssistant) -> None:
    """Choosing SUNAPI for a Wave address explains that, and stores nothing."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="wave:srv-1",
        title="Wave",
        data={
            CONF_CONNECTION: CONNECTION_WAVE,
            CONF_HOST: "192.168.1.10",
            CONF_PORT: 7001,
            CONF_USERNAME: "wave",
            CONF_PASSWORD: "wave-secret",
            CONF_USE_SSL: True,
            "verify_ssl": False,
        },
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
            "unique_id": entry.unique_id,
        },
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_HOST: "192.168.1.10",
            CONF_PORT: 7001,
            CONF_USERNAME: "wave",
            CONF_PASSWORD: "",
            CONF_USE_SSL: True,
            "verify_ssl": False,
            CONF_CONNECTION: "sunapi",
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"]["base"] == "sunapi_on_wave"
    assert entry.data[CONF_PASSWORD] == "wave-secret"
    assert entry.data[CONF_CONNECTION] == CONNECTION_WAVE


async def test_options_flow(hass: HomeAssistant, monkeypatch) -> None:
    """Options reload the entry with the sub stream disabled."""
    patch_sunapi(monkeypatch)
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="SYNTHETIC0001", data=_user_input(), title="Front gate"
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            OPT_SUB_STREAM: False,
            OPT_DIAGNOSTICS: False,
            "allow_configuration_changes": False,
            "ai_auto_off_seconds": 10,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options[OPT_SUB_STREAM] is False


async def test_dhcp_updates_existing_and_discovers_new(
    hass: HomeAssistant, monkeypatch
) -> None:
    """A known MAC updates the host. An unknown MAC opens the confirm step."""
    patch_sunapi(monkeypatch)

    async def _no_model(*_args, **_kwargs):
        return None

    monkeypatch.setattr(
        "custom_components.hanwha_vision.config_flow.read_model_without_auth",
        _no_model,
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="SYNTHETIC0001",
        data={**_user_input(), CONF_MAC: "e4:30:22:00:00:01"},
        title="Front gate",
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_DHCP},
        data=SimpleNamespace(
            ip="192.0.2.50", hostname="front-gate", macaddress="e43022000001"
        ),
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == "192.0.2.50"

    fresh = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_DHCP},
        data=SimpleNamespace(
            ip="192.0.2.60", hostname="other", macaddress="000918aabbcc"
        ),
    )
    assert fresh["type"] is FlowResultType.FORM
    assert fresh["step_id"] == "confirm"
    assert fresh["description_placeholders"]["name"].endswith("(192.0.2.60)")


async def test_dhcp_skips_a_camera_already_on_wave(hass: HomeAssistant) -> None:
    """A discovered camera the Wave server already lists is not offered again."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="wave:srv-1",
        title="DARSO-KSDE-WAVE",
        data={
            **_user_input(port=7001, use_ssl=True),
            CONF_CONNECTION: CONNECTION_WAVE,
            "server_name": "DARSO-KSDE-WAVE",
            "managed_cameras": [
                {
                    "id": "cam-pool",
                    "name": "7. Pool Side",
                    "mac": "e4:30:22:00:00:07",
                    "host": "192.0.2.212",
                }
            ],
        },
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_DHCP},
        data=SimpleNamespace(
            ip="192.0.2.212", hostname="pool", macaddress="e43022000007"
        ),
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_on_wave"


async def test_discovered_card_uses_model_and_ip(
    hass: HomeAssistant, monkeypatch
) -> None:
    """The discovered card and the finished entry show the model and address."""
    patch_sunapi(monkeypatch)

    async def _model(*_args, **_kwargs):
        return "PNM-9085RQZ"

    monkeypatch.setattr(
        "custom_components.hanwha_vision.config_flow.read_model_without_auth",
        _model,
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_DHCP},
        data=SimpleNamespace(
            ip="192.168.1.50", hostname="cam", macaddress="e43022111111"
        ),
    )
    assert result["step_id"] == "confirm"
    assert result["description_placeholders"]["name"] == (
        "Hanwha Vision PNM-9085RQZ (192.168.1.50)"
    )
    progress = next(
        item
        for item in hass.config_entries.flow.async_progress()
        if item["flow_id"] == result["flow_id"]
    )
    assert progress["context"]["title_placeholders"]["name"] == (
        "Hanwha Vision PNM-9085RQZ (192.168.1.50)"
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        _user_input(host="192.168.1.50"),
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Hanwha Vision XNO-A9084R (192.168.1.50)"


async def test_zeroconf_wave_server_is_labelled_with_its_address(
    hass: HomeAssistant, monkeypatch
) -> None:
    """A Wave announcement is labelled Wave server (address) before sign-in."""

    async def _no_model(*_args, **_kwargs):
        return None

    monkeypatch.setattr(
        "custom_components.hanwha_vision.config_flow.read_model_without_auth",
        _no_model,
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_ZEROCONF},
        data=SimpleNamespace(
            ip_address="192.168.1.10",
            host="192.168.1.10",
            port=7001,
            hostname="darso-ksde-wave.local",
            name="Wisenet WAVE._http._tcp.local.",
            type="_http._tcp.local.",
        ),
    )
    assert result["step_id"] == "confirm"
    assert result["description_placeholders"]["name"] == "Wave server (192.168.1.10)"
    progress = next(
        item
        for item in hass.config_entries.flow.async_progress()
        if item["flow_id"] == result["flow_id"]
    )
    assert progress["context"]["title_placeholders"]["name"] == "Wave server (192.168.1.10)"
