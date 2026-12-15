"""Async read-only SUNAPI client.

Actions other than view, check, monitor and monitordiff are refused before
any socket is opened. HTTP 490 blocks the client locally.
"""

from __future__ import annotations

import asyncio
import logging
import re
import ssl
import time
from collections.abc import AsyncIterator
from urllib.parse import urlencode
from dataclasses import dataclass, replace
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
from .fallback import fallback_capabilities
from .models import (
    DeviceInfo,
    DeviceSnapshot,
    HanwhaEvent,
    StreamEndpoint,
    select_main_and_sub,
)
from .writes import READ_ACTIONS, ensure_allowed
from .parse import (
    alarms_from_flat,
    attribute_flags_from_xml,
    device_info_from_flat,
    error_from_payload,
    normalize_flat,
    object_types_from_flat,
    parse_body,
    policies_from_flat,
    align_rtsp,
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
# A codec change on the XNO-A9084R is applied, then shows up in the view
# a few seconds later, often after the stream restarts.
WRITE_SETTLE_SECONDS = 10.0
WRITE_SETTLE_INTERVAL = 1.0
_STREAM_TIMEOUT = ClientTimeout(total=None, connect=20, sock_connect=20, sock_read=None)
_VIEW_ACCEPT = "application/json,text/plain,*/*"
_TEXT_ACCEPT = "text/plain,*/*"
_XML_ACCEPT = "application/xml,text/xml,text/plain,*/*"
_ATTRIBUTE_SUFFIXES = (
    "attributes/image",
    "attributes/media",
    "attributes",
    None,
    "attributes/image.cgi",
    "attributes/media.cgi",
)
_ATTRIBUTE_BODY_LIMIT = 60 * 1024
_REDIRECTS = frozenset({301, 302, 303, 307, 308})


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
        self.collection_warnings: list[str] = []
        self.attributes_report: list[dict[str, Any]] = []
        self.parsed_attributes: dict = {}
        self.parsed_attribute_flags: dict[str, str] = {}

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
        """Perform one SUNAPI call and return the parsed body.

        Reads stay GET. A set, update, or control is a POST. The Digest
        header uses that method and a fresh nonce, so a viewer account that
        can read still fails the write without locking later reads.
        """
        ensure_allowed(cgi, submenu, action, params)
        query = self._query(submenu, action, params)
        writing = action not in READ_ACTIONS and action is not None
        if writing:
            url = self._url(cgi, path_suffix)
            body = urlencode(query).encode()
            status, headers, content = await self._exchange(
                url,
                accept=accept,
                timeout=timeout or _DEFAULT_TIMEOUT,
                permission_error_on_401=permission_error_on_401,
                method="POST",
                body=body,
                content_type="application/x-www-form-urlencoded",
                fresh_challenge=True,
            )
        else:
            url = self._url(cgi, path_suffix).with_query(query)
            status, headers, content = await self._exchange(
                url,
                accept=accept,
                timeout=timeout or _DEFAULT_TIMEOUT,
                permission_error_on_401=permission_error_on_401,
            )
        return self._interpret(
            status,
            headers.get("Content-Type", ""),
            content,
            permission_error_on_401=permission_error_on_401,
        )

    async def search_timeline(self, channel: int, start: str, end: str):
        """Read ``recording.cgi?msubmenu=timeline&action=view`` for one channel."""
        return await self.request(
            "recording.cgi",
            submenu="timeline",
            action="view",
            params={"Channel": channel, "FromDate": start, "ToDate": end},
        )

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
        uri = stream_uri_from_flat(
            result.flat,
            result.text or "",
            channel=channel,
            profile_id=profile_id,
        )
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
        """Read the capability tree. May require a higher access level.

        CGI 2.6 splits the tree across ``/attributes/image`` and
        ``/attributes/media`` as well as the whole ``/attributes`` document.
        Redirects stay on this camera and are signed with the same Digest
        header. Every attempt is kept, capped, for diagnostics.
        """
        self.attributes_report = []
        self.parsed_attributes = {}
        self.parsed_attribute_flags = {}
        for suffix in _ATTRIBUTE_SUFFIXES:
            report, full = await self._fetch_attributes(suffix)
            self.attributes_report.append(report)
            if not full.strip():
                continue
            self.parsed_attributes.update(parse_capabilities(full))
            self.parsed_attribute_flags.update(attribute_flags_from_xml(full))
        if not self.parsed_attributes:
            self.collection_warnings.append(
                "attributes.cgi returned no setting ranges; "
                "controls use built-in WiseNet X/P ranges"
            )
        return ""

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
                    yield _mark_snapshot(event)
                return
            first_part = True
            async for part_headers, body in iter_multipart(
                response.content.iter_chunked(4096), boundary
            ):
                if not body.strip():
                    continue
                part_type = part_headers.get("content-type", content_type)
                yielded = False
                for event in parse_event_document(body, part_type):
                    if not deduper.allow(event):
                        continue
                    yielded = True
                    yield _mark_snapshot(event) if first_part else event
                if yielded:
                    first_part = False
        finally:
            await response.release()

    async def collect_snapshot(self) -> DeviceSnapshot:
        """Read identity, profiles and stream URIs.

        Capability, WiseAI, analytics names and alarm indexes are best-effort:
        a permission or unsupported error on those calls does not fail setup.
        Authentication and lockout errors always propagate.
        """
        device = await self.get_device_info()
        self.collection_warnings.clear()
        views: dict[str, dict[str, str]] = {}
        profile_flat = await self._view_flat("media.cgi", "videoprofile", warn=True)
        profiles = profiles_from_flat(profile_flat)
        if not profiles:
            text_flat = await self._view_flat(
                "media.cgi", "videoprofile", accept=_TEXT_ACCEPT, warn=True
            )
            if text_flat:
                profile_flat = normalize_flat({**profile_flat, **text_flat})
                profiles = profiles_from_flat(profile_flat)
        if profile_flat:
            views["videoprofile"] = profile_flat
        if not profiles:
            self.collection_warnings.append(
                "videoprofile view listed no profiles; streams use profile 1 and 2"
            )
        policies = await self._optional(self.get_profile_policy(), default=[])
        await self._optional(self.get_attributes_xml(), default="")
        wiseai_raw = await self._optional(self._read_wiseai(), default=None)
        rules_raw = await self._optional(self._read_rules(), default=[])
        alarm_raw = await self._optional(self._read_alarms(), default=([], []))
        object_types = await self._optional(self._read_object_types(), default=[])
        streams: list[StreamEndpoint] = []
        chosen = select_main_and_sub(profiles or [], policies or [])
        multi = len({channel for channel, _role, _profile in chosen}) > 1
        for channel, role, profile_id in chosen:
            uri: str | None = None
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
            matched = next(
                (
                    profile
                    for profile in profiles or []
                    if profile.channel == channel and profile.profile_id == profile_id
                ),
                None,
            )
            streams.append(
                StreamEndpoint(
                    channel=channel,
                    role=role,
                    profile_id=profile_id,
                    uri=align_rtsp(
                        uri,
                        host=self.host,
                        channel=channel,
                        profile_id=profile_id,
                        multi=multi,
                        nvr=device.is_nvr,
                    ),
                    resolution=matched.resolution if matched else None,
                )
            )
        alarm_inputs, alarm_outputs = alarm_raw or ([], [])
        flags = dict(self.parsed_attribute_flags)
        for cgi, submenu in _CONFIG_VIEWS:
            flat = await self._view_flat(cgi, submenu, warn=submenu == "camera")
            if not any(key.lower().startswith("channel.") for key in flat):
                retry = await self._view_flat(
                    cgi,
                    submenu,
                    params={"Channel": 0},
                    accept=_TEXT_ACCEPT,
                    warn=submenu == "camera",
                )
                if retry:
                    flat = normalize_flat({**flat, **retry})
            if flat:
                views[submenu] = flat
        if "camera" not in views:
            self.collection_warnings.append("image.cgi camera view returned no settings")
        parsed_capabilities = dict(self.parsed_attributes)
        if parsed_capabilities:
            capabilities = parsed_capabilities
            capability_source = "attributes"
        else:
            capabilities = fallback_capabilities(views)
            capability_source = "fallback"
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
            capabilities=capabilities,
            capability_source=capability_source,
        )

    async def apply_setting(
        self,
        cgi: str,
        submenu: str,
        action: str,
        params: dict[str, Any],
        *,
        settle_seconds: float = WRITE_SETTLE_SECONDS,
        settle_interval: float = WRITE_SETTLE_INTERVAL,
    ) -> dict[str, str]:
        """Change one allowed setting, then read that submenu back.

        The write lock keeps configuration changes one at a time, including
        the readback. Profile changes such as codec can take several seconds
        to show up, so the view is polled until the written value is present
        or ``settle_seconds`` has passed. Any other action or parameter is
        refused before the camera is contacted.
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
            deadline = time.monotonic() + max(0.0, settle_seconds)
            viewed = await self._view_after_write(cgi, submenu, view_params)
            while not _readback_matches(viewed.flat, params):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                await asyncio.sleep(min(settle_interval, remaining))
                viewed = await self._view_after_write(cgi, submenu, view_params)
        return viewed.flat

    async def _view_after_write(
        self, cgi: str, submenu: str, view_params: dict[str, Any]
    ):
        return await self.request(
            cgi,
            submenu=submenu,
            action="view",
            params=view_params or None,
        )

    async def set_clock(self, *, utc_time: str, posix_tz: str, ntp_server: str) -> None:
        """Set the clock to Home Assistant's time and turn NTP on.

        This does not change a Wave server. Call it on the camera.
        """
        await self.request(
            "system.cgi",
            submenu="date",
            action="set",
            params={
                "SyncType": "NTP",
                "UTCTime": utc_time,
                "POSIXTimeZone": posix_tz,
                "NTPURLList": ntp_server,
            },
        )

    async def control_app(self, app_id: str, mode: str) -> None:
        """Start or restart one Open SDK app."""
        await self.request(
            "opensdk.cgi",
            submenu="apps",
            action="control",
            params={"AppID": app_id, "Mode": mode},
        )

    async def _read_wiseai(self) -> dict[str, str] | None:
        result = await self.request(
            "opensdk.cgi",
            submenu="apps",
            action="view",
            permission_error_on_401=True,
        )
        return wiseai_from_flat(result.flat)

    async def _read_rules(self) -> list:
        rules = []
        for submenu, params in (
            ("videoanalysis2", None),
            ("videoanalysis", None),
            ("objectdetection", {"Channel": 0}),
        ):
            try:
                result = await self.request(
                    "eventsources.cgi",
                    submenu=submenu,
                    action="view",
                    params=params,
                    permission_error_on_401=True,
                )
            except (
                SunapiPermissionError,
                SunapiUnsupportedError,
                SunapiResponseError,
            ):
                continue
            rules.extend(rules_from_flat(result.flat))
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

    async def _fetch_attributes(
        self, suffix: str | None
    ) -> tuple[dict[str, Any], str]:
        """GET one attributes path, following same-host redirects with Digest."""
        url = self._url("attributes.cgi", suffix)
        requested = _public_path(url)
        try:
            for _hop in range(4):
                response = await self._open_stream(
                    url,
                    accept=_XML_ACCEPT,
                    permission_error_on_401=True,
                    allow_redirects=False,
                    extra_headers={"Cache-Control": "no-cache", "Pragma": "no-cache"},
                )
                status = response.status
                content_type = response.headers.get("Content-Type", "")
                if status in _REDIRECTS:
                    location = response.headers.get("Location", "")
                    await response.release()
                    nxt = _same_host(url, location, self.host)
                    if nxt is None:
                        return (
                            _attribute_report(
                                requested,
                                status,
                                content_type,
                                "",
                                error="redirect left the camera",
                            ),
                            "",
                        )
                    url = nxt
                    requested = _public_path(url)
                    continue
                body = await response.read()
                await response.release()
                text = body.decode("utf-8", errors="replace")
                if status == 304:
                    return (
                        _attribute_report(requested, status, content_type, ""),
                        "",
                    )
                return (
                    _attribute_report(requested, status, content_type, text, secrets=(self.password, self.username)),
                    text if status < 400 else "",
                )
        except (
            SunapiPermissionError,
            SunapiUnsupportedError,
            SunapiResponseError,
            SunapiConnectionError,
        ) as err:
            return (
                _attribute_report(requested, None, "", "", error=type(err).__name__),
                "",
            )
        return (
            _attribute_report(requested, None, "", "", error="too many redirects"),
            "",
        )

    async def _view_flat(
        self,
        cgi: str,
        submenu: str,
        *,
        params: dict[str, Any] | None = None,
        accept: str = _VIEW_ACCEPT,
        warn: bool = False,
    ) -> dict[str, str]:
        """Read one view and normalise JSON lists into Channel.N keys."""
        result = await self._optional(
            self.request(
                cgi,
                submenu=submenu,
                action="view",
                params=params,
                accept=accept,
                permission_error_on_401=True,
            ),
            default=None,
        )
        if result is None:
            if warn:
                self.collection_warnings.append(f"{cgi} {submenu} view failed")
            return {}
        return normalize_flat(result.flat)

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
        method: str = "GET",
        body: bytes = b"",
        content_type: str | None = None,
        fresh_challenge: bool = False,
    ) -> tuple[int, Any, bytes]:
        response = await self._open_stream(
            url,
            accept=accept,
            timeout=timeout,
            permission_error_on_401=permission_error_on_401,
            method=method,
            body=body,
            content_type=content_type,
            fresh_challenge=fresh_challenge,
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
        allow_redirects: bool = True,
        extra_headers: dict[str, str] | None = None,
        method: str = "GET",
        body: bytes = b"",
        content_type: str | None = None,
        fresh_challenge: bool = False,
    ) -> Any:
        """Open a response after a Digest challenge.

        A read is retried once. A write starts without a saved nonce so
        nginx can issue a new one, and a ``stale`` challenge is retried
        again. A write that is still refused does not block later reads.
        """
        self._gate.raise_if_blocked()
        await self.open()
        assert self._session is not None
        timeout = timeout or _STREAM_TIMEOUT
        limit = 3 if fresh_challenge else 2
        async with self._lock:
            self._gate.raise_if_blocked()
            send_auth = not fresh_challenge
            response = None
            for attempt in range(1, limit + 1):
                response = await self._send(
                    url,
                    accept,
                    timeout,
                    method=method,
                    body=body,
                    content_type=content_type,
                    send_auth=send_auth,
                    allow_redirects=allow_redirects,
                    extra_headers=extra_headers,
                )
                if response.status == 490:
                    payload = await response.read()
                    await response.release()
                    self._fail(response.status, payload, permission_error_on_401=False)
                if response.status != 401 or attempt == limit:
                    break
                www = response.headers.get("WWW-Authenticate", "")
                await response.release()
                if not self._digest.process_challenge(www):
                    if fresh_challenge and self._authenticated:
                        raise SunapiPermissionError(
                            "Camera account lacks admin rights for settings"
                        )
                    self._fail_status(
                        401,
                        "Authentication failed",
                        permission_error_on_401=permission_error_on_401,
                    )
                send_auth = True
            assert response is not None
            if response.status in {401, 490, 491}:
                payload = await response.read()
                await response.release()
                if fresh_challenge and self._authenticated and response.status == 401:
                    raise SunapiPermissionError(
                        "Camera account lacks admin rights for settings"
                    )
                self._fail(
                    response.status,
                    payload,
                    permission_error_on_401=permission_error_on_401,
                )
            if response.status < 400:
                self._authenticated = True
            return response

    async def _send(
        self,
        url: URL,
        accept: str,
        timeout: ClientTimeout,
        *,
        allow_redirects: bool = True,
        extra_headers: dict[str, str] | None = None,
        method: str = "GET",
        body: bytes = b"",
        content_type: str | None = None,
        send_auth: bool = True,
    ) -> Any:
        assert self._session is not None
        headers = {"Accept": accept}
        if content_type:
            headers["Content-Type"] = content_type
        if extra_headers:
            headers.update(extra_headers)
        if send_auth:
            authorization = self._digest.authorization(method, url, body)
            if authorization and not authorization.lower().startswith("basic "):
                headers["Authorization"] = authorization
        try:
            request = {"headers": headers, "timeout": timeout}
            if not allow_redirects:
                request["allow_redirects"] = False
            if method == "POST":
                request["data"] = body
                return await self._session.post(url, **request)
            return await self._session.get(url, **request)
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
        if detail and ("<html" in detail.lower() or "<!doctype" in detail.lower()):
            detail = f"The camera refused the request (HTTP {status})."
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


def _mark_snapshot(event: HanwhaEvent) -> HanwhaEvent:
    """The first monitordiff part is the camera's stored state, not a new pulse."""
    if event.snapshot:
        return event
    return replace(event, snapshot=True)


def _readback_matches(flat: dict[str, str], params: dict[str, Any]) -> bool:
    """Whether the view already shows every setting that was written."""
    channel = str(params.get("Channel", 0))
    profile = params.get("Profile")
    folded = {key.lower(): value for key, value in flat.items() if value != ""}
    for key, value in params.items():
        if key in {"Channel", "Profile"}:
            continue
        wanted = str(value).strip()
        if profile in (None, ""):
            candidates = (f"channel.{channel}.{key}".lower(), key.lower())
        else:
            candidates = (
                f"channel.{channel}.profile.{profile}.{key}".lower(),
                f"profile.{profile}.{key}".lower(),
            )
        found = next((folded[item] for item in candidates if item in folded), None)
        if found is None or found.strip() != wanted:
            return False
    return True


def _public_path(url: URL) -> str:
    """Path and query with no user, password or host."""
    path = url.raw_path or url.path
    if url.query_string:
        return f"{path}?{url.query_string}"
    return path


def _same_host(current: URL, location: str, host: str) -> URL | None:
    if not location:
        return None
    nxt = URL(location)
    if not nxt.is_absolute():
        return current.join(nxt)
    if nxt.host and nxt.host != host:
        return None
    return nxt


def _attribute_report(
    path: str,
    status: int | None,
    content_type: str,
    text: str,
    *,
    secrets: tuple[str, ...] = (),
    error: str | None = None,
) -> dict[str, Any]:
    body, truncated, length = _cap_attribute_body(text, secrets)
    report: dict[str, Any] = {
        "path": path,
        "status": status,
        "content_type": content_type,
        "length": length,
        "truncated": truncated,
        "body": body,
    }
    if error:
        report["error"] = error
    return report


def _cap_attribute_body(
    text: str, secrets: tuple[str, ...] = ()
) -> tuple[str, bool, int]:
    """Return a diagnostics copy with secrets removed and the length capped."""
    cleaned = text
    for secret in secrets:
        if secret:
            cleaned = cleaned.replace(secret, "**REDACTED**")
    cleaned = re.sub(
        r"(?i)(password|passwd|pwd)(\s*[:=]\s*[\"']?)([^\"'\s<]+)",
        r"\1\2**REDACTED**",
        cleaned,
    )
    length = len(cleaned)
    truncated = length > _ATTRIBUTE_BODY_LIMIT
    return cleaned[:_ATTRIBUTE_BODY_LIMIT], truncated, length


def _attributes_usable(text: str) -> bool:
    stripped = text.lstrip()
    if not stripped.startswith("<"):
        return False
    if parse_capabilities(text):
        return True
    if attribute_flags_from_xml(text):
        return True
    lowered = stripped.lower()
    return "<submenu" in lowered or "<parameter" in lowered


def dedupe_safe(events: list[HanwhaEvent], deduper: EventDeduper) -> list[HanwhaEvent]:
    """Yield-compatible filter used for a single non-multipart body."""
    return [event for event in events if deduper.allow(event)]


def _body_failed(payload: Any, text: str) -> bool:
    if isinstance(payload, dict) and str(payload.get("Response", "")).lower() == "fail":
        return True
    return text.strip().upper().startswith("NG")
