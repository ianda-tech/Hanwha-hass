"""Wisenet Wave camera list, events and advanced settings."""

from __future__ import annotations

from custom_components.hanwha_vision.hanwha_wave.client import WaveDevice, WaveServer, devices_from_payload
from custom_components.hanwha_vision.discovery import discovery_title
from custom_components.hanwha_vision.names import canonical_rule_id
from custom_components.hanwha_vision.wave_names import (
    name_from_system_info,
    shared_addresses,
    usable_model,
    wave_registry_id,
)
from custom_components.hanwha_vision.hanwha_wave.events import events_from_wave_records
from custom_components.hanwha_vision.hanwha_wave.settings import advanced_to_capabilities


def test_devices_keep_cameras_and_drop_io_modules() -> None:
    """A Wave device list becomes one record per camera."""
    devices = devices_from_payload(
        [
            {
                "id": "cam-1",
                "name": "Driveway",
                "deviceType": "Camera",
                "url": "http://192.0.2.20:80",
                "mac": "E4-30-22-00-00-10",
                "model": "XNO-A9084R",
                "vendor": "Hanwha",
                "serverId": "srv-1",
                "credentials": {"user": "admin", "password": "camera-secret"},
            },
            {"id": "io-1", "name": "Relay", "deviceType": "IOModule"},
        ]
    )
    assert len(devices) == 1
    assert devices[0].device_id == "cam-1"
    assert devices[0].host == "192.0.2.20"
    assert devices[0].username == "admin"
    server = WaveServer("192.0.2.5", port=7001, username="wave", password="secret")
    assert server.rtsp(devices[0]) == "rtsp://192.0.2.5:7001/cam-1"
    assert server.rtsp(devices[0], secondary=True).endswith("?stream=1")


def test_wave_events_use_the_same_kinds_and_auto_off() -> None:
    """Motion and a person caption become the same sensors as a direct camera."""
    events = events_from_wave_records(
        [
            {
                "eventType": "cameraMotionEvent",
                "eventResourceId": "cam-1",
                "eventTimestampUsec": 1_700_000_000_000_000,
            },
            {
                "eventType": "analyticsSdkEvent",
                "eventParams": '{"objectType": "Person", "ruleName": "FrontYard"}',
                "eventState": "active",
            },
            {
                "eventType": "userDefinedEvent",
                "eventParams": {"caption": "LineCrossing", "ruleName": "FrontYard"},
                "eventState": "inactive",
            },
        ]
    )
    by_kind = {event.kind: event for event in events}
    assert by_kind["motion"].pulse is True
    assert by_kind["motion"].state is True
    assert by_kind["person"].state is True
    assert by_kind["person"].attributes["rule_name"] == "FrontYard"
    assert by_kind["line_crossing"].state is False
    assert by_kind["line_crossing"].pulse is False


def test_advanced_parameters_become_the_same_controls() -> None:
    """Wave ranges for day/night and sharpness are writable controls."""
    views, capabilities = advanced_to_capabilities(
        {
            "groups": [
                {
                    "name": "Image",
                    "parameters": [
                        {
                            "id": "DayNightMode",
                            "value": "Auto",
                            "range": ["Auto", "Color", "BW"],
                        },
                        {"id": "Sharpness", "value": "12", "min": 1, "max": 32},
                        {"id": "Unrelated", "value": "nope"},
                    ],
                }
            ]
        }
    )
    assert views["camera"]["Channel.0.DayNightMode"] == "Auto"
    assert capabilities["camera:DayNightMode"].options == ("Auto", "Color", "BW")
    assert capabilities["camera:Sharpness"].maximum == 32
    assert "camera:Unrelated" not in capabilities


def test_shared_ip_keeps_two_wave_ids_and_real_models() -> None:
    """A masked view and a normal view on one address are not the same camera."""
    devices = devices_from_payload(
        [
            {
                "id": "res-masked",
                "name": "6. Alfresco MASKED",
                "url": "http://192.168.1.213/media.smp",
                "mac": "E4-30-22-00-00-0D",
                "model": "media.smp",
            },
            {
                "id": "res-alf",
                "name": "6. Alfressco",
                "url": "http://192.168.1.213/",
                "mac": "E4-30-22-00-00-0D",
                "model": "IPCAM",
            },
        ]
    )
    assert [device.name for device in devices] == ["6. Alfresco MASKED", "6. Alfressco"]
    assert wave_registry_id(devices[0].device_id) != wave_registry_id(devices[1].device_id)
    hosts, macs = shared_addresses(devices)
    assert hosts == {"192.168.1.213"}
    assert macs
    assert usable_model("IPCAM", "media.smp", "XNF-A9014R") == "XNF-A9014R"
    assert usable_model("media.smp", "IPCAM") is None
    assert name_from_system_info({"name": "DARSO-KSDE-WAVE"}) == "DARSO-KSDE-WAVE"
    assert name_from_system_info({"name": "Wisenet Wave"}) is None
    assert canonical_rule_id("01") == "1"
    assert canonical_rule_id("a" * 36) is None
    assert (
        discovery_title(kind="camera", ip="192.168.1.50", model="PNM-9085RQZ")
        == "Hanwha Vision PNM-9085RQZ (192.168.1.50)"
    )
    assert (
        discovery_title(kind="wave", ip="192.168.1.10")
        == "Wave server (192.168.1.10)"
    )
    assert (
        discovery_title(kind="camera", ip="192.168.1.50", hostname="front-gate.local.")
        == "front-gate (192.168.1.50)"
    )
