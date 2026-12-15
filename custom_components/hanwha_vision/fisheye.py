"""Fisheye models and the dewarp card resource."""

from __future__ import annotations

import logging
import re
from pathlib import Path

_LOGGER = logging.getLogger(__name__)
_FISHEYE = re.compile(r"^(XNF|PNF|QNF|SNF|TNF)-", re.IGNORECASE)
_MOUNT_LEAF = {"mountposition", "cameraposition", "installposition", "viewmode"}
_CARD_URL = "/hanwha_vision/hanwha-dewarp-card.js"


def is_fisheye_model(model: str | None) -> bool:
    """True for Hanwha fisheye families such as XNF and PNF."""
    return bool(model and _FISHEYE.match(model.strip()))


def mount_from_views(views: dict | None) -> str | None:
    """Ceiling, wall, or ground when the camera reports a mount."""
    if not views:
        return None
    for flat in views.values():
        if not isinstance(flat, dict):
            continue
        for key, value in flat.items():
            if key.rsplit(".", 1)[-1].lower() not in _MOUNT_LEAF:
                continue
            text = str(value).lower()
            if "ceil" in text:
                return "ceiling"
            if "wall" in text:
                return "wall"
            if any(word in text for word in ("ground", "desk", "floor", "table")):
                return "ground"
    return None


def fisheye_attributes(model: str | None, views: dict | None) -> dict[str, object]:
    """Attributes the dewarp card reads. Empty for every other model."""
    if not is_fisheye_model(model):
        return {}
    return {"fisheye": True, "mount": mount_from_views(views) or "ceiling"}


async def async_register_dewarp_card(hass) -> None:
    """Serve the card and add it to Lovelace resources when storage mode is in use."""
    from homeassistant.components.http import StaticPathConfig

    script = Path(__file__).parent / "frontend" / "hanwha-dewarp-card.js"
    if not script.is_file():
        return
    try:
        await hass.http.async_register_static_paths(
            [StaticPathConfig(_CARD_URL, str(script), False)]
        )
    except RuntimeError:
        return
    lovelace = hass.data.get("lovelace")
    if not isinstance(lovelace, dict):
        return
    resources = lovelace.get("resources")
    if resources is None or not hasattr(resources, "async_create_item"):
        return
    try:
        if not getattr(resources, "loaded", True):
            await resources.async_load()
        items = resources.async_items() or []
    except Exception:
        _LOGGER.debug("Lovelace resources were not ready for the dewarp card")
        return
    if any(str(item.get("url", "")).startswith(_CARD_URL) for item in items):
        return
    try:
        await resources.async_create_item({"res_type": "module", "url": _CARD_URL})
    except Exception:
        _LOGGER.debug("Could not register the dewarp card", exc_info=True)
