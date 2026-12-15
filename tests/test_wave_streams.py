"""Wave primary and secondary come from the server's stream list."""

from __future__ import annotations

from custom_components.hanwha_vision.hanwha_wave.streams import streams_from_wave


def test_encoder_index_maps_primary_and_secondary() -> None:
    """Index 0 is primary and index 1 is secondary. Profile numbers are read from the URL."""
    mapped = streams_from_wave(
        {
            "parameters": {
                "mediaStreams": [
                    {
                        "encoderIndex": 0,
                        "resolution": "3840x2160",
                        "url": "rtsp://192.0.2.50:554/0/profile2/media.smp",
                    },
                    {
                        "encoderIndex": 1,
                        "resolution": "640x360",
                        "url": "rtsp://192.0.2.50:554/0/profile4/media.smp",
                    },
                ]
            }
        }
    )
    assert [(item.role, item.profile_id, item.resolution) for item in mapped] == [
        ("main", 2, "3840x2160"),
        ("sub", 4, "640x360"),
    ]


def test_a_larger_secondary_stays_secondary() -> None:
    """Wave's primary and secondary are not swapped when the secondary picture is larger."""
    mapped = streams_from_wave(
        {
            "mediaStreams": [
                {"encoderIndex": 0, "resolution": "640x360"},
                {"encoderIndex": 1, "resolution": "3840x2160"},
            ],
            "streamUrls": {
                "0": "rtsp://192.0.2.50/profile4/media.smp",
                "1": "rtsp://192.0.2.50/profile2/media.smp",
            },
        }
    )
    assert mapped[0].role == "main"
    assert mapped[0].resolution == "640x360"
    assert mapped[0].profile_id == 4
    assert mapped[1].role == "sub"
    assert mapped[1].resolution == "3840x2160"
    assert mapped[1].profile_id == 2


def test_nx_stream_urls_use_1_for_primary_and_2_for_secondary() -> None:
    """NX REST streamUrls: key 1 is primary and key 2 is secondary.

    Key 1 must not be read as the secondary stream. That bound the
    secondary controls to the primary profile while the 480 picture
    stayed on the diagnostic.
    """
    mapped = streams_from_wave(
        {
            "url": "rtsp://192.168.1.40:554/0/profile2/media.smp",
            "parameters": {
                "mediaStreams": [
                    {"encoderIndex": 0, "resolution": "3536x3536"},
                    {"encoderIndex": 1, "resolution": "480x480"},
                ],
                "streamUrls": {
                    "1": "rtsp://192.168.1.40:554/0/profile2/media.smp",
                    "2": "rtsp://192.168.1.40:554/0/profile1/media.smp",
                },
            },
        }
    )
    assert [(item.role, item.profile_id, item.resolution) for item in mapped] == [
        ("main", 2, "3536x3536"),
        ("sub", 1, "480x480"),
    ]


def test_pnd_a9082rv_primary_is_profile2_even_when_both_are_4k() -> None:
    """BLACK SIDE Alfresco: Wave primary is profile2 and secondary is profile1."""
    mapped = streams_from_wave(
        {
            "id": "bab8d91d-4aed-b659-a704-40ed6c165e29",
            "primaryStream": "rtsp://192.168.1.213:554/0/profile2/media.smp",
            "secondaryStream": "rtsp://192.168.1.213:554/0/profile1/media.smp",
        }
    )
    assert [(item.role, item.profile_id, item.source_channel) for item in mapped] == [
        ("main", 2, 0),
        ("sub", 1, 0),
    ]
