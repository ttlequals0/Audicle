"""Images carry no curl: it drags in the Kerberos client libraries, so every
HEALTHCHECK probes /health/live with Python's stdlib instead."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_DOCKERFILES = ("Dockerfile", "render/Dockerfile", "tts-wrapper/Dockerfile", "tts-wrapper/Dockerfile.cpu")


def _instructions(name: str) -> list[str]:
    lines = (_ROOT / name).read_text().splitlines()
    text = "\n".join(line for line in lines if not line.lstrip().startswith("#"))
    return [line for line in text.replace("\\\n", " ").splitlines() if line.strip()]


@pytest.mark.parametrize("name", _DOCKERFILES)
def test_image_installs_no_curl_and_healthchecks_with_python(name: str) -> None:
    instructions = _instructions(name)
    assert not [i for i in instructions if re.search(r"\bcurl\b", i)], f"{name} still uses curl"
    healthchecks = [i for i in instructions if i.startswith("HEALTHCHECK")]
    assert len(healthchecks) == 1, name
    assert "CMD " in healthchecks[0] and "python -I -c" in healthchecks[0], name
    assert "urllib.request" in healthchecks[0] and "/health/live" in healthchecks[0], name


@pytest.mark.parametrize("name", (*_DOCKERFILES, "render/egress-proxy/Dockerfile"))
def test_sid_package_blocks_pin_clean_up_and_verify(name: str) -> None:
    sid_runs = [i for i in _instructions(name) if "sid.sources" in i and i.startswith("RUN")]
    assert len(sid_runs) == 1, name
    run = sid_runs[0]
    assert "Pin-Priority: 100" in run
    assert re.search(r"rm -f[^&]*/etc/apt/sources\.list\.d/sid\.sources", run)
    assert re.search(r"rm -f[^&]*/etc/apt/preferences\.d/sid", run)
    assert "dpkg --compare-versions" in run
    # the guard: snapshot installed packages around the sid install and fail on other changes
    assert run.count("dpkg-query -W -f='${Package} ${Version}") == 2
    assert "the sid install changed other packages" in run


def _sid_floors(name: str) -> dict[str, str]:
    (run,) = [i for i in _instructions(name) if "sid.sources" in i and i.startswith("RUN")]
    match = re.search(r"pkgs='([^']*)'", run)
    assert match, name
    return dict(entry.split("=", 1) for entry in match.group(1).split())


def test_shared_sid_packages_use_the_same_floor_version_everywhere() -> None:
    names = (*_DOCKERFILES, "render/egress-proxy/Dockerfile")
    seen: dict[str, dict[str, str]] = {}
    for name in names:
        for package, version in _sid_floors(name).items():
            seen.setdefault(package, {})[name] = version
    for package, versions in seen.items():
        assert len(set(versions.values())) == 1, f"{package} floors disagree: {versions}"


_SUBPROCESS_CALLS = {"run", "Popen", "check_call", "check_output", "call", "create_subprocess_exec"}


def _str(node: ast.AST) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _program_names(root: Path) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for path in root.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            name = None
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args:
                if node.func.attr in _SUBPROCESS_CALLS:
                    arg = node.args[0]
                    name = _str(arg.elts[0]) if isinstance(arg, ast.List) and arg.elts else _str(arg)
            elif isinstance(node, ast.List) and len(node.elts) > 1:
                # command lists built in a variable and passed on, e.g. ["ffmpeg", "-y", ...]
                first, second = _str(node.elts[0]), _str(node.elts[1])
                if first and second and second.startswith("-") and re.fullmatch(r"[a-z][a-z0-9_-]*", first):
                    name = first
            if name:
                found.setdefault(name, set()).add(path.name)
    return found


def test_every_program_the_backend_runs_is_installed_by_the_app_dockerfile() -> None:
    installed = {
        Path(m.group(1)).name
        for i in _instructions("Dockerfile")
        for m in [re.match(r"COPY --from=\S+ \S+ (/usr/local/bin/\S+)", i)]
        if m
    }
    programs = _program_names(_ROOT / "backend" / "app")
    assert {"ffmpeg", "ffprobe"} <= programs.keys(), "scan found no ffmpeg/ffprobe calls; update the scanner"
    missing = {p: sorted(f) for p, f in programs.items() if p not in installed}
    assert not missing, f"programs run by the backend but not installed by the Dockerfile: {missing}"
