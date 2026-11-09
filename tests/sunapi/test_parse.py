"""Parser tests against synthetic SUNAPI fixtures.

The fixtures follow the field names in Hanwha's public SUNAPI documents.
They are not a capture from an XNO-A9084R.
"""

from __future__ import annotations

import json
from pathlib import Path

from hanwha_sunapi.events import dedupe_events, parse_event_document
from hanwha_sunapi.models import HanwhaEvent, select_main_and_sub
from hanwha_sunapi.parse import (
    alarms_from_flat,
    attribute_flags_from_xml,
    device_info_from_flat,
    error_from_payload,
    flatten,
    object_types_from_flat,
    parse_body,
    parse_key_value,
    policies_from_flat,
    profiles_from_flat,
    rules_from_flat,
    stream_uri_from_flat,
    wiseai_from_flat,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _json(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def test_deviceinfo_json_and_text_match() -> None:
    """JSON and key=value deviceinfo expose the same identity fields."""
    from_json = device_info_from_flat(flatten(_json("deviceinfo.json")))
    text = (FIXTURES / "deviceinfo.txt").read_text()
    from_text = device_info_from_flat(parse_key_value(text))
    assert from_json.model == "XNO-A9084R"
    assert from_json.serial_number == "SYNTHETIC0001"
    assert from_json.firmware_version == "2.22.00"
    assert from_json.device_type == "NWC"
    assert from_json.cgi_version == "2.6.8"
    assert from_json.mac_address == "E4:30:22:00:00:01"
    assert from_json.unique_id == "SYNTHETIC0001"
    assert from_json.is_nvr is False
    assert from_text == from_json
    assert "SYNTHETIC0001" not in repr(from_json)


def test_profiles_select_main_and_sub() -> None:
    """Main is the highest resolution and sub follows the live policy."""
    profiles = profiles_from_flat(flatten(_json("videoprofile.json")))
    policies = policies_from_flat(flatten(_json("videoprofilepolicy.json")))
    assert [(profile.profile_id, profile.resolution) for profile in profiles] == [
        (1, "1920x1080"),
        (2, "3840x2160"),
        (3, "640x360"),
    ]
    assert select_main_and_sub(profiles, policies) == [
        (0, "main", 2),
        (0, "sub", 3),
    ]
    payload = _json("streamuri.json")
    assert stream_uri_from_flat(flatten(payload), "") == (
        "rtsp://192.0.2.10:554/profile2/media.smp"
    )


def test_rules_alarms_wiseai_and_attributes() -> None:
    """Optional reads that name rules and alarm indexes."""
    rules = rules_from_flat(flatten(_json("eventsources_videoanalysis.json")))
    assert [(rule.kind, rule.rule_id, rule.name) for rule in rules] == [
        ("line_crossing", "1", "Driveway"),
        ("intrusion", "1", "Front garden"),
    ]
    inputs, outputs = alarms_from_flat(
        parse_key_value((FIXTURES / "alarminput.txt").read_text())
    )
    more_inputs, more_outputs = alarms_from_flat(
        parse_key_value((FIXTURES / "alarmoutput.txt").read_text())
    )
    assert inputs == [1]
    assert more_outputs == [1]
    assert outputs == []
    assert more_inputs == []
    wiseai = wiseai_from_flat(flatten(_json("opensdk_apps.json")))
    assert wiseai == {"status": "Running", "version": "1.42.00"}
    types = object_types_from_flat(flatten(_json("eventsources_objectdetection.json")))
    assert types == ["Person", "Vehicle", "Face", "LicensePlate"]
    flags = attribute_flags_from_xml((FIXTURES / "attributes.xml").read_text())
    assert flags["OpenSDK"] == "True"
    assert flags["MaxAlarmInput"] == "1"


def test_schema_events_fan_out_and_redact_plates() -> None:
    """SchemaBased JSON becomes one signal per class, without plate text."""
    body = (FIXTURES / "eventstatus_check.json").read_bytes()
    events = parse_event_document(body, "application/json")
    kinds = [(event.kind, event.state, event.sub_type) for event in events]
    assert ("motion", False, None) in kinds
    assert ("face", True, "face") in kinds
    assert ("vehicle", True, "vehicle") in kinds
    assert ("vehicle_bicycle", True, "vehicle_bicycle") in kinds
    assert ("vehicle_truck", True, "vehicle_truck") in kinds
    assert ("line_crossing", True, "LineCrossing") in kinds
    assert ("audio_scream", False, "Scream") in kinds
    unknown = [event for event in events if event.kind == "unknown"]
    assert len(unknown) == 1
    assert unknown[0].sub_type == "FutureAnalytic"
    assert unknown[0].attributes["MysteryField"] == "kept"
    rendered = json.dumps([event.attributes for event in events])
    assert "ABC123" not in rendered
    assert any(event.attributes.get("sensitive_redacted") for event in events)


def test_text_events_and_dedupe() -> None:
    """Key=value parts keep rule ids and drop a repeated motion state."""
    body = (FIXTURES / "event_text.txt").read_bytes()
    events = parse_event_document(body, "text/plain")
    by_kind = {event.kind: event for event in events}
    assert by_kind["motion"].state is True
    assert by_kind["motion"].rule_id == "1"
    assert by_kind["line_crossing"].rule_id == "2"
    assert by_kind["person"].state is True
    assert by_kind["alarm_input"].rule_id == "1"
    assert by_kind["sd_fail"].state is False
    assert by_kind["config_change"].state is False
    repeated = [
        events[0],
        HanwhaEvent(
            event_name="MotionDetection",
            kind="motion",
            channel=0,
            state=True,
            rule_id="1",
        ),
        HanwhaEvent(
            event_name="VideoAnalytics.Passing",
            kind="line_crossing",
            channel=0,
            state=True,
            occurred_at=events[0].occurred_at,
        ),
        HanwhaEvent(
            event_name="VideoAnalytics.Passing",
            kind="line_crossing",
            channel=0,
            state=True,
            occurred_at=None,
        ),
    ]
    # The first motion is new. The second motion (same state) is dropped.
    # Line crossings with different timestamps are both kept.
    kept = dedupe_events(repeated)
    assert [event.kind for event in kept] == ["motion", "line_crossing", "line_crossing"]


def test_error_bodies() -> None:
    """Both JSON and NG text expose account lockout as code 490."""
    payload = _json("error_490.json")
    code, detail = error_from_payload(490, "", payload)
    assert code == 490
    assert detail == "AccountBlocked"
    text = (FIXTURES / "error_ng.txt").read_text()
    _payload, parsed, _flat = parse_body(text.encode(), "text/plain")
    code, detail = error_from_payload(200, parsed, _payload)
    assert code == 490
    assert "AccountBlocked" in (detail or "")
