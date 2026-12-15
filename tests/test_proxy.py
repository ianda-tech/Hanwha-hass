"""The camera web proxy only forwards configured devices."""

from __future__ import annotations

from homeassistant.auth.const import GROUP_ID_ADMIN
from homeassistant.components.http.const import KEY_AUTHENTICATED, KEY_HASS_USER
from homeassistant.core import HomeAssistant

from custom_components.hanwha_vision.proxy import (
    PROXY_COOKIE,
    new_proxy_session,
    proxy_allowed,
    rewrite_text,
    safe_proxy_path,
)


class _Request:
    def __init__(self) -> None:
        self.cookies: dict[str, str] = {}
        self.store: dict[str, object] = {}

    def get(self, key, default=None):
        return self.store.get(key, default)


def test_proxy_rejects_off_host_paths() -> None:
    """A path cannot be turned into a request to some other host."""
    assert safe_proxy_path("setup/wiseai") == "/setup/wiseai"
    assert safe_proxy_path("/index.html") == "/index.html"
    assert safe_proxy_path("http://evil.example/") is None
    assert safe_proxy_path("//evil.example/admin") is None
    assert safe_proxy_path("/../../etc/passwd") is None


def test_proxy_rewrites_camera_links_onto_home_assistant() -> None:
    """Absolute camera URLs become proxy URLs and do not contain a password."""
    body = (
        '<a href="http://192.0.2.10/setup">WiseAI</a>'
        "<script src='/js/app.js'></script>"
    )
    rewritten = rewrite_text(body, "cam-1", "http://192.0.2.10:80")
    assert "http://192.0.2.10" not in rewritten
    assert "/api/hanwha_vision/proxy/cam-1/setup" in rewritten
    assert "/api/hanwha_vision/proxy/cam-1/js/app.js" in rewritten
    assert "password" not in rewritten


async def test_proxy_iframe_needs_an_admin_cookie(hass: HomeAssistant) -> None:
    """A request with no bearer token is refused until an admin cookie is set."""
    user = await hass.auth.async_create_user("Panel", group_ids=[GROUP_ID_ADMIN])
    request = _Request()
    assert await proxy_allowed(hass, request) is False
    session = new_proxy_session(hass, user.id)
    request.cookies[PROXY_COOKIE] = str(session["token"])
    assert await proxy_allowed(hass, request) is True
    request.cookies = {}
    request.store[KEY_AUTHENTICATED] = True
    request.store[KEY_HASS_USER] = user
    assert await proxy_allowed(hass, request) is True
