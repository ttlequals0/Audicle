from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

import fetch_browser

BUILD = "official/159.0-beta.43"
DIGEST = "7a9e73d261912566ba29170fdaf9d8d98be6b15e228727b3f72ad7a69ef89bdc"


class Cache:
    """A fake camoufox install under tmp_path, wired in through sys.modules."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.install_dir = tmp_path / "camoufox"
        self.folder = self.install_dir / "browsers" / "official" / "159.0-beta.43-7a9e73d2"
        self.executable = self.folder / "Camoufox.app" / "Contents" / "Resources" / "camoufox-bin"
        self.fetch_calls: list[list[str]] = []
        self.fetch_effect = self.install
        pkgman = types.ModuleType("camoufox.pkgman")
        pkgman.INSTALL_DIR = self.install_dir
        pkgman.launch_path = lambda: str(self.executable)
        monkeypatch.setitem(sys.modules, "camoufox.pkgman", pkgman)
        monkeypatch.setattr(fetch_browser.runpy, "run_module", self.run_module)

    def install(self, record: dict | None = None, executable: bool = True) -> None:
        self.executable.parent.mkdir(parents=True, exist_ok=True)
        if executable:
            self.executable.write_text("#!/bin/sh\n")
            self.executable.chmod(0o755)
        info = {"version": "159.0", "build": "beta.43", "sha256": DIGEST} if record is None else record
        (self.folder / "version.json").write_text(json.dumps(info))

    def run_module(self, name: str, run_name: str) -> None:
        self.fetch_calls.append(list(sys.argv))
        self.fetch_effect()


@pytest.fixture
def cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Cache:
    return Cache(tmp_path, monkeypatch)


def run(capsys: pytest.CaptureFixture[str], build: str = BUILD, digest: str = DIGEST) -> tuple[int, list[dict]]:
    code = fetch_browser.main(["fetch_browser.py", build, digest])
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    return code, events


def test_success_passes_the_build_to_camoufox(cache: Cache, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(capsys) == (0, [])
    assert cache.fetch_calls == [["camoufox", "fetch", BUILD]]
    assert cache.folder.is_dir()


def test_digest_comparison_ignores_case(cache: Cache, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(capsys, digest=DIGEST.upper()) == (0, [])


def test_digest_mismatch_removes_the_install_and_is_permanent(
    cache: Cache, capsys: pytest.CaptureFixture[str]
) -> None:
    cache.fetch_effect = lambda: cache.install({"version": "159.0", "build": "beta.43", "sha256": "ab" * 32})
    code, events = run(capsys)
    assert code == 2
    assert events[0]["event"] == "error" and events[0]["permanent"] is True
    assert not cache.folder.exists()
    assert (cache.install_dir / "browsers").is_dir()


def test_missing_sha256_is_permanent_and_removes_the_install(
    cache: Cache, capsys: pytest.CaptureFixture[str]
) -> None:
    cache.fetch_effect = lambda: cache.install({"version": "159.0", "build": "beta.43"})
    code, events = run(capsys)
    assert code == 2
    assert events[0]["permanent"] is True and "no SHA-256" in events[0]["message"]
    assert not cache.folder.exists()


def test_wrong_build_is_permanent_and_removes_the_install(
    cache: Cache, capsys: pytest.CaptureFixture[str]
) -> None:
    cache.fetch_effect = lambda: cache.install({"version": "160.0", "build": "beta.1", "sha256": DIGEST})
    code, events = run(capsys)
    assert code == 2
    assert events[0]["permanent"] is True and "160.0-beta.1" in events[0]["message"]
    assert not cache.folder.exists()


def test_fetch_raising_exits_1_and_keeps_the_cache(cache: Cache, capsys: pytest.CaptureFixture[str]) -> None:
    def boom() -> None:
        raise OSError("network down")

    cache.install()
    cache.fetch_effect = boom
    code, events = run(capsys)
    assert code == 1
    assert events[0]["permanent"] is False and "network down" in events[0]["message"]
    assert cache.folder.is_dir()


def test_fetch_exiting_nonzero_exits_1(cache: Cache, capsys: pytest.CaptureFixture[str]) -> None:
    def quit_with_one() -> None:
        raise SystemExit(1)

    cache.fetch_effect = quit_with_one
    code, events = run(capsys)
    assert code == 1
    assert events[0]["permanent"] is False


def test_fetch_exiting_zero_is_success(cache: Cache, capsys: pytest.CaptureFixture[str]) -> None:
    def quit_clean() -> None:
        cache.install()
        raise SystemExit(0)

    cache.fetch_effect = quit_clean
    assert run(capsys) == (0, [])


def test_missing_executable_exits_1_and_keeps_the_install(
    cache: Cache, capsys: pytest.CaptureFixture[str]
) -> None:
    cache.fetch_effect = lambda: cache.install(executable=False)
    code, events = run(capsys)
    assert code == 1
    assert events[0]["permanent"] is False
    assert cache.folder.is_dir()


def test_remove_guard_refuses_a_folder_outside_the_browsers_folder(tmp_path: Path) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    browsers = tmp_path / "camoufox" / "browsers"
    browsers.mkdir(parents=True)
    for target in (outside, browsers):
        with pytest.raises(fetch_browser.FetchError) as raised:
            fetch_browser.remove_install(target, browsers)
        assert raised.value.permanent
        assert target.is_dir()


def test_bad_arguments_are_permanent(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(capsys, digest="nothex")[0] == 2
    assert run(capsys, build="official")[0] == 2
    assert fetch_browser.main(["fetch_browser.py"]) == 2
