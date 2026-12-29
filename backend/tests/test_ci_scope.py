"""Path-to-job scoping for .github/workflows/ci.yml."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ci_scope.py"
_spec = importlib.util.spec_from_file_location("ci_scope", _SCRIPT)
assert _spec and _spec.loader
ci_scope = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ci_scope)

ALL_FOUR = {"backend", "render", "tts", "frontend"}


@pytest.mark.parametrize(
    ("path", "areas"),
    [
        (".github/workflows/ci.yml", ALL_FOUR),
        ("VERSION", {"backend", "render", "tts"}),
        ("CHANGELOG.md", {"changelog"}),
        ("frontend/src/App.tsx", {"frontend"}),
        ("branding/logo.svg", {"frontend"}),
        ("scripts/sync_design_tokens.mjs", {"frontend"}),
        ("render/renderer.py", {"render", "backend"}),
        ("tts-wrapper/engine.py", {"tts", "backend"}),
        ("backend/app/main.py", {"backend"}),
        ("scripts/changelog_section.py", {"backend"}),
        ("pyproject.toml", {"backend"}),
        ("uv.lock", {"backend"}),
        ("openapi.yaml", {"backend"}),
        ("Dockerfile", {"backend"}),
        ("entrypoint.sh", {"backend"}),
        (".dockerignore", {"backend"}),
        (".env.example", {"backend"}),
        ("docker-compose.yml", {"backend"}),
        (".trivyignore.tts", {"backend"}),
        ("docs/installation.md", {"docs"}),
        ("README.md", {"docs"}),
        ("LICENSE", {"docs"}),
        ("screenshot.png", {"docs"}),
        ("something/unknown.bin", ALL_FOUR),
        ("./README.md", {"docs"}),
    ],
)
def test_classify_path(path, areas):
    assert ci_scope.classify_path(path) == areas


def test_rule_order_examples():
    assert ci_scope.classify_path("backend/app/reference/README.md") == {"backend"}
    assert ci_scope.classify_path("packaging/macos/README.md") == {"docs"}
    assert ci_scope.classify_path("packaging/macos/build_app.sh") == ALL_FOUR


def test_docs_only_runs_nothing():
    scope = ci_scope.compute_scope(["README.md", "docs/installation.md", "docs/README.md"])
    assert list(scope) == list(ci_scope.KEYS)
    assert not any(scope.values())


def test_changelog_alone():
    scope = ci_scope.compute_scope(["CHANGELOG.md"])
    assert {k for k, v in scope.items() if v} == {"repo_text"}


def test_changelog_with_backend():
    scope = ci_scope.compute_scope(["CHANGELOG.md", "backend/app/main.py"])
    assert scope["backend"] is True
    assert scope["repo_text"] is False


def test_render_change_scope():
    scope = ci_scope.compute_scope(["render/renderer.py"])
    assert scope == {
        "lint": True,
        "backend": True,
        "repo_text": False,
        "render": True,
        "tts": False,
        "frontend": False,
        "app_image": True,
    }


@pytest.mark.parametrize("kwargs", [{"paths": []}, {"paths": ["README.md"], "force_all": True}])
def test_everything_on(kwargs):
    scope = ci_scope.compute_scope(**kwargs)
    assert all(scope.values())
    assert list(scope) == list(ci_scope.KEYS)


def test_split_paths():
    assert ci_scope.split_paths("a.py\0b dir/c.py\0") == ["a.py", "b dir/c.py", ""]
    assert ci_scope.split_paths("a.py\nb.py\n") == ["a.py", "b.py"]


def test_main_output(capsys):
    ci_scope.main(["README.md"])
    lines = capsys.readouterr().out.splitlines()
    assert lines == [f"{k}=false" for k in ci_scope.KEYS]
    ci_scope.main(["--all"])
    lines = capsys.readouterr().out.splitlines()
    assert lines == [f"{k}=true" for k in ci_scope.KEYS]
