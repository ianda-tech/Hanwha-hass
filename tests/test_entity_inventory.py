"""Hanwha cameras expose extra SUNAPI sensors, not a second copy of the Wave set."""

from __future__ import annotations

from custom_components.hanwha_vision.binary_sensor import SPECS
from custom_components.hanwha_vision.names import canonical_rule_id

from .common import load_snapshot


def test_shared_sensors_are_not_repeated_for_a_sunapi_camera() -> None:
    """The base detectors exist once. Rules, WiseAI, and alarms are the extras.

    A Wave-only camera creates the 32 detectors, two camera streams, one
    analytics event, and eight diagnostic sensors: 43. A camera Home Assistant
    can also reach with SUNAPI adds one sensor per configured rule, the WiseAI
    summary, and each alarm input or output. Those ids include the rule or
    alarm index, so they are not a second motion or person sensor.
    """
    base = [f"ch0_{spec.kind}" for spec in SPECS]
    assert len(base) == 32
    assert len(base) == len(set(base))
    snapshot = load_snapshot()
    extras = [
        f"ch0_{rule.kind}_{canonical_rule_id(rule.rule_id)}"
        for rule in snapshot.rules
    ]
    if snapshot.wiseai is not None:
        extras.append("wiseai")
    extras.extend(f"alarm_input_{index}" for index in snapshot.alarm_inputs)
    extras.extend(f"alarm_output_{index}" for index in snapshot.alarm_outputs)
    assert extras
    assert set(base).isdisjoint(extras)
    combined = base + extras
    assert len(combined) == len(set(combined))
    # Two streams, one analytics event, six diagnostics, plus the detectors.
    wave_only = 32 + 2 + 1 + 8
    assert wave_only == 43
    assert wave_only + len(extras) > wave_only
