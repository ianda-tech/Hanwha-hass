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
from custom_components.hanwha_vision.hanwha_wave.client import WaveDevice
from custom_components.hanwha_vision.hanwha_wave.facade import _camera_sub_stream


def test_wave_sub_uses_the_camera_profile_and_keeps_channel_zero() -> None:
    """A Hanwha camera behind Wave plays its own H.264 sub profile."""
    snapshot = DeviceSnapshot(
        device=DeviceInfo(model="XNF-A9014R", device_type="NWC"),
        streams=[
            StreamEndpoint(0, "main", 2, "rtsp://192.0.2.50:554/0/profile2/media.smp"),
            StreamEndpoint(0, "sub", 3, "rtsp://192.0.2.50:554/0/profile3/media.smp"),
            StreamEndpoint(1, "main", 2, "rtsp://192.0.2.50:554/1/profile2/media.smp"),
            StreamEndpoint(1, "sub", 3, "rtsp://192.0.2.50:554/1/profile3/media.smp"),
        ],
    )
    device = WaveDevice(
        "cam-fisheye",
        "Fisheye",
        "http://192.0.2.50/1/profile2/media.smp",
        None,
        "XNF-A9014R",
        "Hanwha",
        "srv",
        None,
        None,
        "1",
    )

    class _Sunapi:
        username = "camera"
        password = "camera-secret"

    sub = _camera_sub_stream(snapshot, device, _Sunapi(), shared_host=True)
    assert sub is not None
    assert sub.channel == 0
    assert sub.profile_id == 3
    assert sub.uri == "rtsp://192.0.2.50:554/1/profile3/media.smp"
    url = authorized_stream_url(sub, username="wave", password="wave-secret")
    assert url == "rtsp://camera:camera-secret@192.0.2.50:554/1/profile3/media.smp"
    assert "wave-secret" not in url
    assert stream_auth_header(sub) is None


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
