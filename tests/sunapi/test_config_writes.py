"""Allow-listed image and profile writes, plus capability-derived controls."""

from __future__ import annotations

from pathlib import Path

import pytest

from custom_components.hanwha_vision.controls import prepare_controls
from custom_components.hanwha_vision.hanwha_sunapi.capabilities import parse_capabilities
from hanwha_sunapi.client import SunapiClient
from hanwha_sunapi.errors import SunapiReadOnlyError
from custom_components.hanwha_vision.hanwha_sunapi.models import DeviceSnapshot, DeviceInfo
from custom_components.hanwha_vision.hanwha_sunapi.parse import parse_key_value

from .test_auth import _Response, _install_session

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_attributes_define_ranges_without_guessing() -> None:
    """Enums and min/max come only from the attribute tree."""
    caps = parse_capabilities((FIXTURES / "attributes_config.xml").read_text())
    day_night = caps["camera:DayNightMode"]
    assert day_night.options == ("Auto", "Color", "BW")
    assert caps["camera:WDRLevel"].minimum == 1
    assert caps["camera:WDRLevel"].maximum == 5
    assert caps["camera:Brightness"].maximum == 100
    assert caps["irled:Mode"].options == ("Off", "On", "Auto")
    assert caps["defog:Level"].maximum == 10
    assert caps["flip:HorizontalFlip"].options == ("True", "False")
    assert caps["imageenhancements:DNRMode"].options == ("Off", "Auto", "Manual")
    assert caps["videoprofile:EncodingType"].options == ("H264", "H265")
    assert caps["videoprofile:Resolution"].options[0] == "3840x2160"
    assert caps["videoprofile:FrameRate"].minimum == 1
    assert caps["videoprofile:Bitrate"].maximum == 20480
    assert caps["videoprofile:BitrateControlType"].options == ("CBR", "VBR")
    assert caps["videoprofile:GOVLength"].maximum == 120
    assert caps["videoprofile:H265.WiseStream"].options == (
        "Off",
        "Low",
        "Medium",
        "High",
    )
    assert "camera:Password" not in caps


def test_controls_require_a_capability_and_a_live_value() -> None:
    """A view value with no attribute range does not become an entity."""
    caps = parse_capabilities((FIXTURES / "attributes_config.xml").read_text())
    camera = parse_key_value((FIXTURES / "image_views.txt").read_text())
    snapshot = DeviceSnapshot(
        device=DeviceInfo(model="XNO-A9084R", serial_number="SYNTHETIC0001"),
        views={
            "camera": camera,
            "irled": {"Channel.0.Mode": "Auto"},
            "defog": {"Channel.0.Mode": "Off", "Channel.0.Level": "4"},
            "flip": {
                "Channel.0.HorizontalFlip": "False",
                "Channel.0.VerticalFlip": "True",
            },
            "imageenhancements": {
                "Channel.0.DNRMode": "Auto",
                "Channel.0.DNRLevel": "8",
            },
            "videoprofile": {
                "Channel.0.Profile.2.EncodingType": "H265",
                "Channel.0.Profile.2.Resolution": "3840x2160",
                "Channel.0.Profile.2.FrameRate": "20",
                "Channel.0.Profile.2.Bitrate": "8192",
                "Channel.0.Profile.2.H265.BitrateControlType": "VBR",
                "Channel.0.Profile.2.H265.GOVLength": "60",
                "Channel.0.Profile.2.H265.WiseStream": "Low",
            },
            "wisestream": {"Channel.0.Mode": "Low"},
        },
        capabilities=caps,
        streams=[],
    )
    from custom_components.hanwha_vision.hanwha_sunapi.models import StreamEndpoint

    snapshot.streams = [
        StreamEndpoint(0, "main", 2, "rtsp://192.0.2.10:554/profile2/media.smp")
    ]
    controls = {item.control_id: item for item in prepare_controls(snapshot)}
    assert controls["day_night"].kind == "select"
    assert controls["day_night"].options == ("Auto", "Color", "BW")
    assert controls["compensation"].kind == "select"
    assert controls["wdr_level"].kind == "number"
    assert controls["wdr_level"].maximum == 5
    assert controls["brightness"].kind == "number"
    assert controls["ir_mode"].kind == "select"
    assert controls["defog_mode"].kind == "select"
    assert controls["defog_level"].kind == "number"
    assert controls["dnr_mode"].kind == "select"
    assert controls["dnr_level"].kind == "number"
    assert controls["flip"].kind == "switch"
    assert controls["flip"].off_value == "False"
    assert controls["mirror"].on_value == "True"
    assert controls["profile_codec"].options == ("H264", "H265")
    assert controls["profile_resolution"].current == "3840x2160"
    assert controls["profile_frame_rate"].maximum == 30
    assert controls["profile_bitrate"].current == "8192"
    assert controls["profile_bitrate_control"].parameter == "H265.BitrateControlType"
    assert controls["profile_gop"].parameter == "H265.GOVLength"
    assert controls["profile_wisestream"].kind == "select"
    assert "wisestream" not in controls

    incomplete = DeviceSnapshot(
        device=snapshot.device,
        views={"camera": {"Channel.0.Brightness": "50"}},
        capabilities={},
    )
    assert prepare_controls(incomplete) == []


@pytest.mark.parametrize(
    ("cgi", "submenu", "action", "params"),
    [
        ("security.cgi", "users", "set", {"Password": "secret"}),
        ("system.cgi", "power", "control", {"Type": "Restart"}),
        ("image.cgi", "camera", "set", {"AdminPassword": "secret"}),
        ("media.cgi", "videoprofile", "remove", {"Profile": "2"}),
        ("media.cgi", "videoprofile", "add", {"Name": "extra"}),
        ("image.cgi", "camera", "set", {}),
        ("network.cgi", "interface", "set", {"IPAddress": "1.2.3.4"}),
    ],
)
async def test_writes_outside_the_allow_list_are_refused(
    cgi, submenu, action, params
) -> None:
    """Accounts, network, reboot, and unknown settings never leave the client."""
    client = SunapiClient("127.0.0.1", port=80, username="ha", password="secret")
    with pytest.raises(SunapiReadOnlyError):
        await client.apply_setting(cgi, submenu, action, params)
    await client.close()


async def test_image_set_reads_back(monkeypatch) -> None:
    """Day/night is set and the following view is what the caller checks."""
    calls = []

    def script(url, headers):
        calls.append(dict(url.query))
        if url.query["action"] == "set":
            assert url.query["DayNightMode"] == "Color"
            assert url.path == "/stw-cgi/image.cgi"
            return _Response(200, b"OK\n", {"Content-Type": "text/plain"})
        assert url.query["action"] == "view"
        body = b"Channel.0.DayNightMode=Color\nChannel.0.Brightness=50\n"
        return _Response(200, body, {"Content-Type": "text/plain"})

    _install_session(monkeypatch, script)
    client = SunapiClient("127.0.0.1", port=80, username="ha", password="secret")
    flat = await client.apply_setting(
        "image.cgi",
        "camera",
        "set",
        {"Channel": 0, "DayNightMode": "Color"},
    )
    await client.close()
    assert flat["Channel.0.DayNightMode"] == "Color"
    assert [call["action"] for call in calls] == ["set", "view"]


async def test_codec_readback_waits_for_a_late_value(monkeypatch) -> None:
    """H265 to H264 is accepted when the view catches up within the settle window."""
    calls = []

    def script(url, headers):
        calls.append(url.query.get("action"))
        if url.query.get("action") == "update":
            assert url.query["EncodingType"] == "H264"
            return _Response(200, b"OK\n", {"Content-Type": "text/plain"})
        if calls.count("view") < 3:
            body = b"Channel.0.Profile.1.EncodingType=H265\n"
        else:
            body = b"Channel.0.Profile.1.EncodingType=H264\n"
        return _Response(200, body, {"Content-Type": "text/plain"})

    _install_session(monkeypatch, script)
    client = SunapiClient("127.0.0.1", port=80, username="ha", password="secret")
    flat = await client.apply_setting(
        "media.cgi",
        "videoprofile",
        "update",
        {"Channel": 0, "Profile": 1, "EncodingType": "H264"},
        settle_seconds=2,
        settle_interval=0.01,
    )
    await client.close()
    assert flat["Channel.0.Profile.1.EncodingType"] == "H264"
    assert calls == ["update", "view", "view", "view"]


async def test_profile_update_reads_back(monkeypatch) -> None:
    """Video profile changes use update, then a view of that profile."""
    calls = []

    def script(url, headers):
        calls.append(dict(url.query))
        if url.query["action"] == "update":
            assert url.query["EncodingType"] == "H264"
            assert url.query["H265.GOVLength"] == "40"
            return _Response(200, b"OK\n", {"Content-Type": "text/plain"})
        body = (
            b"Channel.0.Profile.2.EncodingType=H264\n"
            b"Channel.0.Profile.2.H265.GOVLength=40\n"
        )
        return _Response(200, body, {"Content-Type": "text/plain"})

    _install_session(monkeypatch, script)
    client = SunapiClient("127.0.0.1", port=80, username="ha", password="secret")
    flat = await client.apply_setting(
        "media.cgi",
        "videoprofile",
        "update",
        {"Channel": 0, "Profile": 2, "EncodingType": "H264", "H265.GOVLength": "40"},
    )
    await client.close()
    assert flat["Channel.0.Profile.2.EncodingType"] == "H264"
    assert calls[0]["action"] == "update"
    assert calls[1]["action"] == "view"


@pytest.mark.parametrize(
    ("submenu", "action", "cgi", "params", "readback"),
    [
        (
            "camera",
            "set",
            "image.cgi",
            {"Channel": 0, "CompensationMode": "WDR"},
            "Channel.0.CompensationMode=WDR",
        ),
        (
            "camera",
            "set",
            "image.cgi",
            {"Channel": 0, "WDRLevel": "4"},
            "Channel.0.WDRLevel=4",
        ),
        (
            "camera",
            "set",
            "image.cgi",
            {"Channel": 0, "Brightness": "40"},
            "Channel.0.Brightness=40",
        ),
        (
            "camera",
            "set",
            "image.cgi",
            {"Channel": 0, "Contrast": "30"},
            "Channel.0.Contrast=30",
        ),
        (
            "camera",
            "set",
            "image.cgi",
            {"Channel": 0, "Sharpness": "8"},
            "Channel.0.Sharpness=8",
        ),
        (
            "camera",
            "set",
            "image.cgi",
            {"Channel": 0, "Saturation": "20"},
            "Channel.0.Saturation=20",
        ),
        (
            "irled",
            "set",
            "image.cgi",
            {"Channel": 0, "Mode": "Auto"},
            "Channel.0.Mode=Auto",
        ),
        (
            "defog",
            "set",
            "image.cgi",
            {"Channel": 0, "Mode": "Manual"},
            "Channel.0.Mode=Manual",
        ),
        (
            "defog",
            "set",
            "image.cgi",
            {"Channel": 0, "Level": "6"},
            "Channel.0.Level=6",
        ),
        (
            "imageenhancements",
            "set",
            "image.cgi",
            {"Channel": 0, "DNRMode": "Manual"},
            "Channel.0.DNRMode=Manual",
        ),
        (
            "imageenhancements",
            "set",
            "image.cgi",
            {"Channel": 0, "DNRLevel": "12"},
            "Channel.0.DNRLevel=12",
        ),
        (
            "flip",
            "set",
            "image.cgi",
            {"Channel": 0, "HorizontalFlip": "True"},
            "Channel.0.HorizontalFlip=True",
        ),
        (
            "flip",
            "set",
            "image.cgi",
            {"Channel": 0, "VerticalFlip": "True"},
            "Channel.0.VerticalFlip=True",
        ),
        (
            "videoprofile",
            "update",
            "media.cgi",
            {"Channel": 0, "Profile": 2, "Resolution": "1920x1080"},
            "Channel.0.Profile.2.Resolution=1920x1080",
        ),
        (
            "videoprofile",
            "update",
            "media.cgi",
            {"Channel": 0, "Profile": 2, "FrameRate": "15"},
            "Channel.0.Profile.2.FrameRate=15",
        ),
        (
            "videoprofile",
            "update",
            "media.cgi",
            {"Channel": 0, "Profile": 2, "Bitrate": "4096"},
            "Channel.0.Profile.2.Bitrate=4096",
        ),
        (
            "videoprofile",
            "update",
            "media.cgi",
            {"Channel": 0, "Profile": 2, "H265.BitrateControlType": "CBR"},
            "Channel.0.Profile.2.H265.BitrateControlType=CBR",
        ),
        (
            "videoprofile",
            "update",
            "media.cgi",
            {"Channel": 0, "Profile": 2, "H265.WiseStream": "Medium"},
            "Channel.0.Profile.2.H265.WiseStream=Medium",
        ),
        (
            "wisestream",
            "set",
            "media.cgi",
            {"Channel": 0, "Mode": "High"},
            "Channel.0.Mode=High",
        ),
    ],
)
async def test_each_setting_is_written_and_read_back(
    monkeypatch, submenu, action, cgi, params, readback
) -> None:
    """Every allowed setting is posted, then the view body is returned."""
    seen = []

    def script(url, headers):
        seen.append(url.query["action"])
        if url.query["action"] == action:
            for key, value in params.items():
                assert url.query[key] == str(value)
            return _Response(200, b"OK\n", {"Content-Type": "text/plain"})
        return _Response(200, (readback + "\n").encode(), {"Content-Type": "text/plain"})

    _install_session(monkeypatch, script)
    client = SunapiClient("127.0.0.1", port=80, username="ha", password="secret")
    flat = await client.apply_setting(cgi, submenu, action, params)
    await client.close()
    key, value = readback.split("=", 1)
    assert flat[key] == value
    assert seen == [action, "view"]


async def test_two_writes_do_not_overlap(monkeypatch) -> None:
    """The second change waits until the first set and its readback finish."""
    order = []
    last_setting = ""

    def script(url, headers):
        nonlocal last_setting
        action = url.query["action"]
        if action == "set":
            last_setting = url.query.get("DayNightMode", url.query.get("Brightness", ""))
        order.append(action + ":" + (last_setting if action == "view" else url.query.get("DayNightMode", url.query.get("Brightness", ""))))
        if action == "view" and last_setting == "Color":
            return _Response(
                200, b"Channel.0.DayNightMode=Color\n", {"Content-Type": "text/plain"}
            )
        if action == "view":
            return _Response(
                200, b"Channel.0.Brightness=10\n", {"Content-Type": "text/plain"}
            )
        return _Response(200, b"OK\n", {"Content-Type": "text/plain"})

    _install_session(monkeypatch, script)
    client = SunapiClient("127.0.0.1", port=80, username="ha", password="secret")
    await client.apply_setting(
        "image.cgi", "camera", "set", {"Channel": 0, "DayNightMode": "Color"}
    )
    await client.apply_setting(
        "image.cgi", "camera", "set", {"Channel": 0, "Brightness": "10"}
    )
    await client.close()
    assert order == ["set:Color", "view:Color", "set:10", "view:10"]
