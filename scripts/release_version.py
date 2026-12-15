#!/usr/bin/env python3
"""Tag vX.Y.Z and open a GitHub release when the manifest version changes on main.

This runs from the Release workflow. It does nothing outside GitHub Actions,
and it does not move an existing tag.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from versioning import select_releases  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = "custom_components/hanwha_vision/manifest.json"


def _git_show(revision: str, path: str) -> str | None:
    result = subprocess.run(
        ["git", "show", f"{revision}:{path}"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None
    return result.stdout


def previous_version(before: str) -> str | None:
    """Read the manifest version at the commit main pointed at before this push."""
    if not before or set(before) <= {"0"}:
        return None
    raw = _git_show(before, MANIFEST_PATH)
    if raw is None:
        return None
    version = json.loads(raw).get("version")
    return version if isinstance(version, str) else None


def _request(method: str, path: str, token: str, body: dict | None = None) -> tuple[int, str]:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        f"https://api.github.com{path}",
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
            "User-Agent": "hanwha-vision-release",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode()


def tag_exists(repository: str, tag: str, token: str) -> bool:
    """Return whether the git tag is already on the repository."""
    status, _body = _request("GET", f"/repos/{repository}/git/ref/tags/{tag}", token)
    return status == 200


def publish(repository: str, version: str, notes: str, sha: str, token: str) -> None:
    """Create the vX.Y.Z tag and a release whose notes are the changelog section."""
    tag = f"v{version}"
    if tag_exists(repository, tag, token):
        print(f"{tag} already exists")
        return
    status, body = _request(
        "POST",
        f"/repos/{repository}/releases",
        token,
        {
            "tag_name": tag,
            "target_commitish": sha,
            "name": tag,
            "body": notes,
            "draft": False,
            "prerelease": False,
        },
    )
    if status not in {201, 422}:
        print(body, file=sys.stderr)
        raise SystemExit(f"GitHub did not create {tag} ({status})")
    print(f"published {tag}")


def _commits(before: str, head: str) -> list[str]:
    """Commits added by this push, oldest first."""
    spec = head if not before or set(before) <= {"0"} else f"{before}..{head}"
    result = subprocess.run(
        ["git", "rev-list", "--reverse", spec],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return [head]
    return [line for line in result.stdout.split() if line]


def _version_at(sha: str) -> str | None:
    raw = _git_show(sha, MANIFEST_PATH)
    if raw is None:
        return None
    version = json.loads(raw).get("version")
    return version if isinstance(version, str) else None


def main() -> int:
    """Publish only from a push to main on GitHub Actions.

    A push that contains more than one manifest bump, such as 2.0.0 and then
    2.1.0, tags each of those versions. The tag points at the last commit in
    the push that still has that version, and the notes are its changelog
    section. A commit whose manifest and changelog disagree is skipped.
    """
    if os.environ.get("GITHUB_ACTIONS") != "true":
        print("Not publishing. The release workflow creates the tag when this lands on main.")
        return 0
    if os.environ.get("GITHUB_REF") != "refs/heads/main":
        print("Not publishing. The branch is not main.")
        return 0
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    head = os.environ.get("GITHUB_SHA", "")
    if not token or not repository or not head:
        print("Missing GitHub token, repository, or commit.", file=sys.stderr)
        return 1
    before = os.environ.get("BEFORE_SHA", "")
    entries = [
        (commit, _version_at(commit), _git_show(commit, "CHANGELOG.md"))
        for commit in _commits(before, head)
    ]
    head_version = _version_at(head)
    head_log = _git_show(head, "CHANGELOG.md")
    if head_version and head_log is not None:
        from versioning import changelog_version_from_text

        try:
            top = changelog_version_from_text(head_log)
        except ValueError as err:
            print(err, file=sys.stderr)
            return 1
        if top != head_version:
            print(
                f"manifest {head_version} does not match changelog {top}",
                file=sys.stderr,
            )
            return 1
    chosen = select_releases(entries, previous_version(before))
    if not chosen:
        print("no manifest version change in this push")
        return 0
    for sha, version, notes in chosen:
        publish(repository, version, notes, sha, token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
