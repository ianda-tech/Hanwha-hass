"""HTTP Digest authentication (RFC 7616) with a hard stop on lockout.

aiohttp 3.12+ ships ``DigestAuthMiddleware``. This client implements the
handshake itself so that:

* a 401 challenge is retried at most once;
* HTTP 490 never causes another request;
* the same code runs on the aiohttp release pinned by Home Assistant.

The algorithm follows RFC 7616 section 3. It is not derived from any
third-party SUNAPI project.
"""

from __future__ import annotations

import hashlib
import os
import re
from typing import Final

from yarl import URL

from .errors import SunapiAccountLocked, SunapiAuthError

_PAIR: Final = re.compile(r'(\w+)\s*=\s*(?:"([^"]*)"|([^,\s]+))')

_HASHES: Final = {
    "MD5": "md5",
    "MD5-SESS": "md5",
    "SHA-256": "sha256",
    "SHA256": "sha256",
    "SHA-256-SESS": "sha256",
    "SHA256-SESS": "sha256",
    "SHA-512": "sha512",
    "SHA512": "sha512",
    "SHA-512-SESS": "sha512",
    "SHA512-SESS": "sha512",
}


def parse_digest_challenge(header: str) -> dict[str, str] | None:
    """Return challenge parameters, or None when the header is not Digest."""
    if not header:
        return None
    scheme, separator, rest = header.strip().partition(" ")
    if not separator or scheme.lower() != "digest" or not rest:
        return None
    pairs: dict[str, str] = {}
    for match in _PAIR.finditer(rest):
        value = match.group(2) if match.group(2) is not None else match.group(3)
        pairs[match.group(1).lower()] = value
    if "realm" not in pairs or "nonce" not in pairs or not pairs["nonce"]:
        return None
    return pairs


def compute_digest_response(
    *,
    username: str,
    password: str,
    realm: str,
    nonce: str,
    method: str,
    uri: str,
    algorithm: str = "MD5",
    qop: str | None = "auth",
    nc: str = "00000001",
    cnonce: str = "",
    body: bytes = b"",
) -> str:
    """Return the Digest ``response`` field for one request."""
    algo_key = algorithm.upper()
    hash_name = _HASHES.get(algo_key)
    if hash_name is None:
        raise SunapiAuthError(f"Unsupported digest algorithm {algorithm}")

    def digest(data: bytes) -> str:
        return hashlib.new(hash_name, data).hexdigest()

    ha1 = digest(f"{username}:{realm}:{password}".encode())
    if algo_key.endswith("-SESS"):
        ha1 = digest(f"{ha1}:{nonce}:{cnonce}".encode())
    if qop == "auth-int":
        ha2 = digest(f"{method.upper()}:{uri}:{digest(body)}".encode())
    else:
        ha2 = digest(f"{method.upper()}:{uri}".encode())
    if qop:
        material = f"{ha1}:{nonce}:{nc}:{cnonce}:{qop}:{ha2}"
    else:
        material = f"{ha1}:{nonce}:{ha2}"
    return digest(material.encode())


class DigestAuthorizer:
    """Build Authorization headers and remember a working challenge."""

    def __init__(self, username: str, password: str) -> None:
        if ":" in username:
            raise ValueError("SUNAPI username must not contain ':'")
        self.username = username
        self.password = password
        self._challenge: dict[str, str] | None = None
        self._nonce = ""
        self._nc = 0

    @property
    def has_challenge(self) -> bool:
        """Whether a challenge has been learned for preemptive auth."""
        return self._challenge is not None

    def process_challenge(self, www_authenticate: str) -> bool:
        """Store a Digest challenge. Return False if it is not usable."""
        challenge = parse_digest_challenge(www_authenticate)
        if challenge is None:
            return False
        self._challenge = challenge
        return True

    def authorization(self, method: str, url: URL, body: bytes = b"") -> str | None:
        """Return an Authorization header, or None before the first challenge."""
        if self._challenge is None:
            return None
        return self._header(method, url, body)

    def _header(self, method: str, url: URL, body: bytes) -> str:
        assert self._challenge is not None
        challenge = self._challenge
        realm = challenge["realm"]
        nonce = challenge["nonce"]
        algorithm = challenge.get("algorithm", "MD5")
        opaque = challenge.get("opaque")
        qop = _select_qop(challenge.get("qop", ""))
        if nonce != self._nonce:
            self._nonce = nonce
            self._nc = 0
        self._nc += 1
        nc = f"{self._nc:08x}"
        cnonce = hashlib.sha256(os.urandom(16)).hexdigest()[:16]
        uri = url.path_qs or "/"
        response = compute_digest_response(
            username=self.username,
            password=self.password,
            realm=realm,
            nonce=nonce,
            method=method,
            uri=uri,
            algorithm=algorithm,
            qop=qop,
            nc=nc,
            cnonce=cnonce,
            body=body,
        )
        fields = [
            f'username="{_escape(self.username)}"',
            f'realm="{_escape(realm)}"',
            f'nonce="{_escape(nonce)}"',
            f'uri="{_escape(uri)}"',
            f'response="{response}"',
            f"algorithm={algorithm}",
        ]
        if opaque is not None:
            fields.append(f'opaque="{_escape(opaque)}"')
        if qop:
            fields.append(f"qop={qop}")
            fields.append(f"nc={nc}")
            fields.append(f'cnonce="{cnonce}"')
        return "Digest " + ", ".join(fields)


class AuthGate:
    """Refuse further credential use after a rejected or blocked login.

    A logical request may perform one challenge retry (the Digest handshake).
    HTTP 490, and a 401 that survives that single retry, set this gate so
    later calls fail locally and never touch the camera.
    """

    def __init__(self) -> None:
        self.locked = False
        self.unauthorized = False
        self.detail: str | None = None

    @property
    def blocked(self) -> bool:
        """Whether credentials must not be sent again."""
        return self.locked or self.unauthorized

    def raise_if_blocked(self) -> None:
        """Raise when a previous attempt already failed authentication."""
        if self.locked:
            raise SunapiAccountLocked(
                self.detail
                or "The camera blocked this account (HTTP 490). "
                "Sign-in attempts are stopped."
            )
        if self.unauthorized:
            raise SunapiAuthError(
                self.detail
                or "Authentication failed. Sign-in attempts are stopped."
            )

    def observe(self, status: int, code: int | None, detail: str | None) -> None:
        """Record a final HTTP status. Challenge retries must happen first."""
        effective = code if code is not None else status
        if status == 490 or effective == 490:
            self.locked = True
            self.detail = detail or "Account blocked (HTTP 490)"
            return
        if status in {401, 491} or effective in {401, 491}:
            self.unauthorized = True
            self.detail = detail or f"Authentication failed (HTTP {status})"

    def reset(self) -> None:
        """Allow requests again after the user supplies new credentials."""
        self.locked = False
        self.unauthorized = False
        self.detail = None


def _select_qop(raw: str) -> str | None:
    if not raw:
        return None
    options = {part.strip() for part in raw.split(",") if part.strip()}
    if "auth" in options:
        return "auth"
    if "auth-int" in options:
        return "auth-int"
    raise SunapiAuthError(f"Unsupported digest qop {raw}")


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')
