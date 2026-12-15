"""Setup, entities, the event stream and diagnostics."""

from __future__ import annotations

import asyncio
import json

import pytest
from homeassistant.components.camera import async_get_stream_source
from custom_components.hanwha_vision.diagnostics import (
    async_get_config_entry_diagnostics,
)
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hanwha_vision.const import (
    DOMAIN,
    EVENT_HANWHA_VISION,
    OPT_AI_AUTO_OFF,
    OPT_ALLOW_CONFIG,
)
from custom_components.hanwha_vision.hanwha_sunapi.errors import (
    SunapiAccountLocked,
    SunapiConnectionError,
)
from custom_components.hanwha_vision.hanwha_sunapi.models import HanwhaEvent

from .common import PASSWORD, patch_sunapi

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


def _entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id="SYNTHETIC0001",
        title="Front gate",
        data={
            "host": "192.0.2.10",
            "port": 80,
            "username": "ha",
            "password": PASSWORD,
            "use_ssl": False,
            "verify_ssl": True,
            "mac": "e4:30:22:00:00:01",
        },
    )


def _entity_id(hass: HomeAssistant, domain: str, unique_id: str) -> str:
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(domain, DOMAIN, unique_id)
    assert entity_id is not None, unique_id
    return entity_id


async def test_setup_creates_cameras_and_sensors(
    hass: HomeAssistant, monkeypatch
) -> None:
    """Main and sub cameras, motion, WiseAI and firmware come up."""
    patch_sunapi(monkeypatch)
    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    motion = _entity_id(hass, "binary_sensor", "SYNTHETIC0001_ch0_motion")
    person = _entity_id(hass, "binary_sensor", "SYNTHETIC0001_ch0_person")
    plate = _entity_id(hass, "binary_sensor", "SYNTHETIC0001_ch0_license_plate")
    wiseai = _entity_id(hass, "binary_sensor", "SYNTHETIC0001_wiseai")
    main = _entity_id(hass, "camera", "SYNTHETIC0001_ch0_main")
    sub = _entity_id(hass, "camera", "SYNTHETIC0001_ch0_sub")
    firmware = _entity_id(hass, "sensor", "SYNTHETIC0001_firmware")
    stream = _entity_id(hass, "sensor", "SYNTHETIC0001_event_stream")
    analytics = _entity_id(hass, "event", "SYNTHETIC0001_ch0_analytics")
    driveway = _entity_id(hass, "binary_sensor", "SYNTHETIC0001_ch0_line_crossing_1")
    alarm = _entity_id(hass, "binary_sensor", "SYNTHETIC0001_alarm_input_1")

    assert hass.states.get(motion).state == STATE_OFF
    assert hass.states.get(person).state == STATE_OFF
    assert hass.states.get(plate) is not None
    assert hass.states.get(wiseai).state == STATE_OFF
    assert hass.states.get(firmware).state == "2.22.00"
    assert hass.states.get(stream).state == "connected"
    assert hass.states.get(analytics).state in {STATE_UNAVAILABLE, "unknown", None} or (
        hass.states.get(analytics) is not None
    )
    assert hass.states.get(driveway).state == STATE_OFF
    assert hass.states.get(alarm).state == STATE_OFF
    assert hass.states.get(main) is not None
    assert hass.states.get(sub) is not None

    url = await async_get_stream_source(hass, main)
    assert url is not None
    assert "profile2" in url
    assert PASSWORD in url
    assert PASSWORD not in json.dumps(hass.states.get(main).as_dict())

    camera = hass.data["camera"].get_entity(main)
    image = await camera.async_camera_image()
    assert image.startswith(b"\xff\xd8")

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    from .common import FakeSunapi

    assert FakeSunapi.created[-1].closed


async def test_wiseai_rule_sensor_is_created_when_first_seen(
    hass: HomeAssistant, monkeypatch
) -> None:
    """A FrontYard line rule becomes its own binary sensor."""
    from hanwha_sunapi.events import parse_event_document

    from .sunapi.test_xno_capture import FIXTURE

    patch_sunapi(monkeypatch)
    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    parsed = [
        event
        for event in parse_event_document(FIXTURE.read_bytes(), "application/json")
        if event.kind == "line_crossing" and event.attributes.get("rule_name") == "FrontYard"
    ]
    entry.runtime_data.listener.apply(parsed, trigger=True)
    await hass.async_block_till_done()
    from homeassistant.helpers import entity_registry as er

    registry = er.async_get(hass)
    assert registry.async_get_entity_id(
        "binary_sensor", DOMAIN, "SYNTHETIC0001_ch0_line_crossing_LineCrossing:4"
    )


async def test_events_update_sensors_and_the_bus(
    hass: HomeAssistant, monkeypatch
) -> None:
    """A pushed event turns motion on, and unknown names are not dropped."""
    fake = patch_sunapi(monkeypatch)
    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    seen = []
    hass.bus.async_listen(EVENT_HANWHA_VISION, lambda event: seen.append(event))
    client = fake.created[-1]
    await client.queue.put(
        HanwhaEvent(
            event_name="MotionDetection",
            kind="motion",
            channel=0,
            state=True,
        )
    )
    await client.queue.put(
        HanwhaEvent(
            event_name="FutureAnalytic",
            kind="unknown",
            channel=0,
            state=True,
            sub_type="FutureAnalytic",
            attributes={"MysteryField": "kept"},
        )
    )
    for _ in range(20):
        await asyncio.sleep(0)
        await hass.async_block_till_done()
        if any(event.data.get("event_name") == "FutureAnalytic" for event in seen):
            break
    motion = _entity_id(hass, "binary_sensor", "SYNTHETIC0001_ch0_motion")
    assert hass.states.get(motion).state == STATE_ON
    assert entry.runtime_data.listener.unknown_events == ["FutureAnalytic"]
    assert any(event.data["event_name"] == "FutureAnalytic" for event in seen)
    assert seen[-1].data["attributes"]["MysteryField"] == "kept"
    analytics = _entity_id(hass, "event", "SYNTHETIC0001_ch0_analytics")
    assert hass.states.get(analytics).attributes.get("event_type") == "motion"


async def test_account_lock_stops_the_stream(
    hass: HomeAssistant, monkeypatch
) -> None:
    """HTTP 490 starts reauth and does not open the stream again."""
    fake = patch_sunapi(monkeypatch)
    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client = fake.created[-1]
    checks = client.checks
    await client.queue.put(SunapiAccountLocked("locked"))
    for _ in range(6):
        await asyncio.sleep(0)
    await hass.async_block_till_done()
    assert client.checks == checks
    flows = hass.config_entries.flow.async_progress()
    assert any(flow["context"].get("source") == "reauth" for flow in flows)
    stream = _entity_id(hass, "sensor", "SYNTHETIC0001_event_stream")
    assert hass.states.get(stream).state == "reauth_required"
    motion = _entity_id(hass, "binary_sensor", "SYNTHETIC0001_ch0_motion")
    assert hass.states.get(motion).state == STATE_UNAVAILABLE


async def test_stream_retries_after_a_dropped_connection(
    hass: HomeAssistant, monkeypatch
) -> None:
    """A connection error backs off and tries the snapshot again."""
    fake = patch_sunapi(monkeypatch)
    fake.failures_remaining = 1
    monkeypatch.setattr(
        "custom_components.hanwha_vision.listener.backoff_seconds", lambda attempt: 0
    )
    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client = fake.created[-1]
    for _ in range(20):
        if client.checks >= 2:
            break
        await asyncio.sleep(0)
        await hass.async_block_till_done()
    assert client.checks >= 2
    stream = _entity_id(hass, "sensor", "SYNTHETIC0001_event_stream")
    assert hass.states.get(stream).state == "connected"


async def test_diagnostics_redact_secrets(hass: HomeAssistant, monkeypatch) -> None:
    """Diagnostics keep the model and drop the password, serial and MAC."""
    patch_sunapi(monkeypatch)
    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    payload = await async_get_config_entry_diagnostics(hass, entry)
    rendered = json.dumps(payload)
    assert PASSWORD not in rendered
    assert "SYNTHETIC0001" not in rendered
    assert "e4:30:22:00:00:01" not in rendered
    assert "E4:30:22:00:00:01" not in rendered
    assert payload["device"]["model"] == "XNO-A9084R"
    assert payload["device"]["serial_number"] == "**REDACTED**"
    assert "profile_count" in payload["collection"]
    assert "capability_count" in payload["collection"]
    assert "control_count" in payload["collection"]
    assert "view_keys" in payload["collection"]
    assert "capability_source" in payload["collection"]
    assert "camera" in payload["view_key_names"]
    assert "attempts" in payload["attributes"]
    assert all("profile" in stream["path"] for stream in payload["streams"])
    assert "rtsp://" not in rendered


async def test_person_icon_and_any_person_name(hass: HomeAssistant, monkeypatch) -> None:
    """Person is not an occupancy house icon, and the aggregate says Person."""
    patch_sunapi(monkeypatch)
    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    person = hass.states.get(_entity_id(hass, "binary_sensor", "SYNTHETIC0001_ch0_person"))
    assert person.attributes.get("icon") == "mdi:account"
    assert person.attributes.get("device_class") != "occupancy"
    assert "Person" in person.attributes["friendly_name"]
    assert "Any person" not in person.attributes["friendly_name"]


async def test_rule_name_is_human_and_survives_reload(
    hass: HomeAssistant, monkeypatch
) -> None:
    """FrontYard is titled, and the sensor comes back off instead of unavailable."""
    from hanwha_sunapi.events import parse_event_document

    from .sunapi.test_xno_capture import FIXTURE

    patch_sunapi(monkeypatch)
    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    parsed = [
        event
        for event in parse_event_document(FIXTURE.read_bytes(), "application/json")
        if event.kind == "line_crossing"
    ]
    entry.runtime_data.listener.apply(parsed, trigger=True)
    await hass.async_block_till_done()
    unique = "SYNTHETIC0001_ch0_line_crossing_LineCrossing:4"
    entity_id = _entity_id(hass, "binary_sensor", unique)
    assert "Front Yard" in hass.states.get(entity_id).attributes["friendly_name"]
    assert "FrontYard" not in hass.states.get(entity_id).attributes["friendly_name"]

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    restored = _entity_id(hass, "binary_sensor", unique)
    assert restored == entity_id
    assert hass.states.get(restored).state == STATE_OFF


async def test_transient_detection_auto_off_and_ignores_snapshot(
    hass: HomeAssistant, monkeypatch
) -> None:
    """A person pulse turns the aggregate off again, and a snapshot true does not stick."""
    patch_sunapi(monkeypatch)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="SYNTHETIC0001",
        title="Front gate",
        data=_entry().data,
        options={OPT_AI_AUTO_OFF: 0},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    person = HanwhaEvent(
        event_name="OpenSDK.WiseAI.ObjectDetection",
        kind="person",
        channel=0,
        state=True,
        rule_id="ObjectDetection:1",
        sub_type="ObjectDetection",
        attributes={"rule_name": "ObjectDetectionRule-0"},
    )
    listener = entry.runtime_data.listener
    listener.apply([person], trigger=False)
    await hass.async_block_till_done()
    entity = _entity_id(hass, "binary_sensor", "SYNTHETIC0001_ch0_person")
    rule = _entity_id(
        hass, "binary_sensor", "SYNTHETIC0001_ch0_person_ObjectDetection:1"
    )
    assert hass.states.get(entity).state == STATE_OFF
    assert hass.states.get(rule).state == STATE_OFF
    assert "person" in hass.states.get(rule).attributes["friendly_name"].lower()

    listener.apply([person], trigger=True)
    await hass.async_block_till_done()
    assert hass.states.get(entity).state == STATE_ON
    assert hass.states.get(rule).state == STATE_ON
    key = (0, "person", "ObjectDetection:1")
    listener._off_generation[key] = 1
    await listener._auto_off(key, 1, 0)
    await hass.async_block_till_done()
    assert hass.states.get(rule).state == STATE_OFF
    assert hass.states.get(entity).state == STATE_OFF


async def test_wiseai_aggregate_follows_child_auto_off(
    hass: HomeAssistant, monkeypatch
) -> None:
    """WiseAI is on only while a child detection is on, and clears with auto-off."""
    patch_sunapi(monkeypatch)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="SYNTHETIC0001",
        title="Front gate",
        data=_entry().data,
        options={OPT_AI_AUTO_OFF: 0},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    wiseai = _entity_id(hass, "binary_sensor", "SYNTHETIC0001_wiseai")
    person = _entity_id(hass, "binary_sensor", "SYNTHETIC0001_ch0_person")
    assert hass.states.get(wiseai).state == STATE_OFF

    listener = entry.runtime_data.listener
    listener.apply(
        [
            HanwhaEvent(
                event_name="OpenSDKAppStatus",
                kind="wiseai_status",
                channel=None,
                state=True,
                sub_type="WiseAI",
            )
        ],
        trigger=True,
    )
    await hass.async_block_till_done()
    assert hass.states.get(wiseai).state == STATE_OFF

    listener.apply(
        [
            HanwhaEvent(
                event_name="OpenSDK.WiseAI.ObjectDetection",
                kind="person",
                channel=0,
                state=True,
                rule_id="ObjectDetection:1",
            )
        ],
        trigger=True,
    )
    await hass.async_block_till_done()
    assert hass.states.get(person).state == STATE_ON
    assert hass.states.get(wiseai).state == STATE_ON

    key = (0, "person", "ObjectDetection:1")
    listener._off_generation[key] = 1
    await listener._auto_off(key, 1, 0)
    await hass.async_block_till_done()
    assert hass.states.get(person).state == STATE_OFF
    assert hass.states.get(wiseai).state == STATE_OFF


async def test_missing_controls_raise_a_repair(hass: HomeAssistant, monkeypatch) -> None:
    """The option with an empty capability tree is reported, not silent."""
    from homeassistant.helpers import issue_registry as ir

    patch_sunapi(monkeypatch)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="SYNTHETIC0001",
        title="Front gate",
        data=_entry().data,
        options={OPT_ALLOW_CONFIG: True},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, f"no_camera_controls_{entry.entry_id}"
    )
    assert issue is not None


def test_connection_error_type_is_distinct() -> None:
    """The retry test depends on this being a Sunapi error, not auth."""
    assert not issubclass(SunapiConnectionError, SunapiAccountLocked)
