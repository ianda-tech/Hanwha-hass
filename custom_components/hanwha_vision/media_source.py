"""Media panel source: server, camera, date, then a playable clip."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.components.media_player import MediaClass, MediaType
from homeassistant.components.media_source.error import Unresolvable
from homeassistant.components.media_source.models import (
    BrowseMediaSource,
    MediaSource,
    MediaSourceItem,
    PlayMedia,
)
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .recordings import (
    CameraRef,
    LibraryRoot,
    RecordingClip,
    clip_api_path,
    clips_from_sunapi_timeline,
    clips_from_wave_events,
    clips_from_wave_footage,
    clips_on,
    dates_for,
    parse_play_identifier,
)

_WINDOW = timedelta(days=7)
_CACHE = "recording_clips"


async def async_get_media_source(hass: HomeAssistant) -> HanwhaMediaSource:
    """Return the Hanwha Vision media source."""
    return HanwhaMediaSource(hass)


class HanwhaMediaSource(MediaSource):
    """Recordings from Wave servers and SUNAPI cameras."""

    name = "Hanwha Vision"

    def __init__(self, hass: HomeAssistant) -> None:
        super().__init__(DOMAIN)
        self.hass = hass

    async def async_resolve_media(self, item: MediaSourceItem) -> PlayMedia:
        """Point the browser at the authenticated clip proxy."""
        parsed = parse_play_identifier(item.identifier or "")
        if parsed is None:
            raise Unresolvable("This recording could not be opened.")
        entry_id, camera_id, start, end = parsed
        if _find_camera(self.hass, entry_id, camera_id) is None:
            raise Unresolvable("That camera is not available.")
        return PlayMedia(
            clip_api_path(entry_id, camera_id, start, end),
            "video/mp4",
        )

    async def async_browse_media(self, item: MediaSourceItem) -> BrowseMediaSource:
        """Browse servers, cameras, dates, and clips."""
        identifier = item.identifier or ""
        parts = [part for part in identifier.split("/") if part]
        roots = _roots(self.hass)
        if not parts:
            return _folder(
                "",
                "Hanwha Vision",
                [
                    _child(root.entry_id, root.title, MediaClass.DIRECTORY, False)
                    for root in roots
                ],
            )
        if len(parts) >= 4:
            raise Unresolvable("Open a camera or a date to see recordings.")
        root = next((item for item in roots if item.entry_id == parts[0]), None)
        if root is None:
            raise Unresolvable("That recorder is not available.")
        if len(parts) == 1:
            if root.single_camera:
                return await self._dates(root, root.cameras[0], parts[0])
            return _folder(
                root.entry_id,
                root.title,
                [
                    _child(
                        f"{root.entry_id}/{camera.camera_id}",
                        camera.name,
                        MediaClass.DIRECTORY,
                        False,
                    )
                    for camera in root.cameras
                ],
            )
        camera = next((item for item in root.cameras if item.camera_id == parts[1]), None)
        if camera is None:
            raise Unresolvable("That camera is not available.")
        if len(parts) == 2:
            return await self._dates(root, camera, f"{root.entry_id}/{camera.camera_id}")
        day = parts[2]
        clips = clips_on(await self._clips(camera), day)
        return _folder(
            "/".join(parts),
            day,
            [
                _child(
                    f"{root.entry_id}/{camera.camera_id}/{_stamp(clip.start)}/{_stamp(clip.end)}",
                    clip.label(),
                    MediaClass.VIDEO,
                    True,
                )
                for clip in clips
            ],
            children_class=MediaClass.VIDEO,
        )

    async def _dates(self, root: LibraryRoot, camera: CameraRef, identifier: str):
        clips = await self._clips(camera)
        return _folder(
            identifier,
            camera.name if not root.single_camera else root.title,
            [
                _child(
                    f"{root.entry_id}/{camera.camera_id}/{day}",
                    day,
                    MediaClass.DIRECTORY,
                    False,
                )
                for day in dates_for(clips)
            ],
        )

    async def _clips(self, camera: CameraRef) -> list[RecordingClip]:
        cache = self.hass.data.setdefault(DOMAIN, {}).setdefault(_CACHE, {})
        key = (camera.entry_id, camera.camera_id)
        cached = cache.get(key)
        now = dt_util.utcnow()
        if cached and (now - cached[0]).total_seconds() < 60:
            return cached[1]
        end = now
        start = end - _WINDOW
        found = await _load_clips(self.hass, camera, start, end)
        cache[key] = (now, found)
        return found


def _roots(hass: HomeAssistant) -> list[LibraryRoot]:
    """One root per loaded config entry. Wave cameras are not listed twice."""
    from .const import CONNECTION_WAVE

    roots: list[LibraryRoot] = []
    for entry in hass.config_entries.async_entries(DOMAIN):
        runtime = getattr(entry, "runtime_data", None)
        if runtime is None:
            continue
        cameras: list[CameraRef] = []
        for binding in runtime.cameras:
            camera_id, name = _camera_identity(entry, binding)
            cameras.append(CameraRef(entry.entry_id, camera_id, name))
        if not cameras:
            continue
        grouped = entry.data.get("connection") == CONNECTION_WAVE
        roots.append(
            LibraryRoot(entry.entry_id, entry.title, tuple(cameras), group_cameras=grouped)
        )
    return roots


def _camera_identity(entry, binding) -> tuple[str, str]:
    client = binding.client
    device = getattr(client, "device", None)
    if device is not None and getattr(device, "device_id", None):
        return device.device_id, device.name or device.device_id
    snapshot = binding.coordinator.data
    camera_id = (
        getattr(snapshot, "registry_id", None)
        or snapshot.device.unique_id
        or entry.entry_id
    )
    name = snapshot.device.device_name or entry.title
    return camera_id, name


def _find_camera(hass: HomeAssistant, entry_id: str, camera_id: str):
    for root in _roots(hass):
        if root.entry_id != entry_id:
            continue
        for camera in root.cameras:
            if camera.camera_id == camera_id:
                return camera
    return None


async def _load_clips(hass, camera: CameraRef, start, end) -> list[RecordingClip]:
    entry = hass.config_entries.async_get_entry(camera.entry_id)
    runtime = getattr(entry, "runtime_data", None) if entry else None
    if runtime is None:
        return []
    binding = next(
        (
            item
            for item in runtime.cameras
            if _camera_identity(entry, item)[0] == camera.camera_id
        ),
        None,
    )
    if binding is None:
        return []
    client = binding.client
    wave = getattr(client, "wave", None)
    device = getattr(client, "device", None)
    clips: list[RecordingClip] = []
    if wave is not None and device is not None and hasattr(wave, "footage"):
        footage = await wave.footage(
            device.device_id,
            int(start.timestamp() * 1000),
            int(end.timestamp() * 1000),
        )
        clips.extend(clips_from_wave_footage(footage))
        if hasattr(wave, "bookmarks"):
            bookmarks = await wave.bookmarks(device.device_id)
            rows = bookmarks if isinstance(bookmarks, list) else []
            if isinstance(bookmarks, dict):
                rows = bookmarks.get("items") or bookmarks.get("reply") or []
            clips.extend(clips_from_wave_events(rows if isinstance(rows, list) else []))
        return [clip for clip in clips if start <= clip.start <= end]
    sunapi = getattr(client, "sunapi", None) or client
    if hasattr(sunapi, "search_timeline"):
        try:
            result = await sunapi.search_timeline(
                0,
                start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                end.strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
        except Exception:
            return []
        clips.extend(clips_from_sunapi_timeline(getattr(result, "flat", {}) or {}))
    return [clip for clip in clips if start <= clip.start <= end]


def _folder(identifier, title, children, children_class=MediaClass.DIRECTORY):
    base = BrowseMediaSource(
        domain=DOMAIN,
        identifier=identifier or None,
        media_class=MediaClass.DIRECTORY,
        media_content_type=MediaType.PLAYLIST,
        title=title,
        can_play=False,
        can_expand=True,
        children_media_class=children_class,
    )
    base.children = children
    return base


def _child(identifier: str, title: str, media_class: MediaClass, can_play: bool):
    return BrowseMediaSource(
        domain=DOMAIN,
        identifier=identifier,
        media_class=media_class,
        media_content_type=MediaType.VIDEO if can_play else MediaType.PLAYLIST,
        title=title,
        can_play=can_play,
        can_expand=not can_play,
    )


def _stamp(value) -> str:
    from .recordings import _stamp as stamp

    return stamp(value)
