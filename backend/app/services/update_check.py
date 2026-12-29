"""Check GitHub Releases for newer Audicle versions.

Channels: ``stable`` (newest non-prerelease) and ``edge`` (newest release of
any kind); drafts are ignored. Owns the release fetch, the cache, version
comparison, the ``/system/updates`` payload, and the daily tick that reports a
new version once. The cache lives in ``settings_store`` so every web worker and
the queue worker share one fetch; a short in-process memo sits on top of it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import threading
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from app.config import Settings
from app.services import pinned_fetch, settings_store, webhooks
from app.version import __version__, app_user_agent

logger = logging.getLogger("app.services.update_check")

GITHUB_REPO = "ttlequals0/Audicle"
RELEASES_PER_PAGE = 30  # Audicle release notes are long rollups; keep the page small
RELEASES_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases?per_page={RELEASES_PER_PAGE}"
RELEASES_MAX_BYTES = 4 * 1024 * 1024  # notes are trimmed only after download, so leave headroom
HTTP_TIMEOUT_SECONDS = 10.0
NOTES_MAX_CHARS = 2000
CACHE_TTL_SECONDS = 6 * 3600
REFRESH_MIN_INTERVAL_SECONDS = 30
FAILURE_BACKOFF_SECONDS = 300
MEMO_SECONDS = 30
CHECK_INTERVAL_SECONDS = 24 * 3600
MAC_DMG_ARCH = "arm64"
MAC_DMG_HOSTS = frozenset({"github.com", "objects.githubusercontent.com"})
CHANNELS = ("stable", "edge")

ENABLED_KEY = "update_check_enabled"
CHANNEL_KEY = "update_channel"
LAST_RUN_KEY = "update_check_last_run"
LAST_NOTIFIED_KEY = "update_check_last_notified"
CACHE_KEY = "update_check_cache"

_fetch_lock = threading.Lock()
_memo: tuple[str, float, dict[str, Any]] | None = None
_skips_logged: set[str] = set()


def parse_version(text: object) -> tuple[int, int, int] | None:
    """'v1.2.3' or '1.2.3' -> (1, 2, 3); None when not exactly three integers."""

    if not text:
        return None
    parts = str(text).strip().removeprefix("v").split(".")
    if len(parts) != 3 or not all(p.isascii() and p.isdigit() for p in parts):
        return None
    major, minor, patch = (int(p) for p in parts)
    return major, minor, patch


def _tag_version(release: dict[str, Any]) -> str:
    return str(release.get("tag_name") or "").removeprefix("v")


def _release_info(release: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": _tag_version(release),
        "release_date": (release.get("published_at") or "")[:10] or None,
        "url": release.get("html_url"),
        "notes": release.get("body") or "",
    }


def mac_download_url(release: dict[str, Any]) -> str | None:
    """The https URL of the release's Mac DMG asset, else None."""

    version = _tag_version(release)
    if not version:
        return None
    wanted = f"Audicle-{version}-{MAC_DMG_ARCH}.dmg"
    for asset in release.get("assets") or []:
        if (
            not isinstance(asset, dict)
            or asset.get("name") != wanted
            or asset.get("state") != "uploaded"
        ):
            continue
        url = asset.get("browser_download_url")
        if not isinstance(url, str):
            continue
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError:
            continue
        if (
            parts.scheme == "https"
            and parts.hostname in MAC_DMG_HOSTS
            and port is None
            and not parts.username
        ):
            return url
    return None


def build_status(
    releases: list[dict[str, Any]],
    channel: str,
    current_version: str = __version__,
    mac_app: bool = False,
) -> dict[str, Any]:
    """The ``/system/updates`` payload from a newest-first GitHub releases list.

    Under the Mac app an update is announced only once its DMG is attached.
    """

    published = [r for r in releases if not r.get("draft")]
    stable = next((r for r in published if not r.get("prerelease")), None)
    edge = published[0] if published else None

    current: dict[str, Any] = {"version": current_version}
    for release in published:
        if _tag_version(release) == current_version:
            date = (release.get("published_at") or "")[:10]
            if date:
                current["release_date"] = date
            break

    status: dict[str, Any] = {
        "current": current,
        "stable": _release_info(stable) if stable else None,
        "edge": _release_info(edge) if edge else None,
        "channel": channel,
        "update_available": False,
    }
    target = status[channel]
    cur = parse_version(current_version)
    if target and cur:
        remote = parse_version(target["version"])
        if remote and remote > cur:
            status["update_available"] = True
    if mac_app and status["update_available"]:
        source = stable if channel == "stable" else edge
        dmg = mac_download_url(source) if source else None
        if dmg:
            status["mac_download_url"] = dmg
        else:
            status["update_available"] = False
    return status


def _trim(release: dict[str, Any]) -> dict[str, Any]:
    """Only the fields the payload reads, so the stored list stays small."""

    assets = [
        {k: a.get(k) for k in ("name", "state", "browser_download_url")}
        for a in release.get("assets") or []
        if isinstance(a, dict)
    ]
    return {
        "tag_name": release.get("tag_name"),
        "draft": bool(release.get("draft")),
        "prerelease": bool(release.get("prerelease")),
        "published_at": release.get("published_at"),
        "html_url": release.get("html_url"),
        "body": (release.get("body") or "")[:NOTES_MAX_CHARS],
        "assets": assets,
    }


def fetch_releases(settings: Settings) -> list[dict[str, Any]]:
    """The releases list from the GitHub API, newest first and trimmed. Blocking."""

    body = asyncio.run(
        pinned_fetch.get_text(
            RELEASES_URL,
            settings,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": app_user_agent(),
            },
            max_bytes=RELEASES_MAX_BYTES,
            timeout_seconds=HTTP_TIMEOUT_SECONDS,
            follow_redirects=False,
        )
    )
    releases = json.loads(body)
    if not isinstance(releases, list):
        detail = releases.get("message") if isinstance(releases, dict) else None
        suffix = f": {detail[:200]}" if isinstance(detail, str) and detail else ""
        raise ValueError(f"unexpected GitHub releases payload{suffix}")
    return [_trim(r) for r in releases if isinstance(r, dict)]


def _empty_cache() -> dict[str, Any]:
    return {"releases": None, "at": 0.0, "failure": None}


def _load_cache(
    conn: sqlite3.Connection, settings: Settings, *, fresh: bool = False
) -> dict[str, Any]:
    global _memo
    key = str(settings.DATA_DIR)
    now = time.monotonic()
    if not fresh and _memo and _memo[0] == key and now - _memo[1] < MEMO_SECONDS:
        return _memo[2]
    raw = settings_store.get(conn, CACHE_KEY)
    cache = _empty_cache()
    if raw:
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, dict):
                cache.update({k: loaded.get(k) for k in cache})
                cache["at"] = float(cache["at"] or 0.0)
        except (ValueError, TypeError):
            cache = _empty_cache()
    _memo = (key, now, cache)
    return cache


def _store_cache(conn: sqlite3.Connection, settings: Settings, cache: dict[str, Any]) -> None:
    global _memo
    settings_store.set_(conn, CACHE_KEY, json.dumps(cache))
    _memo = (str(settings.DATA_DIR), time.monotonic(), cache)


def last_failure(conn: sqlite3.Connection, settings: Settings) -> str | None:
    """The message of the failure still in force, else None."""

    failure = _load_cache(conn, settings)["failure"]
    return failure.get("message") if isinstance(failure, dict) else None


def _usable(cache: dict[str, Any], *, force: bool) -> list[dict[str, Any]] | None:
    releases = cache["releases"]
    if releases is None:
        return None
    age = time.time() - cache["at"]
    if age < REFRESH_MIN_INTERVAL_SECONDS or (not force and age < CACHE_TTL_SECONDS):
        return releases
    return None


def get_releases(
    conn: sqlite3.Connection, settings: Settings, *, force: bool = False
) -> list[dict[str, Any]]:
    """The cached releases list. ``force`` skips the TTL, but a live fetch is
    still throttled, and a failed fetch is not retried for FAILURE_BACKOFF_SECONDS
    (the stale list answers meanwhile when there is one)."""

    cached = _usable(_load_cache(conn, settings), force=force)
    if cached is not None:
        return cached
    with _fetch_lock:
        cache = _load_cache(conn, settings, fresh=True)
        cached = _usable(cache, force=force)
        if cached is not None:
            return cached
        failure = cache["failure"]
        if (
            isinstance(failure, dict)
            and time.time() - float(failure.get("at") or 0) < FAILURE_BACKOFF_SECONDS
        ):
            if cache["releases"] is not None:
                return cache["releases"]
            raise ValueError(str(failure.get("message") or "update check failed"))
        try:
            releases = fetch_releases(settings)
        except Exception as exc:
            message = (str(exc) or type(exc).__name__)[:200]
            _store_cache(
                conn,
                settings,
                {**cache, "failure": {"at": time.time(), "message": message}},
            )
            raise
        _store_cache(conn, settings, {"releases": releases, "at": time.time(), "failure": None})
        return releases


def is_enabled(conn: sqlite3.Connection) -> bool:
    return settings_store.get(conn, ENABLED_KEY) != "false"


def get_channel(conn: sqlite3.Connection) -> str:
    value = settings_store.get(conn, CHANNEL_KEY)
    return value if value in CHANNELS else "stable"


def set_enabled(conn: sqlite3.Connection, enabled: bool) -> None:
    settings_store.set_(conn, ENABLED_KEY, "true" if enabled else "false")


def set_channel(conn: sqlite3.Connection, channel: str) -> None:
    settings_store.set_(conn, CHANNEL_KEY, channel)


def get_update_status(
    conn: sqlite3.Connection, settings: Settings, *, force: bool = False
) -> dict[str, Any]:
    """The ``/system/updates`` payload for this instance's channel setting."""

    channel = get_channel(conn)
    mac_app = settings.AUDICLE_MAC_APP
    if not force and not is_enabled(conn):
        # Checks are off: answer from the cache, never the network.
        releases = _load_cache(conn, settings)["releases"] or []
        return build_status(releases, channel, mac_app=mac_app)
    return build_status(get_releases(conn, settings, force=force), channel, mac_app=mac_app)


def _parse_iso(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _log_skip(reason: str) -> None:
    """Log each skip reason once per process, not on every retry pass."""

    if reason not in _skips_logged:
        _skips_logged.add(reason)
        logger.info("Update check skipped", extra={"event": "update_check_skipped", "reason": reason})


def run_tick(conn: sqlite3.Connection, settings: Settings) -> dict[str, Any] | None:
    """Daily update check. Returns the ``update.available`` webhook payload when
    a version newer than the last one reported is on the selected channel, else
    None. Blocking; never raises."""

    try:
        if not is_enabled(conn):
            _log_skip("disabled")
            return None
        last_run = _parse_iso(settings_store.get(conn, LAST_RUN_KEY))
        now = datetime.now(UTC)
        if last_run is not None and (now - last_run).total_seconds() < CHECK_INTERVAL_SECONDS:
            _log_skip("checked within the last 24 hours")
            return None
        status = get_update_status(conn, settings)
        failure = last_failure(conn, settings)
        if failure is not None:
            # Answered from an old list; leave the run unstamped so a later tick retries.
            logger.warning(
                "Update check failed",
                extra={"event": "update_check_failed", "reason": failure[:80]},
            )
            return None
        settings_store.set_(conn, LAST_RUN_KEY, now.isoformat())
        payload = None
        target = status[status["channel"]]
        if status["update_available"]:
            remote = parse_version(target["version"])
            last_notified = parse_version(settings_store.get(conn, LAST_NOTIFIED_KEY))
            if not (last_notified and remote and remote <= last_notified):
                settings_store.set_(conn, LAST_NOTIFIED_KEY, target["version"])
                payload = webhooks.build_update_payload(
                    target["version"], status["channel"], target["release_date"], target["url"]
                )
        logger.info(
            "Update check complete",
            extra={
                "event": "update_check_complete",
                "current": status["current"]["version"],
                "channel": status["channel"],
                "latest": target["version"] if target else None,
                "update_available": status["update_available"],
                "notified": payload is not None,
            },
        )
        return payload
    except Exception as exc:
        logger.warning(
            "Update check failed",
            extra={
                "event": "update_check_failed",
                "error_class": type(exc).__name__,
                "reason": (str(exc) or type(exc).__name__)[:80],
            },
        )
        return None
