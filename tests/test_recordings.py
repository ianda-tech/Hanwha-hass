"""Media browser hierarchy and recording parsers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from homeassistant.components.media_source.models import MediaSourceItem
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hanwha_vision.const import CONF_CONNECTION, CONNECTION_WAVE, DOMAIN
from custom_components.hanwha_vision.media_source import HanwhaMediaSource
from custom_components.hanwha_vision.recordings import (
    clips_from_sunapi_timeline,
    clips_from_wave_events,
    clips_from_wave_footage,
    dates_for,
    parse_play_identifier,
    play_identifier,
)

from .test_config_flow import _user_input

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


def test_wave_footage_and_events_become_labelled_clips() -> None:
    """Footage periods and analytics events keep their times and kinds."""
    start = datetime(2026, 12, 15, 3, 2, tzinfo=timezone.utc)
    footage = clips_from_wave_footage(
        [{"startTimeMs": int(start.timestamp() * 1000), "durationMs": 20000}]
    )
    assert footage[0].kind == "recording"
    assert footage[0].duration_seconds == 20
    assert "03:02" in footage[0].label()
    assert "20s" in footage[0].label()
    events = clips_from_wave_events(
        [
            {
                "eventType": "analyticsSdkEvent",
                "eventParams": {"objectType": "Person", "ruleName": "FrontYard"},
                "eventTimestampUsec": int(start.timestamp() * 1_000_000),
            }
        ]
    )
    assert events[0].kind == "person"
    assert "Front Yard" in events[0].label()
    timeline = clips_from_sunapi_timeline(
        {
            "Channel.0.Result.0.StartTime": "2026-12-15T03:02:00Z",
            "Channel.0.Result.0.EndTime": "2026-12-15T03:02:30Z",
            "Channel.0.Result.0.Type": "Motion",
        }
    )
    assert timeline[0].kind == "motion"
    assert timeline[0].duration_seconds == 30
    assert dates_for(footage) == ["2026-12-15"]
    identifier = play_identifier("entry", "cam-1", start, start + timedelta(seconds=20))
    assert parse_play_identifier(identifier)[1] == "cam-1"


async def test_media_source_browses_server_camera_date_and_resolves(
    hass: HomeAssistant, monkeypatch
) -> None:
    """The panel is server, camera, date, then a playable clip on the local proxy."""
    moment = datetime.now(timezone.utc) - timedelta(hours=2)

    class _Wave:
        async def footage(self, device_id, start_ms, end_ms):
            return [{"startTimeMs": int(moment.timestamp() * 1000), "durationMs": 12000}]

        async def bookmarks(self, device_id):
            return []

    device = SimpleNamespace(device_id="cam-gate", name="1. Front Gate")
    binding = SimpleNamespace(
        client=SimpleNamespace(wave=_Wave(), device=device),
        coordinator=SimpleNamespace(data=SimpleNamespace()),
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="DARSO-KSDE-WAVE",
        data={**_user_input(port=7001), CONF_CONNECTION: CONNECTION_WAVE},
        entry_id="entry-wave",
    )
    entry.runtime_data = SimpleNamespace(cameras=[binding])
    entry.add_to_hass(hass)

    source = HanwhaMediaSource(hass)
    root = await source.async_browse_media(MediaSourceItem(hass, DOMAIN, "", None))
    assert [child.title for child in root.children] == ["DARSO-KSDE-WAVE"]
    cameras = await source.async_browse_media(
        MediaSourceItem(hass, DOMAIN, "entry-wave", None)
    )
    assert [child.title for child in cameras.children] == ["1. Front Gate"]
    dates = await source.async_browse_media(
        MediaSourceItem(hass, DOMAIN, "entry-wave/cam-gate", None)
    )
    assert [child.title for child in dates.children] == ["2026-12-15"]
    clips = await source.async_browse_media(
        MediaSourceItem(hass, DOMAIN, "entry-wave/cam-gate/2026-12-15", None)
    )
    assert len(clips.children) == 1
    assert "12s" in clips.children[0].title
    assert clips.children[0].can_play is True
    resolved = await source.async_resolve_media(
        MediaSourceItem(hass, DOMAIN, clips.children[0].identifier, None)
    )
    assert resolved.mime_type == "video/mp4"
    assert resolved.url.startswith("/api/hanwha_vision/clip/entry-wave/cam-gate/")
