"""Wisenet Wave camera list, events and advanced settings."""

from __future__ import annotations

from custom_components.hanwha_vision.hanwha_sunapi.models import DeviceInfo, DeviceSnapshot
from custom_components.hanwha_vision.hanwha_wave.client import WaveDevice, WaveServer, devices_from_payload
from custom_components.hanwha_vision.hanwha_wave.facade import WaveCameraClient, _camera_url, _wave_streams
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


def _wave_device(device_id: str, url: str | None, *, name: str = "Gate") -> WaveDevice:
    return WaveDevice(
        device_id,
        name,
        url,
        "E4-30-22-00-00-10",
        "XNO-A9084R",
        "Hanwha",
        "srv-1",
        "admin",
        "camera-secret",
        None,
    )


def test_rtsp_device_address_is_a_web_link_and_the_stream_stays() -> None:
    """An RTSP device URL must not become the Home Assistant device link."""
    device = _wave_device(
        "cam-1",
        "rtsp://192.168.1.213:554/0/profile4/media.smp",
    )
    wave = WaveServer("192.0.2.5", port=7001, username="wave", password="secret", use_ssl=True)
    client = WaveCameraClient(wave, device, None)
    streams = _wave_streams(wave, device)
    snapshot = client._as_wave_camera(
        DeviceSnapshot(
            device=DeviceInfo(model="XNO-A9084R", device_name="Camera"),
            streams=list(streams),
        ),
        streams=streams,
    )
    assert snapshot.configuration_url == "http://192.168.1.213:80"
    assert [stream.uri for stream in snapshot.streams] == [
        "rtsp://192.0.2.5:7001/cam-1",
        "rtsp://192.0.2.5:7001/cam-1?stream=1",
    ]
    assert "profile4" not in snapshot.streams[0].uri
    assert "camera-secret" not in (snapshot.configuration_url or "")


def test_http_device_address_stays_and_credentials_are_dropped() -> None:
    """A camera web URL is kept. A password in it is not published."""
    wave = WaveServer("192.0.2.5", port=7001, username="wave", password="secret")
    plain = _wave_device("cam-1", "http://192.0.2.20/media.smp")
    secret = _wave_device("cam-2", "http://admin:camera-secret@192.0.2.20:8080/path?x=1")
    assert _camera_url(plain, wave) == "http://192.0.2.20/media.smp"
    assert _camera_url(secret, wave) == "http://192.0.2.20:8080/path?x=1"
    on_server = _wave_device("cam-3", "rtsp://192.0.2.5:7001/cam-3")
    assert _camera_url(on_server, wave) is None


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
