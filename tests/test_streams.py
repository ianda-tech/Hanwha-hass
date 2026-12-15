"""Sub-stream URLs keep the profile, the sensor, and the right account."""

from __future__ import annotations

from custom_components.hanwha_vision.camera import (
    authorized_stream_url,
    stream_auth_header,
)
from custom_components.hanwha_vision.hanwha_sunapi.models import (
    DeviceInfo,
    DeviceSnapshot,
    StreamEndpoint,
)
from custom_components.hanwha_vision.hanwha_wave.client import WaveDevice, WaveServer
from custom_components.hanwha_vision.hanwha_wave.facade import _wave_streams
from custom_components.hanwha_vision.hanwha_wave.streams import MappedStream


def test_wave_secondary_uses_the_mapped_profile_and_keeps_the_entity_id_role() -> None:
    """Secondary stays role sub, so the entity id does not change, but the URL is Wave's low profile."""
    snapshot = DeviceSnapshot(
        device=DeviceInfo(model="XNF-A9014R", device_type="NWC"),
        streams=[
            StreamEndpoint(0, "main", 2, "rtsp://192.0.2.50:554/profile2/media.smp", resolution="3840x2160"),
            StreamEndpoint(0, "sub", 2, "rtsp://192.0.2.50:554/profile2/media.smp", resolution="3840x2160"),
        ],
    )
    device = WaveDevice(
        "cam-fisheye",
        "Fisheye",
        "http://192.0.2.50/",
        None,
        "XNF-A9014R",
        "Hanwha",
        "srv",
        "camera",
        "camera-secret",
        None,
    )
    wave = WaveServer("192.0.2.5", username="wave", password="wave-secret")

    class _Sunapi:
        username = "camera"
        password = "camera-secret"

    streams = _wave_streams(
        wave,
        device,
        snapshot,
        _Sunapi(),
        mapped=[
            MappedStream("main", "3840x2160", "rtsp://192.0.2.50:554/profile2/media.smp", 2, 3840 * 2160),
            MappedStream("sub", "640x360", "rtsp://192.0.2.50:554/profile4/media.smp", 4, 640 * 360),
        ],
    )
    by_role = {item.role: item for item in streams}
    assert by_role["sub"].uri.endswith("/profile4/media.smp")
    assert by_role["sub"].resolution == "640x360"
    assert by_role["main"].resolution == "3840x2160"
    url = authorized_stream_url(by_role["sub"], username="wave", password="wave-secret")
    assert url == "rtsp://camera:camera-secret@192.0.2.50:554/profile4/media.smp"
    assert "wave-secret" not in (url or "")


def test_wave_only_sub_keeps_stream_1_and_hides_the_token() -> None:
    """A camera without SUNAPI uses the Wave secondary stream and a header."""
    endpoint = StreamEndpoint(
        channel=0,
        role="sub",
        profile_id=2,
        uri="rtsp://192.0.2.5:7001/cam-1?stream=1",
        token="session-token",
    )
    url = authorized_stream_url(endpoint, username="wave", password="wave-secret")
    assert url == "rtsps://192.0.2.5:7001/cam-1?stream=1"
    assert "wave-secret" not in url
    assert "session-token" not in url
    assert stream_auth_header(endpoint) == "Authorization: Bearer session-token\r\n"
