"""Shared fixtures for integration tests."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from custom_components.hanwha_vision.hanwha_sunapi.models import (
    DeviceSnapshot,
    StreamEndpoint,
    select_main_and_sub,
)
from custom_components.hanwha_vision.hanwha_sunapi.parse import (
    alarms_from_flat,
    attribute_flags_from_xml,
    device_info_from_flat,
    flatten,
    object_types_from_flat,
    parse_key_value,
    policies_from_flat,
    profiles_from_flat,
    rules_from_flat,
    wiseai_from_flat,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"

PASSWORD = "secret-pass"


def load_snapshot() -> DeviceSnapshot:
    """Build the snapshot the coordinator would return from the fixtures."""
    device = device_info_from_flat(flatten(_json("deviceinfo.json")))
    profiles = profiles_from_flat(flatten(_json("videoprofile.json")))
    policies = policies_from_flat(flatten(_json("videoprofilepolicy.json")))
    rules = rules_from_flat(flatten(_json("eventsources_videoanalysis.json")))
    inputs, _outputs = alarms_from_flat(
        parse_key_value((FIXTURES / "alarminput.txt").read_text())
    )
    _inputs, outputs = alarms_from_flat(
        parse_key_value((FIXTURES / "alarmoutput.txt").read_text())
    )
    streams = [
        StreamEndpoint(
            channel=channel,
            role=role,
            profile_id=profile_id,
            uri=f"rtsp://192.0.2.10:554/profile{profile_id}/media.smp",
        )
        for channel, role, profile_id in select_main_and_sub(profiles, policies)
    ]
    return DeviceSnapshot(
        device=device,
        profiles=profiles,
        policies=policies,
        streams=streams,
        attribute_flags=attribute_flags_from_xml(
            (FIXTURES / "attributes.xml").read_text()
        ),
        wiseai=wiseai_from_flat(flatten(_json("opensdk_apps.json"))),
        rules=rules,
        alarm_inputs=inputs,
        alarm_outputs=outputs,
        object_types=object_types_from_flat(
            flatten(_json("eventsources_objectdetection.json"))
        ),
    )


def _json(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


class FakeSunapi:
    """In-memory SUNAPI client. No sockets, and no write methods."""

    probe_error: Exception | None = None
    failures_remaining: int = 0
    created: list[FakeSunapi] = []
    seed_views: dict | None = None
    seed_capabilities: dict | None = None
    writes: list = []

    def __init__(
        self,
        host: str,
        *,
        port: int = 80,
        username: str,
        password: str,
        use_ssl: bool = False,
        verify_ssl: bool = True,
    ) -> None:
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.use_ssl = use_ssl
        self.verify_ssl = verify_ssl
        self.closed = False
        self.checks = 0
        self.snapshot_calls = 0
        self.queue: asyncio.Queue = asyncio.Queue()
        self.auth_blocked = False
        self.collection_warnings: list[str] = []
        FakeSunapi.created.append(self)

    async def open(self) -> None:
        """Match the real client context."""

    async def close(self) -> None:
        """Record that setup tore the client down."""
        self.closed = True

    async def get_device_info(self):
        """Used by the config flow."""
        if FakeSunapi.probe_error is not None:
            raise FakeSunapi.probe_error
        return load_snapshot().device

    async def collect_snapshot(self) -> DeviceSnapshot:
        """Used by the coordinator."""
        snapshot = load_snapshot()
        if type(self).seed_views:
            snapshot.views = {
                key: dict(value) for key, value in type(self).seed_views.items()
            }
        if type(self).seed_capabilities:
            snapshot.capabilities = dict(type(self).seed_capabilities)
        return snapshot

    async def apply_setting(self, cgi, submenu, action, params):
        """Record a configuration write and echo it as the readback."""
        type(self).writes.append(
            {"cgi": cgi, "submenu": submenu, "action": action, "params": dict(params)}
        )
        views = type(self).seed_views or {}
        flat = dict(views.get(submenu, {}))
        channel = params.get("Channel", 0)
        profile = params.get("Profile")
        for key, value in params.items():
            if key in {"Channel", "Profile"}:
                continue
            if profile is None:
                flat[f"Channel.{channel}.{key}"] = str(value)
            else:
                flat[f"Channel.{channel}.Profile.{profile}.{key}"] = str(value)
        if type(self).seed_views is not None:
            type(self).seed_views[submenu] = flat
        return flat

    async def check_events(self):
        """Initial resync. Tests can force a few connection failures."""
        self.checks += 1
        if FakeSunapi.failures_remaining:
            FakeSunapi.failures_remaining -= 1
            from custom_components.hanwha_vision.hanwha_sunapi.errors import (
                SunapiConnectionError,
            )

            raise SunapiConnectionError("down")
        return []

    async def iter_events(self):
        """Yield whatever the test pushes, including exceptions."""
        while True:
            item = await self.queue.get()
            if item is None:
                return
            if isinstance(item, BaseException):
                raise item
            yield item

    async def get_snapshot(self, channel: int, profile: int | None = None) -> bytes:
        """A one-pixel JPEG marker."""
        self.snapshot_calls += 1
        return b"\xff\xd8\xff\xd9"

    def reset_auth_state(self) -> None:
        """No-op. A new client is created after reauth."""
        self.auth_blocked = False


def patch_sunapi(monkeypatch) -> type[FakeSunapi]:
    """Replace the real client in the integration and the config flow."""
    FakeSunapi.probe_error = None
    FakeSunapi.failures_remaining = 0
    FakeSunapi.created.clear()
    FakeSunapi.seed_views = None
    FakeSunapi.seed_capabilities = None
    FakeSunapi.writes = []
    monkeypatch.setattr(
        "custom_components.hanwha_vision.SunapiClient", FakeSunapi
    )
    monkeypatch.setattr(
        "custom_components.hanwha_vision.config_flow.SunapiClient", FakeSunapi
    )
    return FakeSunapi
