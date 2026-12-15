"""Year-2000 event times and WiseAI status on an X series AI camera."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from custom_components.hanwha_vision.clock import assess_clock, parse_event_time, posix_timezone
from custom_components.hanwha_vision.hanwha_sunapi.parse import (
    flatten,
    wiseai_from_flat,
    wiseai_install_state,
)
import json
from pathlib import Path


def test_a_year_2000_stamp_is_the_camera_clock() -> None:
    """The parser keeps 2000. The sensor then uses the time the event arrived."""
    reported = parse_event_time("2000-01-02T12:15:00+11:00")
    assert reported is not None
    assert reported.year == 2000
    assert reported.hour == 12
    received = datetime(2026, 12, 15, 12, 15, tzinfo=timezone.utc)
    stored, drift, wrong = assess_clock(reported, received)
    assert wrong is True
    assert stored == received
    assert drift is not None
    assert abs(drift) > timedelta(days=365)
    assert parse_event_time("13:50:00") is None


def test_a_current_stamp_is_kept() -> None:
    """The XNF-A9014R event from a few seconds ago stays on that timestamp."""
    received = datetime(2026, 12, 15, 2, 50, 8, tzinfo=timezone.utc)
    reported = parse_event_time("2026-12-15T02:50:00+00:00")
    stored, _drift, wrong = assess_clock(reported, received)
    assert wrong is False
    assert stored == reported


def test_sydney_posix_offset_is_inverted() -> None:
    """POSIX GMT-11 means UTC+11, which is Sydney in December."""
    moment = datetime(2026, 12, 15, 3, 0, tzinfo=timezone.utc)
    assert posix_timezone("Australia/Sydney", moment) == "GMT-11"


def test_xnf_a9014r_wiseai_is_built_in_when_no_app_is_listed() -> None:
    """Firmware 26.04 on this model does not install WiseAI as an Open SDK app."""
    assert wiseai_install_state("XNF-A9014R", None) == "built_in"
    assert wiseai_install_state("XNO-A9084R", None) == "built_in"
    assert wiseai_install_state("DH-IPC-HDW3849H", None) == "not_installed"


def test_pnd_a9082rv_wiseai_running_with_ellipsis_is_running() -> None:
    """The camera web UI shows WiseAI 26.03.05 as Running... on Open SDK 25.02.25."""
    payload = json.loads(
        (Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "opensdk_pnd_a9082rv.json").read_text()
    )
    found = wiseai_from_flat(flatten(payload))
    assert found is not None
    assert found["status"] == "Running..."
    assert found["version"] == "26.03.05"
    assert found["app_id"] == "WiseAI"
    assert found["status_kind"] == "running"
    assert wiseai_install_state("PND-A9082RV", found) == "running"
    assert wiseai_install_state("PND-A9082RV", None) == "built_in"
    text = {
        "AppName": "wiseai",
        "Status": "Stop",
        "Version": "26.03.05",
    }
    stopped = wiseai_from_flat(text)
    assert stopped is not None
    assert stopped["status_kind"] == "stopped"
    assert wiseai_from_flat({"ApplicationName": "WiseAI", "AppStatus": "Install"})[
        "status_kind"
    ] == "stopped"


def test_a_stopped_open_sdk_app_is_not_called_built_in() -> None:
    """WiseAIApp that is installed and stopped can be started."""
    found = wiseai_from_flat(
        flatten(
            {
                "Apps": {
                    "0": {
                        "AppID": "WiseAIApp",
                        "Status": "Stopped",
                        "Version": "2.0",
                    }
                }
            }
        )
    )
    assert found is not None
    assert found["status_kind"] == "stopped"
    assert found["app_id"] == "WiseAIApp"
    assert wiseai_install_state("XNF-A9014R", found) == "stopped"
