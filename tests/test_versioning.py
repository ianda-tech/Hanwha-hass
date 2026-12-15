"""The manifest version, the changelog, and the release decision stay in step."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _versioning():
    spec = importlib.util.spec_from_file_location(
        "hanwha_versioning", ROOT / "scripts" / "versioning.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_manifest_matches_the_newest_changelog_entry() -> None:
    """The manifest version and the top changelog heading are the same."""
    module = _versioning()
    assert module.manifest_version(ROOT) == "2.3.0"
    assert module.changelog_version(ROOT) == "2.3.0"
    assert module.main_check() == 0


def test_release_notes_describe_wave() -> None:
    """The GitHub release body is the 2.0.0 changelog section."""
    notes = _versioning().release_notes(ROOT, "2.2.0")
    assert "Media panel" in notes
    assert notes.startswith("### Added")


def test_a_release_is_planned_only_when_the_version_changes() -> None:
    """An unchanged manifest does not get another tag."""
    module = _versioning()
    changelog = module.changelog_text(ROOT)
    assert module.plan_release("2.2.0", "2.3.0", changelog) is not None
    assert module.plan_release("2.3.0", "2.3.0", changelog) is None
    assert module.plan_release(None, "2.3.0", changelog) is not None


def test_a_version_is_tagged_at_its_last_consistent_commit() -> None:
    """Later fixes in the same version stay on the tag. A mismatched commit is skipped."""
    module = _versioning()
    early = "## [2.2.0] - 2026-12-15\n\n### Added\n\n- Recordings\n"
    full = (
        "## [2.2.0] - 2026-12-15\n\n### Added\n\n- Recordings\n"
        "- Primary follows the Wave profile URL\n"
    )
    mismatched = "## [2.2.0] - 2026-12-15\n\n### Added\n\n- Recordings\n"
    chosen = module.select_releases(
        [
            ("first", "2.2.0", early),
            ("broken", "2.1.1", mismatched),
            ("merged", "2.2.0", full),
        ],
        "2.1.2",
    )
    assert [(sha, version) for sha, version, _notes in chosen] == [("merged", "2.2.0")]
    assert "Wave profile" in chosen[0][2]
    same = module.select_releases([("merged", "2.2.0", full)], "2.2.0")
    assert same == []


def test_a_changelog_mismatch_is_rejected() -> None:
    """The release script refuses to tag a version the changelog does not lead with."""
    import pytest

    module = _versioning()
    with pytest.raises(ValueError, match="does not match"):
        module.plan_release("2.0.0", "2.0.1", module.changelog_text(ROOT))
