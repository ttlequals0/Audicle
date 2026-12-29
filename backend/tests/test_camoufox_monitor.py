from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / ".github/scripts/check_camoufox.py"
_SPEC = importlib.util.spec_from_file_location("check_camoufox", _SCRIPT)
monitor = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(monitor)


def _release(build, prefix="camoucat", prerelease=False, arches=("x86_64", "arm64")):
    return {
        "prerelease": prerelease,
        "assets": [{"name": f"{prefix}-{build}-lin.{a}.zip"} for a in arches],
    }


def test_pin_is_read_from_dockerfile(tmp_path, monkeypatch):
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text("FROM x\nARG CAMOUFOX_BROWSER=official/159.0-beta.48\nRUN true\n")
    monkeypatch.setattr(monitor, "DOCKERFILE", dockerfile)
    assert monitor.pinned_build() == "159.0-beta.48"


def test_pin_in_repo_dockerfile_parses():
    assert monitor.PIN_RE.search((_SCRIPT.parents[2] / "render/Dockerfile").read_text())


def test_browser_pin_matches_macos_server_env():
    root = _SCRIPT.parents[2]
    docker = re.search(r"^ARG CAMOUFOX_BROWSER=(\S+)$", (root / "render/Dockerfile").read_text(), re.M)
    mac = re.search(r"^CAMOUFOX_BROWSER=(\S+)$", (root / "packaging/macos/server.env").read_text(), re.M)
    assert docker and mac
    assert docker.group(1) == mac.group(1)


def test_versions_compare_numerically():
    order = ["158.0.1-beta.41", "159.0-beta.9", "159.0-beta.43", "159.0-beta.44", "160.0-beta.1"]
    assert sorted(reversed(order), key=monitor.version_key) == order
    assert monitor.version_key("159.0-alpha.50") < monitor.version_key("159.0-beta.1")


def test_stable_builds_skip_prereleases_drafts_and_single_arch_and_accept_both_names():
    releases = [
        _release("159.0-beta.44", prefix="camoufox"),
        _release("159.0-beta.45", prerelease=True),
        _release("159.0-beta.46"),
        _release("159.0-beta.47", arches=("x86_64",)),
        {**_release("159.0-beta.48"), "draft": True},
        {"prerelease": False, "assets": [{"name": "fonts-bundle-v2.tar.xz"}]},
    ]
    assert monitor.stable_builds(releases) == {"159.0-beta.44", "159.0-beta.46"}


def test_pin_with_bad_format_exits(tmp_path, monkeypatch):
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text("ARG CAMOUFOX_BROWSER=official/latest\n")
    monkeypatch.setattr(monitor, "DOCKERFILE", dockerfile)
    with pytest.raises(SystemExit, match="expected format"):
        monitor.pinned_build()


def test_newest_newer_picks_the_highest_stable_build():
    builds = {"159.0-beta.43", "159.0-beta.48", "159.0-beta.9", "160.0-beta.1"}
    assert monitor.newest_newer("159.0-beta.48", builds) == "160.0-beta.1"
    assert monitor.newest_newer("159.0-beta.9", {"159.0-beta.43", "159.0-beta.48"}) == "159.0-beta.48"


@pytest.mark.parametrize("pin", ["159.0-beta.48", "160.0-beta.1"])
def test_nothing_newer(pin):
    assert monitor.newest_newer(pin, {"159.0-beta.43", "159.0-beta.48"}) is None


def test_issue_title_is_stable_across_latest_builds():
    t1, b1 = monitor.issue_a("159.0-beta.48", "159.0-beta.49")
    t2, b2 = monitor.issue_a("159.0-beta.48", "160.0-beta.1")
    assert t1 == t2 == "Pinned Camoufox build 159.0-beta.48 is behind upstream"
    assert "159.0-beta.49" in b1 and "160.0-beta.1" in b2
    assert "camoucat" in b1 and "server.env" in b1


def test_title_match_is_exact_not_substring():
    titles = "Pinned Camoufox build 159.0-beta.48 is behind upstream\nother\n"
    assert monitor.title_listed(titles, "Pinned Camoufox build 159.0-beta.48 is behind upstream")
    assert not monitor.title_listed(titles, "Pinned Camoufox build 159.0-beta.4 is behind upstream")
