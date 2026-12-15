"""Proxy a recording into the browser without putting the token in the URL."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from urllib.parse import quote

from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .recordings import parse_play_identifier

_LOGGER = logging.getLogger(__name__)
_MAX_SECONDS = 15 * 60


class RecordingClipView(HomeAssistantView):
    """Stream one clip to a signed-in Home Assistant session."""

    url = "/api/hanwha_vision/clip/{entry_id}/{camera_id}/{start}/{end}"
    name = "api:hanwha_vision:clip"
    requires_auth = True

    async def get(
        self,
        request: web.Request,
        entry_id: str,
        camera_id: str,
        start: str,
        end: str,
    ) -> web.Response:
        """Return the MP4 for a media-source identifier."""
        identifier = f"{entry_id}/{camera_id}/{start}/{end}"
        parsed = parse_play_identifier(identifier)
        if parsed is None:
            return web.Response(status=404, text="Unknown recording")
        entry_id, camera_id, start, end = parsed
        if (end - start).total_seconds() > _MAX_SECONDS:
            return web.Response(status=400, text="Clip is longer than 15 minutes")
        try:
            content = await fetch_clip(request.app["hass"], entry_id, camera_id, start, end)
        except HomeAssistantError as err:
            _LOGGER.debug("Recording proxy failed: %s", type(err).__name__)
            return web.Response(status=502, text="The recorder did not return this clip")
        return web.Response(body=content, content_type="video/mp4")


async def fetch_clip(hass: HomeAssistant, entry_id: str, camera_id: str, start, end) -> bytes:
    """Download a clip from Wave, or remux a SUNAPI RTSP playback."""
    binding = _binding(hass, entry_id, camera_id)
    if binding is None:
        raise HomeAssistantError("Camera is not available")
    if (end - start).total_seconds() > _MAX_SECONDS:
        raise HomeAssistantError("Clip is longer than 15 minutes")
    client = binding.client
    wave = getattr(client, "wave", None)
    device = getattr(client, "device", None)
    if wave is not None and device is not None and hasattr(wave, "read_media"):
        try:
            return await wave.read_media(
                device.device_id,
                start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                end.strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
        except (ConnectionError, TimeoutError, OSError) as err:
            raise HomeAssistantError("Wave did not return this clip") from err
    sunapi = getattr(client, "sunapi", None) or client
    return await _remux_rtsp(_playback_rtsp(sunapi, start, end), end - start)


def _binding(hass: HomeAssistant, entry_id: str, camera_id: str):
    entry = hass.config_entries.async_get_entry(entry_id)
    runtime = getattr(entry, "runtime_data", None) if entry else None
    if runtime is None:
        return None
    for binding in runtime.cameras:
        client = binding.client
        device = getattr(client, "device", None)
        if device is not None and device.device_id == camera_id:
            return binding
        snapshot = binding.coordinator.data
        identity = getattr(snapshot, "registry_id", None) or snapshot.device.unique_id
        if identity == camera_id:
            return binding
    return None


def _playback_rtsp(client, start, end) -> str:
    """RTSP playback URL. Callers must not log it: it contains the password."""
    user = quote(getattr(client, "username", ""), safe="")
    password = quote(getattr(client, "password", ""), safe="")
    host = client.host
    start_s = start.strftime("%Y%m%dT%H%M%SZ")
    end_s = end.strftime("%Y%m%dT%H%M%SZ")
    return (
        f"rtsp://{user}:{password}@{host}:554/recording/play.smp"
        f"?start={start_s}&end={end_s}"
    )


async def _remux_rtsp(url: str, duration: timedelta) -> bytes:
    seconds = max(1, int(duration.total_seconds()))
    process = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-rw_timeout",
        "15000000",
        "-i",
        url,
        "-t",
        str(seconds),
        "-c",
        "copy",
        "-f",
        "mp4",
        "-movflags",
        "frag_keyframe+empty_moov",
        "pipe:1",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    stdout, _stderr = await process.communicate()
    if process.returncode != 0 or not stdout:
        raise HomeAssistantError("The camera playback stream could not be read")
    return stdout


async def export_clip_file(hass: HomeAssistant, entity_id: str, start, end) -> str:
    """Save a clip under the Home Assistant media directory."""
    from homeassistant.helpers import entity_registry as er

    registry = er.async_get(hass)
    entity = registry.async_get(entity_id)
    if entity is None or not entity.config_entry_id or not entity.unique_id:
        raise HomeAssistantError("Choose a Hanwha Vision camera")
    entry = hass.config_entries.async_get_entry(entity.config_entry_id)
    runtime = getattr(entry, "runtime_data", None) if entry else None
    if runtime is None or entry.domain != DOMAIN:
        raise HomeAssistantError("That camera is not from Hanwha Vision")
    camera_id = None
    for binding in runtime.cameras:
        client = binding.client
        device = getattr(client, "device", None)
        identity = device.device_id if device is not None else None
        snapshot = binding.coordinator.data
        if identity is None:
            identity = getattr(snapshot, "registry_id", None) or snapshot.device.unique_id
        if entity.unique_id.startswith(f"{identity}_"):
            camera_id = identity
            break
    if camera_id is None:
        raise HomeAssistantError("Choose a Hanwha Vision camera")
    content = await fetch_clip(hass, entry.entry_id, camera_id, start, end)
    directory = hass.config.path("media", "hanwha_vision")
    await hass.async_add_executor_job(_mkdir, directory)
    filename = f"{camera_id}-{start.strftime('%Y%m%dT%H%M%SZ')}.mp4"
    path = hass.config.path("media", "hanwha_vision", filename)
    await hass.async_add_executor_job(_write, path, content)
    return path


def _mkdir(path: str) -> None:
    import os

    os.makedirs(path, exist_ok=True)


def _write(path: str, content: bytes) -> None:
    with open(path, "wb") as handle:
        handle.write(content)
