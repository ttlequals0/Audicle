#!/usr/bin/env python3
"""Weekly upstream check for the pinned Camoufox browser build.

Compares the CAMOUFOX_BROWSER pin in render/Dockerfile with the stable builds that
daijro/camoufox publishes (camoufox/camoufox is the package's fallback). Assets are named
  <name>-<version>-<build>-lin.<arch>.zip   e.g. camoufox-159.0-beta.43-lin.x86_64.zip
and `official/159.0-beta.43` in the Dockerfile means version 159.0, build beta.43.

Launchable: camoufox 0.5.x starts `camoufox-bin`. From beta.45 the asset prefix is
`camoucat` and the zip holds `camoucat-bin`, which that package cannot start. The prefix is
read as a proxy for the binary name (checked by listing the zips of beta.44 and beta.45).
A build counts only when both linux arches have an asset, since the image is multi-arch.
Prereleases (the GitHub flag) are skipped, since the pin is a stable build.

Cases:
  A  a newer launchable build exists: file an issue per latest launchable build. The body
     names a newer renamed build too, if there is one.
  B  only newer renamed builds exist: file one issue per pin saying the pin cannot follow
     upstream until a camoufox package release starts the renamed binary.
  C  nothing newer: do nothing.

Run by .github/workflows/camoufox-monitor.yml; gh and GH_TOKEN are provided by the
workflow. Pass --dry-run (or set DRY_RUN=1) to print the case and the issue without
touching issues.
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
    r"^(?P<name>camoufox|camoucat)-(?P<version>[0-9][0-9.]*)-(?P<build>[a-z]+\.[0-9]+)-lin\.(?P<arch>x86_64|arm64)\.zip$"
)
ARCHES = {"x86_64", "arm64"}
LABEL = "camoufox-update"
FOOTER = "_Filed automatically by `.github/workflows/camoufox-monitor.yml`._"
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


def stable_builds(releases: list[dict]) -> dict[str, bool]:
    """Map token ('159.0-beta.44') to launchable, for stable releases with both arches."""
    found: dict[tuple[str, str], set[str]] = {}
    for release in releases:
        if release.get("prerelease") or release.get("draft"):
            continue
        for asset in release.get("assets", []):
            m = ASSET_RE.match(asset["name"])
            if m:
                found.setdefault((f"{m['version']}-{m['build']}", m["name"]), set()).add(m["arch"])
    builds: dict[str, bool] = {}
    for (token, name), arches in found.items():
        if arches >= ARCHES:
            builds[token] = builds.get(token, False) or name == "camoufox"
    return builds


def classify(pin: str, builds: dict[str, bool]) -> tuple[str, str | None, str | None]:
    """Return (case, latest launchable newer than pin, newest renamed newer than pin)."""
    newer = [t for t in builds if version_key(t) > version_key(pin)]
    launchable = [t for t in newer if builds[t]]
    renamed = [t for t in newer if not builds[t]]
    latest = max(launchable, key=version_key) if launchable else None
    top_renamed = max(renamed, key=version_key) if renamed else None
    if latest:
        # a renamed build only matters here when it is newer than the launchable one
        if top_renamed and version_key(top_renamed) < version_key(latest):
            top_renamed = None
        return "A", latest, top_renamed
    if top_renamed:
        return "B", None, top_renamed
    return "C", None, None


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


def issue_already_filed(key: str) -> bool:
    out = subprocess.run(
        ["gh", "issue", "list", "--state", "all", "--label", LABEL,
         "--limit", "200", "--json", "title", "--jq", ".[].title"],
        capture_output=True, text=True, check=True,
    ).stdout
    return key in out


def issue_a(pin: str, latest: str, renamed: str | None) -> tuple[str, str]:
    title = f"Pinned Camoufox browser is behind upstream ({pin} -> {latest})"
    lines = [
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
        "x86_64 and arm64. This is judged from release asset names, not from running the",
        "build, so confirm before bumping.",
    ]
    if renamed:
        lines += [
            "",
            f"The newest upstream stable build is `official/{renamed}`. It ships `camoucat-bin`",
            "and needs a camoufox package that starts `camoucat-bin`.",
        ]
    lines += [
        "",
        "To bump:",
        "1. Change `ARG CAMOUFOX_BROWSER` in render/Dockerfile.",
        "2. Rebuild the render image and run the render tests and a real render.",
        "3. Rebuild with `--pull` and re-run `scripts/trivy_gate.sh`.",
        "4. Close this issue once the Dockerfile is updated.",
        "",
        "Releases: https://github.com/daijro/camoufox/releases",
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
        "Upstream builds from the rename on ship `camoucat-bin`, which the locked camoufox",
        "Python package cannot start. This is judged from release asset names, not from",
        "running the build.",
        "",
        "The way forward is a camoufox package release that launches the renamed binary.",
        "Update it in render/pyproject.toml and render/uv.lock, then bump the pin.",
        "",
        "The browser is baked into the image and invisible to trivy, so the pin keeps aging",
        "until then. This issue is filed once per pin.",
        "",
        "Releases: https://github.com/daijro/camoufox/releases",
        "",
        FOOTER,
    ]
    return title, "\n".join(lines)


def main() -> None:
    dry_run = "--dry-run" in sys.argv or os.environ.get("DRY_RUN") == "1"

    pin = pinned_build()
    print(f"Pinned Camoufox build : {pin}")

    try:
        builds = stable_builds(fetch_releases())
    except Exception as exc:
        print(f"Could not fetch Camoufox releases: {exc}", file=sys.stderr)
        sys.exit(1)
    if not builds:
        sys.exit("No stable Camoufox build found in the releases list.")
    print(f"Newest stable build   : {max(builds, key=version_key)}")

    case, latest, renamed = classify(pin, builds)
    if case == "C":
        print("Case C: up to date. Nothing to do.")
        return
    if case == "A":
        title, body = issue_a(pin, latest, renamed)
        key = latest
        print(f"Case A: newer launchable build {latest}")
    else:
        title, body = issue_b(pin, renamed)
        key = title
        print(f"Case B: only renamed builds are newer (newest {renamed})")

    if dry_run:
        print("[dry-run] Would file issue:")
        print(f"  Title: {title}")
        print("  Body:")
        for line in body.splitlines():
            print(f"    {line}")
        return

    if not (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")):
        print("No GH_TOKEN set; skipping issue creation. Re-run in CI or with GH_TOKEN.")
        return

    if issue_already_filed(key):
        print(f"Issue for {key} already filed. Skipping.")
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
