"""Errors raised by the SUNAPI client.

HTTP 490 (AccountBlocked) is terminal: callers must stop sending credentials
and surface a reauthentication instead of trying again.
"""

from __future__ import annotations


class SunapiError(Exception):
    """Base error for SUNAPI calls."""


class SunapiConnectionError(SunapiError):
    """The camera could not be reached."""


class SunapiAuthError(SunapiError):
    """Credentials were rejected (HTTP 401 or 491).

    After this is raised the client refuses further requests until
    ``reset_auth_state`` is called, so a caller cannot hammer the login.
    """


class SunapiAccountLocked(SunapiAuthError):
    """The camera blocked the account (HTTP 490).

    Further requests are refused locally. Retrying will not reach the camera.
    """

    retry_after = 900


class SunapiPermissionError(SunapiError):
    """The account authenticated but is not allowed to perform the call."""


class SunapiUnsupportedError(SunapiError):
    """The camera does not implement this CGI or parameter."""


class SunapiResponseError(SunapiError):
    """The camera returned a response we could not treat as success."""


class SunapiReadOnlyError(SunapiError):
    """A write or control action was refused.

    This build only issues view, check, monitor and monitordiff.
    """
