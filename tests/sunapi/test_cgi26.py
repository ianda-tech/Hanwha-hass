"""CGI 2.6.8 response shapes from the XNO-A9084R."""

from __future__ import annotations

import json
from pathlib import Path

from custom_components.hanwha_vision.controls import lookup_value, prepare_controls
from custom_components.hanwha_vision.hanwha_sunapi.capabilities import parse_capabilities
from custom_components.hanwha_vision.hanwha_sunapi.models import DeviceInfo, DeviceSnapshot, StreamEndpoint
from custom_components.hanwha_vision.hanwha_sunapi.parse import (
    attribute_flags_from_xml,
    flatten,
    normalize_flat,
    profiles_from_flat,
)
from custom_components.hanwha_vision.names import human_rule_name

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_cgi26_attributes_use_submenu_names_and_entry_values() -> None:
    """Real attributes.cgi names submenus and enum entries with attributes."""
    text = (FIXTURES / "attributes_cgi26.xml").read_text()
    caps = parse_capabilities(text)
    assert caps["camera:DayNightMode"].options == ("Auto", "Color", "BW")
    assert caps["camera:ExposureMode"].options == ("Auto", "Manual")
    assert caps["camera:Brightness"].minimum == 1
    assert caps["camera:Brightness"].maximum == 100
    assert caps["camera:Sharpness"].maximum == 32
    assert caps["videoprofile:Resolution"].options == ("3840x2160", "1920x1080")
    assert caps["videoprofile:FrameRate"].maximum == 30
    assert attribute_flags_from_xml(text)["OpenSDK"] == "True"


def test_cgi26_videoprofile_json_becomes_profiles() -> None:
    """A VideoProfiles list is the same data as Channel.0.Profile.N text."""
    flat = normalize_flat(
        flatten(json.loads((FIXTURES / "videoprofile_cgi26.json").read_text()))
    )
    profiles = profiles_from_flat(flat)
    by_id = {profile.profile_id: profile for profile in profiles}
    assert by_id[1].encoding == "H265"
    assert by_id[1].resolution == "3840x2160"
    assert by_id[1].frame_rate == "20"
    assert by_id[2].resolution == "640x360"
    assert lookup_value(flat, 0, "H265.GOVLength", 1) == "40"
    assert lookup_value(flat, 0, "Bitrate", 2) == "512"


def test_cgi26_camera_json_and_attributes_build_controls() -> None:
    """Exposure, day/night and a profile control appear together."""
    attributes = (FIXTURES / "attributes_cgi26.xml").read_text()
    camera = normalize_flat(flatten(
        {
            "Camera": [
                {
                    "Channel": 0,
                    "DayNightMode": "Auto",
                    "ExposureMode": "Auto",
                    "Brightness": 50,
                    "Sharpness": 12,
                }
            ]
        }
    ))
    profiles = normalize_flat(
        flatten(json.loads((FIXTURES / "videoprofile_cgi26.json").read_text()))
    )
    snapshot = DeviceSnapshot(
        device=DeviceInfo(model="XNO-A9084R"),
        capabilities=parse_capabilities(attributes),
        views={"camera": camera, "videoprofile": profiles},
        streams=[
            StreamEndpoint(channel=0, role="main", profile_id=1, uri="rtsp://example/1")
        ],
    )
    prepared = {control.control_id: control for control in prepare_controls(snapshot)}
    assert prepared["day_night"].current == "Auto"
    assert prepared["exposure_mode"].options == ("Auto", "Manual")
    assert prepared["brightness"].maximum == 100
    assert prepared["sharpness"].current == "12"
    assert prepared["profile_resolution"].current == "3840x2160"
    assert prepared["profile_frame_rate"].current == "20"


def test_rule_names_are_human_and_do_not_repeat_the_kind() -> None:
    """Placeholders and camel case from the driveway camera."""
    assert human_rule_name("motion", "Motion") == "Motion zone"
    assert (
        human_rule_name("person", "ObjectDetectionRule-0", sub_type="ObjectDetection")
        == "Person object detection"
    )
    assert (
        human_rule_name("vehicle", "ObjectDetectionRule-0", sub_type="ObjectDetection")
        == "Vehicle object detection"
    )
    assert human_rule_name("intrusion", "name1") == "Intrusion zone"
    assert human_rule_name("tailgating", "name1") == "Tailgating zone"
    assert human_rule_name("line_crossing", "FrontYard") == "Line crossing Front Yard"
    assert (
        human_rule_name("person", "South", sub_type="ObjectCounting")
        == "Person count South"
    )
    assert human_rule_name("person", "North", sub_type="ObjectCounting") == (
        "Person count North"
    )
