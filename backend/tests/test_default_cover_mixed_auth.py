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


_DEFAULT_BYTES = b"\xff\xd8\xff"


def test_unknown_feed_id_needs_a_key_in_a_mixed_install_and_serves_the_default_otherwise(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _public, protected = _setup(env, monkeypatch)
    client = TestClient(create_app())
    assert client.get("/media/default-000000000000.jpg").status_code == 401
    conn = database.connect(database.db_path(env))
    try:
        feeds.update(conn, protected.id, {"auth_enabled": False})
    finally:
        conn.close()
    response = client.get("/media/default-000000000000.jpg")
    assert (response.status_code, response.content) == (200, _DEFAULT_BYTES)


def _crafted_cases(public: feeds.Feed, protected: feeds.Feed, other: feeds.Feed) -> dict[str, tuple[str, int]]:
    wrong = "d" * 64
    return {
        "protected id, no key": (f"default-{protected.id}", 401),
        "protected id, wrong key": (f"default-{protected.id}-{wrong}", 401),
        "protected id, its own key": (f"default-{protected.id}-{protected.auth_key}", 200),
        # A feed with auth off ignores any key, as it does for its audio and RSS.
        "public id, any 64-hex": (f"default-{public.id}-{wrong}", 200),
        # The legacy form takes any protected feed's key, unchanged from main.
        "legacy, other feed's key": (f"default-{other.auth_key}", 200),
        "legacy, wrong key": (f"default-{wrong}", 401),
        "uppercase feed id": (f"default-{protected.id.upper()}", 401),
        "13-hex id": (f"default-{protected.id}a", 401),
        "empty key": (f"default-{protected.id}-", 401),
        "empty feed id": (f"default--{protected.auth_key}", 404),
    }


@pytest.mark.parametrize(
    "name",
    [
        "protected id, no key",
        "protected id, wrong key",
        "protected id, its own key",
        "public id, any 64-hex",
        "legacy, other feed's key",
        "legacy, wrong key",
        "uppercase feed id",
        "13-hex id",
        "empty key",
        "empty feed id",
    ],
)
def test_crafted_default_cover_paths(env: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    public, protected = _setup(env, monkeypatch)
    conn = database.connect(database.db_path(env))
    try:
        other = feeds.create(conn, get_settings(), title="Other", auth_enabled=True)
        other = feeds.get(conn, other.id)
    finally:
        conn.close()
    stem, expected = _crafted_cases(public, protected, other)[name]
    response = TestClient(create_app()).get(f"/media/{stem}.jpg")
    assert response.status_code == expected, (name, response.status_code)
    if expected == 200:
        assert response.content == _DEFAULT_BYTES
    else:
        assert _DEFAULT_BYTES not in response.content
