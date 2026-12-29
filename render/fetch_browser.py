"""Fetch a pinned Camoucat build and verify it against its SHA-256 digest.

Usage: python fetch_browser.py <build> <sha256> [--install-to <cache home>], for example official/159.0-beta.48 262d...
       python fetch_browser.py --model-only

--model-only installs fpgen's fingerprint model (pinned and SHA-256 checked by camoucore) into the package's
data folder and exits. Run it once at build time as the user that owns site-packages: the browser fetch and every
launch need the model but must never write into site-packages (the Docker build fetches as an unprivileged user,
and the Mac bundle is signed). The fetch fails closed when the model is absent instead of downloading it.

Without --install-to the browser is fetched and verified in place (the Docker build). With it, XDG_CACHE_HOME
must point at a staging folder that nothing else reads: the script fetches and verifies there, then moves the
staging camoucat folder into <cache home>/camoucat, so the live cache only ever receives a verified build.

Stdout holds one JSON event per failure; camoucat prints its own progress text there too.
Exit codes: 0 verified, 1 failed and worth retrying, 3 permanent (wrong build, digest mismatch, no digest).
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
import re
import runpy
import shutil
import sys
from pathlib import Path

EXIT_RETRY = 1
# Not 2: the interpreter itself exits 2 when it cannot open the script.
EXIT_PERMANENT = 3
# The package installs into a pre-existing camoufox folder in preference to a new camoucat one.
STAGING_NAMES = ("camoucat", "camoufox")
SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class FetchError(Exception):
    def __init__(self, message: str, permanent: bool = False) -> None:
        super().__init__(message)
        self.permanent = permanent


def emit_error(message: str, permanent: bool) -> None:
    print(json.dumps({"event": "error", "message": message, "permanent": permanent}), flush=True)


def split_build(build: str) -> tuple[str, str]:
    """'official/159.0-beta.48' -> ('159.0', 'beta.48'), the pair camoucat writes to version.json."""
    version, _, number = build.rpartition("/")[2].partition("-")
    if not version or not number:
        raise FetchError(f"the browser build {build!r} is not <repo>/<version>-<build>", permanent=True)
    return version, number


def run_fetch(build: str) -> None:
    saved = sys.argv
    sys.argv = ["camoucat", "fetch", build]
    try:
        runpy.run_module("camoucat", run_name="__main__")
    except SystemExit as exc:
        if exc.code not in (0, None):
            raise FetchError(f"camoucat fetch exited with {exc.code}") from exc
    except Exception as exc:
        raise FetchError(f"camoucat fetch failed: {exc}") from exc
    finally:
        sys.argv = saved


def installed_folders(install_dir: Path) -> list[Path]:
    """Every install folder under browsers/<repo>/<version>-<build>, found on disk."""
    return sorted(path.parent for path in (install_dir / "browsers").glob("*/*/version.json"))


def remove_within(path: Path, root: Path) -> None:
    path = path.resolve()
    root = root.resolve()
    if path == root or not path.is_relative_to(root):
        raise FetchError(f"refusing to remove {path}: it is outside {root}", permanent=True)
    shutil.rmtree(path)


def clear_staging(staging: Path, live: Path) -> None:
    if staging.name not in STAGING_NAMES or staging.resolve() == live.resolve() or live.resolve().is_relative_to(
        staging.resolve()
    ):
        raise FetchError(f"refusing to clear {staging}: it is not a staging folder apart from {live}", permanent=True)
    if staging.exists():
        remove_within(staging, staging.parent)


def check_install(
    install_dir: Path, build: str, sha256: str, remove_on_mismatch: bool
) -> None:
    """Verify the install that was just fetched; a mismatch is permanent."""
    from camoucat.pkgman import launch_path

    version, number = split_build(build)
    found = {}
    for folder in installed_folders(install_dir):
        try:
            found[folder] = json.loads((folder / "version.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise FetchError(f"version.json in {folder} is unreadable: {exc}") from exc
    if not found:
        raise FetchError("camoucat installed no browser")
    matching = [f for f, info in found.items() if (info.get("version"), info.get("build")) == (version, number)]
    if matching:
        folder = matching[0]
        info = found[folder]
        recorded = str(info.get("sha256") or "").lower()
        if not recorded:
            problem = "the installed browser records no SHA-256 digest"
        elif recorded != sha256.lower():
            problem = f"the installed browser digest {recorded} does not match the pinned {sha256.lower()}"
        else:
            problem = ""
    elif len(found) == 1:
        folder, info = next(iter(found.items()))
        problem = (
            f"the installed browser is {info.get('version')}-{info.get('build')}, not the pinned "
            f"{version}-{number}"
        )
    else:
        raise FetchError("cannot tell which of several installs was just fetched")
    if problem:
        if remove_on_mismatch:
            remove_within(folder, install_dir / "browsers")
        raise FetchError(f"{problem}; the install was rejected", permanent=True)
    try:
        executable = Path(launch_path(folder))
    except Exception as exc:
        raise FetchError(f"the browser is missing after the download: {exc}") from exc
    if not (executable.is_file() and os.access(executable, os.X_OK)):
        raise FetchError("the browser is missing after the download")


def promote(staging: Path, live: Path) -> None:
    """Replace the live camoucat folder with the verified staging one; never copies."""
    live.parent.mkdir(parents=True, exist_ok=True)
    backup = live.with_name(live.name + ".old")
    if backup.exists():
        shutil.rmtree(backup)
    had_live = live.exists()
    try:
        if had_live:
            os.replace(live, backup)
        os.replace(staging, live)
    except OSError as exc:
        if had_live and backup.exists() and not live.exists():
            os.replace(backup, live)
        if exc.errno == errno.EXDEV:
            raise FetchError(f"staging and {live} are on different volumes, so the move was refused") from exc
        raise FetchError(f"could not move the verified browser into {live}: {exc}") from exc
    if had_live:
        shutil.rmtree(backup, ignore_errors=True)


def install_model() -> None:
    """Install fpgen's pinned model, then confirm every file matches the pin."""
    # Deferred: camoucore comes with the optional render extra, which the test environment does not install.
    from camoucore.fpgen_model import ensure_fpgen_model, fpgen_data_dir, is_pinned

    try:
        ensure_fpgen_model()
        installed = is_pinned()
    except Exception as exc:
        raise FetchError(f"fpgen model installation failed: {exc}") from exc
    if not installed:
        raise FetchError(f"the fpgen model in {fpgen_data_dir()} does not match its pin", permanent=True)


def require_model() -> None:
    """Fail closed when the model is absent: camoucat would otherwise write it into site-packages."""
    from camoucore.fpgen_model import fpgen_data_dir, is_pinned

    if not is_pinned():
        raise FetchError(
            f"the fpgen model is not installed in {fpgen_data_dir()}; install it first with "
            "fetch_browser.py --model-only (at build time, as the owner of site-packages)",
            permanent=True,
        )


def run(build: str, sha256: str, install_to: Path | None) -> None:
    from camoucat.pkgman import INSTALL_DIR

    require_model()
    install_dir = Path(INSTALL_DIR)
    if install_to is None:
        run_fetch(build)
        check_install(install_dir, build, sha256, remove_on_mismatch=True)
        return
    live = install_to / "camoucat"
    # The verified pin is already live: nothing to download.
    with contextlib.suppress(FetchError):
        check_install(live, build, sha256, remove_on_mismatch=False)
        return
    clear_staging(install_dir, live)
    try:
        run_fetch(build)
        check_install(install_dir, build, sha256, remove_on_mismatch=False)
        promote(install_dir, live)
    except BaseException:
        with contextlib.suppress(FetchError, OSError):
            clear_staging(install_dir, live)
        raise


def main(argv: list[str]) -> int:
    try:
        args = argv[1:]
        if args == ["--model-only"]:
            install_model()
            return 0
        install_to = None
        if len(args) == 4 and args[2] == "--install-to":
            install_to = Path(args[3])
            args = args[:2]
        if len(args) != 2:
            raise FetchError("usage: fetch_browser.py <build> <sha256> [--install-to <cache home>] | --model-only", permanent=True)
        build, sha256 = args
        if not SHA256_RE.match(sha256):
            raise FetchError("the pinned SHA-256 is not 64 hex characters", permanent=True)
        split_build(build)
        run(build, sha256, install_to)
    except FetchError as exc:
        emit_error(str(exc), exc.permanent)
        return EXIT_PERMANENT if exc.permanent else EXIT_RETRY
    except Exception as exc:
        emit_error(str(exc), False)
        return EXIT_RETRY
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
