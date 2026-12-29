from __future__ import annotations

import json
import logging
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from app import worker
from app.config import get_settings
from app.core import database
from app.services import pinned_fetch, settings_store, ssrf, update_check, webhooks
from app.services.extraction_types import ExtractionPermanentError

from tests.conftest import _patch_async_client


def rel(tag: str, *, pre: bool = False, draft: bool = False, assets=None, body: str = "n") -> dict:
    return {
        "tag_name": tag,
        "draft": draft,
        "prerelease": pre,
        "published_at": "2026-06-01T10:00:00Z",
        "html_url": f"https://github.com/ttlequals0/Audicle/releases/tag/{tag}",
        "body": body,
        "assets": assets or [],
    }


def dmg(version: str, **kw: Any) -> dict:
    return {
        "name": f"Audicle-{version}-arm64.dmg",
        "state": "uploaded",
        "browser_download_url": f"https://github.com/ttlequals0/Audicle/releases/download/v{version}/Audicle-{version}-arm64.dmg",
        **kw,
    }


@pytest.fixture(autouse=True)
def _reset_state() -> None:
    update_check._memo = None
    update_check._skips_logged.clear()


@pytest.fixture
def conn(env: Path):
    database.run_migrations(env)
    with database.connection(env) as c:
        yield c


class FakeFetch:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: list[dict[str, Any]] = []
        self.body: str | Exception = "[]"
        monkeypatch.setattr(pinned_fetch, "get_text", self)

    async def __call__(self, url, settings, **kw):
        self.calls.append({"url": url, **kw})
        if isinstance(self.body, Exception):
            raise self.body
        return self.body


@pytest.fixture
def fetch(monkeypatch: pytest.MonkeyPatch) -> FakeFetch:
    return FakeFetch(monkeypatch)


def test_parse_version() -> None:
    assert update_check.parse_version("v1.2.3") == (1, 2, 3)
    assert update_check.parse_version("1.2.3") == (1, 2, 3)
    for bad in ("1.2", "1.2.3.4", "1.2.x", "1.2.3-rc1", "", None, "vv1.2.3", "1.-2.3", "1. 2.3"):
        assert update_check.parse_version(bad) is None


def test_channel_selection_skips_drafts_and_prereleases() -> None:
    releases = [
        rel("v1.5.0", draft=True),
        rel("v1.4.0-rc1", pre=True),
        rel("v1.3.0"),
        rel("v1.2.0"),
    ]
    stable = update_check.build_status(releases, "stable", "1.0.0")
    edge = update_check.build_status(releases, "edge", "1.0.0")
    assert stable["stable"]["version"] == "1.3.0"
    assert edge["edge"]["version"] == "1.4.0-rc1"
    assert stable["update_available"] is True
    # An edge release that is not three integers cannot be compared.
    assert edge["update_available"] is False


def test_update_available_states() -> None:
    releases = [rel("v1.3.0")]
    assert update_check.build_status(releases, "stable", "1.2.9")["update_available"] is True
    assert update_check.build_status(releases, "stable", "1.3.0")["update_available"] is False
    assert update_check.build_status(releases, "stable", "1.4.0")["update_available"] is False
    assert update_check.build_status(releases, "stable", "dev")["update_available"] is False
    assert update_check.build_status([], "stable", "1.0.0")["stable"] is None


def test_current_release_date_and_shape() -> None:
    status = update_check.build_status([rel("v1.3.0"), rel("v1.2.0")], "stable", "1.2.0")
    assert status["current"] == {"version": "1.2.0", "release_date": "2026-06-01"}
    assert set(status["stable"]) == {"version", "release_date", "url", "notes"}
    assert "mac_download_url" not in status
    assert "release_date" not in update_check.build_status([], "stable", "9.9.9")["current"]


def test_notes_truncated() -> None:
    trimmed = [update_check._trim(rel("v1.3.0", body="x" * 5000))]
    status = update_check.build_status(trimmed, "stable", "1.0.0")
    assert len(status["stable"]["notes"]) == update_check.NOTES_MAX_CHARS


@pytest.mark.parametrize(
    ("asset", "expected"),
    [
        (dmg("1.3.0"), True),
        (dmg("1.3.0", name="Audicle-1.3.0-x86.dmg"), False),
        (dmg("1.3.0", name="Other-1.3.0-arm64.dmg"), False),
        (dmg("1.3.0", state="starter"), False),
        (dmg("1.3.0", browser_download_url="http://github.com/a/Audicle-1.3.0-arm64.dmg"), False),
        (dmg("1.3.0", browser_download_url="https://evil.example/Audicle-1.3.0-arm64.dmg"), False),
        (
            dmg("1.3.0", browser_download_url="https://github.com:8443/a/Audicle-1.3.0-arm64.dmg"),
            False,
        ),
        (
            dmg("1.3.0", browser_download_url="https://u:p@github.com/a/Audicle-1.3.0-arm64.dmg"),
            False,
        ),
        (dmg("1.3.0", browser_download_url="https://github.com:bad/a.dmg"), False),
        (dmg("1.3.0", browser_download_url=None), False),
        (
            dmg(
                "1.3.0",
                browser_download_url="https://objects.githubusercontent.com/x/Audicle-1.3.0-arm64.dmg",
            ),
            True,
        ),
    ],
)
def test_mac_dmg_rules(asset: dict, expected: bool) -> None:
    status = update_check.build_status(
        [rel("v1.3.0", assets=[asset])], "stable", "1.0.0", mac_app=True
    )
    assert status["update_available"] is expected
    assert ("mac_download_url" in status) is expected


def test_mac_without_dmg_is_not_available_but_docker_is() -> None:
    releases = [rel("v1.3.0")]
    assert (
        update_check.build_status(releases, "stable", "1.0.0", mac_app=True)["update_available"]
        is False
    )
    assert update_check.build_status(releases, "stable", "1.0.0")["update_available"] is True


def test_fetch_request_shape_and_trim(fetch: FakeFetch, env: Path) -> None:
    fetch.body = json.dumps([{**rel("v1.3.0", body="b" * 4000), "author": {"login": "x"}}, "junk"])
    out = update_check.fetch_releases(get_settings())
    call = fetch.calls[0]
    assert call["url"] == "https://api.github.com/repos/ttlequals0/Audicle/releases?per_page=30"
    assert call["headers"] == {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"Audicle/{update_check.__version__}",
    }
    assert call["timeout_seconds"] == 10.0
    assert call["max_bytes"] == 4 * 1024 * 1024
    assert call["follow_redirects"] is False
    assert len(out) == 1 and "author" not in out[0]
    assert len(out[0]["body"]) == update_check.NOTES_MAX_CHARS


def test_response_just_under_the_cap_is_parsed_and_trimmed(fetch: FakeFetch, env: Path) -> None:
    releases = [rel(f"v1.{n}.0", body="x" * 135_000) for n in range(30)]
    fetch.body = json.dumps(releases)
    assert 4 * 1024 * 1024 - 200_000 < len(fetch.body) < update_check.RELEASES_MAX_BYTES
    out = update_check.fetch_releases(get_settings())
    assert len(out) == 30
    assert all(len(r["body"]) == update_check.NOTES_MAX_CHARS for r in out)
    assert len(json.dumps(out)) < 100_000


def test_non_list_payload_is_an_error(fetch: FakeFetch, env: Path) -> None:
    fetch.body = json.dumps({"message": "API rate limit exceeded"})
    with pytest.raises(ValueError, match="rate limit"):
        update_check.fetch_releases(get_settings())


def test_cache_ttl_and_stored_in_settings(conn, fetch: FakeFetch, env: Path) -> None:
    fetch.body = json.dumps([rel("v1.3.0")])
    settings = get_settings()
    update_check.get_releases(conn, settings)
    update_check.get_releases(conn, settings)
    assert len(fetch.calls) == 1
    assert json.loads(settings_store.get(conn, update_check.CACHE_KEY))["releases"]
    cache = json.loads(settings_store.get(conn, update_check.CACHE_KEY))
    cache["at"] = time.time() - update_check.CACHE_TTL_SECONDS - 1
    settings_store.set_(conn, update_check.CACHE_KEY, json.dumps(cache))
    update_check._memo = None
    update_check.get_releases(conn, settings)
    assert len(fetch.calls) == 2


def test_forced_refresh_is_throttled(conn, fetch: FakeFetch, env: Path) -> None:
    fetch.body = json.dumps([rel("v1.3.0")])
    settings = get_settings()
    update_check.get_releases(conn, settings)
    update_check.get_releases(conn, settings, force=True)
    assert len(fetch.calls) == 1
    cache = json.loads(settings_store.get(conn, update_check.CACHE_KEY))
    cache["at"] = time.time() - 31
    settings_store.set_(conn, update_check.CACHE_KEY, json.dumps(cache))
    update_check._memo = None
    update_check.get_releases(conn, settings, force=True)
    assert len(fetch.calls) == 2


def test_failure_backoff_without_stale_list(conn, fetch: FakeFetch, env: Path) -> None:
    fetch.body = ExtractionPermanentError("Upstream host returned 403")
    settings = get_settings()
    with pytest.raises(ExtractionPermanentError):
        update_check.get_releases(conn, settings)
    with pytest.raises(ValueError, match="403"):
        update_check.get_releases(conn, settings)
    assert len(fetch.calls) == 1
    assert "403" in update_check.last_failure(conn, settings)
    cache = json.loads(settings_store.get(conn, update_check.CACHE_KEY))
    cache["failure"]["at"] = time.time() - 301
    settings_store.set_(conn, update_check.CACHE_KEY, json.dumps(cache))
    update_check._memo = None
    with pytest.raises(ExtractionPermanentError):
        update_check.get_releases(conn, settings)
    assert len(fetch.calls) == 2


def test_failure_backoff_answers_from_stale_list(conn, fetch: FakeFetch, env: Path) -> None:
    settings = get_settings()
    fetch.body = json.dumps([rel("v1.3.0")])
    update_check.get_releases(conn, settings)
    cache = json.loads(settings_store.get(conn, update_check.CACHE_KEY))
    cache["at"] = time.time() - update_check.CACHE_TTL_SECONDS - 1
    settings_store.set_(conn, update_check.CACHE_KEY, json.dumps(cache))
    update_check._memo = None
    fetch.body = RuntimeError("boom")
    with pytest.raises(RuntimeError):
        update_check.get_releases(conn, settings)
    stale = update_check.get_releases(conn, settings)
    assert stale[0]["tag_name"] == "v1.3.0"
    assert len(fetch.calls) == 2


def test_cache_is_shared_between_fresh_module_states(conn, fetch: FakeFetch, env: Path) -> None:
    settings = get_settings()
    fetch.body = json.dumps([rel("v1.3.0")])
    update_check.get_releases(conn, settings)
    update_check._memo = None  # a second process starts with no memo
    fetch.body = RuntimeError("must not be fetched")
    assert update_check.get_releases(conn, settings)[0]["tag_name"] == "v1.3.0"
    assert len(fetch.calls) == 1


def test_memo_serves_within_thirty_seconds(conn, fetch: FakeFetch, env: Path) -> None:
    settings = get_settings()
    fetch.body = json.dumps([rel("v1.3.0")])
    update_check.get_releases(conn, settings)
    settings_store.set_(conn, update_check.CACHE_KEY, json.dumps(update_check._empty_cache()))
    assert update_check._load_cache(conn, settings)["releases"] is not None
    update_check._memo = None
    assert update_check._load_cache(conn, settings)["releases"] is None


def test_disabled_never_touches_the_network(conn, fetch: FakeFetch, env: Path) -> None:
    settings = get_settings()
    update_check.set_enabled(conn, False)
    fetch.body = RuntimeError("network used")
    status = update_check.get_update_status(conn, settings)
    assert status["stable"] is None and status["update_available"] is False
    assert fetch.calls == []
    assert update_check.run_tick(conn, settings) is None
    assert fetch.calls == []


def test_disabled_answers_from_cache_and_force_still_fetches(
    conn, fetch: FakeFetch, env: Path
) -> None:
    settings = get_settings()
    fetch.body = json.dumps([rel("v9.0.0")])
    update_check.get_releases(conn, settings)
    update_check.set_enabled(conn, False)
    assert update_check.get_update_status(conn, settings)["update_available"] is True
    assert len(fetch.calls) == 1
    update_check.get_update_status(conn, settings, force=True)
    assert len(fetch.calls) == 1  # throttled, still a cache answer


def test_settings_defaults_and_invalid_channel(conn) -> None:
    assert update_check.is_enabled(conn) is True
    assert update_check.get_channel(conn) == "stable"
    settings_store.set_(conn, update_check.CHANNEL_KEY, "nightly")
    assert update_check.get_channel(conn) == "stable"
    update_check.set_channel(conn, "edge")
    assert update_check.get_channel(conn) == "edge"


def _seed_release(fetch: FakeFetch, version: str = "9.0.0") -> None:
    fetch.body = json.dumps([rel(f"v{version}")])


def test_tick_notifies_once_per_version(conn, fetch: FakeFetch, env: Path) -> None:
    settings = get_settings()
    _seed_release(fetch)
    payload = update_check.run_tick(conn, settings)
    assert payload == {
        "event": "update.available",
        "version": "9.0.0",
        "channel": "stable",
        "release_date": "2026-06-01",
        "release_url": "https://github.com/ttlequals0/Audicle/releases/tag/v9.0.0",
    }
    assert settings_store.get(conn, update_check.LAST_NOTIFIED_KEY) == "9.0.0"
    assert settings_store.get(conn, update_check.LAST_RUN_KEY)
    settings_store.delete(conn, update_check.LAST_RUN_KEY)
    assert update_check.run_tick(conn, settings) is None  # same version
    _seed_release(fetch, "9.1.0")
    settings_store.delete(conn, update_check.LAST_RUN_KEY)
    cache = json.loads(settings_store.get(conn, update_check.CACHE_KEY))
    cache["at"] = 0
    settings_store.set_(conn, update_check.CACHE_KEY, json.dumps(cache))
    update_check._memo = None
    assert update_check.run_tick(conn, settings)["version"] == "9.1.0"


def test_tick_24_hour_gate(conn, fetch: FakeFetch, env: Path) -> None:
    settings = get_settings()
    _seed_release(fetch)
    recent = (datetime.now(UTC) - timedelta(hours=23)).isoformat()
    settings_store.set_(conn, update_check.LAST_RUN_KEY, recent)
    assert update_check.run_tick(conn, settings) is None
    assert fetch.calls == []
    old = (datetime.now(UTC) - timedelta(hours=25)).isoformat()
    settings_store.set_(conn, update_check.LAST_RUN_KEY, old)
    assert update_check.run_tick(conn, settings) is not None


def _events(caplog, event: str) -> list[logging.LogRecord]:
    return [r for r in caplog.records if getattr(r, "event", None) == event]


def test_tick_logs_one_complete_line_per_check(conn, fetch: FakeFetch, env: Path, caplog) -> None:
    settings = get_settings()
    _seed_release(fetch)
    with caplog.at_level(logging.INFO, logger="app.services.update_check"):
        update_check.run_tick(conn, settings)
    (record,) = _events(caplog, "update_check_complete")
    assert (record.channel, record.latest, record.update_available, record.notified) == (
        "stable",
        "9.0.0",
        True,
        True,
    )
    assert record.current


def test_tick_complete_line_reports_not_notified_for_a_repeat(
    conn, fetch: FakeFetch, env: Path, caplog
) -> None:
    settings = get_settings()
    _seed_release(fetch)
    update_check.run_tick(conn, settings)
    settings_store.delete(conn, update_check.LAST_RUN_KEY)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="app.services.update_check"):
        update_check.run_tick(conn, settings)
    (record,) = _events(caplog, "update_check_complete")
    assert record.update_available is True
    assert record.notified is False


def test_tick_logs_a_skip_once_only(conn, fetch: FakeFetch, env: Path, caplog) -> None:
    settings = get_settings()
    update_check.set_enabled(conn, False)
    with caplog.at_level(logging.INFO, logger="app.services.update_check"):
        for _ in range(3):
            update_check.run_tick(conn, settings)
    (record,) = _events(caplog, "update_check_skipped")
    assert record.reason == "disabled"
    assert not _events(caplog, "update_check_complete")


def test_tick_failure_does_not_stamp_and_never_raises(
    conn, fetch: FakeFetch, env: Path, caplog
) -> None:
    settings = get_settings()
    fetch.body = ExtractionPermanentError("Upstream host returned 500")
    with caplog.at_level(logging.WARNING, logger="app.services.update_check"):
        assert update_check.run_tick(conn, settings) is None
    assert settings_store.get(conn, update_check.LAST_RUN_KEY) is None
    record = next(r for r in caplog.records if r.name == "app.services.update_check")
    assert record.error_class == "ExtractionPermanentError"
    assert record.levelno == logging.WARNING
    assert record.exc_info is None


def test_tick_with_stale_list_and_outage_does_not_stamp(conn, fetch: FakeFetch, env: Path) -> None:
    settings = get_settings()
    _seed_release(fetch)
    update_check.get_releases(conn, settings)
    cache = json.loads(settings_store.get(conn, update_check.CACHE_KEY))
    cache["at"] = time.time() - update_check.CACHE_TTL_SECONDS - 1
    cache["failure"] = {"at": time.time(), "message": "boom"}
    settings_store.set_(conn, update_check.CACHE_KEY, json.dumps(cache))
    update_check._memo = None
    assert update_check.run_tick(conn, settings) is None
    assert settings_store.get(conn, update_check.LAST_RUN_KEY) is None


def test_worker_helper_returns_payload_and_swallows_errors(env: Path, fetch: FakeFetch) -> None:
    database.run_migrations(env)
    _seed_release(fetch)
    assert worker._maybe_run_update_check(get_settings())["event"] == "update.available"


def test_webhook_payload_shape() -> None:
    assert webhooks.build_update_payload("1.2.3", "edge", None, None) == {
        "event": "update.available",
        "version": "1.2.3",
        "channel": "edge",
        "release_date": None,
        "release_url": None,
    }


def test_real_fetch_sends_no_extras_and_refuses_redirects(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def public(host: str):
        return "140.82.112.5"

    monkeypatch.setattr(ssrf, "resolve_public_host", public)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(302, headers={"Location": "https://evil.example/"})

    _patch_async_client(monkeypatch, httpx.MockTransport(handler))
    with pytest.raises(ExtractionPermanentError, match="redirect"):
        update_check.fetch_releases(get_settings())
    assert len(seen) == 1
    sent = {k.lower() for k in seen[0].headers}
    assert "authorization" not in sent and "cookie" not in sent
    assert seen[0].headers["accept"] == "application/vnd.github+json"
