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
_PROGRAM = re.compile(r"[a-z][a-z0-9_-]*")
_CMD_NAMES = {"cmd", "command", "args", "argv"}
_RUNNER_HINTS = ("ffmpeg", "subprocess", "run_", "exec")
# program -> apt package, only where they differ
_APT_PROGRAMS: dict[str, str] = {}


def _str(node: ast.AST) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _first_program(node: ast.AST) -> str | None:
    """Bare program word: first element of a list literal, or a string literal itself."""
    target = node.elts[0] if isinstance(node, ast.List) and node.elts else node
    name = _str(target)
    return name if name and _PROGRAM.fullmatch(name) else None


def _callee(call: ast.Call) -> str:
    func = call.func
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""


def _list_assignment(node: ast.AST) -> str | None:
    """Target name of `name = [...]`, else None."""
    if isinstance(node, ast.Assign) and isinstance(node.value, ast.List) and isinstance(node.targets[0], ast.Name):
        return node.targets[0].id
    return None


def _scan_source(source: str) -> set[str]:
    tree = ast.parse(source)
    walk = list(ast.walk(tree))
    imported = {
        a.asname or a.name
        for n in walk
        if isinstance(n, ast.ImportFrom) and n.module in ("subprocess", "asyncio")
        for a in n.names
        if a.name in _SUBPROCESS_CALLS
    }
    found: set[str] = set()
    for n in walk:
        if isinstance(n, ast.Call) and n.args:
            attr_call = isinstance(n.func, ast.Attribute) and n.func.attr in _SUBPROCESS_CALLS
            if attr_call or (isinstance(n.func, ast.Name) and n.func.id in imported):
                found.add(_first_program(n.args[0]) or "")
        elif _list_assignment(n) in _CMD_NAMES:
            found.add(_first_program(n.value) or "")
    for fn in (n for n in walk if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))):
        body = list(ast.walk(fn))
        passed = {
            a.value.id if isinstance(a, ast.Starred) else a.id
            for c in body
            if isinstance(c, ast.Call) and (_callee(c) in _SUBPROCESS_CALLS or any(h in _callee(c) for h in _RUNNER_HINTS))
            for a in c.args
            if isinstance(a, ast.Name) or (isinstance(a, ast.Starred) and isinstance(a.value, ast.Name))
        }
        for a in body:
            if _list_assignment(a) in passed:
                found.add(_first_program(a.value) or "")
    found.discard("")
    return found


def _program_names(root: Path) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for path in root.rglob("*.py"):
        for name in _scan_source(path.read_text()):
            found.setdefault(name, set()).add(path.name)
    return found


def _installed_programs() -> set[str]:
    instructions = _instructions("Dockerfile")
    final = instructions[max(i for i, x in enumerate(instructions) if x.startswith("FROM ")) :]
    installed: set[str] = set()
    for i in final:
        m = re.match(r"COPY\s+((?:--\S+\s+)+)\S+\s+/usr/local/bin/(\S+)", i)
        if m and "--from=" in m.group(1):
            installed.add(m.group(2))
    apt = {
        re.split(r"[=/]", tok)[0]
        for i in final
        for run in re.findall(r"apt-get install\s+([^&;|$]*)", i)
        for tok in run.split()
        if re.fullmatch(r"[a-z0-9][a-z0-9.+:=/~-]*", tok)
    }
    return installed | {p for p in {*_APT_PROGRAMS, *apt} if _APT_PROGRAMS.get(p, p) in apt}


@pytest.mark.parametrize(
    "source",
    [
        "import subprocess\nsubprocess.run(['git', 'status'])",
        "import asyncio\nasyncio.create_subprocess_exec('git', 'log')",
        "from subprocess import run\nrun(['git', 'status'])",
        "from subprocess import Popen as P\nP(['git', 'log'])",
        "cmd = ['git', 'status']",
        "def f():\n    c = ['git', 'status']\n    return run_ffmpeg(c, 1)",
        "def f():\n    c = ['git', 'status']\n    subprocess.run(c)",
        "def f():\n    c = ['git', 'status']\n    return exec_it(*c)",
    ],
)
def test_scanner_finds_each_call_shape(source: str) -> None:
    assert _scan_source(source) == {"git"}


@pytest.mark.parametrize(
    "source",
    [
        "names = ['foo', 'bar']",
        "other = ['a', '-b']",
        "def f():\n    d = ['a', '-b']\n    return len(d)",
        "def f():\n    c = ['git', 'status']\n    return len(c)",
        "run(['git', 'status'])",  # run not imported from subprocess
    ],
)
def test_scanner_ignores_plain_data(source: str) -> None:
    assert _scan_source(source) == set()


def test_best_effort_scan_finds_programs_the_backend_runs_and_the_dockerfile_installs() -> None:
    """Best-effort AST scan of backend/app subprocess calls against the final image stage."""
    installed = _installed_programs()
    programs = _program_names(_ROOT / "backend" / "app")
    assert {"ffmpeg", "ffprobe"} <= programs.keys(), "scan found no ffmpeg/ffprobe calls; update the scanner"
    assert {"ffmpeg", "ffprobe"} <= installed, f"ffmpeg/ffprobe not both installed: {installed}"
    missing = {p: sorted(f) for p, f in programs.items() if p not in installed}
    assert not missing, f"programs run by the backend but not installed by the Dockerfile: {missing}"
