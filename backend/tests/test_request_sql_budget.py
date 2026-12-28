"""Upper bounds on SQL statements per request for the two hot public routes.

Every statement on every connection opened during the request is counted
(the session middleware, the guard and the handler all included)."""

from __future__ import annotations

import io
import sqlite3
from pathlib import Path

import pytest
from app.config import get_settings
from app.core import database
from app.main import create_app
from app.services import feeds
from fastapi.testclient import TestClient
from PIL import Image

from tests.test_api_feeds import _publish

# Measured once the guard resolves the served feed and the default a single time
# (before: 8 for the mp3 request, 14 for the warm rss request).
_MP3_BUDGET = 5
_RSS_BUDGET = 8


@pytest.fixture
def counted(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    statements: list[str] = []
    real_connect = database.connect

    def _connect(*args, **kwargs) -> sqlite3.Connection:
        conn = real_connect(*args, **kwargs)
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(database, "connect", _connect)
    return statements


def _keyed_second_feed(env: Path) -> tuple[feeds.Feed, str]:
    database.run_migrations(env)
    conn = database.connect(database.db_path(env))
    try:
        feed = feeds.create(conn, get_settings(), title="Second Show", auth_enabled=True)
        _publish(env, "epsql1", feed.id)
        return feed, feeds.get(conn, feed.id).auth_key
    finally:
        conn.close()


def test_keyed_mp3_request_stays_within_its_sql_budget(env: Path, counted: list[str]) -> None:
    _, key = _keyed_second_feed(env)
    with TestClient(create_app()) as client:
        counted.clear()
        response = client.get(f"/media/epsql1.mp3?key={key}")
    assert response.status_code == 200
    assert len(counted) <= _MP3_BUDGET, counted


def test_keyed_rss_request_stays_within_its_sql_budget(env: Path, counted: list[str]) -> None:
    feed, key = _keyed_second_feed(env)
    url = f"/rss/{feed.slug}.xml?key={key}"
    with TestClient(create_app()) as client:
        assert client.get(url).status_code == 200  # renders and caches
        counted.clear()
        response = client.get(url)
    assert response.status_code == 200
    assert len(counted) <= _RSS_BUDGET, counted


def test_keyed_feed_artwork_request_stays_within_its_sql_budget(
    env: Path, counted: list[str]
) -> None:
    feed, key = _keyed_second_feed(env)
    with TestClient(create_app()) as client:
        up = client.post(
            f"/api/v1/feeds/{feed.id}/artwork",
            files={"file": ("a.png", _png(), "image/png")},
        )
        assert up.status_code == 200, up.text
        url = up.json()["artwork_image_url"]
        assert url.endswith(f"-{key}.jpg")
        counted.clear()
        response = client.get(url)
    assert response.status_code == 200
    assert len(counted) <= _MP3_BUDGET, counted


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (700, 700), (10, 20, 30)).save(out, format="PNG")
    return out.getvalue()


def _api_statements(env: Path, counted: list[str], path: str, extra_feeds: int) -> int:
    database.run_migrations(env)
    conn = database.connect(database.db_path(env))
    try:
        for index in range(extra_feeds):
            feeds.create(conn, get_settings(), title=f"Extra {index}", auth_enabled=True)
    finally:
        conn.close()
    with TestClient(create_app()) as client:
        assert client.get(path).status_code == 200
        counted.clear()
        assert client.get(path).status_code == 200
    return len(counted)


# Measured with 3 extra feeds; the count does not grow with the number of feeds.
# (Before: 10 for the feed list and 9 for the episode list.)
_API_BUDGETS = {"/api/v1/feeds": 7, "/api/v1/episodes": 8}


@pytest.mark.parametrize("path", sorted(_API_BUDGETS))
def test_feed_and_episode_lists_do_not_query_per_feed(
    env: Path, counted: list[str], path: str
) -> None:
    used = _api_statements(env, counted, path, 3)
    assert used <= _API_BUDGETS[path], counted
