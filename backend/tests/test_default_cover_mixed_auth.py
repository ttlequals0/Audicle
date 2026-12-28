"""The built-in cover of a public feed stays public while another feed is protected."""

from __future__ import annotations

from pathlib import Path

import defusedxml.ElementTree as DET
import pytest
from app.config import get_settings
from app.core import database
from app.core.paths import default_artwork_path, media_dir
from app.main import create_app
from app.services import episodes, feeds
from fastapi.testclient import TestClient

_ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"


def _setup(env: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[feeds.Feed, feeds.Feed]:
    """The default feed is public; a second feed is protected. Both cover URL settings are blank."""

    monkeypatch.setenv("DEFAULT_ARTWORK_URL", "")
    monkeypatch.setenv("FEED_ARTWORK_URL", "")
    get_settings.cache_clear()
    database.run_migrations(env)
    media = media_dir(get_settings())
    media.mkdir(parents=True, exist_ok=True)
    default_artwork_path(get_settings()).write_bytes(b"\xff\xd8\xff")
    conn = database.connect(database.db_path(env))
    try:
        public = feeds.get_default(conn)
        protected = feeds.create(conn, get_settings(), title="Protected", auth_enabled=True)
        episodes.upsert(
            conn,
            id="000000000001",
            job_id=None,
            original_url="https://example.test/a",
            title="a",
            author="A",
            audio_path=None,
            artwork_path=None,
            transcript_vtt="WEBVTT\n",
            duration_secs=1,
        )
        conn.execute("UPDATE episodes SET feed_id = ? WHERE id = '000000000001'", (public.id,))
        conn.commit()
        return public, feeds.get(conn, protected.id)
    finally:
        conn.close()


def _cover_of(client: TestClient, slug: str, key: str | None = None) -> str:
    url = f"/rss/{slug}.xml" + (f"?key={key}" if key else "")
    response = client.get(url)
    assert response.status_code == 200, response.text
    root = DET.fromstring(response.content)
    href = root.find(f"channel/{_ITUNES}image").get("href")
    return "/" + href.split("/", 3)[3]


def test_public_feed_cover_is_fetchable_without_a_key_while_another_feed_is_protected(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    public, protected = _setup(env, monkeypatch)
    client = TestClient(create_app())
    cover = _cover_of(client, public.slug)
    assert protected.auth_key not in cover
    assert client.get(cover).status_code == 200


def test_protected_feed_cover_needs_that_feeds_key_only(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    public, protected = _setup(env, monkeypatch)
    client = TestClient(create_app())
    cover = _cover_of(client, protected.slug, protected.auth_key)
    assert protected.auth_key in cover
    assert client.get(cover).status_code == 200
    keyless = cover.replace(f"-{protected.auth_key}", "")
    assert client.get(keyless).status_code == 401
    assert client.get(cover.replace(protected.auth_key, "e" * 64)).status_code == 401
    # The public feed's key-less cover does not open the protected feed's.
    assert client.get(f"/media/default-{protected.id}.jpg").status_code == 401
    assert client.get(f"/media/default-{public.id}.jpg").status_code == 200
