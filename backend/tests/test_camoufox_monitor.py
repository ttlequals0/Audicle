from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / ".github/scripts/check_camoufox.py"
_SPEC = importlib.util.spec_from_file_location("check_camoufox", _SCRIPT)
monitor = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(monitor)


def _release(build, prefix="camoufox", prerelease=False, arches=("x86_64", "arm64")):
    return {
        "prerelease": prerelease,
        "assets": [{"name": f"{prefix}-{build}-lin.{a}.zip"} for a in arches],
    }


def test_pin_is_read_from_dockerfile(tmp_path, monkeypatch):
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text("FROM x\nARG CAMOUFOX_BROWSER=official/159.0-beta.43\nRUN true\n")
    monkeypatch.setattr(monitor, "DOCKERFILE", dockerfile)
    assert monitor.pinned_build() == "159.0-beta.43"


def test_pin_in_repo_dockerfile_parses():
    assert monitor.PIN_RE.search((_SCRIPT.parents[2] / "render/Dockerfile").read_text())


def test_versions_compare_numerically():
    order = ["158.0.1-beta.41", "159.0-beta.9", "159.0-beta.43", "159.0-beta.44", "160.0-beta.1"]
    assert sorted(reversed(order), key=monitor.version_key) == order
    assert monitor.version_key("159.0-alpha.50") < monitor.version_key("159.0-beta.1")


def test_only_stable_camoufox_named_builds_with_both_arches_count():
    releases = [
        _release("159.0-beta.44"),
        _release("159.0-beta.45", prerelease=True),
        _release("159.0-beta.46", prefix="camoucat"),
        _release("159.0-beta.47", arches=("x86_64",)),
        _release("159.0-beta.43"),
    ]
    assert monitor.launchable_builds(releases) == ["159.0-beta.43", "159.0-beta.44"]


@pytest.mark.parametrize(
    "pin,expected",
    [
        ("159.0-beta.43", "160.0-beta.1"),
        ("160.0-beta.1", None),
        ("160.0-beta.2", None),
    ],
)
def test_newest_after_picks_highest_newer_build(pin, expected):
    builds = ["159.0-beta.43", "159.0-beta.44", "160.0-beta.1"]
    result = monitor.newest_after(pin, builds)
    assert result == expected
