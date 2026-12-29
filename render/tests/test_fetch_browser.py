from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

import fetch_browser

BUILD = "official/159.0-beta.48"
DIGEST = "262d445e35e62294f8dbd83c7f9fc61df8c388440620f84d38c2041c14162047"


class Cache:
    """A fake camoucat install under tmp_path, wired in through sys.modules."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.install_dir = tmp_path / "camoucat"
        self.folder = self.install_dir / "browsers" / "official" / "159.0-beta.48-262d445e"
        self.executable = self.folder / "Camoucat.app" / "Contents" / "Resources" / "camoucat-bin"
        self.fetch_calls: list[list[str]] = []
        self.fetch_effect = self.install
        pkgman = types.ModuleType("camoucat.pkgman")
        pkgman.INSTALL_DIR = self.install_dir
        pkgman.launch_path = self.launch_path
        monkeypatch.setitem(sys.modules, "camoucat.pkgman", pkgman)
        self.model_present = True
        self.model_installs = 0
        model = types.ModuleType("camoucore.fpgen_model")
        model.is_pinned = lambda: self.model_present
        model.fpgen_data_dir = lambda: tmp_path / "fpgen" / "data"
        model.ensure_fpgen_model = self.ensure_model
        monkeypatch.setitem(sys.modules, "camoucore.fpgen_model", model)
        monkeypatch.setattr(fetch_browser.runpy, "run_module", self.run_module)

    def ensure_model(self) -> None:
        self.model_installs += 1
        self.model_present = True

    def launch_path(self, browser_path: Path | None = None) -> str:
        exe = Path(browser_path or self.folder) / "Camoucat.app" / "Contents" / "Resources" / "camoucat-bin"
        if not exe.exists():
            raise FileNotFoundError(str(exe))
        return str(exe)

    def install(self, record: dict | None = None, executable: bool = True) -> None:
        self.executable.parent.mkdir(parents=True, exist_ok=True)
        if executable:
            self.executable.write_text("#!/bin/sh\n")
            self.executable.chmod(0o755)
        info = {"version": "159.0", "build": "beta.48", "sha256": DIGEST} if record is None else record
        (self.folder / "version.json").write_text(json.dumps(info))

    def run_module(self, name: str, run_name: str) -> None:
        self.fetch_calls.append(list(sys.argv))
        self.fetch_effect()


@pytest.fixture
def cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Cache:
    return Cache(tmp_path, monkeypatch)


def run(
    capsys: pytest.CaptureFixture[str], build: str = BUILD, digest: str = DIGEST, live: Path | None = None
) -> tuple[int, list[dict]]:
    argv = ["fetch_browser.py", build, digest] + (["--install-to", str(live)] if live else [])
    code = fetch_browser.main(argv)
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    return code, events


def test_success_passes_the_build_to_camoucat(cache: Cache, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(capsys) == (0, [])
    assert cache.fetch_calls == [["camoucat", "fetch", BUILD]]
    assert cache.folder.is_dir()


def test_digest_comparison_ignores_case(cache: Cache, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(capsys, digest=DIGEST.upper()) == (0, [])


def test_digest_mismatch_removes_the_install_and_is_permanent(
    cache: Cache, capsys: pytest.CaptureFixture[str]
) -> None:
    cache.fetch_effect = lambda: cache.install({"version": "159.0", "build": "beta.48", "sha256": "ab" * 32})
    code, events = run(capsys)
    assert code == 3
    assert events[0]["event"] == "error" and events[0]["permanent"] is True
    assert not cache.folder.exists()
    assert (cache.install_dir / "browsers").is_dir()


def test_missing_sha256_is_permanent_and_removes_the_install(
    cache: Cache, capsys: pytest.CaptureFixture[str]
) -> None:
    cache.fetch_effect = lambda: cache.install({"version": "159.0", "build": "beta.48"})
    code, events = run(capsys)
    assert code == 3
    assert events[0]["permanent"] is True and "no SHA-256" in events[0]["message"]
    assert not cache.folder.exists()


def test_wrong_build_is_permanent_and_removes_the_install(
    cache: Cache, capsys: pytest.CaptureFixture[str]
) -> None:
    cache.fetch_effect = lambda: cache.install({"version": "160.0", "build": "beta.1", "sha256": DIGEST})
    code, events = run(capsys)
    assert code == 3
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
    browsers = tmp_path / "camoucat" / "browsers"
    browsers.mkdir(parents=True)
    for target in (outside, browsers):
        with pytest.raises(fetch_browser.FetchError) as raised:
            fetch_browser.remove_within(target, browsers)
        assert raised.value.permanent
        assert target.is_dir()


def test_bad_arguments_are_permanent(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(capsys, digest="nothex")[0] == 3
    assert run(capsys, build="official")[0] == 3
    assert fetch_browser.main(["fetch_browser.py"]) == 3


def _live(tmp_path: Path) -> Path:
    return tmp_path / "live"


def _old_live_install(live: Path) -> Path:
    marker = live / "camoucat" / "old.txt"
    marker.parent.mkdir(parents=True)
    marker.write_text("older build")
    return marker


def test_staging_success_moves_the_install_into_the_live_cache(
    cache: Cache, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    live = _live(tmp_path)
    assert run(capsys, live=live) == (0, [])
    moved = live / "camoucat" / "browsers" / "official" / "159.0-beta.48-262d445e" / "version.json"
    assert moved.is_file()
    assert not cache.install_dir.exists()


def test_staging_skips_the_download_when_the_live_cache_has_the_verified_pin(
    cache: Cache, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    live = _live(tmp_path)
    assert run(capsys, live=live) == (0, [])
    assert run(capsys, live=live) == (0, [])
    assert len(cache.fetch_calls) == 1


def test_staging_success_replaces_an_older_live_install(
    cache: Cache, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    live = _live(tmp_path)
    marker = _old_live_install(live)
    assert run(capsys, live=live) == (0, [])
    assert not marker.exists()
    assert (live / "camoucat" / "browsers").is_dir()
    assert not (live / "camoucat.old").exists()


def test_staging_digest_mismatch_leaves_the_live_cache_untouched(
    cache: Cache, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    live = _live(tmp_path)
    marker = _old_live_install(live)
    cache.fetch_effect = lambda: cache.install({"version": "159.0", "build": "beta.48", "sha256": "ab" * 32})
    code, events = run(capsys, live=live)
    assert code == 3
    assert events[0]["permanent"] is True
    assert marker.is_file()
    assert not cache.install_dir.exists()


def test_staging_fetch_that_installs_nothing_is_not_permanent(
    cache: Cache, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    live = _live(tmp_path)
    marker = _old_live_install(live)
    cache.fetch_effect = lambda: None
    code, events = run(capsys, live=live)
    assert code == 1
    assert events[0]["permanent"] is False
    assert marker.is_file()




def test_a_leftover_staging_folder_is_removed_before_fetching(
    cache: Cache, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    leftover = cache.install_dir / "browsers" / "official" / "stale" / "version.json"
    leftover.parent.mkdir(parents=True)
    leftover.write_text(json.dumps({"version": "1.0", "build": "beta.1", "sha256": DIGEST}))
    cache.fetch_effect = lambda: None
    code, events = run(capsys, live=_live(tmp_path))
    assert code == 1 and "no browser" in events[0]["message"]
    assert not cache.install_dir.exists()


def test_staging_refuses_to_clear_the_live_folder(tmp_path: Path) -> None:
    live = tmp_path / "live"
    with pytest.raises(fetch_browser.FetchError):
        fetch_browser.clear_staging(live / "camoucat", live / "camoucat")


def test_model_only_installs_the_model_and_fetches_no_browser(cache: Cache, capsys: pytest.CaptureFixture[str]) -> None:
    cache.model_present = False
    assert fetch_browser.main(["fetch_browser.py", "--model-only"]) == 0
    assert (cache.model_installs, cache.fetch_calls) == (1, [])


def test_model_only_fails_when_the_installed_files_do_not_match_the_pin(
    cache: Cache, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cache.model_present = False
    monkeypatch.setattr(cache, "ensure_model", lambda: None)
    sys.modules["camoucore.fpgen_model"].ensure_fpgen_model = cache.ensure_model
    assert fetch_browser.main(["fetch_browser.py", "--model-only"]) == fetch_browser.EXIT_PERMANENT
    assert "does not match its pin" in json.loads(capsys.readouterr().out)["message"]


def test_model_only_install_error_is_retryable(
    cache: Cache, capsys: pytest.CaptureFixture[str]
) -> None:
    def boom() -> None:
        raise OSError("network down")

    sys.modules["camoucore.fpgen_model"].ensure_fpgen_model = boom
    assert fetch_browser.main(["fetch_browser.py", "--model-only"]) == fetch_browser.EXIT_RETRY


def test_fetch_fails_closed_when_the_model_is_missing(cache: Cache, capsys: pytest.CaptureFixture[str]) -> None:
    cache.model_present = False
    code, events = run(capsys)
    assert code == fetch_browser.EXIT_PERMANENT
    assert "--model-only" in events[0]["message"]
    assert cache.fetch_calls == [] and cache.model_installs == 0


def test_staging_fails_closed_when_the_model_is_missing_even_with_a_verified_live_pin(
    cache: Cache, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    live = tmp_path / "live"
    cache.install_dir = live / "camoucat"
    cache.model_present = False
    code, _ = run(capsys, live=live)
    assert code == fetch_browser.EXIT_PERMANENT
    assert cache.fetch_calls == []
