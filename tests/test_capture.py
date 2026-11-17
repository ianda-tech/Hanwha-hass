"""The capture script stays read-only and redacts secrets."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from hanwha_sunapi.client import READ_ACTIONS
from hanwha_sunapi.models import DeviceInfo


def _capture_module():
    path = Path(__file__).resolve().parents[1] / "scripts" / "capture.py"
    spec = importlib.util.spec_from_file_location("hanwha_capture", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_capture_plan_is_read_only() -> None:
    """Every planned CGI action is a read."""
    module = _capture_module()
    assert module.CAPTURE_PLAN
    for step in module.CAPTURE_PLAN:
        assert step["action"] in READ_ACTIONS
    source = Path(module.__file__).read_text()
    assert "action=\"set\"" not in source
    assert "action=\"control\"" not in source
    assert "action=\"update\"" not in source
    assert "action=\"remove\"" not in source


def test_capture_redacts_serial_and_host() -> None:
    """The written document replaces the serial, MAC and address."""
    module = _capture_module()
    info = DeviceInfo(
        model="XNO-A9084R",
        serial_number="SYNTHETIC0001",
        mac_address="E4:30:22:00:00:01",
        device_name="Front gate",
    )
    document = {
        "calls": {"note": "serial SYNTHETIC0001 at 192.0.2.10"},
        "streamuri": [{"uri": "rtsp://192.0.2.10:554/profile2/media.smp"}],
    }
    redacted = module._redact_document(document, info, "192.0.2.10")
    rendered = str(redacted)
    assert "SYNTHETIC0001" not in rendered
    assert "192.0.2.10" not in rendered
    assert "E4:30:22:00:00:01" not in rendered
    assert redacted["device"]["model"] == "XNO-A9084R"
    assert redacted["device"]["serial_number"] == "**REDACTED**"
