"""Path-to-job scoping for .github/workflows/ci.yml."""

from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ci_scope.py"
_spec = importlib.util.spec_from_file_location("ci_scope", _SCRIPT)
assert _spec and _spec.loader
ci_scope = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ci_scope)

ALL = set(ci_scope.FLAGS)


@pytest.mark.parametrize(
    ("path", "flags"),
    [
        (".github/workflows/ci.yml", ALL),
        ("VERSION", {"backend", "render", "tts", "app_image"}),
        ("CHANGELOG.md", {"backend"}),
        ("frontend/src/App.tsx", {"frontend", "app_image"}),
        ("branding/logo.svg", {"frontend", "app_image"}),
        ("render/renderer.py", {"lint", "render", "backend"}),
        ("tts-wrapper/engine.py", {"lint", "tts", "backend"}),
        ("backend/tests/test_x.py", {"lint", "backend"}),
        ("backend/app/main.py", {"lint", "backend", "app_image"}),
        ("scripts/changelog_section.py", {"lint", "backend"}),
        ("scripts/rotate_master_passphrase.py", {"lint", "backend", "app_image"}),
        ("pyproject.toml", {"lint", "backend", "app_image"}),
        ("uv.lock", {"lint", "backend", "app_image"}),
        ("Dockerfile", {"backend", "app_image"}),
        ("entrypoint.sh", {"backend", "app_image"}),
        (".dockerignore", {"backend", "app_image"}),
        ("openapi.yaml", {"backend"}),
        ("docker-compose.yml", {"backend"}),
        (".trivyignore.tts", {"backend"}),
        (".env.example", {"backend"}),
        ("packaging/macos/build_app.sh", {"lint"}),
        ("ios-shortcut/shortcut.json", {"lint"}),
        ("packaging/macos/server.env", {"lint", "backend"}),
        ("docs/installation.md", set()),
        ("README.md", set()),
        ("LICENSE", set()),
        ("docs/screenshots/x.png", set()),
        ("redo-menu.png", ALL),
    ],
)
def test_flags_for(path, flags):
    assert ci_scope.flags_for(path) == flags


def test_union_cases():
    assert ci_scope.flags_for("backend/app/reference/README.md") == {
        "lint",
        "backend",
        "app_image",
    }
    assert ci_scope.flags_for("scripts/sync_design_tokens.mjs") == {
        "lint",
        "backend",
        "frontend",
        "app_image",
    }
    assert ci_scope.flags_for(".github/workflows/ci.yml") == ALL


def test_docs_only_runs_nothing():
    scope = ci_scope.compute_scope(["README.md", "docs/installation.md", "docs/screenshots/x.png"])
    assert list(scope) == list(ci_scope.FLAGS)
    assert not any(scope.values())
    assert ci_scope.arm64_matrix(scope) == []


def test_unmatched_path_runs_everything():
    assert all(ci_scope.compute_scope(["some-new-tool/x.txt"]).values())


def test_empty_input_runs_everything():
    scope = ci_scope.compute_scope(["", "  "])
    assert all(scope.values())
    assert len(ci_scope.arm64_matrix(scope)) == 4


def test_render_arm64_images():
    scope = ci_scope.compute_scope(["render/renderer.py"])
    names = [i["name"] for i in ci_scope.arm64_matrix(scope)]
    assert names == ["render", "render-egress"]


def test_backend_test_change():
    scope = ci_scope.compute_scope(["backend/tests/test_x.py"])
    assert scope["backend"] is True
    assert scope["lint"] is True
    assert scope["app_image"] is False
    assert ci_scope.arm64_matrix(scope) == []


def test_main_output(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("render/renderer.py\0README.md\0"))
    ci_scope.main()
    lines = capsys.readouterr().out.splitlines()
    assert [ln.split("=", 1)[0] for ln in lines] == ["scope", "arm64_matrix"]
    scope = json.loads(lines[0].split("=", 1)[1])
    matrix = json.loads(lines[1].split("=", 1)[1])
    assert scope["render"] is True
    assert scope["tts"] is False
    assert [i["name"] for i in matrix] == ["render", "render-egress"]
    assert " " not in lines[0]
