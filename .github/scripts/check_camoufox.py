#!/usr/bin/env python3
"""Weekly check of the CAMOUFOX_BROWSER pin in render/Dockerfile against daijro/camoufox.

Release assets are named <name>-<version>-<build>-lin.<arch>.zip (camoufox-159.0-beta.43-
lin.x86_64.zip is `official/159.0-beta.43`). A stable build needs both linux arches. It is
launchable when named `camoufox`; builds named `camoucat` (from beta.45) hold `camoucat-bin`,
which the locked camoufox package cannot start. Newer launchable build: one issue per pin.
Only newer renamed builds: one issue per pin, asking for a newer package.
Dry run: `python3 .github/scripts/check_camoufox.py --dry-run` (gh must be authenticated).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

DOCKERFILE = Path("render/Dockerfile")
RELEASES_ENDPOINT = "repos/daijro/camoufox/releases?per_page=100"
PIN_FORMAT = "<digits and dots>-<letters>.<digits>, for example official/159.0-beta.43"
PIN_RE = re.compile(r"^ARG CAMOUFOX_BROWSER=official/([0-9.]+-[a-z]+\.[0-9]+)$", re.MULTILINE)
ASSET_RE = re.compile(
    r"^(?P<name>camoufox|camoucat)-(?P<version>[0-9][0-9.]*)-(?P<build>[a-z]+\.[0-9]+)"
    r"-lin\.(?P<arch>x86_64|arm64)\.zip$"
)
ARCHES = {"x86_64", "arm64"}
LABEL = "camoufox-update"
RELEASES_LINK = "Releases: https://github.com/daijro/camoufox/releases"
FOOTER = "_Filed automatically by `.github/workflows/camoufox-monitor.yml`._"
UNJUDGED = (
    "Launchable is judged from release asset names, not from running the build, so confirm "
    "before bumping."
)
RENAMED = (
    "Builds from the rename on ship `camoucat-bin`, which the locked camoufox Python package "
    "cannot start."
)


def version_key(token: str) -> tuple:
    """Order '159.0-beta.43' numerically: browser version, channel, build number."""
    version, _, build = token.partition("-")
    channel, _, number = build.partition(".")
    return (tuple(int(x) for x in version.split(".")), channel, int(number))


def pinned_build() -> str:
    m = PIN_RE.search(DOCKERFILE.read_text(encoding="utf-8"))
    if not m:
        sys.exit(f"No CAMOUFOX_BROWSER pin in {DOCKERFILE} matches the expected format: {PIN_FORMAT}")
    return m.group(1)


def stable_builds(releases: list[dict]) -> dict[str, bool]:
    """Map '159.0-beta.44' to launchable, for stable releases with assets for both arches."""
    arches: dict[tuple[str, str], set[str]] = {}
    for release in releases:
        if release.get("prerelease") or release.get("draft"):
            continue
        for asset in release.get("assets", []):
            m = ASSET_RE.match(asset["name"])
            if m:
                arches.setdefault((f"{m['version']}-{m['build']}", m["name"]), set()).add(m["arch"])
    return {
        token: name == "camoufox"
        for (token, name), found in arches.items()
        if found >= ARCHES
    }


def classify(pin: str, builds: dict[str, bool]) -> tuple[str | None, str | None]:
    """Return (newest launchable build newer than pin, newest renamed build newer than that)."""
    newer = [t for t in builds if version_key(t) > version_key(pin)]
    launchable = max((t for t in newer if builds[t]), key=version_key, default=None)
    renamed = max((t for t in newer if not builds[t]), key=version_key, default=None)
    if launchable and renamed and version_key(renamed) < version_key(launchable):
        renamed = None
    return launchable, renamed


def title_listed(titles: str, title: str) -> bool:
    return title in titles.splitlines()


def issue_already_filed(title: str, state: str) -> bool:
    out = subprocess.run(
        ["gh", "issue", "list", "--state", state, "--label", LABEL, "--limit", "1000",
         "--json", "title", "--jq", ".[].title"],
        capture_output=True, text=True, check=True,
    ).stdout
    return title_listed(out, title)


def issue_a(pin: str, latest: str, renamed: str | None) -> tuple[str, str]:
    title = f"Pinned Camoufox build {pin} is behind upstream"
    lines = [
        f"- **Pinned build:** `official/{pin}` (`CAMOUFOX_BROWSER` in render/Dockerfile)",
        f"- **Newest launchable stable build:** `official/{latest}`",
        "",
        "The browser is fetched at image build time and pinned, so it never updates on its",
        "own, and trivy cannot see it. This workflow is the only update signal.",
        UNJUDGED,
    ]
    if renamed:
        lines += [
            "",
            f"The newest upstream stable build is `official/{renamed}`. {RENAMED}",
            "Using it needs a camoufox package that launches the renamed binary.",
        ]
    lines += [
        "",
        "To bump:",
        "1. Change `ARG CAMOUFOX_BROWSER` in render/Dockerfile.",
        "2. Update the three SHA-256 digests with it: `CAMOUFOX_BROWSER_SHA256_AMD64` and",
        "   `CAMOUFOX_BROWSER_SHA256_ARM64` in render/Dockerfile, and `CAMOUFOX_BROWSER` plus",
        "   `CAMOUFOX_BROWSER_SHA256` in packaging/macos/server.env. Use the `digest` values GitHub",
        "   publishes for the release assets of the new build.",
        "3. Rebuild the render image and run the render tests and a real render.",
        "4. Rebuild with `--pull` and re-run `scripts/trivy_gate.sh`.",
        "5. Close this issue once the Dockerfile and server.env are updated.",
        "",
        RELEASES_LINK,
        "",
        FOOTER,
    ]
    return title, "\n".join(lines)


def issue_b(pin: str, renamed: str) -> tuple[str, str]:
    title = f"Pinned Camoufox build {pin} cannot follow upstream without a newer camoufox package"
    lines = [
        f"- **Pinned build:** `official/{pin}` (`CAMOUFOX_BROWSER` in render/Dockerfile)",
        f"- **Newest upstream stable build:** `official/{renamed}`",
        "",
        RENAMED,
        UNJUDGED,
        "",
        "The way forward is a camoufox package release that launches the renamed binary.",
        "Update it in render/pyproject.toml and render/uv.lock, then bump the pin.",
        "",
        "The browser is baked into the image and invisible to trivy, so the pin keeps aging",
        "until then. This issue is filed once per pin.",
        "",
        RELEASES_LINK,
        "",
        FOOTER,
    ]
    return title, "\n".join(lines)


def main() -> None:
    dry_run = "--dry-run" in sys.argv or os.environ.get("DRY_RUN") == "1"

    pin = pinned_build()
    print(f"Pinned Camoufox build : {pin}")

    releases = json.loads(
        subprocess.run(["gh", "api", RELEASES_ENDPOINT], capture_output=True, text=True, check=True).stdout
    )
    builds = stable_builds(releases)
    if not builds:
        sys.exit(
            "No stable Camoufox build with both linux arches found in the releases list. "
            "Upstream has probably changed its release layout, so this monitor is blind."
        )
    print(f"Newest stable build   : {max(builds, key=version_key)}")

    latest, renamed = classify(pin, builds)
    if latest:
        title, body = issue_a(pin, latest, renamed)
        state = "open"
        print(f"Newer launchable build {latest}")
    elif renamed:
        title, body = issue_b(pin, renamed)
        state = "all"
        print(f"Only renamed builds are newer (newest {renamed})")
    else:
        print("Up to date. Nothing to do.")
        return

    if dry_run:
        print("[dry-run] Would file issue:")
        print(f"  Title: {title}")
        print("  Body:")
        for line in body.splitlines():
            print(f"    {line}")
        return

    if issue_already_filed(title, state):
        print(f"Already filed: {title}")
        return

    subprocess.run(
        ["gh", "label", "create", LABEL, "--color", "e4e669",
         "--description", "Camoufox browser upstream update available", "--force"],
        check=False,
    )
    subprocess.run(
        ["gh", "issue", "create", "--title", title, "--label", LABEL, "--body", body],
        check=True,
    )
    print(f"Opened issue: {title}")


if __name__ == "__main__":
    main()
