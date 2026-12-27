#!/usr/bin/env python3
"""Weekly upstream check for the pinned Camoufox browser build.

Opens a GitHub issue when daijro/camoufox publishes a newer stable browser build than the
CAMOUFOX_BROWSER pin in render/Dockerfile, among builds the pinned camoufox Python package
can launch.

How builds are published: GitHub releases of daijro/camoufox (camoufox/camoufox is the
package's fallback) carry assets named
  <name>-<version>-<build>-lin.<arch>.zip   e.g. camoufox-159.0-beta.43-lin.x86_64.zip
and `official/159.0-beta.43` in the Dockerfile means version 159.0, build beta.43.

Launchable: camoufox 0.5.x starts `camoufox-bin`. From beta.45 the asset prefix is
`camoucat` and the zip holds `camoucat-bin`, which that package cannot start. Only assets
with the `camoufox` prefix count. Checked by listing the zips of beta.44 and beta.45; the
prefix is read here as a proxy for the binary name. Both linux arches (the image is
multi-arch) must have an asset.

Prereleases (GitHub flag) are skipped, since the pin is a stable build.

Run by .github/workflows/camoufox-monitor.yml; gh and GH_TOKEN are provided by the
workflow. Pass --dry-run (or set DRY_RUN=1) to print the comparison without touching issues.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

DOCKERFILE = Path("render/Dockerfile")
RELEASES_API = "https://api.github.com/repos/daijro/camoufox/releases?per_page=100"
PIN_RE = re.compile(r"^ARG CAMOUFOX_BROWSER=official/(\S+)$", re.MULTILINE)
ASSET_RE = re.compile(
    r"^camoufox-(?P<version>[0-9][0-9.]*)-(?P<build>[a-z]+\.[0-9]+)-lin\.(?P<arch>x86_64|arm64)\.zip$"
)
ARCHES = {"x86_64", "arm64"}
LABEL = "camoufox-update"
CHANNEL_RANK = {"alpha": 0, "beta": 1}


def version_key(token: str) -> tuple:
    """Order '159.0-beta.43' numerically: browser version, then channel, then build number."""
    version, _, build = token.partition("-")
    channel, _, number = build.partition(".")
    return (
        tuple(int(x) for x in version.split(".")),
        CHANNEL_RANK.get(channel, len(CHANNEL_RANK)),
        int(number),
    )


def pinned_build() -> str:
    m = PIN_RE.search(DOCKERFILE.read_text(encoding="utf-8"))
    if not m:
        sys.exit(f"Could not find the CAMOUFOX_BROWSER pin in {DOCKERFILE}")
    return m.group(1)


def launchable_builds(releases: list[dict]) -> list[str]:
    """Tokens ('159.0-beta.44') of stable releases with a camoufox-prefixed asset per arch."""
    found: dict[str, set[str]] = {}
    for release in releases:
        if release.get("prerelease") or release.get("draft"):
            continue
        for asset in release.get("assets", []):
            m = ASSET_RE.match(asset["name"])
            if m:
                found.setdefault(f"{m['version']}-{m['build']}", set()).add(m["arch"])
    return sorted((t for t, arches in found.items() if arches >= ARCHES), key=version_key)


def newest_after(pin: str, builds: list[str]) -> str | None:
    newer = [b for b in builds if version_key(b) > version_key(pin)]
    return max(newer, key=version_key) if newer else None


def fetch_releases() -> list[dict]:
    req = urllib.request.Request(
        RELEASES_API,
        headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"},
    )
    gh_token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if gh_token:
        req.add_header("Authorization", f"Bearer {gh_token}")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def issue_already_filed(latest: str) -> bool:
    out = subprocess.run(
        ["gh", "issue", "list", "--state", "all", "--label", LABEL,
         "--limit", "200", "--json", "title", "--jq", ".[].title"],
        capture_output=True, text=True, check=True,
    ).stdout
    return latest in out


def issue_body(pin: str, latest: str) -> str:
    return "\n".join([
        "A newer stable Camoufox browser build is available than the one pinned in the",
        "render sidecar image.",
        "",
        f"- **Pinned build:** `official/{pin}` (`CAMOUFOX_BROWSER` in render/Dockerfile)",
        f"- **Newest launchable stable build:** `official/{latest}`",
        "",
        "The browser is fetched at image build time and pinned, so it never updates on its",
        "own, and trivy cannot see it. This workflow is the only update signal.",
        "",
        "Launchable here means a stable release with `camoufox-` named linux zips for",
        "x86_64 and arm64. Newer builds named `camoucat-` are skipped: the zip holds",
        "`camoucat-bin`, which the locked camoufox package cannot start. This is judged from",
        "release asset names, not from running the build, so confirm before bumping.",
        "",
        "To bump:",
        "1. Change `ARG CAMOUFOX_BROWSER` in render/Dockerfile.",
        "2. Rebuild the render image and run the render tests and a real render.",
        "3. Rebuild with `--pull` and re-run `scripts/trivy_gate.sh`.",
        "4. Close this issue once the Dockerfile is updated.",
        "",
        "Releases: https://github.com/daijro/camoufox/releases",
        "",
        "_Filed automatically by `.github/workflows/camoufox-monitor.yml`._",
    ])


def main() -> None:
    dry_run = "--dry-run" in sys.argv or os.environ.get("DRY_RUN") == "1"

    pin = pinned_build()
    print(f"Pinned Camoufox build : {pin}")

    try:
        builds = launchable_builds(fetch_releases())
    except Exception as exc:
        print(f"Could not fetch Camoufox releases: {exc}", file=sys.stderr)
        sys.exit(1)
    if not builds:
        sys.exit("No launchable stable Camoufox build found in the releases list.")
    print(f"Newest launchable build: {builds[-1]}")

    latest = newest_after(pin, builds)
    if latest is None:
        print("Up to date. Nothing to do.")
        return

    title = f"Pinned Camoufox browser is behind upstream ({pin} -> {latest})"
    print(f"Out of date: {title}")

    if dry_run:
        print("[dry-run] Would file issue:")
        print(f"  Title: {title}")
        print("  Body:")
        for line in issue_body(pin, latest).splitlines():
            print(f"    {line}")
        return

    if not (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")):
        print("No GH_TOKEN set; skipping issue creation. Re-run in CI or with GH_TOKEN.")
        return

    if issue_already_filed(latest):
        print(f"Issue for {latest} already filed. Skipping.")
        return

    subprocess.run(
        ["gh", "label", "create", LABEL, "--color", "e4e669",
         "--description", "Camoufox browser upstream update available", "--force"],
        check=False,
    )
    subprocess.run(
        ["gh", "issue", "create", "--title", title, "--label", LABEL,
         "--body", issue_body(pin, latest)],
        check=True,
    )
    print(f"Opened issue: {title}")


if __name__ == "__main__":
    main()
