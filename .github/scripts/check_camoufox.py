#!/usr/bin/env python3
"""Weekly check of the CAMOUFOX_BROWSER pin in render/Dockerfile against daijro/camoucat.

Release assets are named <name>-<version>-<build>-lin.<arch>.zip (camoucat-159.0-beta.48-
lin.x86_64.zip is `official/159.0-beta.48`). Builds up to beta.43 use the old `camoufox` prefix and
are ignored: all of them are older than any pin this script reads. A stable build is a release not marked pre-release, with both linux arches.
Newer stable build than the pin: one issue per pin while it stays open.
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
RELEASES_ENDPOINT = "repos/daijro/camoucat/releases?per_page=100"
PIN_FORMAT = "<digits and dots>-<letters>.<digits>, for example official/159.0-beta.48"
PIN_RE = re.compile(r"^ARG CAMOUFOX_BROWSER=official/([0-9.]+-[a-z]+\.[0-9]+)$", re.MULTILINE)
ASSET_RE = re.compile(
    r"^camoucat-(?P<version>[0-9][0-9.]*)-(?P<build>[a-z]+\.[0-9]+)"
    r"-lin\.(?P<arch>x86_64|arm64)\.zip$"
)
ARCHES = {"x86_64", "arm64"}
LABEL = "camoufox-update"
RELEASES_LINK = "Releases: https://github.com/daijro/camoucat/releases"
FOOTER = "_Filed automatically by `.github/workflows/camoufox-monitor.yml`._"
UNJUDGED = (
    "Whether the locked camoucat package can launch the build is not checked here, so confirm "
    "before bumping."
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


def stable_builds(releases: list[dict]) -> set[str]:
    """Stable releases (not pre-release, not draft) with assets for both arches, as '159.0-beta.48'."""
    arches: dict[str, set[str]] = {}
    for release in releases:
        if release.get("prerelease") or release.get("draft"):
            continue
        for asset in release.get("assets", []):
            m = ASSET_RE.match(asset["name"])
            if m:
                arches.setdefault(f"{m['version']}-{m['build']}", set()).add(m["arch"])
    return {token for token, found in arches.items() if found >= ARCHES}


def newest_newer(pin: str, builds: set[str]) -> str | None:
    """The newest stable build newer than the pin, or None."""
    return max((t for t in builds if version_key(t) > version_key(pin)), key=version_key, default=None)


def title_listed(titles: str, title: str) -> bool:
    return title in titles.splitlines()


def issue_already_filed(title: str, state: str) -> bool:
    out = subprocess.run(
        ["gh", "issue", "list", "--state", state, "--label", LABEL, "--limit", "1000",
         "--json", "title", "--jq", ".[].title"],
        capture_output=True, text=True, check=True,
    ).stdout
    return title_listed(out, title)


def issue_a(pin: str, latest: str) -> tuple[str, str]:
    title = f"Pinned Camoufox build {pin} is behind upstream"
    lines = [
        f"- **Pinned build:** `official/{pin}` (`CAMOUFOX_BROWSER` in render/Dockerfile)",
        f"- **Newest stable build:** `official/{latest}`",
        "",
        "The browser is fetched at image build time and pinned, so it never updates on its",
        "own, and trivy cannot see it. This workflow is the only update signal.",
        UNJUDGED,
        "",
        "To bump:",
        "1. Update `camoucat` in render/pyproject.toml and render/uv.lock (`cd render && uv lock`).",
        "   Each camoucat release names the browser it was tested with in",
        "   `camoucat_pin/browser-pin.json`; prefer the package release that pairs with the new build.",
        "2. Change `ARG CAMOUFOX_BROWSER` in render/Dockerfile.",
        "3. Update the three SHA-256 digests with it: `CAMOUFOX_BROWSER_SHA256_AMD64` and",
        "   `CAMOUFOX_BROWSER_SHA256_ARM64` in render/Dockerfile, and `CAMOUFOX_BROWSER` plus",
        "   `CAMOUFOX_BROWSER_SHA256` in packaging/macos/server.env. Use the `digest` values GitHub",
        "   publishes for the release assets of the new build.",
        "4. Rebuild the render image and run the render tests and a real render.",
        "5. Rebuild with `--pull` and re-run `scripts/trivy_gate.sh`.",
        "6. Close this issue once the Dockerfile and server.env are updated.",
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

    latest = newest_newer(pin, builds)
    if not latest:
        print("Up to date. Nothing to do.")
        return
    print(f"Newer stable build {latest}")
    title, body = issue_a(pin, latest)
    state = "open"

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
