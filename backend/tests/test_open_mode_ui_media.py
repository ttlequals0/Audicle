"""The URLs the API hands the web UI must load as returned when feed keys are on,
in open mode (no password) and in a logged-in session, without opening any feed
to a keyless caller."""

from __future__ import annotations

import io
import logging
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from app.config import get_settings
from app.core import database
from app.core.paths import default_artwork_path, media_dir
from app.main import create_app
from app.services import auth, episodes, feeds
from fastapi.testclient import TestClient
from PIL import Image

API = "/api/v1"
_EPISODE_URLS = ("audio_url", "artwork_url", "transcript_url", "chapters_url", "text_url")
_PASSWORD = "s3cret-pass"


@pytest.fixture(autouse=True)
def _builtin_cover(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Most tests here cover the built-in cover link, so start with no DEFAULT_ARTWORK_URL."""

    monkeypatch.setenv("DEFAULT_ARTWORK_URL", "")
    get_settings.cache_clear()


def _seed(env: Path, *, password: bool = False) -> tuple[feeds.Feed, feeds.Feed]:
    """A default feed and a second feed, both keyed, one episode each."""

    database.run_migrations(env)
    media = media_dir(get_settings())
    media.mkdir(parents=True, exist_ok=True)
    conn = database.connect(database.db_path(env))
    try:
        default = feeds.get_default(conn)
        feeds.update(conn, default.id, {"auth_enabled": True, "artwork_url": ""})
        feeds.regenerate_key(conn, default.id)
        second = feeds.create(conn, get_settings(), title="Second Show", auth_enabled=True)
        for episode_id, feed in (("0000000000a1", default), ("0000000000a2", second)):
            (media / f"{episode_id}.mp3").write_bytes(b"ID3fake")
            (media / f"{episode_id}.jpg").write_bytes(b"\xff\xd8\xff")
            episodes.upsert(
                conn,
                id=episode_id,
                job_id=None,
                original_url=f"https://example.test/{episode_id}",
                title=episode_id,
                author="A",
                audio_path=str(media / f"{episode_id}.mp3"),
                artwork_path=str(media / f"{episode_id}.jpg"),
                transcript_vtt="WEBVTT\n",
                duration_secs=10,
                cleaned_text="text",
                chapters_json="{}",
            )
            conn.execute("UPDATE episodes SET feed_id = ? WHERE id = ?", (feed.id, episode_id))
        # An episode with no artwork of its own links the shared default cover.
        episodes.upsert(
            conn,
            id="0000000000a3",
            job_id=None,
            original_url="https://example.test/0000000000a3",
            title="0000000000a3",
            author="A",
            audio_path=str(media / "0000000000a1.mp3"),
            artwork_path=None,
            transcript_vtt="WEBVTT\n",
            duration_secs=10,
        )
        conn.execute("UPDATE episodes SET feed_id = ? WHERE id = '0000000000a3'", (second.id,))
        if password:
            auth.set_password(conn, _PASSWORD)
        conn.commit()
        return feeds.get(conn, default.id), feeds.get(conn, second.id)
    finally:
        conn.close()


def _client(env: Path, *, login: bool = False) -> TestClient:
    client = TestClient(create_app())
    if login:
        assert client.post(f"{API}/auth/login", json={"password": _PASSWORD}).status_code == 200
    return client


def _ui_urls(client: TestClient) -> dict[str, str]:
    """Every media or feed URL the UI loads, by a label."""

    urls: dict[str, str] = {}
    listing = client.get(f"{API}/episodes")
    assert listing.status_code == 200, listing.text
    for ep in listing.json():
        assert ep.get("audio_url") and ep.get("artwork_url") and ep.get("transcript_url")
        for field in _EPISODE_URLS:
            if ep.get(field):
                urls[f"{ep['id']}.{field}"] = ep[field]
    feed_list = client.get(f"{API}/feeds")
    assert feed_list.status_code == 200, feed_list.text
    for feed in feed_list.json():
        urls[f"{feed['slug']}.artwork_image_url"] = feed["artwork_image_url"]
        urls[f"{feed['slug']}.feed_url"] = feed["feed_url"]
    return urls


def _strip_key(url: str, key: str) -> str:
    parts = urlsplit(url)
    path = parts.path.replace(f"-{key}", "")
    query = "&".join(q for q in parts.query.split("&") if q and q != f"key={key}")
    return path + (f"?{query}" if query else "")


def test_open_mode_urls_load_as_returned_and_not_without_the_key(env: Path) -> None:
    default, second = _seed(env)
    keys = {default.auth_key, second.auth_key}
    with _client(env) as client:
        urls = _ui_urls(client)
        assert {u.split(".", 1)[1] for u in urls} >= set(_EPISODE_URLS) | {"artwork_image_url"}
        for label, url in urls.items():
            if url.startswith("http"):
                continue
            assert client.get(url).status_code == 200, label
            key = next(k for k in keys if k in url)
            assert client.get(_strip_key(url, key)).status_code == 401, label


def test_open_mode_one_feeds_key_does_not_open_another(env: Path) -> None:
    default, second = _seed(env)
    with _client(env) as client:
        listing = {ep["id"]: ep for ep in client.get(f"{API}/episodes").json()}
        url = listing["0000000000a1"]["audio_url"]
        assert default.auth_key in url
        wrong = url.replace(default.auth_key, second.auth_key)
        assert client.get(wrong).status_code == 401
        assert second.auth_key in listing["0000000000a2"]["audio_url"]
        assert client.get(f"/rss/{default.slug}.xml").status_code == 401


def test_open_mode_default_cover_is_keyed_for_the_episode_feed(env: Path) -> None:
    _, second = _seed(env)
    with _client(env) as client:
        listing = {ep["id"]: ep for ep in client.get(f"{API}/episodes").json()}
        url = listing["0000000000a3"]["artwork_url"]
        assert url == f"/media/default-{second.id}-{second.auth_key}.jpg"
        assert client.get("/media/default.jpg").status_code == 401


def test_keys_off_urls_stay_keyless(env: Path) -> None:
    database.run_migrations(env)
    _seed(env)
    conn = database.connect(database.db_path(env))
    try:
        for feed in feeds.list_feeds(conn):
            feeds.update(conn, feed.id, {"auth_enabled": False})
    finally:
        conn.close()
    with _client(env) as client:
        for label, url in _ui_urls(client).items():
            if label.endswith("feed_url") or url.startswith("http"):
                continue
            assert "key" not in url and "-" + "a" * 8 not in url, label
            assert client.get(url).status_code == 200, label


def test_session_urls_are_keyless_and_load_through_the_session(env: Path) -> None:
    default, second = _seed(env, password=True)
    keys = (default.auth_key, second.auth_key)
    with _client(env, login=True) as client:
        urls = _ui_urls(client)
        assert any(label.endswith(".artwork_url") for label in urls)
        for label, url in urls.items():
            if url.startswith("http") or label.endswith("feed_url"):
                continue
            assert not any(k in url for k in keys), label
            assert "key=" not in url, label
            assert client.get(url).status_code == 200, label
        cover = {ep["id"]: ep for ep in client.get(f"{API}/episodes").json()}["0000000000a3"]
        assert cover["artwork_url"] == f"/media/default-{second.id}.jpg"
        public = TestClient(create_app())
        assert public.get(cover["artwork_url"]).status_code == 401


def test_feed_upload_artwork_is_keyed_in_open_mode_and_keyless_in_a_session(env: Path) -> None:
    default, _ = _seed(env)
    with _client(env) as client:
        url = _upload_cover(client, default.id, (10, 20, 30))
        assert url.endswith(f"-{default.auth_key}.jpg")
        assert client.get(url).status_code == 200
        assert client.get(url.replace(f"-{default.auth_key}", "")).status_code == 401
    conn = database.connect(database.db_path(env))
    try:
        auth.set_password(conn, _PASSWORD)
    finally:
        conn.close()
    with _client(env, login=True) as client:
        bare = client.get(f"{API}/feeds/{default.id}").json()["artwork_image_url"]
        assert default.auth_key not in bare
        assert client.get(bare).status_code == 200


def test_logged_out_with_password_gets_no_urls_and_no_media(env: Path) -> None:
    default, _ = _seed(env, password=True)
    with _client(env) as client:
        assert client.get(f"{API}/episodes").status_code == 401
        assert client.get(f"{API}/feeds").status_code == 401
        assert client.get("/media/0000000000a1.mp3").status_code == 401
        assert client.get(f"/media/0000000000a1.mp3?key={default.auth_key}").status_code == 200


def _logged_text(caplog: pytest.LogCaptureFixture) -> str:
    return "\n".join(f"{r.getMessage()} {sorted(r.__dict__.items())}" for r in caplog.records)


def test_feed_keys_stay_out_of_the_logs_in_every_url_form(
    env: Path, caplog: pytest.LogCaptureFixture
) -> None:
    default, second = _seed(env)
    wrong = "d" * 64
    default_artwork_path(get_settings()).write_bytes(b"\xff\xd8\xff")
    # No `with`: the lifespan reconfigures logging and drops caplog's handler.
    client = TestClient(create_app())
    with caplog.at_level(logging.DEBUG):
        _upload_cover(client, default.id, (10, 20, 30))
        urls = _ui_urls(client)
        art = urls[f"{default.slug}.artwork_image_url"]
        assert "/media/feed-art/" in art
        forms = {
            "query": urls["0000000000a1.audio_url"],
            "episode cover": urls["0000000000a1.artwork_url"],
            "default cover": urls["0000000000a3.artwork_url"],
            "feed art": art,
        }
        for name, url in forms.items():
            key = next(k for k in (default.auth_key, second.auth_key) if k in url)
            assert client.get(url).status_code == 200, name
            assert client.get(url.replace(key, wrong)).status_code == 401, name
    text = _logged_text(caplog)
    for secret in (default.auth_key, second.auth_key, wrong):
        assert secret not in text
    assert "[REDACTED]" in text


def test_public_feeds_default_cover_loads_next_to_a_protected_feed(env: Path) -> None:
    default, second = _seed(env)
    conn = database.connect(database.db_path(env))
    try:
        feeds.update(conn, default.id, {"auth_enabled": False, "artwork_url": ""})
        conn.execute("UPDATE episodes SET feed_id = ? WHERE id = '0000000000a3'", (default.id,))
        conn.commit()
    finally:
        conn.close()
    with _client(env) as client:
        cover = {ep["id"]: ep for ep in client.get(f"{API}/episodes").json()}["0000000000a3"]
        assert cover["artwork_url"] == f"/media/default-{default.id}.jpg"
        assert client.get(cover["artwork_url"]).status_code == 200
        shown = {f["id"]: f["artwork_image_url"] for f in client.get(f"{API}/feeds").json()}
        assert shown[default.id] == f"/media/default-{default.id}.jpg"
        assert client.get(shown[default.id]).status_code == 200
        protected = shown[second.id]
        assert protected == f"/media/default-{second.id}-{second.auth_key}.jpg"
        assert client.get(protected).status_code == 200
        assert client.get(f"/media/default-{second.id}.jpg").status_code == 401
        assert client.get(protected.replace(second.auth_key, default.auth_key)).status_code == 401


def _upload_cover(client: TestClient, feed_id: str, color: tuple[int, int, int]) -> str:
    image = io.BytesIO()
    Image.new("RGB", (700, 700), color).save(image, format="PNG")
    up = client.post(
        f"{API}/feeds/{feed_id}/artwork", files={"file": ("a.png", image.getvalue(), "image/png")}
    )
    assert up.status_code == 200, up.text
    return up.json()["artwork_image_url"]


def _episode_covers(client: TestClient) -> dict[str, str]:
    return {ep["id"]: ep["artwork_url"] for ep in client.get(f"{API}/episodes").json()}


def _artless_cover(client: TestClient) -> str:
    return _episode_covers(client)["0000000000a3"]


def _feed_cover(client: TestClient, feed_id: str) -> str:
    return {f["id"]: f for f in client.get(f"{API}/feeds").json()}[feed_id]["artwork_image_url"]


@pytest.mark.parametrize("session", [False, True], ids=["open-mode-keyed", "session-keyless"])
def test_artless_episode_shows_its_feeds_uploaded_cover(env: Path, session: bool) -> None:
    _, second = _seed(env)
    with _client(env) as client:
        _upload_cover(client, second.id, (10, 20, 30))
    if session:
        conn = database.connect(database.db_path(env))
        try:
            auth.set_password(conn, _PASSWORD)
        finally:
            conn.close()
    with _client(env, login=session) as client:
        url = _artless_cover(client)
        assert url == _feed_cover(client, second.id)
        assert url.startswith("/media/feed-art/")
        if session:
            assert second.auth_key not in url
        else:
            assert url.endswith(f"-{second.auth_key}.jpg")
        assert client.get(url).status_code == 200


def test_artless_episodes_in_two_feeds_show_their_own_covers(env: Path) -> None:
    default, second = _seed(env)
    conn = database.connect(database.db_path(env))
    try:
        conn.execute("UPDATE episodes SET artwork_path = NULL WHERE id = '0000000000a1'")
        conn.commit()
    finally:
        conn.close()
    with _client(env) as client:
        _upload_cover(client, default.id, (200, 20, 30))
        _upload_cover(client, second.id, (10, 20, 230))
        listing = _episode_covers(client)
        assert listing["0000000000a1"] == _feed_cover(client, default.id)
        assert listing["0000000000a3"] == _feed_cover(client, second.id)
        assert listing["0000000000a1"] != listing["0000000000a3"]


def test_artless_episode_shows_its_feeds_artwork_url(env: Path) -> None:
    _, second = _seed(env)
    conn = database.connect(database.db_path(env))
    try:
        feeds.update(conn, second.id, {"artwork_url": "https://img.example.test/cover.jpg"})
    finally:
        conn.close()
    with _client(env) as client:
        assert _feed_cover(client, second.id) == "https://img.example.test/cover.jpg"
        assert _artless_cover(client) == "https://img.example.test/cover.jpg"


def test_artless_episode_in_a_feed_with_no_cover_keeps_the_per_feed_default(env: Path) -> None:
    _, second = _seed(env)
    with _client(env) as client:
        url = _artless_cover(client)
        assert url == _feed_cover(client, second.id)
        assert url == f"/media/default-{second.id}-{second.auth_key}.jpg"


def test_episode_with_artwork_keeps_its_own_cover_next_to_a_feed_cover(env: Path) -> None:
    _, second = _seed(env)
    with _client(env) as client:
        _upload_cover(client, second.id, (10, 20, 30))
        listing = _episode_covers(client)
        assert listing["0000000000a2"] == f"/media/0000000000a2-{second.auth_key}.jpg"


def test_artless_episode_in_an_artless_feed_gets_the_podcast_app_fallback(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEFAULT_ARTWORK_URL", "https://img.example.test/brand.jpg")
    get_settings.cache_clear()
    _, second = _seed(env)
    with _client(env) as client:
        assert _artless_cover(client) == "https://img.example.test/brand.jpg"
        assert _feed_cover(client, second.id) == "https://img.example.test/brand.jpg"


def test_artless_fallback_follows_the_runtime_default_artwork_setting(env: Path) -> None:
    _, second = _seed(env)
    conn = database.connect(database.db_path(env))
    try:
        conn.execute(
            "INSERT INTO runtime_settings (key, value) VALUES ('DEFAULT_ARTWORK_URL', ?)",
            ("https://img.example.test/runtime.jpg",),
        )
        conn.commit()
    finally:
        conn.close()
    with _client(env) as client:
        assert _artless_cover(client) == "https://img.example.test/runtime.jpg"
        assert _feed_cover(client, second.id) == "https://img.example.test/runtime.jpg"
