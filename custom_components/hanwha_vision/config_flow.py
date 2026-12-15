"""Config, reauth, reconfigure and options flows."""

from __future__ import annotations

import re
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.core import callback
from homeassistant.helpers.device_registry import format_mac

from .const import (
    CONF_CONNECTION,
    CONF_MAC,
    CONF_MANAGED_CAMERAS,
    CONF_SERVER_NAME,
    CONF_USE_SSL,
    CONNECTION_SUNAPI,
    CONNECTION_WAVE,
    DEFAULT_PORT,
    DEFAULT_WAVE_PORT,
    DOMAIN,
    FALLBACK_ENTRY_TITLE,
    DEFAULT_AI_AUTO_OFF,
    OPT_AI_AUTO_OFF,
    OPT_ALLOW_CONFIG,
    OPT_CAMERA_ADMIN_ID,
    OPT_CAMERA_ADMIN_PASSWORD,
    OPT_CAMERA_ADMIN_USER,
    OPT_DIAGNOSTICS,
    OPT_SUB_STREAM,
)
from .discovery import discovery_title, read_model_without_auth
from .wave_names import camera_record, iter_managed, managed_match, usable_model
from .hanwha_wave.client import WaveServer
from .hanwha_sunapi.client import SunapiClient
from .hanwha_sunapi.errors import (
    SunapiAccountLocked,
    SunapiAuthError,
    SunapiConnectionError,
    SunapiError,
)
from .hanwha_sunapi.models import DeviceInfo

_MAC = re.compile(r"^([0-9a-f]{2}:){5}[0-9a-f]{2}$")
_WAVE_RESPONSE = (
    "wisenet wave",
    "nx witness",
    "networkoptix",
    "/rest/v1/login",
    "/rest/v2/login",
    "/rest/v3/login",
    "errorid",
    "errorstring",
)


def sunapi_target_is_wave(port: int, detail: str | None = None) -> bool:
    """True when a SUNAPI attempt is aimed at a Wave server.

    Port 7001 is the Wave mediaserver port. A Wave or Nx reply is the other
    sign, even when the port is different.
    """
    if int(port) == DEFAULT_WAVE_PORT:
        return True
    text = (detail or "").lower()
    return any(marker in text for marker in _WAVE_RESPONSE)


def _sunapi_was_wave(user_input: dict[str, Any], err: Exception | None = None) -> bool:
    """A SUNAPI choice pointed at Wave, by port or by the reply."""
    if user_input.get(CONF_CONNECTION) == CONNECTION_WAVE:
        return False
    detail = None if err is None else str(err)
    return sunapi_target_is_wave(int(user_input[CONF_PORT]), detail)


_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Required(CONF_PORT): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_PASSWORD): str,
        vol.Required(CONF_USE_SSL): bool,
        vol.Required(CONF_VERIFY_SSL): bool,
        vol.Optional(CONF_CONNECTION, default=CONNECTION_SUNAPI): vol.In(
            {
                CONNECTION_SUNAPI: "Camera or NVR (SUNAPI)",
                CONNECTION_WAVE: "Wisenet Wave server",
            }
        ),
        vol.Optional("camera_username", default=""): str,
        vol.Optional("camera_password", default=""): str,
    }
)


class HanwhaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up a Hanwha Vision camera or NVR from the UI."""

    VERSION = 1

    def __init__(self) -> None:
        """Start with no discovery hints."""
        self._discovered_host: str | None = None
        self._discovered_mac: str | None = None
        self._discovered_port: int | None = None
        self._discovered_connection: str | None = None
        self._discovery_title: str | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the camera address and a SUNAPI user."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get(CONF_CONNECTION) == CONNECTION_WAVE:
                return await self._async_create_wave(user_input)
            if _sunapi_was_wave(user_input):
                errors["base"] = "wave_server"
            else:
                try:
                    info = await self._async_probe(user_input)
                except SunapiAccountLocked:
                    errors["base"] = "account_locked"
                except SunapiAuthError:
                    errors["base"] = "invalid_auth"
                except SunapiConnectionError:
                    errors["base"] = "cannot_connect"
                except SunapiError as err:
                    errors["base"] = (
                        "wave_server" if _sunapi_was_wave(user_input, err) else "unknown"
                    )
                else:
                    if not info.unique_id:
                        errors["base"] = "no_identifier"
                    else:
                        await self.async_set_unique_id(info.unique_id)
                        self._abort_if_unique_id_configured()
                        mac = _normalise_mac(info.mac_address) or self._discovered_mac
                        title = info.device_name or info.model or user_input[CONF_HOST]
                        if self._discovery_title:
                            model = usable_model(info.model)
                            host = user_input[CONF_HOST].strip()
                            title = (
                                f"Hanwha Vision {model} ({host})"
                                if model
                                else self._discovery_title
                            )
                            self.context["title_placeholders"] = {"name": title}
                        return self.async_create_entry(
                            title=title,
                            data={
                                CONF_CONNECTION: CONNECTION_SUNAPI,
                                CONF_HOST: user_input[CONF_HOST].strip(),
                                CONF_PORT: int(user_input[CONF_PORT]),
                                CONF_USERNAME: user_input[CONF_USERNAME],
                                CONF_PASSWORD: user_input[CONF_PASSWORD],
                                CONF_USE_SSL: bool(user_input[CONF_USE_SSL]),
                                CONF_VERIFY_SSL: bool(user_input[CONF_VERIFY_SSL]),
                                CONF_MAC: mac,
                            },
                        )
        suggested = {
            CONF_HOST: self._discovered_host or "",
            CONF_PORT: self._discovered_port or DEFAULT_PORT,
            CONF_USE_SSL: (self._discovered_port or DEFAULT_PORT) in {443, DEFAULT_WAVE_PORT},
            CONF_VERIFY_SSL: self._discovered_connection != CONNECTION_WAVE,
            CONF_CONNECTION: self._discovered_connection or CONNECTION_SUNAPI,
        }
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(_USER_SCHEMA, suggested),
            errors=errors,
        )

    async def async_step_dhcp(self, discovery_info: Any) -> ConfigFlowResult:
        """Offer setup when a Hanwha OUI appears on the LAN.

        An entry that already has this MAC gets its host updated. The flow
        does not send anything to the camera until the user submits credentials.
        """
        mac = _normalise_mac(discovery_info.macaddress)
        host = discovery_info.ip
        if managed_match(iter_managed(self.hass), mac=mac, host=host, serial=None):
            return self.async_abort(reason="already_on_wave")
        if mac:
            for entry in self._async_current_entries(include_ignore=False):
                entry_mac = _normalise_mac(entry.data.get(CONF_MAC))
                if entry_mac != mac:
                    continue
                if entry.data.get(CONF_HOST) != host:
                    self.hass.config_entries.async_update_entry(
                        entry, data={**entry.data, CONF_HOST: host}
                    )
                return self.async_abort(reason="already_configured")
        self._discovered_host = host
        self._discovered_mac = mac
        self._discovered_port = DEFAULT_PORT
        self._discovered_connection = CONNECTION_SUNAPI
        model = await read_model_without_auth(host, DEFAULT_PORT, False)
        await self._async_show_discovered(
            discovery_title(
                kind="camera",
                ip=host,
                model=model,
                hostname=getattr(discovery_info, "hostname", None),
            )
        )
        return await self.async_step_confirm()

    async def async_step_zeroconf(self, discovery_info: Any) -> ConfigFlowResult:
        """Offer a camera or Wave server announced on the local network."""
        ip = str(getattr(discovery_info, "host", None) or discovery_info.ip_address)
        port = int(discovery_info.port or DEFAULT_PORT)
        service_name = f"{getattr(discovery_info, 'name', '')} {getattr(discovery_info, 'type', '')}"
        kind = (
            "wave"
            if port == DEFAULT_WAVE_PORT or "wave" in service_name.lower() or "nx" in service_name.lower()
            else "camera"
        )
        if managed_match(iter_managed(self.hass), mac=None, host=ip, serial=None):
            return self.async_abort(reason="already_on_wave")
        self._discovered_host = ip
        self._discovered_port = port
        self._discovered_connection = CONNECTION_WAVE if kind == "wave" else CONNECTION_SUNAPI
        model = None
        if kind == "camera":
            model = await read_model_without_auth(ip, port, port == 443)
        await self._async_show_discovered(
            discovery_title(
                kind=kind,
                ip=ip,
                model=model,
                hostname=getattr(discovery_info, "hostname", None),
            )
        )
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the discovered model and address before asking for a password."""
        if user_input is not None:
            return await self.async_step_user()
        title = self._discovery_title or "Hanwha Vision"
        return self.async_show_form(
            step_id="confirm",
            description_placeholders={"name": title},
        )

    async def _async_show_discovered(self, title: str) -> None:
        """Set the title used by the discovered card and the confirm step."""
        self._discovery_title = title
        self.context["title_placeholders"] = {"name": title}

    async def async_step_reauth(
        self, entry_data: dict[str, Any]
    ) -> ConfigFlowResult:
        """Start reauthentication after a rejected or blocked login."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a username and password. The host is unchanged."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            candidate = {
                **entry.data,
                CONF_USERNAME: user_input[CONF_USERNAME],
                CONF_PASSWORD: user_input[CONF_PASSWORD],
            }
            try:
                if entry.data.get(CONF_CONNECTION) == CONNECTION_WAVE:
                    await self._async_wave_login(candidate)
                    info = None
                else:
                    info = await self._async_probe(candidate)
            except SunapiAccountLocked:
                errors["base"] = "account_locked"
            except SunapiAuthError:
                errors["base"] = "invalid_auth"
            except SunapiConnectionError:
                errors["base"] = "cannot_connect"
            except SunapiError:
                errors["base"] = "unknown"
            except PermissionError:
                errors["base"] = "invalid_auth"
            except (ConnectionError, OSError, TimeoutError):
                errors["base"] = "cannot_connect"
            else:
                if info is not None and info.unique_id:
                    await self.async_set_unique_id(info.unique_id)
                    self._abort_if_unique_id_mismatch(reason="unique_id_mismatch")
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        CONF_USERNAME: user_input[CONF_USERNAME],
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                    },
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_USERNAME): str,
                        vol.Required(CONF_PASSWORD): str,
                    }
                ),
                {CONF_USERNAME: entry.data.get(CONF_USERNAME, "")},
            ),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Update the address or credentials of an existing entry."""
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            if user_input.get(CONF_CONNECTION, entry.data.get(CONF_CONNECTION)) == CONNECTION_WAVE:
                return await self._async_reconfigure_wave(entry, user_input)
            if _sunapi_was_wave(user_input):
                errors["base"] = "wave_server"
            else:
                password = user_input[CONF_PASSWORD] or entry.data[CONF_PASSWORD]
                candidate = {
                    CONF_HOST: user_input[CONF_HOST].strip(),
                    CONF_PORT: int(user_input[CONF_PORT]),
                    CONF_USERNAME: user_input[CONF_USERNAME],
                    CONF_PASSWORD: password,
                    CONF_USE_SSL: bool(user_input[CONF_USE_SSL]),
                    CONF_VERIFY_SSL: bool(user_input[CONF_VERIFY_SSL]),
                }
                try:
                    info = await self._async_probe(candidate)
                except SunapiAccountLocked:
                    errors["base"] = "account_locked"
                except SunapiAuthError:
                    errors["base"] = "invalid_auth"
                except SunapiConnectionError:
                    errors["base"] = "cannot_connect"
                except SunapiError as err:
                    errors["base"] = (
                        "wave_server" if _sunapi_was_wave(user_input, err) else "unknown"
                    )
                else:
                    if not info.unique_id:
                        errors["base"] = "no_identifier"
                    else:
                        await self.async_set_unique_id(info.unique_id)
                        self._abort_if_unique_id_mismatch(reason="unique_id_mismatch")
                        mac = _normalise_mac(info.mac_address) or entry.data.get(CONF_MAC)
                        return self.async_update_reload_and_abort(
                            entry,
                            data_updates={**candidate, CONF_MAC: mac},
                        )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                _USER_SCHEMA,
                {
                    CONF_HOST: entry.data[CONF_HOST],
                    CONF_PORT: entry.data[CONF_PORT],
                    CONF_USERNAME: entry.data[CONF_USERNAME],
                    CONF_PASSWORD: "",
                    CONF_USE_SSL: entry.data.get(CONF_USE_SSL, False),
                    CONF_VERIFY_SSL: entry.data.get(CONF_VERIFY_SSL, True),
                    CONF_CONNECTION: entry.data.get(CONF_CONNECTION, CONNECTION_SUNAPI),
                    "camera_username": entry.data.get("camera_username", ""),
                    "camera_password": "",
                },
            ),
            errors=errors,
        )

    async def _async_reconfigure_wave(self, entry, user_input: dict[str, Any]) -> ConfigFlowResult:
        """Update a Wave entry without probing it as a camera."""
        password = user_input[CONF_PASSWORD] or entry.data[CONF_PASSWORD]
        camera_password = user_input.get("camera_password") or entry.data.get("camera_password") or ""
        candidate = {
            CONF_HOST: user_input[CONF_HOST].strip(),
            CONF_PORT: int(user_input[CONF_PORT]),
            CONF_USERNAME: user_input[CONF_USERNAME],
            CONF_PASSWORD: password,
            CONF_USE_SSL: bool(user_input[CONF_USE_SSL]),
            CONF_VERIFY_SSL: bool(user_input[CONF_VERIFY_SSL]),
        }
        try:
            await self._async_wave_login(candidate)
        except PermissionError:
            errors = {"base": "invalid_auth"}
        except (ConnectionError, OSError, TimeoutError):
            errors = {"base": "cannot_connect"}
        else:
            return self.async_update_reload_and_abort(
                entry,
                data_updates={
                    **candidate,
                    "camera_username": user_input.get("camera_username") or "",
                    "camera_password": camera_password,
                },
            )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(_USER_SCHEMA, user_input),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> HanwhaOptionsFlow:
        """Return the options flow."""
        return HanwhaOptionsFlow()

    async def _async_wave_login(self, data: dict[str, Any]) -> str:
        server = WaveServer(
            data[CONF_HOST].strip(),
            port=int(data[CONF_PORT]),
            username=data[CONF_USERNAME],
            password=data[CONF_PASSWORD],
            use_ssl=bool(data.get(CONF_USE_SSL, True)),
            verify_ssl=bool(data.get(CONF_VERIFY_SSL, False)),
        )
        try:
            return await server.login()
        finally:
            await server.close()

    async def _async_create_wave(self, user_input: dict[str, Any]) -> ConfigFlowResult:
        """Sign in to Wave and create one entry for every camera it lists."""
        server = WaveServer(
            user_input[CONF_HOST].strip(),
            port=int(user_input[CONF_PORT] or DEFAULT_WAVE_PORT),
            username=user_input[CONF_USERNAME],
            password=user_input[CONF_PASSWORD],
            use_ssl=bool(user_input[CONF_USE_SSL]),
            verify_ssl=bool(user_input[CONF_VERIFY_SSL]),
        )
        try:
            server_id = await server.login()
            cameras = await server.cameras()
        except PermissionError:
            return self.async_show_form(
                step_id="user",
                data_schema=self.add_suggested_values_to_schema(_USER_SCHEMA, user_input),
                errors={"base": "invalid_auth"},
            )
        except (ConnectionError, OSError, TimeoutError):
            return self.async_show_form(
                step_id="user",
                data_schema=self.add_suggested_values_to_schema(_USER_SCHEMA, user_input),
                errors={"base": "cannot_connect"},
            )
        finally:
            await server.close()
        if not cameras:
            return self.async_show_form(
                step_id="user",
                data_schema=self.add_suggested_values_to_schema(_USER_SCHEMA, user_input),
                errors={"base": "no_cameras"},
            )
        await self.async_set_unique_id(f"wave:{server_id}")
        self._abort_if_unique_id_configured()
        server_name = getattr(server, "system_name", None) or FALLBACK_ENTRY_TITLE
        return self.async_create_entry(
            title=server_name,
            data={
                CONF_CONNECTION: CONNECTION_WAVE,
                CONF_HOST: user_input[CONF_HOST].strip(),
                CONF_PORT: int(user_input[CONF_PORT] or DEFAULT_WAVE_PORT),
                CONF_USERNAME: user_input[CONF_USERNAME],
                CONF_PASSWORD: user_input[CONF_PASSWORD],
                CONF_USE_SSL: bool(user_input[CONF_USE_SSL]),
                CONF_VERIFY_SSL: bool(user_input[CONF_VERIFY_SSL]),
                "camera_username": user_input.get("camera_username") or "",
                "camera_password": user_input.get("camera_password") or "",
                CONF_SERVER_NAME: server_name,
                CONF_MANAGED_CAMERAS: [camera_record(camera) for camera in cameras],
            },
        )

    async def _async_probe(self, data: dict[str, Any]) -> DeviceInfo:
        client = SunapiClient(
            data[CONF_HOST].strip(),
            port=int(data[CONF_PORT]),
            username=data[CONF_USERNAME],
            password=data[CONF_PASSWORD],
            use_ssl=bool(data.get(CONF_USE_SSL, False)),
            verify_ssl=bool(data.get(CONF_VERIFY_SSL, True)),
        )
        try:
            await client.open()
            return await client.get_device_info()
        finally:
            await client.close()


class HanwhaOptionsFlow(OptionsFlow):
    """Choose the sub stream and diagnostic sensors."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the options form."""
        if user_input is not None:
            return self.async_create_entry(
                title="", data=_admin_options(self.config_entry.options, user_input)
            )
        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(OPT_SUB_STREAM): bool,
                        vol.Required(OPT_DIAGNOSTICS): bool,
                        vol.Required(OPT_ALLOW_CONFIG): bool,
                        vol.Required(OPT_AI_AUTO_OFF): vol.All(
                            vol.Coerce(int), vol.Range(min=0, max=300)
                        ),
                        vol.Optional(OPT_CAMERA_ADMIN_ID, default=""): str,
                        vol.Optional(OPT_CAMERA_ADMIN_USER, default=""): str,
                        vol.Optional(OPT_CAMERA_ADMIN_PASSWORD, default=""): str,
                    }
                ),
                {
                    OPT_SUB_STREAM: options.get(OPT_SUB_STREAM, True),
                    OPT_DIAGNOSTICS: options.get(OPT_DIAGNOSTICS, True),
                    OPT_ALLOW_CONFIG: options.get(OPT_ALLOW_CONFIG, False),
                    OPT_AI_AUTO_OFF: options.get(OPT_AI_AUTO_OFF, DEFAULT_AI_AUTO_OFF),
                    OPT_CAMERA_ADMIN_ID: "",
                    OPT_CAMERA_ADMIN_USER: options.get(OPT_CAMERA_ADMIN_USER, ""),
                    OPT_CAMERA_ADMIN_PASSWORD: "",
                },
            ),
        )


def _admin_options(previous: dict, user_input: dict) -> dict:
    """Store an admin override. A blank password keeps the saved one.

    The password is written only into the config entry. It is not logged.
    """
    data = dict(user_input)
    password = str(data.get(OPT_CAMERA_ADMIN_PASSWORD) or "")
    username = str(data.get(OPT_CAMERA_ADMIN_USER) or "").strip()
    device_id = str(data.get(OPT_CAMERA_ADMIN_ID) or "").strip()
    admins = dict(previous.get("camera_admins") or {})
    if device_id:
        saved = admins.get(device_id) if isinstance(admins.get(device_id), dict) else {}
        if username and not password:
            password = str(saved.get("password") or "")
        if username and password:
            admins[device_id] = {"username": username, "password": password}
        elif not username:
            admins.pop(device_id, None)
        data[OPT_CAMERA_ADMIN_USER] = previous.get(OPT_CAMERA_ADMIN_USER, "")
        data[OPT_CAMERA_ADMIN_PASSWORD] = previous.get(OPT_CAMERA_ADMIN_PASSWORD, "")
    else:
        if username and not password:
            password = str(previous.get(OPT_CAMERA_ADMIN_PASSWORD) or "")
        if username and password:
            data[OPT_CAMERA_ADMIN_USER] = username
            data[OPT_CAMERA_ADMIN_PASSWORD] = password
        else:
            data[OPT_CAMERA_ADMIN_USER] = ""
            data[OPT_CAMERA_ADMIN_PASSWORD] = ""
    data["camera_admins"] = admins
    data[OPT_CAMERA_ADMIN_ID] = ""
    return data


def _normalise_mac(value: str | None) -> str | None:
    if not value:
        return None
    formatted = format_mac(value)
    if _MAC.match(formatted):
        return formatted
    return None
