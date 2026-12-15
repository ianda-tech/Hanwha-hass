"""Digest calculation and the account-lockout gate."""

from __future__ import annotations

import pytest
from yarl import URL

from hanwha_sunapi.auth import compute_digest_response
from hanwha_sunapi.client import SunapiClient
from hanwha_sunapi.errors import (
    SunapiAccountLocked,
    SunapiAuthError,
    SunapiPermissionError,
    SunapiReadOnlyError,
    SunapiResponseError,
)


def test_rfc2617_digest_vector() -> None:
    """The response field matches the worked example in RFC 2617."""
    response = compute_digest_response(
        username="Mufasa",
        password="Circle Of Life",
        realm="testrealm@host.com",
        nonce="dcd98b7102dd2f0e8b11d0f600bfb0c093",
        method="GET",
        uri="/dir/index.html",
        algorithm="MD5",
        qop="auth",
        nc="00000001",
        cnonce="0a4f113b",
    )
    assert response == "6629fae49393a05397450978507c4ef1"


class _Content:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    async def iter_chunked(self, size: int):
        for index in range(0, len(self._payload), size):
            yield self._payload[index : index + size]


class _Response:
    def __init__(self, status: int, body: bytes = b"", headers: dict | None = None) -> None:
        self.status = status
        self.headers = headers or {}
        self.content = _Content(body)
        self._body = body

    async def read(self) -> bytes:
        return self._body

    async def release(self) -> None:
        return None


class _Session:
    """Scripted session. No sockets, so the lockout tests cannot touch the network."""

    def __init__(self, script) -> None:
        self.script = script
        self.calls: list[tuple[URL, dict]] = []
        self.methods: list[str] = []
        self.bodies: list[bytes | None] = []
        self.closed = False

    async def get(self, url: URL, headers=None, timeout=None, **_kwargs) -> _Response:
        self.methods.append("GET")
        self.bodies.append(None)
        self.calls.append((url, dict(headers or {})))
        step = self.script(url, headers or {})
        return step

    async def post(self, url: URL, headers=None, data=None, timeout=None, **_kwargs) -> _Response:
        from urllib.parse import parse_qsl

        self.methods.append("POST")
        body = data if isinstance(data, bytes) else str(data or "").encode()
        self.bodies.append(body)
        self.calls.append((url, dict(headers or {})))
        parsed = dict(parse_qsl(body.decode(), keep_blank_values=True))
        shown = url.with_query(parsed) if parsed else url
        step = self.script(shown, headers or {})
        return step

    async def close(self) -> None:
        self.closed = True


def _install_session(monkeypatch, script) -> _Session:
    session = _Session(script)

    class _Factory:
        def __init__(self, *args, **kwargs) -> None:
            return None

        def __new__(cls, *args, **kwargs):
            return session

    monkeypatch.setattr("hanwha_sunapi.client.ClientSession", _Factory)
    monkeypatch.setattr(
        "hanwha_sunapi.client.TCPConnector", lambda *args, **kwargs: object()
    )
    return session


def _challenge(status: int = 401, body: bytes = b"unauthorized") -> _Response:
    return _Response(
        status,
        body,
        {
            "WWW-Authenticate": (
                'Digest realm="camera", nonce="abc", qop="auth", algorithm=MD5'
            ),
            "Content-Type": "text/plain",
        },
    )


async def test_http_490_is_not_retried(monkeypatch) -> None:
    """A lockout response is a single request, and the next call stays local."""
    session = _install_session(
        monkeypatch,
        lambda url, headers: _Response(
            490,
            b"NG\nError Code: 490\nDetails: AccountBlocked\n",
            {"Content-Type": "text/plain"},
        ),
    )
    client = SunapiClient("127.0.0.1", port=80, username="ha", password="secret")
    with pytest.raises(SunapiAccountLocked):
        await client.get_device_info()
    assert len(session.calls) == 1
    with pytest.raises(SunapiAccountLocked):
        await client.get_device_info()
    assert len(session.calls) == 1
    assert client.auth_blocked
    await client.close()


async def test_bad_password_stops_after_one_challenge_retry(monkeypatch) -> None:
    """Digest needs one retry. A second 401 does not start a third request."""
    session = _install_session(monkeypatch, lambda url, headers: _challenge())
    client = SunapiClient("127.0.0.1", port=80, username="ha", password="wrong")
    with pytest.raises(SunapiAuthError):
        await client.get_device_info()
    assert len(session.calls) == 2
    assert "Authorization" not in session.calls[0][1]
    assert session.calls[1][1]["Authorization"].startswith("Digest ")
    with pytest.raises(SunapiAuthError):
        await client.get_device_info()
    assert len(session.calls) == 2
    await client.close()


async def test_digest_success_and_readonly_guard(monkeypatch) -> None:
    """A challenge followed by 200 is one logical read. set is never sent."""

    def script(url, headers):
        if "Authorization" not in headers:
            return _challenge(body=b"")
        assert url.query["action"] == "view"
        assert url.path == "/stw-cgi/system.cgi"
        body = (
            b'{"Model":"XNO-A9084R","SerialNumber":"SYNTHETIC0001",'
            b'"DeviceType":"NWC","DeviceName":"Front gate"}'
        )
        return _Response(200, body, {"Content-Type": "application/json"})

    session = _install_session(monkeypatch, script)
    client = SunapiClient("127.0.0.1", port=80, username="ha", password="secret")
    info = await client.get_device_info()
    assert info.model == "XNO-A9084R"
    assert len(session.calls) == 2
    with pytest.raises(SunapiReadOnlyError):
        await client.request("image.cgi", submenu="camera", action="set")
    assert len(session.calls) == 2
    await client.get_device_info()
    assert len(session.calls) == 3
    assert session.calls[2][1]["Authorization"].startswith("Digest ")
    await client.close()


async def test_ng_body_does_not_lock_unless_490(monkeypatch) -> None:
    """An ordinary NG response can be retried. Lockout cannot."""
    session = _install_session(
        monkeypatch,
        lambda url, headers: _Response(
            200,
            b"NG\nError Code: 4\nDetails: Invalid parameter\n",
            {"Content-Type": "text/plain"},
        ),
    )
    client = SunapiClient("127.0.0.1", port=80, username="ha", password="secret")
    with pytest.raises(SunapiResponseError):
        await client.get_device_info()
    with pytest.raises(SunapiResponseError):
        await client.get_device_info()
    assert len(session.calls) == 2
    assert client.auth_blocked is False
    await client.close()


async def test_ng_490_in_a_200_body_locks_without_a_second_request(monkeypatch) -> None:
    """Some firmware reports lockout as HTTP 200 plus an NG body."""
    session = _install_session(
        monkeypatch,
        lambda url, headers: _Response(
            200,
            b"NG\nError Code: 490\nDetails: AccountBlocked\n",
            {"Content-Type": "text/plain"},
        ),
    )
    client = SunapiClient("127.0.0.1", port=80, username="ha", password="secret")
    with pytest.raises(SunapiAccountLocked):
        await client.get_device_info()
    assert len(session.calls) == 1
    with pytest.raises(SunapiAccountLocked):
        await client.get_device_info()
    assert len(session.calls) == 1
    await client.close()


async def test_monitordiff_stream(monkeypatch) -> None:
    """The long-poll parser reads a chunked multipart body."""
    import json

    document = json.dumps(
        {
            "EventStatus": [
                {
                    "EventName": "ObjectDetection.Person",
                    "Source": {"Channel": 0},
                    "Data": {"State": True},
                }
            ]
        }
    ).encode()
    payload = (
        b"--sunapi\r\n"
        b"Content-Type: application/json\r\n"
        b"\r\n" + document + b"\r\n"
        b"--sunapi--\r\n"
    )

    def script(url, headers):
        assert url.query["action"] == "monitordiff"
        return _Response(
            200,
            payload,
            {"Content-Type": "multipart/x-mixed-replace; boundary=sunapi"},
        )

    _install_session(monkeypatch, script)
    client = SunapiClient("127.0.0.1", port=80, username="ha", password="secret")
    events = [event async for event in client.iter_events()]
    await client.close()
    assert any(event.kind == "person" and event.state is True for event in events)


def test_url_builder_has_no_userinfo() -> None:
    """Credentials travel in the Digest header, not the URL."""
    url = URL("http://127.0.0.1/stw-cgi/system.cgi")
    assert url.user is None


_NGINX_401 = (
    b"<html><head><title>401 Authorization Required</title></head>"
    b"<body><h1>401 Authorization Required</h1><center>nginx</center></body></html>"
)


def _nginx_challenge(nonce: str = "nonce-1", *, stale: bool = False) -> _Response:
    stale_field = ', stale="true"' if stale else ""
    return _Response(
        401,
        _NGINX_401,
        {
            "WWW-Authenticate": (
                'Digest realm="iPolis", nonce="'
                + nonce
                + '", qop="auth", algorithm=MD5'
                + stale_field
            ),
            "Content-Type": "text/html",
        },
    )


async def test_a_setting_is_a_digest_post_with_a_fresh_nonce(monkeypatch) -> None:
    """Nginx 401 HTML is answered with Digest on the POST, not basic auth."""
    seen = {"posts": 0}

    def script(url, headers):
        if url.query.get("action") == "view":
            if "Authorization" not in headers:
                return _nginx_challenge("read-nonce")
            return _Response(
                200,
                b'{"Model":"PND-A9082RV","DeviceType":"NWC"}',
                {"Content-Type": "application/json"},
            )
        seen["posts"] += 1
        assert "Authorization" not in headers or headers["Authorization"].startswith("Digest ")
        assert not headers.get("Authorization", "").lower().startswith("basic ")
        if "Authorization" not in headers:
            return _nginx_challenge("write-nonce")
        header = headers["Authorization"]
        assert 'uri="/stw-cgi/system.cgi"' in header
        assert "qop=auth" in header
        assert "nc=00000001" in header
        assert "nonce=\"write-nonce\"" in header
        return _Response(200, b"OK", {"Content-Type": "text/plain"})

    session = _install_session(monkeypatch, script)
    client = SunapiClient("127.0.0.1", port=80, username="admin", password="secret")
    await client.get_device_info()
    await client.set_clock(
        utc_time="2026-12-15 03:40:00",
        posix_tz="GMT-11",
        ntp_server="192.168.1.1",
    )
    assert "POST" in session.methods
    post_headers = [
        headers
        for method, (_url, headers) in zip(session.methods, session.calls, strict=True)
        if method == "POST"
    ]
    assert post_headers[0].get("Authorization") is None
    assert post_headers[1]["Authorization"].startswith("Digest ")
    assert b"msubmenu=date" in session.bodies[session.methods.index("POST")]
    await client.close()


async def test_a_refused_write_does_not_lock_reads(monkeypatch) -> None:
    """A viewer account keeps reading after a setting is refused."""

    def script(url, headers):
        if url.query.get("action") == "view":
            if "Authorization" not in headers:
                return _nginx_challenge("read-nonce")
            return _Response(
                200,
                b'{"Model":"PND-A9082RV","DeviceType":"NWC"}',
                {"Content-Type": "application/json"},
            )
        if "Authorization" not in headers:
            return _nginx_challenge("write-nonce")
        if "stale" not in headers.get("Authorization", ""):
            return _nginx_challenge("write-nonce-2", stale=True)
        return _nginx_challenge("write-nonce-3", stale=True)

    session = _install_session(monkeypatch, script)
    client = SunapiClient("127.0.0.1", port=80, username="viewer", password="secret")
    await client.get_device_info()
    with pytest.raises(SunapiPermissionError, match="admin rights"):
        await client.set_clock(
            utc_time="2026-12-15 03:40:00",
            posix_tz="GMT-11",
            ntp_server="pool.ntp.org",
        )
    assert client.auth_blocked is False
    await client.get_device_info()
    assert session.methods[-1] == "GET"
    await client.close()
