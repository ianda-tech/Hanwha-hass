"""Multipart framing, including bodies split across small chunks."""

from __future__ import annotations

import json

from hanwha_sunapi.events import iter_multipart, parse_event_document


async def _chunks(payload: bytes, size: int):
    for index in range(0, len(payload), size):
        yield payload[index : index + size]


async def test_fragmented_multipart_skips_empty_keepalive() -> None:
    """A boundary split across 5-byte reads still yields both parts."""
    document = {
        "EventStatus": [
            {
                "EventName": "MotionDetection",
                "Time": "2020-04-21T14:20:59.336+00:00",
                "Source": {"Channel": 0},
                "Data": {"State": True},
            }
        ]
    }
    encoded = json.dumps(document).encode()
    payload = (
        b"preamble\r\n"
        b"--frame\r\n"
        b"Content-Type: application/json\r\n"
        b"\r\n" + encoded + b"\r\n"
        b"--frame\r\n"
        b"\r\n"
        b"\r\n"
        b"--frame\r\n"
        b"Content-Type: text/plain\r\n"
        b"\r\n"
        b"Channel.0.VideoAnalytics.Intrusion=True\r\n"
        b"--frame--\r\n"
    )
    parts = [
        (headers, body)
        async for headers, body in iter_multipart(_chunks(payload, 5), b"frame")
    ]
    assert len(parts) == 3
    assert parts[1][1].strip() == b""
    motion = parse_event_document(parts[0][1], parts[0][0]["content-type"])
    intrusion = parse_event_document(parts[2][1], parts[2][0]["content-type"])
    assert motion[0].kind == "motion"
    assert motion[0].state is True
    assert intrusion[0].kind == "intrusion"
    assert intrusion[0].state is True


def test_parse_event_document_ignores_blank() -> None:
    """Keep-alive parts are not events."""
    assert parse_event_document(b" \r\n", "text/plain") == []
