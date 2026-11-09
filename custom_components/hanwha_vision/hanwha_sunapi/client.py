"""Async read-only SUNAPI client.

Actions other than view, check, monitor and monitordiff are refused before
any socket is opened. HTTP 490 blocks the client locally.
"""

from __future__ import annotations

import asyncio
import logging
import ssl
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import aiohttp
from aiohttp import ClientSession, ClientTimeout, TCPConnector
from yarl import URL

from .auth import AuthGate, DigestAuthorizer
from .errors import (
    SunapiAccountLocked,
    SunapiAuthError,
    SunapiConnectionError,
    SunapiError,
    SunapiPermissionError,
    SunapiResponseError,
    SunapiUnsupportedError,
)
from .events import (
    EventDeduper,
    boundary_from_content_type,
    iter_multipart,
    parse_event_document,
)
from .capabilities import parse_capabilities
from .models import (
    DeviceInfo,
    DeviceSnapshot,
    HanwhaEvent,
    StreamEndpoint,
    select_main_and_sub,
)
from .writes import ensure_allowed
from .parse import (
    alarms_from_flat,
    attribute_flags_from_xml,
    device_info_from_flat,
    error_from_payload,
    object_types_from_flat,
    parse_body,
    policies_from_flat,
    profiles_from_flat,
    rules_from_flat,
    stream_uri_from_flat,
    wiseai_from_flat,
)

_LOGGER = logging.getLogger(__name__)

READ_ACTIONS = frozenset({"view", "check", "monitor", "monitordiff"})

_CONFIG_VIEWS = (
    ("image.cgi", "camera"),
    ("image.cgi", "imageenhancements"),
    ("image.cgi", "irled"),
    ("image.cgi", "defog"),
    ("image.cgi", "flip"),
    ("media.cgi", "wisestream"),
)

_DEFAULT_TIMEOUT = ClientTimeout(total=30, connect=15, sock_connect=15)
_STREAM_TIMEOUT = ClientTimeout(total=None, connect=20, sock_connect=20, sock_read=None)


@dataclass
class SunapiResponse:
    """A successful SUNAPI response."""

    status: int
    content_type: str
    content: bytes
    text: str | None
    payload: Any
    flat: dict[str, str]


class SunapiClient:
    """Talk to one camera or NVR."""

    def __init__(
        self,
        host: str,
        *,
        port: int = 80,
        username: str,
        password: str,
        use_ssl: bool = False,
        verify_ssl: bool = True,
    ) -> None:
        self.host = host.strip().strip("[]")
        self.port = int(port)
        self.username = username
        self.password = password
        self.use_ssl = use_ssl
        self.verify_ssl = verify_ssl
        self._digest = DigestAuthorizer(username, password)
        self._gate = AuthGate()
        self._session: ClientSession | None = None
        self._lock = asyncio.Lock()
        self._write_lock = asyncio.Lock()
        self._authenticated = False

    async def __aenter__(self) -> SunapiClient:
        await self.open()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    async def open(self) -> None:
        """Create the dedicated client session."""
        if self._session is not None and not self._session.closed:
            return
        connector = TCPConnector(ssl=self._ssl_argument())
        self._session = ClientSession(
            timeout=_DEFAULT_TIMEOUT,
            connector=connector,
            raise_for_status=False,
        )

    async def close(self) -> None:
        """Close the session."""
        session = self._session
        self._session = None
        if session is not None and not session.closed:
            await session.close()

    def reset_auth_state(self) -> None:
        """Allow another sign-in after the user updates credentials."""
        self._gate.reset()
        self._authenticated = False

    @property
    def auth_blocked(self) -> bool:
        """Whether further credential use has been stopped."""
        return self._gate.blocked

    async def request(
        self,
        cgi: str,
        *,
        submenu: str | None = None,
        action: str | None = None,
        params: dict[str, Any] | None = None,
        accept: str = "application/json",
        path_suffix: str | None = None,
        permission_error_on_401: bool = False,
        timeout: ClientTimeout | None = None,
    ) -> SunapiResponse:
        """Perform one read-only GET and return the parsed body."""
        ensure_allowed(cgi, submenu, action, params)
        query = self._query(submenu, action, params)
        url = self._url(cgi, path_suffix).with_query(query)
        status, headers, content = await self._exchange(
            url,
            accept=accept,
            timeout=timeout or _DEFAULT_TIMEOUT,
            permission_error_on_401=permission_error_on_401,
        )
        return self._interpret(status, headers.get("Content-Type", ""), content)

    async def get_device_info(self) -> DeviceInfo:
        """Read ``system.cgi?msubmenu=deviceinfo&action=view``."""
        result = await self.request("system.cgi", submenu="deviceinfo", action="view")
        return device_info_from_flat(result.flat)

    async def get_video_profiles(self) -> list:
        """Read video profiles."""
        result = await self.request(
            "media.cgi", submenu="videoprofile", action="view"
        )
        return profiles_from_flat(result.flat)

    async def get_profile_policy(self) -> list:
        """Read which profiles are live, record and event."""
        result = await self.request(
            "media.cgi", submenu="videoprofilepolicy", action="view"
        )
        return policies_from_flat(result.flat)

    async def get_stream_uri(
        self, channel: int, profile_id: int, *, nvr: bool = False
    ) -> str:
        """Read the RTSP URI for one profile. The camera's URI is returned as-is."""
        params: dict[str, Any] = {
            "Channel": channel,
            "Profile": profile_id,
            "MediaType": "Live",
            "Mode": "Full",
            "StreamType": "RTPUnicast",
            "TransportProtocol": "TCP",
            "RTSPOverHTTP": "False",
        }
        if nvr:
            params["ClientType"] = "PC"
        result = await self.request(
            "media.cgi", submenu="streamuri", action="view", params=params
        )
        uri = stream_uri_from_flat(result.flat, result.text or "")
        if not uri:
            raise SunapiResponseError(
                f"Camera did not return an RTSP URI for channel {channel} "
                f"profile {profile_id}"
            )
        return uri

    async def get_snapshot(self, channel: int, profile: int | None = None) -> bytes:
        """Read a JPEG snapshot. Read-only."""
        params: dict[str, Any] = {"Channel": channel}
        if profile is not None:
            params["Profile"] = profile
        result = await self.request(
            "video.cgi",
            submenu="snapshot",
            action="view",
            params=params,
            accept="image/jpeg",
        )
        if not result.content:
            raise SunapiResponseError("Snapshot response was empty")
        return result.content

    async def get_attributes_xml(self) -> str:
        """Read the capability tree. May require a higher access level."""
        result = await self.request(
            "attributes.cgi",
            path_suffix="attributes",
            accept="application/xml,text/xml",
            permission_error_on_401=True,
        )
        return result.text or ""

    async def check_events(self, *, schema_based: bool = True) -> list[HanwhaEvent]:
        """Read one event-status snapshot."""
        params = {"SchemaBased": "True"} if schema_based else None
        result = await self.request(
            "eventstatus.cgi",
            submenu="eventstatus",
            action="check",
            params=params,
        )
        return parse_event_document(result.content, result.content_type)

    async def iter_events(
        self, *, schema_based: bool = True
    ) -> AsyncIterator[HanwhaEvent]:
        """Yield events from the long-lived monitordiff stream.

        The first part is the full state. Later parts are changes. Empty
        keep-alive parts are ignored. On HTTP 401 or 490 the generator raises
        and the client will not open the stream again.
        """
        params: dict[str, Any] = {"msubmenu": "eventstatus", "action": "monitordiff"}
        if schema_based:
            params["SchemaBased"] = "True"
        url = self._url("eventstatus.cgi").with_query(params)
        ensure_allowed("eventstatus.cgi", "eventstatus", "monitordiff", None)
        response = await self._open_stream(url)
        status = response.status
        content_type = response.headers.get("Content-Type", "")
        deduper = EventDeduper()
        try:
            if status >= 400:
                body = await response.read()
                self._interpret(
                    status, content_type, body, permission_error_on_401=False
                )
                return
            boundary = boundary_from_content_type(content_type)
            if boundary is None:
                body = await response.read()
                for event in dedupe_safe(
                    parse_event_document(body, content_type), deduper
                ):
                    yield event
                return
            async for part_headers, body in iter_multipart(
                response.content.iter_chunked(4096), boundary
            ):
                if not body.strip():
                    continue
                part_type = part_headers.get("content-type", content_type)
                for event in parse_event_document(body, part_type):
                    if deduper.allow(event):
                        yield event
        finally:
            await response.release()

    async def collect_snapshot(self) -> DeviceSnapshot:
        """Read identity, profiles and stream URIs.

        Capability, WiseAI, analytics names and alarm indexes are best-effort:
        a permission or unsupported error on those calls does not fail setup.
        Authentication and lockout errors always propagate.
        """
        device = await self.get_device_info()
        views: dict[str, dict[str, str]] = {}
        profile_view = await self._optional(
            self.request("media.cgi", submenu="videoprofile", action="view"),
            default=None,
        )
        profiles = (
            profiles_from_flat(profile_view.flat) if profile_view is not None else []
        )
        if profile_view is not None:
            views["videoprofile"] = profile_view.flat
        policies = await self._optional(self.get_profile_policy(), default=[])
        attributes_xml = await self._optional(self.get_attributes_xml(), default="")
        wiseai_raw = await self._optional(self._read_wiseai(), default=None)
        rules_raw = await self._optional(self._read_rules(), default=[])
        alarm_raw = await self._optional(self._read_alarms(), default=([], []))
        object_types = await self._optional(self._read_object_types(), default=[])
        streams: list[StreamEndpoint] = []
        for channel, role, profile_id in select_main_and_sub(
            profiles or [], policies or []
        ):
            try:
                uri = await self.get_stream_uri(
                    channel, profile_id, nvr=device.is_nvr
                )
            except (SunapiPermissionError, SunapiUnsupportedError, SunapiResponseError) as err:
                _LOGGER.debug(
                    "Stream URI for channel %s profile %s was not available: %s",
                    channel,
                    profile_id,
                    err,
                )
                continue
            streams.append(
                StreamEndpoint(
                    channel=channel, role=role, profile_id=profile_id, uri=uri
                )
            )
        alarm_inputs, alarm_outputs = alarm_raw or ([], [])
        flags = attribute_flags_from_xml(attributes_xml or "")
        for cgi, submenu in _CONFIG_VIEWS:
            viewed = await self._optional(
                self.request(
                    cgi,
                    submenu=submenu,
                    action="view",
                    permission_error_on_401=True,
                ),
                default=None,
            )
            if viewed is not None:
                views[submenu] = viewed.flat
        return DeviceSnapshot(
            device=device,
            profiles=profiles or [],
            policies=policies or [],
            streams=streams,
            attribute_flags=flags,
            wiseai=wiseai_raw,
            rules=rules_raw or [],
            alarm_inputs=alarm_inputs,
            alarm_outputs=alarm_outputs,
            object_types=object_types or [],
            views=views,
            capabilities=parse_capabilities(attributes_xml or ""),
        )

    async def apply_setting(
        self,
        cgi: str,
        submenu: str,
        action: str,
        params: dict[str, Any],
    ) -> dict[str, str]:
        """Change one allowed setting, then read that submenu back.

        The write lock keeps configuration changes one at a time, including
        the readback. Any other action or parameter is refused before the
        camera is contacted.
        """
        ensure_allowed(cgi, submenu, action, params)
        view_params = {
            key: value
            for key, value in params.items()
            if key in {"Channel", "Profile"}
        }
        async with self._write_lock:
            await self.request(
                cgi, submenu=submenu, action=action, params=params
            )
            viewed = await self.request(
                cgi,
                submenu=submenu,
                action="view",
                params=view_params or None,
            )
        return viewed.flat

    async def _read_wiseai(self) -> dict[str, str] | None:
        result = await self.request(
            "opensdk.cgi",
            submenu="apps",
            action="view",
            permission_error_on_401=True,
        )
        return wiseai_from_flat(result.flat)

    async def _read_rules(self) -> list:
        result = await self.request(
            "eventsources.cgi",
            submenu="videoanalysis2",
            action="view",
            permission_error_on_401=True,
        )
        rules = rules_from_flat(result.flat)
        return rules

    async def _read_alarms(self) -> tuple[list[int], list[int]]:
        inputs: set[int] = set()
        outputs: set[int] = set()
        for submenu in ("alarminput", "alarmoutput"):
            try:
                result = await self.request(
                    "io.cgi",
                    submenu=submenu,
                    action="view",
                    permission_error_on_401=True,
                )
            except (
                SunapiPermissionError,
                SunapiUnsupportedError,
                SunapiResponseError,
            ):
                continue
            found_inputs, found_outputs = alarms_from_flat(result.flat)
            inputs.update(found_inputs)
            outputs.update(found_outputs)
        return sorted(inputs), sorted(outputs)

    async def _read_object_types(self) -> list[str]:
        result = await self.request(
            "eventsources.cgi",
            submenu="objectdetection",
            action="view",
            params={"Channel": 0},
            permission_error_on_401=True,
        )
        return object_types_from_flat(result.flat)

    async def _optional(self, awaitable: Any, *, default: Any) -> Any:
        try:
            return await awaitable
        except (SunapiPermissionError, SunapiUnsupportedError, SunapiResponseError) as err:
            _LOGGER.debug("Optional SUNAPI read skipped: %s", err)
            return default

    async def _exchange(
        self,
        url: URL,
        *,
        accept: str,
        timeout: ClientTimeout,
        permission_error_on_401: bool,
    ) -> tuple[int, Any, bytes]:
        response = await self._open_stream(
            url,
            accept=accept,
            timeout=timeout,
            permission_error_on_401=permission_error_on_401,
        )
        try:
            content = await response.read()
            return response.status, response.headers, content
        finally:
            await response.release()

    async def _open_stream(
        self,
        url: URL,
        *,
        accept: str = "application/json",
        timeout: ClientTimeout | None = None,
        permission_error_on_401: bool = False,
    ) -> Any:
        """Open a response after at most one Digest retry.

        The returned response is left open for the caller to read.
        """
        self._gate.raise_if_blocked()
        await self.open()
        assert self._session is not None
        timeout = timeout or _STREAM_TIMEOUT
        async with self._lock:
            self._gate.raise_if_blocked()
            response = await self._send(url, accept, timeout)
            if response.status == 490:
                body = await response.read()
                await response.release()
                self._fail(response.status, body, permission_error_on_401=False)
            if response.status == 401:
                www = response.headers.get("WWW-Authenticate", "")
                await response.release()
                if not self._digest.process_challenge(www):
                    self._fail_status(
                        401,
                        "Authentication failed",
                        permission_error_on_401=permission_error_on_401,
                    )
                response = await self._send(url, accept, timeout)
                if response.status in {401, 490, 491}:
                    body = await response.read()
                    await response.release()
                    self._fail(
                        response.status,
                        body,
                        permission_error_on_401=permission_error_on_401,
                    )
            if response.status < 400:
                self._authenticated = True
            return response

    async def _send(self, url: URL, accept: str, timeout: ClientTimeout) -> Any:
        assert self._session is not None
        headers = {"Accept": accept}
        authorization = self._digest.authorization("GET", url)
        if authorization:
            headers["Authorization"] = authorization
        try:
            return await self._session.get(url, headers=headers, timeout=timeout)
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise SunapiConnectionError(
                f"Cannot reach {self.host}:{self.port}"
            ) from err

    def _fail(
        self, status: int, body: bytes, *, permission_error_on_401: bool
    ) -> None:
        text = body.decode("utf-8", errors="replace")
        payload, _, _flat = parse_body(body, "")
        code, detail = error_from_payload(status, text, payload)
        self._fail_status(
            status,
            detail,
            code=code,
            permission_error_on_401=permission_error_on_401,
        )

    def _fail_status(
        self,
        status: int,
        detail: str | None,
        *,
        code: int | None = None,
        permission_error_on_401: bool,
    ) -> None:
        effective = code if code is not None else status
        if status == 490 or effective == 490:
            self._gate.observe(490, 490, detail)
            self._gate.raise_if_blocked()
        if status in {401, 491} or effective in {401, 491}:
            if permission_error_on_401 and self._authenticated and status != 491:
                raise SunapiPermissionError(
                    detail or "The account is not allowed to read this CGI"
                )
            self._gate.observe(status, effective, detail)
            self._gate.raise_if_blocked()
        raise self._map_error(status, effective, detail)

    def _interpret(
        self,
        status: int,
        content_type: str,
        content: bytes,
        *,
        permission_error_on_401: bool = False,
    ) -> SunapiResponse:
        payload, text, flat = parse_body(content, content_type)
        code, detail = error_from_payload(status, text, payload)
        failed = status >= 400 or _body_failed(payload, text)
        if failed and (code is not None or status >= 400):
            self._fail_status(
                status if status >= 400 else (code or status),
                detail,
                code=code,
                permission_error_on_401=permission_error_on_401,
            )
        if content_type.lower().startswith("image/") or content.startswith(b"\xff\xd8"):
            return SunapiResponse(
                status=status,
                content_type=content_type,
                content=content,
                text=None,
                payload=None,
                flat={},
            )
        return SunapiResponse(
            status=status,
            content_type=content_type,
            content=content,
            text=text,
            payload=payload,
            flat=flat,
        )

    def _map_error(
        self, status: int, code: int | None, detail: str | None
    ) -> SunapiError:
        message = detail or f"SUNAPI error {code or status}"
        lowered = message.lower()
        if status in {403} or code in {403}:
            return SunapiPermissionError(message)
        if (
            status in {404}
            or "not support" in lowered
            or "unsupported" in lowered
            or "invalid submenu" in lowered
            or "no such" in lowered
        ):
            return SunapiUnsupportedError(message)
        return SunapiResponseError(message)

    def _query(
        self,
        submenu: str | None,
        action: str | None,
        params: dict[str, Any] | None,
    ) -> dict[str, str]:
        query: dict[str, str] = {}
        if submenu is not None:
            query["msubmenu"] = submenu
        if action is not None:
            query["action"] = action
        for key, value in (params or {}).items():
            if value is None:
                continue
            query[str(key)] = str(value)
        return query

    def _url(self, cgi: str, path_suffix: str | None = None) -> URL:
        scheme = "https" if self.use_ssl else "http"
        url = URL.build(scheme=scheme, host=self.host, port=self.port)
        url = url / "stw-cgi" / cgi
        if path_suffix:
            url = url / path_suffix
        return url

    def _ssl_argument(self) -> ssl.SSLContext | bool:
        if not self.use_ssl:
            return False
        if self.verify_ssl:
            return True
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context


def dedupe_safe(events: list[HanwhaEvent], deduper: EventDeduper) -> list[HanwhaEvent]:
    """Yield-compatible filter used for a single non-multipart body."""
    return [event for event in events if deduper.allow(event)]


def _body_failed(payload: Any, text: str) -> bool:
    if isinstance(payload, dict) and str(payload.get("Response", "")).lower() == "fail":
        return True
    return text.strip().upper().startswith("NG")
