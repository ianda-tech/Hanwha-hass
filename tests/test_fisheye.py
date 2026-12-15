"""Fisheye models and mount words the dewarp card uses."""

from __future__ import annotations

from pathlib import Path

from custom_components.hanwha_vision.fisheye import (
    fisheye_attributes,
    is_fisheye_model,
    mount_from_views,
)

ROOT = Path(__file__).resolve().parents[1]


def test_xnf_is_a_fisheye_and_a_bullet_is_not() -> None:
    """The card is offered for fisheye families only."""
    assert is_fisheye_model("XNF-A9014R")
    assert is_fisheye_model("PNF-9011RV")
    assert not is_fisheye_model("XNO-A9084R")
    assert not is_fisheye_model("XND-A9084RV")
    assert fisheye_attributes("XNO-A9084R", {}) == {}


def test_mount_is_read_from_the_camera_and_defaults_to_ceiling() -> None:
    """A ceiling, wall or ground word in the image view is the card's starting mount."""
    views = {"camera": {"Channel.0.MountPosition": "Wall"}}
    assert mount_from_views(views) == "wall"
    assert fisheye_attributes("XNF-A9014R", {}) == {"fisheye": True, "mount": "ceiling"}
    assert fisheye_attributes("XNF-A9014R", views)["mount"] == "wall"


def test_dewarp_card_script_is_shipped() -> None:
    """The Lovelace module is in the integration and registers its element."""
    script = (
        ROOT / "custom_components" / "hanwha_vision" / "frontend" / "hanwha-dewarp-card.js"
    ).read_text()
    assert "hanwha-dewarp-card" in script
    assert "uZoom" in script
    assert "double panorama" in script or "Double panorama" in script
