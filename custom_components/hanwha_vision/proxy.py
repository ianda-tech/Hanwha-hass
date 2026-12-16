"""Reverse proxy for a configured camera or Wave server web UI.

The browser never sees the camera password. Requests are accepted only for a
device id that belongs to a loaded config entry, so this is not an open proxy.
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
import ssl
import time
from dataclasses import dataclass
from urllib.parse import urlsplit
from yarl import URL

import aiohttp
from aiohttp import ClientSession, ClientTimeout, TCPConnector, web
from homeassistant.components.http import HomeAssistantView
from homeassistant.components.http.const import KEY_AUTHENTICATED, KEY_HASS_USER
from homeassistant.components.http.decorators import require_admin
from homeassistant.core import HomeAssistant

from .const import CONF_USE_SSL, DOMAIN
from .hanwha_sunapi.auth import DigestAuthorizer
from .wave_names import server_registry_id

_LOGGER = logging.getLogger(__name__)
PROXY_COOKIE = "hanwha_vision_proxy"
_SESSIONS = "hanwha_vision_proxy_sessions"
_SESSION_TTL = 12 * 60 * 60
_HOP = {"connection", "keep-alive", "transfer-encoding", "content-length", "content-encoding"}
_TEXT = ("text/", "application/javascript", "application/json", "application/xml")


@dataclass
class ProxyTarget:
    """Where one configured device's web UI lives."""

    device_id: str
    host: str
    port: int
    use_ssl: bool
    username: str | None
    password: str | None
    token: str | None
    label: str

    @property
    def origin(self) -> str:
        scheme = "https" if self.use_ssl else "http"
        return f"{scheme}://{self.host}:{self.port}"


def safe_proxy_path(path: str) -> str | None:
    """Return a same-origin path, or None when it could leave the device."""
    if path.startswith("//") or "://" in path or "\\" in path:
        return None
    cleaned = "/" + path.lstrip("/")
    if ".." in cleaned.split("/"):
        return None
    return cleaned


def rewrite_text(body: str, device_id: str, origin: str) -> str:
    """Point absolute and root-relative links at the Home Assistant proxy."""
    prefix = f"/api/hanwha_vision/proxy/{device_id}"
    parsed = urlsplit(origin)
    host = re.escape(parsed.hostname or "")
    rewritten = re.sub(
        rf"https?://{host}(?::\d+)?",
        prefix,
        body,
    )
    rewritten = re.sub(
        r"""(?P<attr>\b(?:href|src|action)\s*=\s*['"])/(?!api/hanwha_vision/proxy/)""",
        rf"\g<attr>{prefix}/",
        rewritten,
        flags=re.IGNORECASE,
    )
    return rewritten


def new_proxy_session(hass: HomeAssistant, user_id: str) -> dict[str, int | str]:
    """Mint a cookie token for an admin. It is not a camera password."""
    token = secrets.token_urlsafe(32)
    sessions = hass.data.setdefault(_SESSIONS, {})
    now = time.monotonic()
    for key, item in list(sessions.items()):
        if item["expires"] <= now:
            sessions.pop(key, None)
    sessions[token] = {"user_id": user_id, "expires": now + _SESSION_TTL}
    return {"token": token, "max_age": _SESSION_TTL}


async def proxy_allowed(hass: HomeAssistant, request) -> bool:
    """True for an admin bearer token or a live panel cookie.

    The camera page is loaded by an iframe, which cannot send Home Assistant's
    bearer token. The cookie is issued only over the admin websocket.
    """
    if request.get(KEY_AUTHENTICATED):
        user = request.get(KEY_HASS_USER)
        return bool(user and user.is_admin and user.is_active)
    token = request.cookies.get(PROXY_COOKIE)
    if not token:
        return False
    session = hass.data.get(_SESSIONS, {}).get(token)
    if not session or session["expires"] <= time.monotonic():
        return False
    user = await hass.auth.async_get_user(session["user_id"])
    return bool(user and user.is_admin and user.is_active)


def targets(hass: HomeAssistant) -> dict[str, ProxyTarget]:
    """Configured devices only. Unknown ids are not forwarded."""
    found: dict[str, ProxyTarget] = {}
    for entry in hass.config_entries.async_entries(DOMAIN):
        runtime = getattr(entry, "runtime_data", None)
        if runtime is None:
            continue
        wave = getattr(runtime, "wave", None)
        if wave is not None:
            server_id = getattr(wave, "server_id", None) or entry.data.get("host")
            found[server_registry_id(str(server_id))] = ProxyTarget(
                device_id=server_registry_id(str(server_id)),
                host=wave.host,
                port=int(wave.port),
                use_ssl=bool(wave.use_ssl),
                username=None,
                password=None,
                token=getattr(wave, "token", None),
                label=entry.title,
            )
        for binding in runtime.cameras:
            client = binding.client
            device = getattr(client, "device", None)
            snapshot = binding.coordinator.data
            camera_id = (
                device.device_id
                if device is not None
                else getattr(snapshot, "registry_id", None) or snapshot.device.unique_id
            )
            if not camera_id:
                continue
            sunapi = getattr(client, "sunapi", None) or (
                client if device is None else None
            )
            if sunapi is not None and getattr(sunapi, "host", None):
                found[str(camera_id)] = ProxyTarget(
                    device_id=str(camera_id),
                    host=sunapi.host,
                    port=int(sunapi.port),
                    use_ssl=bool(sunapi.use_ssl),
                    username=sunapi.username,
                    password=sunapi.password,
                    token=None,
                    label=snapshot.device.device_name or entry.title,
                )
            elif device is not None and device.host:
                found[str(camera_id)] = ProxyTarget(
                    device_id=str(camera_id),
                    host=device.host,
                    port=device.port,
                    use_ssl=device.use_ssl,
                    username=device.username or entry.data.get("camera_username") or None,
                    password=device.password or entry.data.get("camera_password") or None,
                    token=None,
                    label=device.name,
                )
    return found


class CameraUiView(HomeAssistantView):
    """Admin page that links to each camera's proxied web UI."""

    url = "/api/hanwha_vision/ui"
    name = "api:hanwha_vision:ui"
    requires_auth = True

    @require_admin
    async def get(self, request: web.Request) -> web.Response:
        """List the cameras an administrator can open."""
        hass: HomeAssistant = request.app["hass"]
        items = []
        for target in targets(hass).values():
            href = f"/api/hanwha_vision/proxy/{target.device_id}/"
            label = (
                target.label.replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;")
            )
            items.append(f'<li><a href="{href}">{label}</a></li>')
        body = (
            "<!DOCTYPE html><html><head><title>Hanwha cameras</title></head>"
            "<body><h1>Hanwha Vision</h1><ul>"
            + "".join(items)
            + "</ul><p>Video plugins in the camera page do not play through this proxy. "
            "WiseAI and other settings pages do.</p></body></html>"
        )
        return web.Response(text=body, content_type="text/html")


class CameraProxyView(HomeAssistantView):
    """Forward one configured device's web UI. Admin users only."""

    url = "/api/hanwha_vision/proxy/{device_id}/{path:.*}"
    name = "api:hanwha_vision:proxy"
    # An iframe cannot send the bearer token. The handler rejects anything
    # that is not an admin bearer request or a live panel cookie.
    requires_auth = False

    def __init__(self) -> None:
        self._sessions: dict[str, ClientSession] = {}
        self._digest: dict[str, DigestAuthorizer] = {}

    @require_admin
    async def get(self, request: web.Request, device_id: str, path: str) -> web.StreamResponse:
        return await self._forward(request, device_id, path)

    @require_admin
    async def post(self, request: web.Request, device_id: str, path: str) -> web.StreamResponse:
        return await self._forward(request, device_id, path)

    @require_admin
    async def put(self, request: web.Request, device_id: str, path: str) -> web.StreamResponse:
        return await self._forward(request, device_id, path)

    @require_admin
    async def patch(self, request: web.Request, device_id: str, path: str) -> web.StreamResponse:
        return await self._forward(request, device_id, path)

    @require_admin
    async def delete(self, request: web.Request, device_id: str, path: str) -> web.StreamResponse:
        return await self._forward(request, device_id, path)

    async def _forward(
        self, request: web.Request, device_id: str, path: str
    ) -> web.StreamResponse:
        hass: HomeAssistant = request.app["hass"]
        if not await proxy_allowed(hass, request):
            return web.Response(status=401, text="Unauthorized")
        target = targets(hass).get(device_id)
        cleaned = safe_proxy_path(path)
        if target is None or cleaned is None:
            return web.Response(status=404, text="Unknown camera")
        if request.headers.get("Upgrade", "").lower() == "websocket":
            return await self._websocket(request, target, cleaned)
        session = await self._session(target)
        url = f"{target.origin}{cleaned}"
        if request.query_string:
            url = f"{url}?{request.query_string}"
        body = await request.read()
        headers = self._upstream_headers(request, target, url)
        try:
            async with session.request(
                request.method, url, data=body or None, headers=headers, allow_redirects=False
            ) as response:
                if response.status == 401 and target.username and target.token is None:
                    authorizer = self._digest.setdefault(
                        device_id, DigestAuthorizer(target.username, target.password or "")
                    )
                    if authorizer.process_challenge(response.headers.get("WWW-Authenticate", "")):
                        headers["Authorization"] = authorizer.authorization(request.method, url) or ""
                        async with session.request(
                            request.method,
                            url,
                            data=body or None,
                            headers=headers,
                            allow_redirects=False,
                        ) as retried:
                            return await self._response(retried, target, cleaned)
                return await self._response(response, target, cleaned)
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
            _LOGGER.debug("Camera web UI for %s did not answer", device_id)
            return web.Response(status=502, text="The camera web UI did not answer")

    async def _websocket(
        self, request: web.Request, target: ProxyTarget, path: str
    ) -> web.StreamResponse:
        """Bridge a websocket only to the same configured device."""
        downstream = web.WebSocketResponse()
        await downstream.prepare(request)
        scheme = "wss" if target.use_ssl else "ws"
        url = f"{scheme}://{target.host}:{target.port}{path}"
        session = await self._session(target)
        try:
            upstream = await session.ws_connect(
                url, headers=self._upstream_headers(request, target, url), ssl=self._ssl(target)
            )
        except (aiohttp.ClientError, OSError):
            await downstream.close()
            return downstream

        async def pump_down() -> None:
            async for message in downstream:
                if message.type == web.WSMsgType.TEXT:
                    await upstream.send_str(message.data)
                elif message.type == web.WSMsgType.BINARY:
                    await upstream.send_bytes(message.data)
                else:
                    break

        async def pump_up() -> None:
            async for message in upstream:
                if message.type == aiohttp.WSMsgType.TEXT:
                    await downstream.send_str(message.data)
                elif message.type == aiohttp.WSMsgType.BINARY:
                    await downstream.send_bytes(message.data)
                else:
                    break

        await asyncio.gather(pump_down(), pump_up(), return_exceptions=True)
        if not upstream.closed:
            await upstream.close()
        if not downstream.closed:
            await downstream.close()
        return downstream

    async def _response(self, response, target: ProxyTarget, path: str) -> web.Response:
        raw = await response.read()
        content_type = response.headers.get("Content-Type", "application/octet-stream")
        prefix = f"/api/hanwha_vision/proxy/{target.device_id}"
        if any(content_type.startswith(kind) for kind in _TEXT):
            text = raw.decode("utf-8", errors="replace")
            raw = rewrite_text(text, target.device_id, target.origin).encode()
        headers = {}
        location = response.headers.get("Location")
        if location:
            if location.startswith(target.origin):
                headers["Location"] = prefix + location[len(target.origin) :]
            elif location.startswith("/") and safe_proxy_path(location):
                headers["Location"] = prefix + location
        return web.Response(status=response.status, body=raw, content_type=content_type, headers=headers)

    def _upstream_headers(self, request, target: ProxyTarget, url: str) -> dict[str, str]:
        headers = {}
        accept = request.headers.get("Accept")
        if accept:
            headers["Accept"] = accept
        content_type = request.headers.get("Content-Type")
        if content_type:
            headers["Content-Type"] = content_type
        if target.token:
            headers["Authorization"] = f"Bearer {target.token}"
        else:
            authorizer = self._digest.get(target.device_id)
            if authorizer is not None:
                authorization = authorizer.authorization(request.method, URL(url))
                if authorization:
                    headers["Authorization"] = authorization
        return headers

    async def _session(self, target: ProxyTarget) -> ClientSession:
        existing = self._sessions.get(target.device_id)
        if existing is not None and not existing.closed:
            return existing
        session = ClientSession(
            timeout=ClientTimeout(total=30),
            connector=TCPConnector(ssl=self._ssl(target)),
        )
        self._sessions[target.device_id] = session
        return session

    def _ssl(self, target: ProxyTarget) -> ssl.SSLContext | bool:
        if not target.use_ssl:
            return False
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context
