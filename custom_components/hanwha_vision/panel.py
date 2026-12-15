"""Sidebar panel that uses the signed-in hass connection, not an iframe fetch."""

from __future__ import annotations

from pathlib import Path

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant
import voluptuous as vol

from .proxy import new_proxy_session, targets

_PANEL_PATH = "/hanwha_vision/hanwha-vision-panel.js"


async def async_register(hass: HomeAssistant) -> None:
    """Serve the panel and list cameras over the websocket."""
    from homeassistant.components.http import StaticPathConfig
    from homeassistant.components.panel_custom import async_register_panel

    script = Path(__file__).parent / "frontend" / "hanwha-vision-panel.js"
    try:
        await hass.http.async_register_static_paths(
            [StaticPathConfig(_PANEL_PATH, str(script), False)]
        )
    except RuntimeError:
        pass
    websocket_api.async_register_command(hass, ws_cameras)
    websocket_api.async_register_command(hass, ws_proxy_session)
    await async_register_panel(
        hass,
        frontend_url_path="hanwha-vision",
        webcomponent_name="hanwha-vision-panel",
        sidebar_title="Hanwha cameras",
        sidebar_icon="mdi:cctv",
        module_url=_PANEL_PATH,
        require_admin=True,
        embed_iframe=False,
    )


@websocket_api.websocket_command({vol.Required("type"): "hanwha_vision/cameras"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_cameras(hass, connection, msg) -> None:
    """Camera names only. Passwords stay on the server."""
    rows = [
        {"device_id": target.device_id, "label": target.label}
        for target in targets(hass).values()
    ]
    connection.send_result(msg["id"], rows)


@websocket_api.websocket_command({vol.Required("type"): "hanwha_vision/proxy_session"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_proxy_session(hass, connection, msg) -> None:
    """A short-lived cookie token so the camera page can load inside the panel."""
    session = new_proxy_session(hass, connection.user.id)
    connection.send_result(msg["id"], session)


def panel_config(hass: HomeAssistant) -> dict | None:
    """The registered sidebar panel, for tests."""
    panels = hass.data.get("frontend_panels", {})
    panel = panels.get("hanwha-vision")
    if panel is None:
        return None
    return panel.to_response()
