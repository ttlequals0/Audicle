"""Fetch a pinned Camoufox build and verify it against its SHA-256 digest.

Usage: python fetch_browser.py <build> <sha256>, for example official/159.0-beta.43 7a9e...

Stdout carries one JSON event per failure; camoufox prints its own progress text there too.
Exit codes: 0 verified, 1 failed and worth retrying, 2 permanent (wrong build, digest mismatch, no digest).
"""

from __future__ import annotations

import json
import os
import re
import runpy
import shutil
import sys
from pathlib import Path

EXIT_RETRY = 1
EXIT_PERMANENT = 2
SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class FetchError(Exception):
    def __init__(self, message: str, permanent: bool = False) -> None:
        super().__init__(message)
        self.permanent = permanent


def emit_error(message: str, permanent: bool) -> None:
    print(json.dumps({"event": "error", "message": message, "permanent": permanent}), flush=True)


def split_build(build: str) -> tuple[str, str]:
    """'official/159.0-beta.43' -> ('159.0', 'beta.43'), the pair camoufox writes to version.json."""
    version, _, number = build.rpartition("/")[2].partition("-")
    if not version or not number:
        raise FetchError(f"the browser build {build!r} is not <repo>/<version>-<build>", permanent=True)
    return version, number


def run_fetch(build: str) -> None:
    saved = sys.argv
    sys.argv = ["camoufox", "fetch", build]
    try:
        runpy.run_module("camoufox", run_name="__main__")
    except SystemExit as exc:
        if exc.code not in (0, None):
            raise FetchError(f"camoufox fetch exited with {exc.code}") from exc
    except Exception as exc:
        raise FetchError(f"camoufox fetch failed: {exc}") from exc
    finally:
        sys.argv = saved


def install_folder(executable: Path) -> Path:
    """The nearest parent of the executable that holds version.json."""
    for parent in executable.parents:
        if (parent / "version.json").is_file():
            return parent
    raise FetchError(f"no version.json found above {executable}")


def remove_install(folder: Path, browsers: Path) -> None:
    folder = folder.resolve()
    browsers = browsers.resolve()
    if folder == browsers or not folder.is_relative_to(browsers):
        raise FetchError(f"refusing to remove {folder}: it is outside {browsers}", permanent=True)
    shutil.rmtree(folder)


def verify(build: str, sha256: str) -> None:
    from camoufox.pkgman import INSTALL_DIR, launch_path

    try:
        executable = Path(launch_path())
    except Exception as exc:
        raise FetchError(f"the browser is missing after the download: {exc}") from exc
    if not (executable.is_file() and os.access(executable, os.X_OK)):
        raise FetchError("the browser is missing after the download")
    folder = install_folder(executable)
    try:
        info = json.loads((folder / "version.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise FetchError(f"version.json in {folder} is unreadable: {exc}") from exc
    version, number = split_build(build)
    recorded = str(info.get("sha256") or "").lower()
    if (info.get("version"), info.get("build")) != (version, number):
        problem = (
            f"the installed browser is {info.get('version')}-{info.get('build')}, not the pinned "
            f"{version}-{number}"
        )
    elif not recorded:
        problem = "the installed browser records no SHA-256 digest"
    elif recorded != sha256.lower():
        problem = f"the installed browser digest {recorded} does not match the pinned {sha256.lower()}"
    else:
        return
    remove_install(folder, Path(INSTALL_DIR) / "browsers")
    raise FetchError(f"{problem}; the install was removed", permanent=True)


def main(argv: list[str]) -> int:
    try:
        if len(argv) != 3:
            raise FetchError("usage: fetch_browser.py <build> <sha256>", permanent=True)
        build, sha256 = argv[1], argv[2]
        if not SHA256_RE.match(sha256):
            raise FetchError("the pinned SHA-256 is not 64 hex characters", permanent=True)
        split_build(build)
        run_fetch(build)
        verify(build, sha256)
    except FetchError as exc:
        emit_error(str(exc), exc.permanent)
        return EXIT_PERMANENT if exc.permanent else EXIT_RETRY
    except Exception as exc:
        emit_error(str(exc), False)
        return EXIT_RETRY
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
