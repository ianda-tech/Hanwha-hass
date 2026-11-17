#!/usr/bin/env python3
"""Read-only SUNAPI capture for later fixture replacement.

Run on a machine that can reach the camera. Credentials come from the
environment, never from the command line:

    export HV_USER=ha
    export HV_PASS='the password'
    python scripts/capture.py --host 192.168.42.189 --duration 180

The script only calls view, check and monitordiff. It will not change a
setting, a password, or an image profile. Serial numbers, MAC addresses and
the camera address are redacted in the JSON file.

HTTP 490 stops the script immediately. Do not run it again until the camera
clears the lockout.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "hanwha_vision"
if str(COMPONENT) not in sys.path:
    sys.path.insert(0, str(COMPONENT))

from hanwha_sunapi.client import READ_ACTIONS, SunapiClient  # noqa: E402
from hanwha_sunapi.errors import (  # noqa: E402
    SunapiAccountLocked,
    SunapiAuthError,
    SunapiConnectionError,
    SunapiError,
)
from hanwha_sunapi.redact import REDACTED, redact_tree  # noqa: E402

# Every call below is a read. Tests assert each action is in READ_ACTIONS.
CAPTURE_PLAN = (
    {"cgi": "system.cgi", "submenu": "deviceinfo", "action": "view"},
    {"cgi": "media.cgi", "submenu": "videoprofile", "action": "view"},
    {"cgi": "media.cgi", "submenu": "videoprofilepolicy", "action": "view"},
    {"cgi": "eventstatus.cgi", "submenu": "eventstatus", "action": "check"},
    {"cgi": "eventsources.cgi", "submenu": "videoanalysis2", "action": "view"},
    {"cgi": "eventsources.cgi", "submenu": "objectdetection", "action": "view"},
    {"cgi": "eventsources.cgi", "submenu": "audioanalysis", "action": "view"},
    {"cgi": "eventsources.cgi", "submenu": "tamperingdetection", "action": "view"},
    {"cgi": "opensdk.cgi", "submenu": "apps", "action": "view"},
    {"cgi": "io.cgi", "submenu": "alarminput", "action": "view"},
    {"cgi": "io.cgi", "submenu": "alarmoutput", "action": "view"},
)


def _assert_plan_is_read_only() -> None:
    for step in CAPTURE_PLAN:
        if step["action"] not in READ_ACTIONS:
            raise RuntimeError(f"Refusing capture step {step}")


async def _read(client: SunapiClient, **kwargs):
    try:
        result = await client.request(**kwargs)
    except SunapiAccountLocked:
        raise
    except SunapiAuthError:
        raise
    except SunapiError as err:
        return {"error": type(err).__name__}
    body: dict = {"status": result.status}
    if result.payload is not None:
        body["json"] = result.payload
    elif result.text and result.text.lstrip().startswith("<"):
        body["xml"] = result.text
    else:
        body["text"] = result.text
    return body


async def capture(client: SunapiClient, duration: int) -> dict:
    """Collect device info, URIs and a slice of the event stream."""
    _assert_plan_is_read_only()
    document: dict = {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "note": (
            "Read-only SUNAPI capture. Serials, MAC addresses and the host "
            "are redacted. Replace the synthetic fixtures with this file only "
            "after reviewing it."
        ),
        "calls": {},
    }
    for step in CAPTURE_PLAN:
        key = f"{step['cgi']}:{step['submenu']}"
        params = {"Channel": 0} if step["submenu"] == "objectdetection" else None
        document["calls"][key] = await _read(
            client,
            cgi=step["cgi"],
            submenu=step["submenu"],
            action=step["action"],
            params=params,
            permission_error_on_401=True,
        )
    document["calls"]["attributes.cgi"] = await _read(
        client,
        cgi="attributes.cgi",
        path_suffix="attributes",
        accept="application/xml,text/xml",
        permission_error_on_401=True,
    )
    text_check = await _read(
        client,
        cgi="eventstatus.cgi",
        submenu="eventstatus",
        action="check",
        accept="text/plain",
    )
    document["calls"]["eventstatus.cgi:eventstatus:text"] = text_check

    info = await client.get_device_info()
    profiles = []
    try:
        profiles = await client.get_video_profiles()
    except SunapiError as err:
        document["profile_error"] = type(err).__name__
    uris = []
    for profile in profiles:
        try:
            uri = await client.get_stream_uri(
                profile.channel, profile.profile_id, nvr=info.is_nvr
            )
        except SunapiError as err:
            uris.append(
                {
                    "channel": profile.channel,
                    "profile_id": profile.profile_id,
                    "error": type(err).__name__,
                }
            )
            continue
        uris.append(
            {
                "channel": profile.channel,
                "profile_id": profile.profile_id,
                "uri": uri,
            }
        )
    document["streamuri"] = uris

    events = []
    try:
        async with asyncio.timeout(duration):
            async for event in client.iter_events():
                events.append(
                    {
                        "event_name": event.event_name,
                        "kind": event.kind,
                        "channel": event.channel,
                        "state": event.state,
                        "rule_id": event.rule_id,
                        "sub_type": event.sub_type,
                        "time": (
                            event.occurred_at.isoformat() if event.occurred_at else None
                        ),
                        "attributes": event.attributes,
                    }
                )
    except TimeoutError:
        pass
    except SunapiAccountLocked:
        raise
    except SunapiError as err:
        document["monitordiff_error"] = type(err).__name__
    document["monitordiff"] = events
    return _redact_document(document, info, client.host)


def _redact_document(document: dict, info, host: str) -> dict:
    replacements = {host: "CAMERA"}
    if info.serial_number:
        replacements[info.serial_number] = "SERIAL"
    if info.mac_address:
        replacements[info.mac_address] = "MAC"
        compact = info.mac_address.replace(":", "").replace("-", "")
        replacements[compact] = "MAC"
        replacements[compact.lower()] = "MAC"
    redacted = redact_tree(document, replacements)
    redacted["device"] = {
        "model": info.model,
        "device_type": info.device_type,
        "device_name": info.device_name,
        "firmware_version": info.firmware_version,
        "cgi_version": info.cgi_version,
        "onvif_version": info.onvif_version,
        "opensdk_version": info.opensdk_version,
        "serial_number": REDACTED,
        "mac_address": REDACTED,
    }
    return redacted


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, help="Camera IP or hostname")
    parser.add_argument("--port", type=int, default=80)
    parser.add_argument("--use-ssl", action="store_true")
    parser.add_argument(
        "--insecure",
        action="store_true",
        help="Do not verify the TLS certificate",
    )
    parser.add_argument(
        "--duration",
        type=int,
        default=180,
        help="Seconds of monitordiff to record (1-600)",
    )
    parser.add_argument(
        "--output",
        default="hanwha-capture.json",
        help="Where to write the redacted JSON",
    )
    return parser


async def _main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    if args.duration < 1 or args.duration > 600:
        print("Duration must be between 1 and 600 seconds.", file=sys.stderr)
        return 1
    username = os.environ.get("HV_USER")
    password = os.environ.get("HV_PASS")
    if not username or not password:
        print(
            "Set HV_USER and HV_PASS in the environment. Do not pass them as arguments.",
            file=sys.stderr,
        )
        return 1
    client = SunapiClient(
        args.host,
        port=args.port,
        username=username,
        password=password,
        use_ssl=args.use_ssl,
        verify_ssl=not args.insecure,
    )
    try:
        document = await capture(client, args.duration)
    except SunapiAccountLocked:
        print(
            "The camera blocked this account (HTTP 490). "
            "The script stopped and will not try again. "
            "Wait for the lockout to clear before another attempt.",
            file=sys.stderr,
        )
        return 2
    except SunapiAuthError:
        print(
            "The camera rejected the credentials. They were not retried.",
            file=sys.stderr,
        )
        return 3
    except SunapiConnectionError:
        print(f"Could not reach {args.host}:{args.port}.", file=sys.stderr)
        return 4
    finally:
        await client.close()
    output = Path(args.output)
    output.write_text(json.dumps(document, indent=2), encoding="utf-8")
    print(
        f"Wrote {output} with {len(document.get('monitordiff', []))} events. "
        "Serial, MAC and host are redacted. Do not commit the file until you "
        "have checked it."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main(sys.argv[1:])))
