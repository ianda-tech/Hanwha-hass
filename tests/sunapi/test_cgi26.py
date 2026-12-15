"""CGI 2.6.8 response shapes from the XNO-A9084R."""

from __future__ import annotations

import json
from pathlib import Path

from custom_components.hanwha_vision.controls import lookup_value, prepare_controls
from custom_components.hanwha_vision.hanwha_sunapi.capabilities import parse_capabilities
from custom_components.hanwha_vision.hanwha_sunapi.client import _cap_attribute_body, _same_host
from custom_components.hanwha_vision.hanwha_sunapi.fallback import fallback_capabilities
from custom_components.hanwha_vision.hanwha_sunapi.models import DeviceInfo, DeviceSnapshot, StreamEndpoint
from custom_components.hanwha_vision.hanwha_sunapi.parse import (
    attribute_flags_from_xml,
    flatten,
    normalize_flat,
    profiles_from_flat,
)
from custom_components.hanwha_vision.names import human_rule_name
from yarl import URL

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


def test_grouped_attribute_elements_and_namespaces() -> None:
    """CGI 2.6 group/category/attribute trees, with or without a prefix."""
    document = """
    <attributes xmlns:a="urn:hanwha">
      <a:group name="image">
        <a:category name="camera">
          <a:attribute name="DayNightMode" type="enum" value="Auto,Color,BW"/>
          <a:attribute name="Sharpness" type="int" min="1" max="32"/>
        </a:category>
      </a:group>
      <a:group name="media">
        <a:category name="videoprofile">
          <a:attribute name="FrameRate" type="int" min="1" max="30"/>
        </a:category>
      </a:group>
    </attributes>
    """
    caps = parse_capabilities(document)
    assert caps["camera:DayNightMode"].options == ("Auto", "Color", "BW")
    assert caps["camera:Sharpness"].maximum == 32
    assert caps["videoprofile:FrameRate"].minimum == 1
    broken = document.replace("</attributes>", "")
    again = parse_capabilities(broken)
    assert again["camera:DayNightMode"].options == ("Auto", "Color", "BW")


def test_fallback_ranges_follow_the_live_view() -> None:
    """Empty attributes still expose day/night, sharpness and profile lists."""
    views = {
        "camera": {
            "Channel.0.Image.DayNightMode": "Auto",
            "Channel.0.Image.Sharpness": "12",
            "Channel.0.Image.WDRMode": "On",
        },
        "videoprofile": {
            "Channel.0.Profile.1.Resolution": "3840x2160",
            "Channel.0.Profile.1.SupportedResolutions": "3840x2160,1920x1080,640x360",
            "Channel.0.Profile.1.FrameRate": "20",
            "Channel.0.Profile.1.Bitrate": "8192",
            "Channel.0.Profile.1.EncodingType": "H265",
        },
    }
    caps = fallback_capabilities(views)
    assert caps["camera:Sharpness"].minimum == 1
    assert caps["camera:Sharpness"].maximum == 32
    assert caps["camera:DayNightMode"].options == ("Auto", "Color", "BW")
    assert "camera:Iris" not in caps
    snapshot = DeviceSnapshot(
        device=DeviceInfo(model="XNO-A9084R"),
        capabilities=caps,
        capability_source="fallback",
        views=views,
        streams=[
            StreamEndpoint(channel=0, role="main", profile_id=1, uri="rtsp://example/1")
        ],
    )
    prepared = {control.control_id: control for control in prepare_controls(snapshot)}
    assert snapshot.capability_source == "fallback"
    assert prepared["day_night"].current == "Auto"
    assert prepared["sharpness"].current == "12"
    assert prepared["wdr_mode"].options == ("Off", "On")
    assert prepared["profile_resolution"].options == (
        "3840x2160",
        "1920x1080",
        "640x360",
    )
    assert prepared["profile_frame_rate"].maximum == 30
    assert prepared["profile_bitrate"].current == "8192"
    assert lookup_value(views["camera"], 0, "Sharpness") == "12"


def test_attribute_diagnostics_drop_secrets_and_stay_on_host() -> None:
    """The capped body keeps the path and drops a password."""
    body, truncated, length = _cap_attribute_body(
        "password=hunter2 " + ("x" * 70_000),
        ("hunter2",),
    )
    assert truncated is True
    assert length > 60_000
    assert len(body) == 60 * 1024
    assert "hunter2" not in body
    assert "**REDACTED**" in body
    current = URL("http://192.0.2.10/stw-cgi/attributes.cgi/attributes")
    followed = _same_host(current, "/stw-cgi/attributes.cgi/attributes/image", "192.0.2.10")
    assert followed is not None
    assert followed.path == "/stw-cgi/attributes.cgi/attributes/image"
    assert _same_host(current, "http://evil.example/attributes", "192.0.2.10") is None


def test_rule_names_use_the_configured_zone_and_keep_the_index() -> None:
    """Placeholders and camel case from the driveway camera."""
    assert human_rule_name("motion", "Motion") == "Motion"
    assert (
        human_rule_name("person", "ObjectDetectionRule-0", sub_type="ObjectDetection")
        == "Person - Object Detection"
    )
    assert (
        human_rule_name("vehicle", "ObjectDetectionRule-0", sub_type="ObjectDetection")
        == "Vehicle - Object Detection"
    )
    assert human_rule_name("intrusion", "name1", rule_id="1") == "Intrusion - Area 1"
    assert human_rule_name("tailgating", "name1", rule_id="2") == "Tailgating - Line 2"
    assert human_rule_name("line_crossing", "FrontYard") == "Line Crossing - Front Yard"
    assert human_rule_name(
        "line_crossing", "Gate Line", camera_name="Driveway", rule_id="1"
    ) == "Driveway Line Crossing - Gate Line"
    assert (
        human_rule_name("person", "South", sub_type="ObjectCounting")
        == "Person count - South"
    )
    assert human_rule_name("person", "North", sub_type="ObjectCounting") == (
        "Person count - North"
    )
