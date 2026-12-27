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


def test_stable_builds_mark_launchable_and_renamed():
    releases = [
        _release("159.0-beta.44"),
        _release("159.0-beta.45", prerelease=True),
        _release("159.0-beta.46", prefix="camoucat"),
        _release("159.0-beta.47", arches=("x86_64",)),
        _release("159.0-beta.43"),
    ]
    assert monitor.stable_builds(releases) == {
        "159.0-beta.44": True,
        "159.0-beta.46": False,
        "159.0-beta.43": True,
    }


def test_pin_with_bad_format_exits(tmp_path, monkeypatch):
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text("ARG CAMOUFOX_BROWSER=official/latest\n")
    monkeypatch.setattr(monitor, "DOCKERFILE", dockerfile)
    with pytest.raises(SystemExit, match="expected format"):
        monitor.pinned_build()


def test_launchable_newer_than_pin():
    builds = {"159.0-beta.43": True, "159.0-beta.44": True}
    assert monitor.classify("159.0-beta.43", builds) == ("159.0-beta.44", None)


def test_mixed_builds_note_newer_renamed_build():
    builds = {"159.0-beta.43": True, "159.0-beta.44": True, "159.0-beta.46": False}
    assert monitor.classify("159.0-beta.43", builds) == ("159.0-beta.44", "159.0-beta.46")


def test_renamed_build_older_than_latest_launchable_is_dropped():
    builds = {"159.0-beta.44": False, "160.0-beta.1": True}
    assert monitor.classify("159.0-beta.43", builds) == ("160.0-beta.1", None)


def test_renamed_only_upstream():
    builds = {"159.0-beta.43": True, "159.0-beta.46": False, "159.0-beta.9": False}
    assert monitor.classify("159.0-beta.43", builds) == (None, "159.0-beta.46")


@pytest.mark.parametrize("pin", ["159.0-beta.46", "160.0-beta.1"])
def test_nothing_newer(pin):
    builds = {"159.0-beta.43": True, "159.0-beta.46": False}
    assert monitor.classify(pin, builds) == (None, None)


def test_case_a_title_is_stable_across_latest_builds():
    t1, b1 = monitor.issue_a("159.0-beta.43", "159.0-beta.44", None)
    t2, b2 = monitor.issue_a("159.0-beta.43", "160.0-beta.1", None)
    assert t1 == t2 == "Pinned Camoufox build 159.0-beta.43 is behind upstream"
    assert "159.0-beta.44" in b1 and "160.0-beta.1" in b2


def test_case_a_body_names_renamed_build():
    _, body = monitor.issue_a("159.0-beta.43", "159.0-beta.44", "159.0-beta.46")
    assert "159.0-beta.46" in body and "camoucat-bin" in body


def test_case_b_title_is_stable_per_pin():
    t1, _ = monitor.issue_b("159.0-beta.43", "159.0-beta.46")
    t2, _ = monitor.issue_b("159.0-beta.43", "159.0-beta.53")
    assert t1 == t2 == (
        "Pinned Camoufox build 159.0-beta.43 cannot follow upstream without a newer camoufox package"
    )


def test_title_match_is_exact_not_substring():
    titles = "Pinned Camoufox build 159.0-beta.43 is behind upstream\nother\n"
    assert monitor.title_listed(titles, "Pinned Camoufox build 159.0-beta.43 is behind upstream")
    assert not monitor.title_listed(titles, "Pinned Camoufox build 159.0-beta.4 is behind upstream")
