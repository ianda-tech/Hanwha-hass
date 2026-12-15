"""Parse SUNAPI text, JSON and XML without assuming one firmware shape."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any
from yarl import URL

from .models import (
    AnalyticsRule,
    DeviceInfo,
    ProfilePolicy,
    VideoProfile,
)

_PROFILE_FIELD = re.compile(
    r"^channel\.(\d+)\.profile\.(\d+)\.([a-z0-9]+)$",
    re.IGNORECASE,
)
_POLICY_FIELD = re.compile(
    r"^channel\.(\d+)\.(defaultprofile|recordprofile|eventprofile|liveprofile|networkprofile)$",
    re.IGNORECASE,
)
_LINE_NAME = re.compile(r"^channel\.(\d+)\.line\.(\d+)\.name$", re.IGNORECASE)
_AREA_NAME = re.compile(
    r"^channel\.(\d+)\.(?:definedarea|area|roi|loitering|entering|exiting|appearing|ivaarea)\.(\d+)\.name$",
    re.IGNORECASE,
)
_OBJECT_AREA_NAME = re.compile(
    r"^channel\.(\d+)\.(?:objectdetection|detectionarea)\.(?:roi\.)?(\d+)\.name$",
    re.IGNORECASE,
)
_ALARM = re.compile(r"alarm(input|output)\.(\d+)", re.IGNORECASE)
_ERROR_CODE = re.compile(r"Error\s*Code:\s*(\d+)", re.IGNORECASE)
_ERROR_DETAIL = re.compile(r"Details:\s*(.+)", re.IGNORECASE)

_MODE_KIND = {
    "passing": "line_crossing",
    "linecrossing": "line_crossing",
    "intrusion": "intrusion",
    "entering": "enter",
    "enter": "enter",
    "exiting": "exit",
    "exit": "exit",
    "appearing": "appear",
    "appear": "appear",
    "disappearing": "disappear",
    "loitering": "loitering",
    "loiter": "loitering",
    "tailgating": "tailgating",
    "tailgate": "tailgating",
    "socialdistancing": "tailgating",
    "iva": "intrusion",
}


def parse_key_value(text: str) -> dict[str, str]:
    """Parse a SUNAPI ``key=value`` body. Lines without '=' are ignored."""
    data: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.upper() == "NG" or "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip()
    return data


def flatten(value: Any, prefix: str = "") -> dict[str, str]:
    """Flatten nested JSON into dotted keys matching the text response."""
    if isinstance(value, dict):
        flat: dict[str, str] = {}
        for key, item in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            flat.update(flatten(item, path))
        return flat
    if isinstance(value, list):
        flat = {}
        for index, item in enumerate(value):
            path = f"{prefix}.{index}" if prefix else str(index)
            flat.update(flatten(item, path))
        return flat
    if not prefix:
        return {}
    if value is None:
        return {prefix: ""}
    return {prefix: str(value)}


def parse_body(
    content: bytes, content_type: str = ""
) -> tuple[Any, str, dict[str, str]]:
    """Return ``(json_or_none, text, flat_keys)`` for a SUNAPI body."""
    if not content:
        return None, "", {}
    stripped = content.lstrip()
    ctype = content_type.lower()
    looks_json = "json" in ctype or stripped.startswith((b"{", b"["))
    looks_xml = "xml" in ctype or stripped.startswith(b"<")
    text = content.decode("utf-8", errors="replace")
    if looks_json:
        import json

        try:
            payload = json.loads(text)
        except ValueError:
            return None, text, parse_key_value(text)
        if isinstance(payload, (dict, list)):
            return payload, text, flatten(payload)
        return payload, text, {}
    if looks_xml:
        return None, text, {}
    return None, text, parse_key_value(text)


def error_from_payload(
    status: int, text: str, payload: Any
) -> tuple[int | None, str | None]:
    """Return ``(code, detail)`` when the body describes a failure."""
    if isinstance(payload, dict):
        response = str(payload.get("Response", ""))
        error = payload.get("Error")
        failed = response.lower() == "fail" or isinstance(error, dict)
        if failed:
            code: int | None = None
            detail: str | None = None
            if isinstance(error, dict):
                raw_code = error.get("Code", error.get("ErrorCode"))
                raw_detail = error.get("Details", error.get("Detail"))
                code = _optional_int(raw_code)
                if raw_detail is not None:
                    detail = str(raw_detail)
            if code is None and status >= 400:
                code = status
            return code, detail
    stripped = text.strip()
    if stripped.upper().startswith("NG") or "Error Code:" in stripped:
        match = _ERROR_CODE.search(stripped)
        detail_match = _ERROR_DETAIL.search(stripped)
        code = int(match.group(1)) if match else (status if status >= 400 else None)
        detail = detail_match.group(1).strip() if detail_match else stripped
        return code, detail
    if status >= 400:
        return status, stripped[:300] or None
    return None, None


def device_info_from_flat(flat: dict[str, str]) -> DeviceInfo:
    """Build device info from flattened deviceinfo keys."""
    return DeviceInfo(
        model=_lookup(flat, "Model"),
        serial_number=_lookup(flat, "SerialNumber"),
        firmware_version=_lookup(flat, "FirmwareVersion"),
        device_type=_lookup(flat, "DeviceType"),
        mac_address=_lookup(flat, "ConnectedMACAddress", "MACAddress", "MAC"),
        cgi_version=_lookup(flat, "CGIVersion"),
        onvif_version=_lookup(flat, "ONVIFVersion"),
        opensdk_version=_lookup(flat, "OpenSDKVersion"),
        device_name=_lookup(flat, "DeviceName"),
    )


_PROFILE_LEAVES = frozenset(
    {
        "name",
        "encodingtype",
        "resolution",
        "framerate",
        "bitrate",
        "bitratecontroltype",
        "govlength",
        "wisestream",
        "wisestreammode",
    }
)
_IMAGE_LEAVES = frozenset(
    {
        "daynightmode",
        "compensationmode",
        "wdrlevel",
        "wdrmode",
        "brightness",
        "contrast",
        "sharpness",
        "saturation",
        "defogmode",
        "defoglevel",
        "irmode",
        "ledmode",
        "irledmode",
        "mode",
        "level",
        "horizontalflip",
        "verticalflip",
        "rotate",
        "dnrmode",
        "dnrlevel",
        "ssnrmode",
        "ssnrlevel",
        "noisereduction",
        "noisereductionmode",
        "noisereductionlevel",
        "exposuremode",
        "agcmode",
        "agclevel",
        "shutter",
        "shutterspeed",
        "iris",
        "irismode",
    }
)
_POLICY_LEAVES = frozenset(
    {
        "defaultprofile",
        "recordprofile",
        "eventprofile",
        "liveprofile",
        "networkprofile",
    }
)
_CODEC_NODES = frozenset({"h264", "h265", "mjpeg", "mpeg4"})


def normalize_flat(flat: dict[str, str]) -> dict[str, str]:
    """Add ``Channel.N`` aliases for CGI 2.6 JSON lists.

    A JSON body such as ``VideoProfiles[0].Profile = 1`` does not use the
    text form ``Channel.0.Profile.1.EncodingType``. Both shapes are kept.
    """
    result = dict(flat)
    groups: dict[str, dict[str, str]] = {}
    for key, value in flat.items():
        parent, separator, leaf = key.rpartition(".")
        if not separator:
            continue
        groups.setdefault(parent, {})[leaf] = value

    def _inherited(parent: str, *names: str) -> int | None:
        current = parent
        while current:
            found = _int_field(groups.get(current, {}), *names)
            if found is not None:
                return found
            if "." not in current:
                break
            current = current.rsplit(".", 1)[0]
        return None

    for parent, fields in groups.items():
        channel = _int_field(fields, "Channel")
        if channel is None:
            channel = _inherited(parent.rsplit(".", 1)[0] if "." in parent else "", "Channel")
        profile_id = _int_field(fields, "Profile", "ProfileID")
        if profile_id is None:
            profile_id = _inherited(
                parent.rsplit(".", 1)[0] if "." in parent else "",
                "Profile",
                "ProfileID",
            )
        codec = parent.rsplit(".", 1)[-1]
        codec_prefix = codec if codec.lower() in _CODEC_NODES else None
        if channel is None and profile_id is None:
            continue
        if channel is None:
            channel = 0
        for leaf, value in fields.items():
            if leaf.lower() in {"channel", "profile", "profileid"} or value == "":
                continue
            leaf_name = f"{codec_prefix}.{leaf}" if codec_prefix else leaf
            lowered = leaf.lower()
            if profile_id is not None and (
                lowered in _PROFILE_LEAVES or codec_prefix is not None
            ):
                alias = f"Channel.{channel}.Profile.{profile_id}.{leaf_name}"
                result.setdefault(alias, value)
            elif profile_id is None and lowered in _IMAGE_LEAVES | _POLICY_LEAVES:
                result.setdefault(f"Channel.{channel}.{leaf_name}", value)
    return result


def _int_field(fields: dict[str, str], *names: str) -> int | None:
    wanted = {name.lower() for name in names}
    for key, value in fields.items():
        if key.lower() in wanted:
            return _optional_int(value)
    return None


def profiles_from_flat(flat: dict[str, str]) -> list[VideoProfile]:
    """Build video profiles from dotted profile keys."""
    flat = normalize_flat(flat)
    found: dict[tuple[int, int], dict[str, str]] = {}
    for key, value in flat.items():
        match = _PROFILE_FIELD.match(key)
        if not match:
            continue
        channel = int(match.group(1))
        profile_id = int(match.group(2))
        field = match.group(3).lower()
        found.setdefault((channel, profile_id), {})[field] = value
    profiles: list[VideoProfile] = []
    for (channel, profile_id), fields in sorted(found.items()):
        profiles.append(
            VideoProfile(
                channel=channel,
                profile_id=profile_id,
                name=fields.get("name") or None,
                encoding=fields.get("encodingtype") or None,
                resolution=fields.get("resolution") or None,
                frame_rate=fields.get("framerate") or None,
                bitrate=fields.get("bitrate") or None,
            )
        )
    return profiles


def policies_from_flat(flat: dict[str, str]) -> list[ProfilePolicy]:
    """Build profile policy records."""
    flat = normalize_flat(flat)
    found: dict[int, dict[str, int | None]] = {}
    for key, value in flat.items():
        match = _POLICY_FIELD.match(key)
        if not match:
            continue
        channel = int(match.group(1))
        found.setdefault(channel, {})[match.group(2).lower()] = _optional_int(value)
    policies: list[ProfilePolicy] = []
    for channel, fields in sorted(found.items()):
        policies.append(
            ProfilePolicy(
                channel=channel,
                default_profile=fields.get("defaultprofile"),
                record_profile=fields.get("recordprofile"),
                event_profile=fields.get("eventprofile"),
                live_profile=fields.get("liveprofile"),
                network_profile=fields.get("networkprofile"),
            )
        )
    return policies


def stream_uri_from_flat(
    flat: dict[str, str],
    text: str,
    *,
    channel: int | None = None,
    profile_id: int | None = None,
) -> str | None:
    """Return the RTSP URI for the requested profile.

    A camera sometimes lists every profile in one response. The first URI is
    then the main profile, and the sub stream would play the wrong one.
    """
    wanted: list[str] = []
    others: list[str] = []
    for key, value in flat.items():
        if not value.lower().startswith("rtsp:"):
            continue
        leaf = key.rsplit(".", 1)[-1].lower()
        if leaf not in {"uri", "streamuri"} and "uri" not in leaf:
            continue
        if _key_matches_profile(key, channel, profile_id) or (
            profile_id is not None and f"profile{profile_id}" in value.lower()
        ):
            wanted.append(value)
        else:
            others.append(value)
    if wanted:
        return wanted[0]
    if profile_id is None and others:
        return others[0]
    for token in text.split():
        if token.lower().startswith("rtsp:") and (
            profile_id is None or f"profile{profile_id}" in token.lower()
        ):
            return token.strip()
    if profile_id is None and others:
        return others[0]
    return None


def _key_matches_profile(key: str, channel: int | None, profile_id: int | None) -> bool:
    if profile_id is None:
        return False
    lowered = key.lower()
    if f"profile.{profile_id}." not in lowered and not lowered.endswith(
        f"profile.{profile_id}"
    ):
        return False
    if channel is None:
        return True
    return f"channel.{channel}." in lowered


def canonical_rtsp(
    host: str,
    channel: int,
    profile_id: int,
    *,
    multi: bool,
    nvr: bool,
    port: int = 554,
) -> str:
    """Build the RTSP path Hanwha documents for this profile.

    A single sensor uses ``/profileN/media.smp``. A multi-sensor camera puts
    the sensor number first, starting at 0. An NVR uses ``LiveChannel``.
    """
    if nvr:
        return f"rtsp://{host}:{port}/LiveChannel/{channel}/media.smp/profile={profile_id}"
    if multi:
        return f"rtsp://{host}:{port}/{channel}/profile{profile_id}/media.smp"
    return f"rtsp://{host}:{port}/profile{profile_id}/media.smp"


def align_rtsp(
    uri: str | None,
    *,
    host: str,
    channel: int,
    profile_id: int,
    multi: bool,
    nvr: bool,
) -> str:
    """Keep a camera URI when it already names this profile, else build one."""
    fallback = canonical_rtsp(
        host, channel, profile_id, multi=multi, nvr=nvr
    )
    if not uri or not uri.lower().startswith("rtsp:"):
        return fallback
    lowered = uri.lower()
    if nvr:
        if f"/livechannel/{channel}/" in lowered and f"profile={profile_id}" in lowered:
            return uri
        return fallback
    if f"profile{profile_id}" not in lowered and f"profile={profile_id}" not in lowered:
        return fallback
    if multi and f"/{channel}/" not in URL(uri).path:
        path = URL(uri).path
        marker = path.lower().find("/profile")
        if marker >= 0:
            return str(URL(uri).with_path(f"/{channel}{path[marker:]}"))
        return fallback
    return uri


def rules_from_flat(flat: dict[str, str]) -> list[AnalyticsRule]:
    """Read IVA line and area names when the camera exposes them."""
    rules: list[AnalyticsRule] = []
    modes = {_lower_key(key): value for key, value in flat.items()}
    for key, value in flat.items():
        if not value.strip():
            continue
        line = _LINE_NAME.match(key)
        if line:
            channel = int(line.group(1))
            rule_id = line.group(2)
            mode_key = f"channel.{channel}.line.{rule_id}.mode"
            kind = _MODE_KIND.get(
                _compact_mode(modes.get(mode_key, "")), "line_crossing"
            )
            if "tailgat" in value.lower():
                kind = "tailgating"
            rules.append(
                AnalyticsRule(
                    channel=channel, kind=kind, rule_id=rule_id, name=value.strip()
                )
            )
            continue
        area = _AREA_NAME.match(key)
        if area:
            channel = int(area.group(1))
            rule_id = area.group(2)
            mode_key = f"channel.{channel}.definedarea.{rule_id}.mode"
            alt_key = f"channel.{channel}.area.{rule_id}.mode"
            mode = modes.get(mode_key) or modes.get(alt_key) or ""
            token = key.split(".")[2].lower()
            default = {
                "loitering": "loitering",
                "entering": "enter",
                "exiting": "exit",
                "appearing": "appear",
            }.get(token, "intrusion")
            kind = _MODE_KIND.get(_compact_mode(mode), default)
            if "tailgat" in value.lower():
                kind = "tailgating"
            rules.append(
                AnalyticsRule(
                    channel=channel, kind=kind, rule_id=rule_id, name=value.strip()
                )
            )
            continue
        detected = _OBJECT_AREA_NAME.match(key)
        if detected:
            rules.append(
                AnalyticsRule(
                    channel=int(detected.group(1)),
                    kind="person",
                    rule_id=detected.group(2),
                    name=value.strip(),
                )
            )
    return _unique_rules(rules)


def _unique_rules(rules: list[AnalyticsRule]) -> list[AnalyticsRule]:
    """Keep the first named rule for each channel, kind and index."""
    seen: set[tuple[int, str, str]] = set()
    unique: list[AnalyticsRule] = []
    for rule in rules:
        key = (rule.channel, rule.kind, rule.rule_id)
        if key in seen:
            continue
        seen.add(key)
        unique.append(rule)
    return unique


def alarms_from_flat(flat: dict[str, str]) -> tuple[list[int], list[int]]:
    """Return sorted alarm input and output indexes."""
    inputs: set[int] = set()
    outputs: set[int] = set()
    for key in flat:
        match = _ALARM.search(key)
        if not match:
            continue
        index = int(match.group(2))
        if index <= 0:
            continue
        if match.group(1).lower() == "input":
            inputs.add(index)
        else:
            outputs.add(index)
    return sorted(inputs), sorted(outputs)


_AI_APP_NAMES = {"wiseai", "wiseaiapp", "aianalytics", "wisenetai"}
_AI_MODEL = re.compile(
    r"^(?:XNO|XNF|XND|XNV|XNB|PNM|PND|PNV|TNO|TNF)-A\d",
    re.IGNORECASE,
)
_APP_NAME_LEAVES = {"appid", "appname", "applicationname", "application", "name"}
_STATUS_LEAVES = ("Status", "AppStatus", "State")
_VERSION_LEAVES = ("Version", "AppVersion", "VersionNumber")
_RUNNING_WORDS = {"running", "run", "start", "started", "starting", "active", "on", "true"}


def _status_kind(status: str) -> str:
    """Map Open SDK status text, including ``Running...``, onto running or stopped."""
    compact = re.sub(r"[^a-z]", "", status.lower())
    if compact in _RUNNING_WORDS or compact.startswith("running") or compact.startswith("start"):
        return "running"
    return "stopped"


def wiseai_from_flat(flat: dict[str, str]) -> dict[str, str] | None:
    """Return a WiseAI Open SDK app when the camera lists one.

    Open SDK 25 and 26 use AppID, AppName or ApplicationName, and a status
    such as ``Running...``. The match ignores case. Built-in is decided later,
    only when no app row exists.
    """
    status: str | None = None
    version: str | None = None
    app_id: str | None = None
    app_prefixes: list[str] = []
    for key, value in flat.items():
        if not value or not value.strip():
            continue
        leaf = key.rsplit(".", 1)[-1].lower()
        compact = re.sub(r"[^a-z0-9]", "", value.strip().lower())
        if leaf in _APP_NAME_LEAVES and compact in _AI_APP_NAMES:
            prefix = key.rsplit(".", 1)[0] if "." in key else ""
            app_prefixes.append(prefix)
            app_id = app_id or value.strip()
    for prefix in app_prefixes:
        for leaf in _STATUS_LEAVES:
            status = status or _prefixed(flat, prefix, leaf)
        for leaf in _VERSION_LEAVES:
            version = version or _prefixed(flat, prefix, leaf)
        app_id = app_id or _prefixed(flat, prefix, "AppID") or _prefixed(
            flat, prefix, "AppName"
        )
    if not app_id and not status:
        return None
    found: dict[str, str] = {"installed": "true", "status_kind": _status_kind(status or "")}
    if status:
        found["status"] = status
    if version:
        found["version"] = version
    if app_id:
        found["app_id"] = app_id
    return found


def wiseai_install_state(model: str | None, wiseai: dict[str, str] | None) -> str:
    """Running, stopped, not_installed, or built_in.

    X series AI models such as the XNF-A9014R ship WiseAI in the firmware.
    An Open SDK app with the same name is a package that can be stopped.
    """
    if wiseai and wiseai.get("installed") == "true":
        return "running" if wiseai.get("status_kind") == "running" else "stopped"
    if model and _AI_MODEL.match(model):
        return "built_in"
    return "not_installed"


def object_types_from_flat(flat: dict[str, str]) -> list[str]:
    """Return configured object classes, preserving the camera's names."""
    types: list[str] = []
    for key, value in flat.items():
        if key.rsplit(".", 1)[-1].lower() != "objecttypes":
            continue
        for part in value.split(","):
            name = part.strip()
            if name and name not in types:
                types.append(name)
    return types


def attribute_flags_from_xml(text: str) -> dict[str, str]:
    """Pull a few capability values out of ``attributes.cgi`` XML."""
    if not text.strip():
        return {}
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return {}
    wanted = {
        "maxalarmoutput": "MaxAlarmOutput",
        "maxalarminput": "MaxAlarmInput",
        "opensdk": "OpenSDK",
        "mqtt": "MQTT",
    }
    flags: dict[str, str] = {}
    for element in root.iter():
        name = element.tag.rsplit("}", 1)[-1]
        named = element.attrib.get("name") or name
        key = wanted.get(named.lower()) or wanted.get(name.lower())
        text = (element.text or "").strip() or element.attrib.get("value", "").strip()
        if key and text:
            flags[key] = text
    return flags


def _lookup(flat: dict[str, str], *names: str) -> str | None:
    wanted = {name.lower() for name in names}
    for key, value in flat.items():
        if not value or not value.strip():
            continue
        leaf = key.rsplit(".", 1)[-1].lower()
        if leaf in wanted:
            return value.strip()
    return None


def _prefixed(flat: dict[str, str], prefix: str, leaf: str) -> str | None:
    target = leaf.lower() if not prefix else f"{prefix}.{leaf}".lower()
    for key, value in flat.items():
        if key.lower() == target and value.strip():
            return value.strip()
    return None


def _lower_key(key: str) -> str:
    return key.lower()


def _compact_mode(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.strip().lower())


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None
