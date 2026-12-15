"""Login, camera list, thumbnails and event polling for one Wave server."""

from __future__ import annotations

import asyncio
import logging
import ssl
import time
from collections import defaultdict
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import aiohttp
from aiohttp import ClientSession, ClientTimeout, TCPConnector

from ..background import schedule_background

_LOGGER = logging.getLogger(__name__)

_CAMERA_TYPES = {"camera", "encoder", "multisensorcamera", "io module"}
_LOGIN_PATHS = ("/rest/v3/login/sessions", "/rest/v2/login/sessions", "/rest/v1/login/sessions")
_DEVICE_PATHS = ("/rest/v3/devices", "/rest/v2/devices", "/rest/v1/devices")
_EVENT_PATHS = (
    "/rest/v3/servers/{server}/events",
    "/rest/v2/servers/{server}/events",
    "/rest/v1/servers/{server}/events",
)


@dataclass(frozen=True)
class WaveDevice:
    """One camera reported by a Wave server."""

    device_id: str
    name: str
    url: str | None
    mac: str | None
    model: str | None
    vendor: str | None
    server_id: str | None
    username: str | None
    password: str | None
    logical_id: str | None

    @property
    def host(self) -> str | None:
        if not self.url:
            return None
        return urlparse(self.url).hostname

    @property
    def port(self) -> int:
        if not self.url:
            return 80
        parsed = urlparse(self.url)
        if parsed.port:
            return parsed.port
        return 443 if parsed.scheme == "https" else 80

    @property
    def use_ssl(self) -> bool:
        return bool(self.url and urlparse(self.url).scheme == "https")


def devices_from_payload(payload: Any) -> list[WaveDevice]:
    """Normalise a devices response into cameras only."""
    rows = payload
    if isinstance(payload, dict):
        rows = (
            payload.get("devices")
            or payload.get("items")
            or payload.get("reply")
            or []
        )
    if not isinstance(rows, list):
        return []
    devices: list[WaveDevice] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        kind = str(
            row.get("deviceType") or row.get("type") or row.get("device_type") or "camera"
        )
        compact_kind = kind.lower().replace(" ", "")
        if compact_kind in {"iomodule", "server"}:
            continue
        if "camera" not in compact_kind and compact_kind not in {"encoder", "multisensor"}:
            continue
        device_id = str(row.get("id") or row.get("physicalId") or "")
        if not device_id:
            continue
        credentials = row.get("credentials") if isinstance(row.get("credentials"), dict) else {}
        devices.append(
            WaveDevice(
                device_id=device_id,
                name=_device_name(row, device_id),
                url=row.get("url") or row.get("streamUrl") or None,
                mac=_text(row.get("mac") or row.get("physicalId")),
                model=_device_model(row),
                vendor=_text(row.get("vendor") or row.get("manufacturer")),
                server_id=_text(row.get("serverId") or row.get("server_id")),
                username=_text(credentials.get("user") or credentials.get("username")),
                password=_text(credentials.get("password")),
                logical_id=_text(row.get("logicalId") or row.get("logical_id")),
            )
        )
    return devices


class WaveServer:
    """One Wisenet Wave mediaserver session."""

    def __init__(
        self,
        host: str,
        *,
        port: int = 7001,
        username: str,
        password: str,
        use_ssl: bool = True,
        verify_ssl: bool = False,
    ) -> None:
        self.host = host.strip().strip("[]")
        self.port = int(port)
        self.username = username
        self.password = password
        self.use_ssl = use_ssl
        self.verify_ssl = verify_ssl
        self.server_id: str | None = None
        self.token: str | None = None
        self._session: ClientSession | None = None
        self._queues: dict[str, asyncio.Queue] = defaultdict(asyncio.Queue)
        self._task: asyncio.Task | None = None
        self._start_unsub = None
        self._stop = asyncio.Event()
        self._seen: set[str] = set()
        self._event_path: str | None = None
        self.system_name: str | None = None
        self._camera_cache: list[WaveDevice] | None = None
        self._camera_cache_at: float = 0.0
        self._camera_lock = asyncio.Lock()
        self._ssl_context: ssl.SSLContext | None = None

    @property
    def base(self) -> str:
        scheme = "https" if self.use_ssl else "http"
        return f"{scheme}://{self.host}:{self.port}"

    def rtsp(self, device: WaveDevice, *, secondary: bool = False) -> str:
        """RTSP URL served by Wave for one camera. Credentials are added later."""
        query = "?stream=1" if secondary else ""
        return f"rtsp://{self.host}:{self.port}/{device.device_id}{query}"

    async def open(self) -> None:
        if self._session is not None and not self._session.closed:
            return
        connector = TCPConnector(ssl=await self._connector_ssl())
        self._session = ClientSession(
            timeout=ClientTimeout(total=30),
            connector=connector,
            raise_for_status=False,
        )

    async def close(self) -> None:
        self._stop.set()
        unsub = self._start_unsub
        self._start_unsub = None
        if unsub is not None:
            unsub()
        task = self._task
        self._task = None
        if task is not None and not task.done():
            task.cancel()
        session = self._session
        self._session = None
        if session is not None and not session.closed:
            if self.token:
                try:
                    await session.delete(
                        f"{self.base}/rest/v2/login/sessions/{self.token}",
                        headers=self._headers(),
                    )
                except aiohttp.ClientError:
                    pass
            await session.close()

    async def login(self) -> str:
        """Create a bearer session and return the server id."""
        await self.open()
        assert self._session is not None
        payload = {"username": self.username, "password": self.password, "setCookie": False}
        last_error = "Wave did not accept the login"
        for path in _LOGIN_PATHS:
            try:
                async with self._session.post(f"{self.base}{path}", json=payload) as response:
                    body = await response.json(content_type=None)
                    if response.status in {401, 403}:
                        raise PermissionError(last_error)
                    if response.status >= 400 or not isinstance(body, dict) or not body.get("token"):
                        last_error = f"Wave login {path} returned {response.status}"
                        continue
                    self.token = str(body["token"])
            except PermissionError:
                raise
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
                raise ConnectionError(f"Cannot reach Wave at {self.host}:{self.port}") from err
            break
        else:
            raise ConnectionError(last_error)
        info = await self._get_json("/rest/v2/system/info") or await self._get_json(
            "/rest/v1/system/info"
        )
        if isinstance(info, dict):
            self.server_id = _text(
                info.get("serverId") or info.get("localId") or info.get("id")
            )
        self.server_id = self.server_id or self.host
        await self._load_system_name(info if isinstance(info, dict) else None)
        return self.server_id

    async def cameras(self) -> list[WaveDevice]:
        """Return the camera list, reusing a fetch from the last few seconds."""
        async with self._camera_lock:
            if self._camera_cache is not None and time.monotonic() - self._camera_cache_at < 20:
                return list(self._camera_cache)
            devices = await self._fetch_cameras()
            await self._load_system_name(None)
            self._camera_cache = devices
            self._camera_cache_at = time.monotonic()
            return list(devices)

    async def refresh_device(self, device_id: str) -> WaveDevice | None:
        """Return the current Wave record for one resource, including a renamed camera."""
        for device in await self.cameras():
            if device.device_id == device_id:
                return device
        return None

    async def _load_system_name(self, info: dict[str, Any] | None) -> None:
        """Remember the site or server name. A generic label is ignored."""
        from ..wave_names import name_from_servers, name_from_system_info

        chosen = name_from_system_info(info) if info else None
        if not chosen:
            payload = await self._get_json("/rest/v2/servers") or await self._get_json(
                "/rest/v1/servers"
            )
            chosen = name_from_servers(payload, self.server_id)
        if not chosen and info is None:
            fresh = await self._get_json("/rest/v2/system/info") or await self._get_json(
                "/rest/v1/system/info"
            )
            chosen = name_from_system_info(fresh)
        if chosen:
            self.system_name = chosen

    async def _fetch_cameras(self) -> list[WaveDevice]:
        for path in _DEVICE_PATHS:
            payload = await self._get_json(path)
            if payload is None:
                continue
            devices = devices_from_payload(payload)
            if devices or isinstance(payload, list):
                return devices
        return []

    async def media_document(self, device_id: str) -> Any:
        """Device record that lists primary and secondary streams, when present."""
        for path in (
            f"/rest/v3/devices/{device_id}",
            f"/rest/v2/devices/{device_id}",
            f"/rest/v1/devices/{device_id}",
            f"/ec2/getCameraUserAttributes?id={device_id}",
            f"/ec2/getCamerasEx?id={device_id}",
        ):
            payload = await self._get_json(path)
            if payload:
                return payload
        return None

    async def footage(self, device_id: str, start_ms: int, end_ms: int) -> Any:
        """Recorded periods for one camera. Empty when the server has none."""
        query = f"?startTimeMs={int(start_ms)}&endTimeMs={int(end_ms)}"
        for version in ("v3", "v2", "v1"):
            payload = await self._get_json(f"/rest/{version}/devices/{device_id}/footage{query}")
            if payload:
                return payload
        return None

    async def analytics(self, device_id: str) -> Any:
        """Configured analytics rules, when the server exposes them."""
        for path in (
            f"/rest/v3/devices/{device_id}/analytics",
            f"/rest/v2/devices/{device_id}/analytics",
            f"/ec2/analytics?cameraId={device_id}",
        ):
            payload = await self._get_json(path)
            if payload:
                return payload
        return None

    async def bookmarks(self, device_id: str) -> Any:
        """Bookmarks for one camera, from the REST or legacy ec2 path."""
        for path in (
            f"/rest/v3/devices/{device_id}/bookmarks",
            f"/rest/v2/devices/{device_id}/bookmarks",
            f"/ec2/bookmarks?cameraId={device_id}",
        ):
            payload = await self._get_json(path)
            if payload:
                return payload
        return None

    async def read_media(self, device_id: str, pos: str, end_pos: str) -> bytes:
        """Download one MP4 span. The bearer token stays on the request header."""
        query = f"?pos={pos}&endPos={end_pos}"
        for path in (
            f"/media/{device_id}.mp4{query}",
            f"/rest/v2/devices/{device_id}/media.mp4{query}",
            f"/rest/v3/devices/{device_id}/media.mp4{query}",
        ):
            content = await self._get_bytes(path)
            if content and _looks_like_mp4(content):
                return content
        raise ConnectionError("Wave did not return a recording")

    async def thumbnail(self, device_id: str) -> bytes:
        await self.open()
        assert self._session is not None
        for path in (
            f"/rest/v2/devices/{device_id}/image",
            f"/ec2/cameraThumbnail?cameraId={device_id}",
        ):
            try:
                async with self._session.get(
                    f"{self.base}{path}", headers=self._headers()
                ) as response:
                    if response.status >= 400:
                        continue
                    content = await response.read()
                    if content.startswith(b"\xff\xd8"):
                        return content
            except (aiohttp.ClientError, asyncio.TimeoutError):
                continue
        raise ConnectionError("Wave did not return a JPEG thumbnail")

    async def advanced(self, device_id: str) -> Any:
        for path in (
            f"/rest/v2/devices/{device_id}/advancedParameters",
            f"/rest/v1/devices/{device_id}/advanced",
        ):
            payload = await self._get_json(path)
            if payload:
                return payload
        return None

    async def write_advanced(self, device_id: str, parameter: str, value: str) -> None:
        await self.open()
        assert self._session is not None
        body = {"parameters": {parameter: value}, "id": parameter, "value": value}
        path = f"/rest/v2/devices/{device_id}/advancedParameters"
        async with self._session.patch(
            f"{self.base}{path}", json=body, headers=self._headers()
        ) as response:
            if response.status >= 400:
                raise ConnectionError(f"Wave refused {parameter}")

    def subscribe(self, device_id: str) -> asyncio.Queue:
        return self._queues[device_id]

    def start_events(self, hass, entry) -> None:
        """Poll the event log after Home Assistant has finished starting.

        Creating the task during setup makes bootstrap wait on
        ``WaveServer._poll_events``. The task is still owned by the config
        entry, so unload cancels it.
        """
        if self._task is not None or self._start_unsub is not None:
            return

        def _launch() -> None:
            self._start_unsub = None
            if self._stop.is_set() or self._task is not None:
                return
            _LOGGER.info("Starting Wave event poll for %s", self.host)
            self._task = entry.async_create_background_task(
                hass,
                self._poll_events(),
                "hanwha_vision_wave_events",
            )

        self._start_unsub = schedule_background(hass, entry, _launch)

    async def iter_device_events(self, device_id: str) -> AsyncIterator[dict[str, Any]]:
        queue = self.subscribe(device_id)
        while not self._stop.is_set():
            record = await queue.get()
            if record is None:
                return
            yield record

    async def _poll_events(self) -> None:
        while not self._stop.is_set():
            try:
                records = await self._fetch_events()
            except (aiohttp.ClientError, asyncio.TimeoutError, ConnectionError):
                _LOGGER.debug("Wave event poll failed for %s", self.host)
                records = []
            for record in records:
                if not isinstance(record, dict):
                    continue
                stamp = str(
                    record.get("eventTimestampUsec")
                    or record.get("timestamp")
                    or record.get("eventTimestamp")
                    or ""
                )
                identity = "|".join(
                    (
                        str(record.get("eventResourceId") or ""),
                        str(record.get("eventType") or ""),
                        stamp,
                    )
                )
                if identity in self._seen:
                    continue
                self._seen.add(identity)
                if len(self._seen) > 4000:
                    self._seen.clear()
                resource = str(record.get("eventResourceId") or record.get("resourceId") or "")
                queue = self._queues.get(resource)
                if queue is not None:
                    queue.put_nowait(record)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=2)
            except TimeoutError:
                continue

    async def _fetch_events(self) -> list[Any]:
        paths = []
        if self._event_path:
            paths.append(self._event_path)
        if self.server_id:
            paths.extend(path.format(server=self.server_id) for path in _EVENT_PATHS)
        paths.append("/api/getEvents")
        for path in paths:
            payload = await self._get_json(path)
            if payload is None:
                continue
            self._event_path = path.split("?", 1)[0]
            if isinstance(payload, list):
                return payload
            if isinstance(payload, dict):
                for key in ("events", "reply", "items"):
                    if isinstance(payload.get(key), list):
                        return payload[key]
        return []

    async def _get_bytes(self, path: str) -> bytes | None:
        await self.open()
        assert self._session is not None
        try:
            async with self._session.get(
                f"{self.base}{path}", headers=self._headers()
            ) as response:
                if response.status >= 400:
                    return None
                return await response.read()
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return None

    async def _get_json(self, path: str) -> Any:
        await self.open()
        assert self._session is not None
        try:
            async with self._session.get(
                f"{self.base}{path}", headers=self._headers()
            ) as response:
                if response.status >= 400:
                    return None
                return await response.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            return None

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    async def _connector_ssl(self) -> ssl.SSLContext | bool:
        """TLS settings for the connector. Building a context loads the CA store."""
        if not self.use_ssl:
            return False
        if self.verify_ssl:
            return True
        if self._ssl_context is None:
            self._ssl_context = await asyncio.get_running_loop().run_in_executor(
                None, _unverified_ssl_context
            )
        return self._ssl_context


def _unverified_ssl_context() -> ssl.SSLContext:
    """A context that accepts the Wave server's own certificate."""
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def _looks_like_mp4(content: bytes) -> bool:
    return len(content) > 12 and (b"ftyp" in content[:32] or content[4:8] == b"ftyp")


def _device_name(row: dict[str, Any], device_id: str) -> str:
    name = _text(row.get("name"))
    if name and "://" not in name and not name.lower().endswith(".smp"):
        return name
    return device_id


def _device_model(row: dict[str, Any]) -> str | None:
    info = row.get("info") if isinstance(row.get("info"), dict) else {}
    parameters = row.get("parameters") if isinstance(row.get("parameters"), dict) else {}
    return _text(
        row.get("model")
        or row.get("deviceModel")
        or row.get("modelName")
        or info.get("model")
        or parameters.get("model")
    )


def _text(value: Any) -> str | None:
    if value in (None, ""):
        return None
    return str(value)
