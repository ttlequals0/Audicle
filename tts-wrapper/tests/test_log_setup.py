"""Library noise (warnings, print, tqdm) must reach the log as JSON, not raw lines."""

from __future__ import annotations

import io
import json
import logging
import re
import subprocess
import sys
import threading
import warnings
from pathlib import Path

import pytest

from log_setup import capture_stdout, setup_logging

_WRAPPER_DIR = str(Path(__file__).resolve().parent.parent)


@pytest.fixture
def json_logging(capsys):
    """Restores root logging; each test calls ``_configure`` in the call phase so the
    handler binds the stream capsys holds then (it is re-created between phases)."""

    root = logging.getLogger()
    saved = (root.handlers[:], root.level)
    yield capsys
    root.handlers[:] = saved[0]
    root.setLevel(saved[1])
    logging.captureWarnings(False)


def _configure() -> None:
    # pytest swaps warnings.showwarning per test; reset so captureWarnings re-hooks it.
    logging.captureWarnings(False)
    setup_logging("DEBUG", "json")


def _records(out: str) -> list[dict]:
    return [json.loads(line) for line in out.splitlines() if line.strip()]


def test_warning_becomes_one_json_record(json_logging) -> None:
    _configure()
    with warnings.catch_warnings():
        warnings.simplefilter("always")
        warnings.warn_explicit(
            "LoRACompatibleLinear is deprecated.\nUse PEFT instead.",
            FutureWarning,
            "diffusers/models/lora.py",
            42,
        )
    out = json_logging.readouterr().out
    assert len(out.splitlines()) == 1
    record = json.loads(out)
    assert record["logger"] == "py.warnings"
    assert record["level"] == "WARNING"
    assert "LoRACompatibleLinear is deprecated." in record["message"]


def test_captured_print_becomes_debug_record_not_stdout(json_logging) -> None:
    _configure()
    with capture_stdout():
        print("S3 Token -> Mel Inference...")
        sys.stdout.write("loaded PerthNet (Implicit) at step 250,000\n\n")
        sys.stdout.write("partial line without newline")
    records = _records(json_logging.readouterr().out)
    assert [r["message"] for r in records] == [
        "S3 Token -> Mel Inference...",
        "loaded PerthNet (Implicit) at step 250,000",
        "partial line without newline",
    ]
    assert {r["level"] for r in records} == {"DEBUG"}
    assert {r["logger"] for r in records} == {"tts.engine.lib"}


def test_capture_restores_stdout_and_survives_overlap(json_logging) -> None:
    _configure()
    original = sys.stdout
    entered = threading.Event()
    release = threading.Event()

    def other() -> None:
        with capture_stdout():
            entered.set()
            release.wait(5)

    thread = threading.Thread(target=other)
    thread.start()
    entered.wait(5)
    with capture_stdout():
        pass
    assert sys.stdout is not original  # still captured while the other holds it
    release.set()
    thread.join()
    assert sys.stdout is original


class _FakeTty(io.StringIO):
    encoding = "utf-8"
    errors = "strict"

    def fileno(self) -> int:
        return 7

    def isatty(self) -> bool:
        return True


def test_other_threads_print_to_the_real_stream_during_a_capture(json_logging, monkeypatch) -> None:
    real = _FakeTty()
    monkeypatch.setattr(sys, "stdout", real)
    _configure()
    entered = threading.Event()
    release = threading.Event()

    def capturing() -> None:
        with capture_stdout():
            print("from capturing thread")
            entered.set()
            release.wait(5)

    thread = threading.Thread(target=capturing)
    thread.start()
    entered.wait(5)
    print("from event loop thread")
    release.set()
    thread.join()
    lines = real.getvalue().splitlines()
    assert "from event loop thread" in lines
    records = [json.loads(line) for line in lines if line.startswith("{")]
    assert [r["message"] for r in records] == ["from capturing thread"]
    assert records[0]["level"] == "DEBUG"


def test_capture_delegates_stream_probes_to_the_original(json_logging, monkeypatch) -> None:
    real = _FakeTty()
    monkeypatch.setattr(sys, "stdout", real)
    _configure()
    with capture_stdout():
        assert sys.stdout.fileno() == 7
        assert sys.stdout.isatty() is True
        assert sys.stdout.encoding == "utf-8"
        assert sys.stdout.errors == "strict"


def test_progress_bars_are_disabled_before_tqdm_can_import() -> None:
    code = (
        "import sys, os; sys.path.insert(0, sys.argv[1]);"
        "assert 'tqdm' not in sys.modules;"
        "import log_setup;"
        "print(os.environ['TQDM_DISABLE'])"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", code, _WRAPPER_DIR],
        capture_output=True,
        text=True,
        env={},
        check=False,
    )
    assert result.stdout.strip() == "1", result.stderr


_TEXT_LINE = re.compile(r"^\d{2}:\d{2}:\d{2} (INFO |WARNING) (tts\.main|uvicorn\.error|uvicorn\.access) ")


def test_text_format_starts_every_line_with_a_timestamp(json_logging) -> None:
    logging.captureWarnings(False)
    setup_logging("INFO", "text")
    logging.getLogger("tts.main").info("ready")
    logging.getLogger("uvicorn.error").info("Application startup complete.")
    logging.getLogger("uvicorn.access").warning("GET /x 500")
    lines = json_logging.readouterr().out.splitlines()
    assert len(lines) == 3
    assert all(_TEXT_LINE.match(line) for line in lines), lines


@pytest.mark.parametrize("fmt", ["text", "json"])
def test_uvicorn_color_message_is_never_emitted(json_logging, fmt) -> None:
    setup_logging("INFO", fmt)
    logging.getLogger("uvicorn.error").info(
        "Started", extra={"color_message": "x \x1b[36m%d\x1b[0m", "kept": "yes"}
    )
    out = json_logging.readouterr().out
    assert "color_message" not in out
    assert "\x1b" not in out
    assert "kept" in out
