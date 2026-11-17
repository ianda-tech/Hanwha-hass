"""Mappings checked against the 9 Nov 2026 XNO-A9084R walk."""

from __future__ import annotations

import json
from pathlib import Path

from hanwha_sunapi.events import parse_event_document

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "xno_a9084r_walk.json"


def test_walk_capture_maps_wiseai_event_names() -> None:
    """OpenSDK.WiseAI.<AppEvent> follows AppEvent, not the app prefix."""
    events = parse_event_document(FIXTURE.read_bytes(), "application/json")
    by_key = {(event.kind, event.rule_id, event.sub_type): event for event in events}

    line = by_key[("line_crossing", "LineCrossing:4", "LineCrossing")]
    assert line.state is True
    assert line.attributes["rule_name"] == "FrontYard"
    assert line.event_name == "OpenSDK.WiseAI.LineCrossing"

    intrusion = by_key[("intrusion", "IvaArea:1", "IvaArea")]
    assert intrusion.state is True
    assert intrusion.attributes["rule_name"] == "name1"
    assert ("loitering", "1", "IvaArea") not in by_key

    motion = by_key[("motion", "MotionDetectionArea:1", "MotionDetectionArea")]
    assert motion.state is True
    assert motion.attributes["rule_name"] == "Motion"

    assert by_key[("vehicle", "ObjectDetection:1", "ObjectDetection")].state is True
    assert by_key[("vehicle_car", "ObjectDetection:1", "ObjectDetection")].state is True
    assert ("person", "ObjectDetection:1", "ObjectDetection") not in by_key

    counted = by_key[("person", "ObjectCounting:2", "ObjectCounting")]
    assert counted.state is False
    assert counted.attributes["rule_name"] == "South"
    assert counted.attributes["ObjectType"] == "Person"

    tail = by_key[("tailgating", "TailgatingDetection:1", "TailgatingDetection")]
    assert tail.state is False
    assert tail.attributes["rule_name"] == "name1"
    assert ("tailgating", "TailgatingDetection:1", "SocialDistancingViolation") not in by_key

    social = by_key[
        ("social_distancing", "SocialDistancingViolation:1", "SocialDistancingViolation")
    ]
    assert social.state is False
    assert by_key[("mask", "MaskDetection:1", "MaskDetection")].state is False
    assert by_key[("alarm_input", "1", None)].state is False
    native_motion = by_key[("motion", "1", None)]
    assert native_motion.event_name == "MotionDetection"
    assert native_motion.state is True

    assert not any(event.kind == "unknown" for event in events)


def test_iva_area_action_loitering_is_not_intrusion() -> None:
    """An IvaArea payload whose Action is Loitering is the loitering sensor."""
    body = json.dumps(
        {
            "EventStatus": [
                {
                    "EventName": "OpenSDK.OtherApp.IvaArea",
                    "Source": {
                        "Channel": 0,
                        "AppEvent": "IvaArea",
                        "AppID": "OtherApp",
                        "RuleIndex": 3,
                        "RuleName": "Lobby",
                    },
                    "Data": {"State": True, "Action": "Loitering"},
                }
            ]
        }
    ).encode()
    events = parse_event_document(body, "application/json")
    assert [(event.kind, event.rule_id) for event in events] == [("loitering", "IvaArea:3")]
    assert events[0].attributes["rule_name"] == "Lobby"
    assert events[0].attributes["AppID"] == "OtherApp"


def test_object_detection_person_class_turns_person_on() -> None:
    """ClassTypes Person on any WiseAI object event is the person sensor."""
    body = json.dumps(
        {
            "EventStatus": [
                {
                    "EventName": "OpenSDK.WiseAI.ObjectDetection",
                    "Source": {
                        "Channel": 0,
                        "AppEvent": "ObjectDetection",
                        "AppID": "WiseAI",
                        "RuleIndex": 1,
                        "RuleName": "ObjectDetectionRule-0",
                    },
                    "Data": {"State": True, "ClassTypes": "Person"},
                }
            ]
        }
    ).encode()
    events = parse_event_document(body, "application/json")
    person = next(event for event in events if event.kind == "person")
    assert person.state is True
    assert person.rule_id == "ObjectDetection:1"
    assert person.attributes["rule_name"] == "ObjectDetectionRule-0"


def test_object_counting_ignores_a_stuck_true_when_count_is_zero() -> None:
    """Count is the occupancy. A leftover State true with Count 0 is clear."""
    body = json.dumps(
        {
            "EventStatus": [
                {
                    "EventName": "OpenSDK.WiseAI.ObjectCounting",
                    "Source": {
                        "Channel": 0,
                        "AppEvent": "ObjectCounting",
                        "RuleIndex": 2,
                        "RuleName": "South",
                    },
                    "Data": {"State": True, "Count": 0, "ObjectType": "Person"},
                }
            ]
        }
    ).encode()
    events = parse_event_document(body, "application/json")
    person = next(event for event in events if event.kind == "person")
    assert person.state is False


def test_object_counting_with_people_present_turns_person_on() -> None:
    """A non-zero person count is occupancy, a zero count is clear."""
    body = json.dumps(
        {
            "EventStatus": [
                {
                    "EventName": "OpenSDK.WiseAI.ObjectCounting",
                    "Source": {
                        "Channel": 0,
                        "AppEvent": "ObjectCounting",
                        "AppID": "WiseAI",
                        "RuleIndex": 2,
                        "RuleName": "South",
                    },
                    "Data": {"Count": 2, "ObjectType": "Person"},
                }
            ]
        }
    ).encode()
    events = parse_event_document(body, "application/json")
    person = next(event for event in events if event.kind == "person")
    assert person.state is True
    assert person.rule_id == "ObjectCounting:2"
