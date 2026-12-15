"""Titles for cameras and Wave servers found on the network."""

from __future__ import annotations

import re

import aiohttp
from aiohttp import ClientTimeout

from .wave_names import usable_model

_MODEL = re.compile(r"(?:^|\n)\s*Model\s*=\s*(\S+)", re.IGNORECASE)


def discovery_title(
    *,
    kind: str,
    ip: str,
    model: str | None = None,
    hostname: str | None = None,
) -> str:
    """Card title for a discovered device.

    A camera with a model is ``Hanwha Vision PNM-9085RQZ (192.168.1.50)``.
    A Wave server is ``Wave server (192.168.1.10)``. Without a model, the
    hostname is used, then the Hanwha vendor name.
    """
    if kind == "wave":
        return f"Wave server ({ip})"
    product = usable_model(model)
    if product:
        return f"Hanwha Vision {product} ({ip})"
    label = _hostname_label(hostname, ip)
    if label:
        return f"{label} ({ip})"
    return f"Hanwha Vision ({ip})"


def _hostname_label(hostname: str | None, ip: str) -> str | None:
    if not hostname:
        return None
    label = hostname.strip().rstrip(".").split(".")[0]
    if not label or label == ip:
        return None
    return label


async def read_model_without_auth(host: str, port: int, use_ssl: bool) -> str | None:
    """Ask the camera for its model before a password is available.

    Many cameras refuse this until Digest authentication. A refusal is not a
    failure: the card falls back to the hostname or the vendor name, and the
    real model is filled in after sign-in.
    """
    scheme = "https" if use_ssl else "http"
    url = (
        f"{scheme}://{host}:{port}/stw-cgi/system.cgi"
        "?msubmenu=deviceinfo&action=view"
    )
    timeout = ClientTimeout(total=3)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, ssl=False if use_ssl else None) as response:
                if response.status != 200:
                    return None
                body = await response.text(errors="replace")
    except (aiohttp.ClientError, TimeoutError, OSError):
        return None
    match = _MODEL.search(body.replace("\r", ""))
    if match is None:
        return None
    return usable_model(match.group(1))
