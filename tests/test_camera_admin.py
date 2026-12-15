"""Admin override and the Sync time button category."""

from __future__ import annotations

import inspect
from types import SimpleNamespace

from custom_components.hanwha_vision.button import HanwhaSyncTimeButton
from custom_components.hanwha_vision.config_flow import _admin_options
from custom_components.hanwha_vision.const import (
    OPT_CAMERA_ADMIN_ID,
    OPT_CAMERA_ADMIN_PASSWORD,
    OPT_CAMERA_ADMIN_USER,
)
from custom_components.hanwha_vision.hanwha_wave.client import WaveDevice
from custom_components.hanwha_vision.hanwha_wave.facade import sunapi_login


def _device() -> WaveDevice:
    return WaveDevice(
        "bab8d91d-4aed-b659-a704-40ed6c165e29",
        "6. Alfresco",
        "http://192.168.1.213/",
        None,
        "PND-A9082RV",
        "Hanwha",
        "srv",
        "viewer",
        "viewer-secret",
        None,
    )


def test_an_admin_override_replaces_the_wave_account() -> None:
    """A per-camera admin account wins. The Wave viewer account is the fallback."""
    device = _device()
    entry = SimpleNamespace(options={}, data={"camera_username": "shared", "camera_password": "shared-secret"})
    assert sunapi_login(entry, device)[:2] == ("viewer", "viewer-secret")
    entry.options = {
        "camera_admins": {
            device.device_id: {"username": "admin", "password": "admin-secret"}
        }
    }
    assert sunapi_login(entry, device) == ("admin", "admin-secret", True)


def test_a_blank_password_keeps_the_saved_one() -> None:
    """Resaving options does not wipe the stored admin password."""
    saved = _admin_options(
        {OPT_CAMERA_ADMIN_PASSWORD: "kept"},
        {
            OPT_CAMERA_ADMIN_ID: "",
            OPT_CAMERA_ADMIN_USER: "admin",
            OPT_CAMERA_ADMIN_PASSWORD: "",
        },
    )
    assert saved[OPT_CAMERA_ADMIN_PASSWORD] == "kept"
    assert saved[OPT_CAMERA_ADMIN_USER] == "admin"


def test_sync_time_is_a_diagnostic_button() -> None:
    """The button sits with Clock drift, and its entity id is unchanged."""
    source = inspect.getsource(HanwhaSyncTimeButton)
    assert "EntityCategory.DIAGNOSTIC" in source
    assert '_attr_translation_key = "sync_time"' in source
    assert "_sync_time" in source
