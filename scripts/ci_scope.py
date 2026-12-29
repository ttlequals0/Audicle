"""Map changed paths to CI job flags and the arm64 image matrix for GITHUB_OUTPUT."""

import json
import sys
from fnmatch import fnmatchcase

FLAGS = ("lint", "backend", "render", "tts", "frontend", "app_image")
ALL = frozenset(FLAGS)

# A path gets the union of the flags of every matching row; no match means ALL.
# render and tts-wrapper include backend because backend tests read
# render/Dockerfile and tts-wrapper/engine.py. packaging/macos/server.env is read
# by a backend test. The app_image rows are the files the app Dockerfile copies.
RULES = (
    ((".github/*",), ALL),
    (("VERSION",), {"backend", "render", "tts", "app_image"}),
    (("CHANGELOG.md",), {"backend"}),
    (("frontend/*", "branding/*", "scripts/sync_design_tokens.mjs"), {"frontend", "app_image"}),
    (("render/*",), {"lint", "render", "backend"}),
    (("tts-wrapper/*",), {"lint", "tts", "backend"}),
    (("backend/*",), {"lint", "backend"}),
    (("backend/app/*",), {"app_image"}),
    (("scripts/*",), {"lint", "backend"}),
    (("scripts/rotate_master_passphrase.py",), {"app_image"}),
    (("pyproject.toml", "uv.lock"), {"lint", "backend", "app_image"}),
    (("Dockerfile", "entrypoint.sh", ".dockerignore"), {"backend", "app_image"}),
    (("openapi.yaml", "docker-compose*", ".trivyignore*", ".env.example"), {"backend"}),
    (("packaging/*", "ios-shortcut/*"), {"lint"}),
    (("packaging/macos/server.env",), {"backend"}),
    (("docs/*", "*.md", "LICENSE*", "*.png"), set()),
)

ARM64_IMAGES = (
    ("app_image", {"name": "app", "context": ".", "file": "Dockerfile"}),
    ("render", {"name": "render", "context": "render", "file": "render/Dockerfile"}),
    (
        "tts",
        {
            "name": "tts-cpu",
            "context": "tts-wrapper",
            "file": "tts-wrapper/Dockerfile.cpu",
            "wrapper_version": True,
        },
    ),
    (
        "render",
        {
            "name": "render-egress",
            "context": "render/egress-proxy",
            "file": "render/egress-proxy/Dockerfile",
        },
    ),
)


def flags_for(path):
    """Return the flags a changed path switches on."""
    flags = set()
    matched = False
    for globs, row_flags in RULES:
        if any(fnmatchcase(path, g) for g in globs):
            matched = True
            flags |= row_flags
    return flags if matched else set(ALL)


def compute_scope(paths):
    """Map changed paths to job flags; no paths means run everything."""
    paths = [p for p in (x.strip() for x in paths) if p]
    if not paths:
        return dict.fromkeys(FLAGS, True)
    on = set()
    for p in paths:
        on |= flags_for(p)
    return {f: f in on for f in FLAGS}


def arm64_matrix(scope):
    """Return the arm64 image entries whose flag is on."""
    return [image for flag, image in ARM64_IMAGES if scope[flag]]


def main():
    scope = compute_scope(sys.stdin.read().split("\0"))
    compact = {"separators": (",", ":")}
    print(f"scope={json.dumps(scope, **compact)}")
    print(f"arm64_matrix={json.dumps(arm64_matrix(scope), **compact)}")


if __name__ == "__main__":
    main()
