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


def test_a_larger_secondary_is_swapped_onto_main() -> None:
    """The bigger picture stays on the primary entity even if Wave numbered it second."""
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
    assert mapped[0].resolution == "3840x2160"
    assert mapped[0].profile_id == 2
    assert mapped[1].role == "sub"
    assert mapped[1].resolution == "640x360"
