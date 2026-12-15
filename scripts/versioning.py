"""Compare the manifest version with the changelog, and plan a GitHub release.

Git tags are ``vX.Y.Z``. ``manifest.json`` carries ``X.Y.Z``. The first
``## [X.Y.Z]`` heading in ``CHANGELOG.md`` has to be that same number.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = Path("custom_components/hanwha_vision/manifest.json")
CHANGELOG = Path("CHANGELOG.md")
SEMVER = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
HEADING = re.compile(r"^## \[(\d+\.\d+\.\d+)\]", re.MULTILINE)


def manifest_version(root: Path = ROOT) -> str:
    """Return the version string from manifest.json."""
    document = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
    version = document.get("version")
    if not isinstance(version, str) or SEMVER.fullmatch(version) is None:
        raise ValueError(f"manifest version {version!r} is not MAJOR.MINOR.PATCH")
    return version


def changelog_text(root: Path = ROOT) -> str:
    """Return the changelog body."""
    return (root / CHANGELOG).read_text(encoding="utf-8")


def changelog_version(root: Path = ROOT) -> str:
    """Return the newest changelog version, which is the first heading."""
    return changelog_version_from_text(changelog_text(root))


def changelog_version_from_text(text: str) -> str:
    """Return the first Keep a Changelog version heading."""
    match = HEADING.search(text)
    if match is None:
        raise ValueError("CHANGELOG.md has no ## [X.Y.Z] heading")
    return match.group(1)


def release_notes(root: Path, version: str) -> str:
    """Return the changelog section for one version, without the heading."""
    return release_notes_from_text(changelog_text(root), version)


def release_notes_from_text(text: str, version: str) -> str:
    """Return the body under ``## [version]`` up to the next heading."""
    pattern = re.compile(
        rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## |\Z)",
        re.MULTILINE | re.DOTALL,
    )
    match = pattern.search(text)
    if match is None:
        raise ValueError(f"CHANGELOG.md has no section for {version}")
    notes = match.group(1).strip()
    if not notes:
        raise ValueError(f"CHANGELOG.md section {version} is empty")
    return notes + "\n"


def should_publish(previous: str | None, current: str) -> bool:
    """A release is due when the manifest version changed."""
    return previous != current


def select_releases(
    commits: list[tuple[str, str | None, str | None]],
    before_version: str | None,
) -> list[tuple[str, str, str]]:
    """Choose one tag per new version in a push to main.

    ``commits`` is oldest first, as ``(sha, manifest version, changelog text)``.
    A commit whose changelog heading does not match its manifest is skipped.
    The tag points at the last consistent commit that still has that version,
    so later fixes in the same release are what the tag contains.
    """
    last: dict[str, tuple[str, str]] = {}
    order: list[str] = []
    for sha, current, changelog in commits:
        if not current or changelog is None:
            continue
        if SEMVER.fullmatch(current) is None:
            continue
        try:
            top = changelog_version_from_text(changelog)
            notes = release_notes_from_text(changelog, current)
        except ValueError:
            continue
        if top != current:
            continue
        if current not in last:
            order.append(current)
        last[current] = (sha, notes)
    chosen: list[tuple[str, str, str]] = []
    for version in order:
        if version == before_version:
            continue
        sha, notes = last[version]
        chosen.append((sha, version, notes))
    return chosen


def plan_release(previous: str | None, current: str, changelog: str) -> str | None:
    """Return release notes when a new version should be tagged.

    ``None`` means the version did not change. A mismatch between the
    manifest and the top changelog entry is an error.
    """
    if SEMVER.fullmatch(current) is None:
        raise ValueError(f"manifest version {current!r} is not MAJOR.MINOR.PATCH")
    top = changelog_version_from_text(changelog)
    if top != current:
        raise ValueError(f"manifest {current} does not match changelog {top}")
    if not should_publish(previous, current):
        return None
    return release_notes_from_text(changelog, current)


def main_check() -> int:
    """Exit 0 when the manifest and the newest changelog entry agree."""
    try:
        current = manifest_version()
        top = changelog_version()
    except (OSError, ValueError, json.JSONDecodeError) as err:
        print(err, file=sys.stderr)
        return 1
    if current != top:
        print(f"manifest {current} does not match changelog {top}", file=sys.stderr)
        return 1
    print(f"version {current}")
    return 0
