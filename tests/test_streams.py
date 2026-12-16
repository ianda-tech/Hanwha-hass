"""Sub-stream URLs keep the profile, the sensor, and the right account."""

from __future__ import annotations

from pathlib import Path

from custom_components.hanwha_vision.camera import (
    authorized_stream_url,
    stream_auth_header,
)
from custom_components.hanwha_vision.controls import prepare_controls
from custom_components.hanwha_vision.entity_migration import stable_profile_unique_id
from custom_components.hanwha_vision.hanwha_sunapi.capabilities import parse_capabilities
from custom_components.hanwha_vision.hanwha_sunapi.models import (
    DeviceInfo,
    DeviceSnapshot,
    ProfilePolicy,
    StreamEndpoint,
    VideoProfile,
)
from custom_components.hanwha_vision.hanwha_wave.client import WaveDevice, WaveServer
from custom_components.hanwha_vision.hanwha_wave.facade import _wave_streams
from custom_components.hanwha_vision.hanwha_wave.streams import (
    MappedStream,
    channel_and_profile,
    stream_balance_warning,
    streams_from_wave,
)
from custom_components.hanwha_vision.stream_profile import played_resolution

FIXTURES = Path(__file__).resolve().parent / "fixtures"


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


def test_pnd_controls_follow_wave_profiles_and_keep_the_entity_id() -> None:
    """Primary controls edit profile 2. Secondary controls edit profile 1. Ids stay on the role."""
    mapped = streams_from_wave(
        {
            "primaryStream": "rtsp://192.168.1.213:554/0/profile2/media.smp",
            "secondaryStream": "rtsp://192.168.1.213:554/0/profile1/media.smp",
        }
    )
    snapshot = DeviceSnapshot(
        device=DeviceInfo(model="PND-A9082RV", device_type="NWC"),
        profiles=[
            VideoProfile(0, 1, encoding="MJPEG", resolution="3840x2160", frame_rate="1", bitrate="6144"),
            VideoProfile(0, 2, encoding="H264", resolution="3840x2160", frame_rate="30", bitrate="12288"),
        ],
        views={
            "videoprofile": {
                "Channel.0.Profile.1.EncodingType": "MJPEG",
                "Channel.0.Profile.1.Resolution": "3840x2160",
                "Channel.0.Profile.1.FrameRate": "1",
                "Channel.0.Profile.1.Bitrate": "6144",
                "Channel.0.Profile.2.EncodingType": "H264",
                "Channel.0.Profile.2.Resolution": "3840x2160",
                "Channel.0.Profile.2.FrameRate": "30",
                "Channel.0.Profile.2.Bitrate": "12288",
                "Channel.0.Profile.2.H264.BitrateControlType": "VBR",
                "Channel.0.Profile.2.H264.GOVLength": "60",
            }
        },
        capabilities=parse_capabilities((FIXTURES / "attributes_config.xml").read_text()),
    )
    device = WaveDevice(
        "bab8d91d-4aed-b659-a704-40ed6c165e29",
        "6. BLACK SIDE Alfresco",
        "http://192.168.1.213/",
        None,
        "PND-A9082RV",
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

    streams = _wave_streams(wave, device, snapshot, _Sunapi(), mapped=mapped)
    snapshot.streams = streams
    by_role = {item.role: item for item in streams}
    assert by_role["main"].profile_id == 2
    assert by_role["main"].uri.endswith("/0/profile2/media.smp")
    assert by_role["sub"].profile_id == 1
    assert by_role["sub"].uri.endswith("/0/profile1/media.smp")
    assert by_role["main"].resolution == "3840x2160"
    assert by_role["sub"].resolution == "3840x2160"
    assert stream_balance_warning(by_role["main"].resolution, by_role["sub"].resolution)

    bound = {
        (item.role, item.control_id): item
        for item in prepare_controls(snapshot)
        if item.role
    }
    assert bound[("main", "profile_codec")].profile_id == 2
    assert bound[("main", "profile_codec")].current == "H264"
    assert bound[("main", "profile_codec")].role_label == "Primary"
    assert bound[("main", "profile_frame_rate")].current == "30"
    assert bound[("main", "profile_bitrate")].current == "12288"
    assert bound[("main", "profile_bitrate_control")].current == "VBR"
    assert bound[("main", "profile_gop")].current == "60"
    assert bound[("sub", "profile_codec")].profile_id == 1
    assert bound[("sub", "profile_codec")].current == "MJPEG"
    assert bound[("sub", "profile_codec")].role_label == "Secondary"
    assert bound[("sub", "profile_resolution")].current == "3840x2160"
    assert bound[("sub", "profile_frame_rate")].current == "1"
    assert bound[("sub", "profile_bitrate")].current == "6144"
    assert stable_profile_unique_id(
        "bab8d91d-4aed-b659-a704-40ed6c165e29_ch0_main_p1_profile_codec"
    ) == "bab8d91d-4aed-b659-a704-40ed6c165e29_ch0_main_profile_codec"
    assert stable_profile_unique_id(
        "bab8d91d-4aed-b659-a704-40ed6c165e29_ch0_main_profile_codec"
    ) is None


def test_fisheye_secondary_controls_use_the_profile_in_the_wave_url() -> None:
    """A 480 secondary is not edited through the 3536 primary profile.

    The diagnostic resolution comes from Wave. The select and number
    entities have to use the same profile number as that RTSP URL.
    """
    mapped = streams_from_wave(
        {
            "url": "rtsp://192.0.2.40:554/0/profile2/media.smp",
            "mediaStreams": [
                {"encoderIndex": 0, "resolution": "3536x3536"},
                {"encoderIndex": 1, "resolution": "480x480"},
            ],
            "streamUrls": {
                "1": "rtsp://192.0.2.40:554/0/profile2/media.smp",
                "2": "rtsp://192.0.2.40:554/0/profile1/media.smp",
            },
        }
    )
    snapshot = _profile_snapshot()
    streams = _wave_streams(
        WaveServer("192.0.2.5", username="wave", password="secret"),
        WaveDevice(
            "fisheye",
            "1. Fisheye",
            "http://192.0.2.40/",
            None,
            "XNF-A9014RV",
            "Hanwha",
            "srv",
            "camera",
            "camera-secret",
            None,
        ),
        snapshot,
        mapped=mapped,
    )
    snapshot.streams = streams
    by_role = {item.role: item for item in streams}
    assert by_role["main"].profile_id == 2
    assert by_role["sub"].profile_id == 1
    assert by_role["sub"].resolution == "480x480"
    assert by_role["main"].resolution == "3536x3536"
    bound = {
        (item.role, item.control_id): item
        for item in prepare_controls(snapshot)
        if item.role
    }
    assert bound[("sub", "profile_resolution")].profile_id == 1
    assert bound[("sub", "profile_resolution")].current == "480x480"
    assert bound[("sub", "profile_bitrate")].current == "512"
    assert bound[("sub", "profile_frame_rate")].current == "10"
    assert bound[("sub", "profile_codec")].current == "MJPEG"
    assert bound[("main", "profile_resolution")].current == "3536x3536"
    assert bound[("main", "profile_bitrate")].current == "16384"
    assert bound[("main", "profile_frame_rate")].current == "20"
    assert bound[("main", "profile_gop")].current == "20"
    assert bound[("main", "profile_codec")].current == "H264"
    assert stable_profile_unique_id(
        "fisheye_ch0_sub_profile_resolution"
    ) is None


def test_sub_camera_controls_and_resolution_sensor_share_the_played_profile() -> None:
    """The picture, the controls, and the sensor use the profile in the played URL.

    Wave can report 480x480 while profile 1 is configured as 640x640. The
    secondary camera plays profile 1, so the sensor shows 640x640 too.
    """
    mapped = streams_from_wave(
        {
            "mediaStreams": [
                {"encoderIndex": 0, "resolution": "3536x3536"},
                {"encoderIndex": 1, "resolution": "480x480"},
            ],
            "streamUrls": {
                "1": "rtsp://192.0.2.40:554/0/profile2/media.smp",
                "2": "rtsp://192.0.2.40:554/0/profile1/media.smp",
            },
        }
    )
    snapshot = _profile_snapshot()
    snapshot.views["videoprofile"]["Channel.0.Profile.1.Resolution"] = "640x640"
    snapshot.profiles[0] = VideoProfile(
        0, 1, encoding="MJPEG", resolution="640x640", frame_rate="10", bitrate="512"
    )
    streams = _wave_streams(
        WaveServer("192.0.2.5", username="wave", password="secret"),
        WaveDevice(
            "fisheye",
            "1. Fisheye",
            "http://192.0.2.40/",
            None,
            "XNF-A9014RV",
            "Hanwha",
            "srv",
            "camera",
            "camera-secret",
            None,
        ),
        snapshot,
        mapped=mapped,
    )
    snapshot.streams = streams
    sub = next(item for item in streams if item.role == "sub")
    source = authorized_stream_url(sub, username="camera", password="camera-secret")
    assert source is not None
    played_id = channel_and_profile(source)[1]
    controls = {
        item.control_id: item
        for item in prepare_controls(snapshot)
        if item.role == "sub"
    }
    sensor = played_resolution(snapshot, sub.channel, "sub")
    assert played_id == 1
    assert controls["profile_resolution"].profile_id == played_id
    assert controls["profile_resolution"].current == "640x640"
    assert sensor == controls["profile_resolution"].current
    assert sub.resolution == sensor


def test_secondary_without_a_profile_url_is_not_bound_to_primary() -> None:
    """A size guess must not point secondary settings at the primary profile."""
    snapshot = _profile_snapshot()
    streams = _wave_streams(
        WaveServer("192.0.2.5", username="wave", password="secret"),
        WaveDevice(
            "fisheye",
            "1. Fisheye",
            "http://192.0.2.40/",
            None,
            "XNF-A9014RV",
            "Hanwha",
            "srv",
            None,
            None,
            None,
        ),
        snapshot,
        mapped=[
            MappedStream("main", "3536x3536", None, None, 3536 * 3536),
            MappedStream("sub", "480x480", None, None, 480 * 480),
        ],
    )
    snapshot.streams = streams
    by_role = {item.role: item for item in streams}
    assert by_role["sub"].resolution == "480x480"
    assert by_role["sub"].profile_bound is False
    assert by_role["main"].profile_id == 2
    roles = {item.role for item in prepare_controls(snapshot) if item.role}
    assert "sub" not in roles
    assert "main" in roles
    assert not stream_balance_warning("3536x3536", "480x480")


def _profile_snapshot() -> DeviceSnapshot:
    return DeviceSnapshot(
        device=DeviceInfo(model="XNF-A9014RV", device_type="NWC"),
        profiles=[
            VideoProfile(0, 1, encoding="MJPEG", resolution="480x480", frame_rate="10", bitrate="512"),
            VideoProfile(0, 2, encoding="H264", resolution="3536x3536", frame_rate="20", bitrate="16384"),
            VideoProfile(0, 5, encoding="H264", resolution="640x640", frame_rate="15", bitrate="1024"),
        ],
        policies=[ProfilePolicy(channel=0, default_profile=2, record_profile=2)],
        views={
            "videoprofile": {
                "Channel.0.Profile.2.EncodingType": "H264",
                "Channel.0.Profile.2.Resolution": "3536x3536",
                "Channel.0.Profile.2.FrameRate": "20",
                "Channel.0.Profile.2.Bitrate": "16384",
                "Channel.0.Profile.2.H264.BitrateControlType": "VBR",
                "Channel.0.Profile.2.H264.GOVLength": "20",
                "Channel.0.Profile.1.EncodingType": "MJPEG",
                "Channel.0.Profile.1.Resolution": "480x480",
                "Channel.0.Profile.1.FrameRate": "10",
                "Channel.0.Profile.1.Bitrate": "512",
                "Channel.0.Profile.5.EncodingType": "H264",
                "Channel.0.Profile.5.Resolution": "640x640",
                "Channel.0.Profile.5.FrameRate": "15",
                "Channel.0.Profile.5.Bitrate": "1024",
                "Channel.0.Profile.5.H264.BitrateControlType": "VBR",
                "Channel.0.Profile.5.H264.GOVLength": "15",
            }
        },
        capabilities=parse_capabilities((FIXTURES / "attributes_config.xml").read_text()),
    )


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
