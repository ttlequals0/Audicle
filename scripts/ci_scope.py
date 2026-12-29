"""Classify changed paths into CI areas and print key=value lines for GITHUB_OUTPUT."""

import argparse
import sys
from pathlib import PurePosixPath

KEYS = ("lint", "backend", "repo_text", "render", "tts", "frontend", "app_image")
EVERYTHING = {"backend", "render", "tts", "frontend"}
BACKEND_FILES = {
    "pyproject.toml",
    "uv.lock",
    "openapi.yaml",
    "Dockerfile",
    "entrypoint.sh",
    ".dockerignore",
    ".env.example",
}


def classify_path(path):
    """Return the set of areas a changed path belongs to."""
    p = path.strip().removeprefix("./")
    name = PurePosixPath(p).name
    if p.startswith(".github/"):
        return set(EVERYTHING)
    if p == "VERSION":
        return {"backend", "render", "tts"}
    if p == "CHANGELOG.md":
        return {"changelog"}
    if (
        p.startswith(("frontend/", "branding/"))
        or p == "scripts/sync_design_tokens.mjs"
    ):
        return {"frontend"}
    # Backend tests read render/Dockerfile and tts-wrapper/engine.py.
    if p.startswith("render/"):
        return {"render", "backend"}
    if p.startswith("tts-wrapper/"):
        return {"tts", "backend"}
    if (
        p.startswith(("backend/", "scripts/"))
        or p in BACKEND_FILES
        or name.startswith(("docker-compose", ".trivyignore"))
    ):
        return {"backend"}
    if (
        p.startswith("docs/")
        or name.endswith(".md")
        or name.startswith("LICENSE")
        or ("/" not in p and p.endswith(".png"))
    ):
        return {"docs"}
    return set(EVERYTHING)


def compute_scope(paths, force_all=False):
    """Map changed paths to boolean CI outputs; no paths means run everything."""
    paths = [p for p in (x.strip() for x in paths) if p]
    if force_all or not paths:
        return dict.fromkeys(KEYS, True)
    areas = set()
    for p in paths:
        areas |= classify_path(p)
    backend = "backend" in areas
    render = "render" in areas
    tts = "tts" in areas
    frontend = "frontend" in areas
    return {
        "lint": backend or render or tts,
        "backend": backend,
        "repo_text": "changelog" in areas and not backend,
        "render": render,
        "tts": tts,
        "frontend": frontend,
        "app_image": backend or frontend,
    }


def split_paths(text):
    """Paths from `git diff -z` output (NUL separated) or one per line."""
    return text.split("\0") if "\0" in text else text.splitlines()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*")
    parser.add_argument("--all", action="store_true", help="force every area on")
    args = parser.parse_args(argv)
    paths = args.paths or ([] if args.all or sys.stdin.isatty() else split_paths(sys.stdin.read()))
    for key, value in compute_scope(paths, args.all).items():
        print(f"{key}={'true' if value else 'false'}")


if __name__ == "__main__":
    main()
