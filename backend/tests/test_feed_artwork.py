"""Per-feed uploaded artwork: storage, precedence, keyed serving and lifecycle."""

from __future__ import annotations

import io
import re
from pathlib import Path

import defusedxml.ElementTree as DET
import pytest
from app.config import get_settings
from app.core import database
from app.core.paths import feed_artwork_path
from app.main import create_app
from app.services import auth, feed_revision, retention
from fastapi.testclient import TestClient
from PIL import Image

from tests.test_api_feeds import API, _client, _db, _default_id, _make_feed, _publish

_ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
_ART_PATH = re.compile(r"/media/feed-art/[0-9a-f]+-[0-9a-f]{16}(?:-[0-9a-f]{64})?\.jpg$")


def _image(size: tuple[int, int] = (800, 800), fmt: str = "PNG", color=(200, 30, 30)) -> bytes:
    out = io.BytesIO()
    image = Image.new("RGB", size, color)
    exif = Image.Exif()
    exif[0x010F] = "SecretCamera"
    image.save(out, format=fmt, **({"exif": exif.tobytes()} if fmt == "JPEG" else {}))
    return out.getvalue()


def _upload(client: TestClient, feed_id: str, data: bytes, name: str = "a.png"):
    return client.post(f"{API}/feeds/{feed_id}/artwork", files={"file": (name, data, "image/png")})


def _rss_images(client: TestClient, slug: str, key: str | None = None) -> tuple[str, str]:
    url = f"/rss/{slug}.xml" + (f"?key={key}" if key else "")
    root = DET.fromstring(client.get(url).content)
    channel = root.find(f"channel/{_ITUNES}image").get("href")
    item = root.find(f"channel/item/{_ITUNES}image").get("href")
    return channel, item


def _path(url: str) -> str:
    return "/" + url.split("/", 3)[3]


def test_upload_stores_a_stripped_jpeg_and_changes_version_on_reupload(env: Path) -> None:
    with _client(env) as client:
        feed = _make_feed(client)
        first = _upload(client, feed["id"], _image((900, 700), "JPEG"))
        assert first.status_code == 200, first.text
        body = first.json()
        assert body["artwork_uploaded"] is True
        assert body["artwork_source"] == "upload"
        stored = feed_artwork_path(get_settings(), feed["id"])
        with Image.open(stored) as image:
            assert image.format == "JPEG"
            assert image.size == (get_settings().ARTWORK_SIZE_PX,) * 2
            assert not image.getexif()
        old = body["artwork_image_url"]
        assert client.get(old).status_code == 200
        second = _upload(client, feed["id"], _image()).json()
        assert second["artwork_image_url"] != old
        assert client.get(old).status_code == 404
        assert client.get(second["artwork_image_url"]).status_code == 200
        head = client.head(second["artwork_image_url"])
        assert head.status_code == 200
        assert "max-age=31536000" in head.headers["cache-control"]


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"not an image", "not a readable image"),
        (_image((300, 300)), "at least"),
        (_image(fmt="PNG")[:60], "not a readable image"),
    ],
)
def test_upload_rejects_bad_files_with_400(env: Path, data: bytes, message: str) -> None:
    with _client(env) as client:
        feed = _make_feed(client)
        response = _upload(client, feed["id"], data)
        assert response.status_code == 400
        assert message in response.text
        assert not feed_artwork_path(get_settings(), feed["id"]).exists()
        assert client.get(f"{API}/feeds/{feed['id']}").json()["artwork_uploaded"] is False


def test_upload_rejects_unsupported_format_and_oversize(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _client(env) as client:
        feed = _make_feed(client)
        assert "unsupported image format" in _upload(client, feed["id"], _image(fmt="ICO")).text
        monkeypatch.setenv("ARTWORK_MAX_DOWNLOAD_BYTES", "1000")
        get_settings.cache_clear()
        big = _upload(client, feed["id"], _image())
        assert big.status_code == 400
        assert "<=" in big.text


def test_upload_unknown_feed_is_404(env: Path) -> None:
    with _client(env) as client:
        assert _upload(client, "nope", _image()).status_code == 404
        assert client.delete(f"{API}/feeds/nope/artwork").status_code == 404


def test_artwork_routes_need_session_and_csrf(env: Path) -> None:
    database.run_migrations(env)
    conn = database.connect(database.db_path(env))
    try:
        auth.set_password(conn, "s3cret-pass")
    finally:
        conn.close()
    with TestClient(create_app()) as client:
        files = {"file": ("a.png", _image(), "image/png")}
        assert client.post(f"{API}/feeds/abc/artwork", files=files).status_code == 401
        assert client.delete(f"{API}/feeds/abc/artwork").status_code == 401
        client.post(f"{API}/auth/login", json={"password": "s3cret-pass"})
        assert client.post(f"{API}/feeds/abc/artwork", files=files).status_code == 403
        assert client.delete(f"{API}/feeds/abc/artwork").status_code == 403


def test_delete_is_idempotent_and_removes_the_file(env: Path) -> None:
    with _client(env) as client:
        feed = _make_feed(client)
        _upload(client, feed["id"], _image())
        path = feed_artwork_path(get_settings(), feed["id"])
        assert path.exists()
        first = client.delete(f"{API}/feeds/{feed['id']}/artwork")
        assert first.status_code == 200
        assert first.json()["artwork_uploaded"] is False
        assert first.json()["artwork_source"] == "default_feed_url"
        assert not path.exists()
        conn = _db(env)
        before = feed_revision.current(conn, feed["id"]).revision
        conn.close()
        assert client.delete(f"{API}/feeds/{feed['id']}/artwork").status_code == 200
        conn = _db(env)
        assert feed_revision.current(conn, feed["id"]).revision == before
        conn.close()


def test_precedence_matrix_through_api_and_rss(env: Path) -> None:
    with _client(env) as client:
        default_id = _default_id(client)
        feed = _make_feed(client)
        fid = feed["id"]
        _publish(env, "epart1", fid)
        _publish(env, "epart0", default_id)
        base = get_settings().BASE_URL.rstrip("/")

        def state() -> tuple[str, str, str, str]:
            out = client.get(f"{API}/feeds/{fid}").json()
            channel, item = _rss_images(client, out["slug"])
            return out["artwork_source"], out["artwork_image_url"], channel, item

        client.patch(f"{API}/feeds/{default_id}", json={"artwork_url": ""})
        source, image, channel, item = state()
        assert source == "builtin"
        assert image == "/media/default.jpg"
        assert channel == item
        assert channel.endswith("default.jpg") or "branding" in channel

        client.patch(f"{API}/feeds/{default_id}", json={"artwork_url": "https://img.test/d.jpg"})
        assert state()[::2] == ("default_feed_url", "https://img.test/d.jpg")

        _upload(client, default_id, _image())
        source, image, channel, item = state()
        assert source == "default_feed_upload"
        assert channel == item == base + image
        assert _ART_PATH.search(channel)

        client.patch(f"{API}/feeds/{fid}", json={"artwork_url": "https://img.test/own.jpg"})
        source, image, channel, item = state()
        assert (source, image, channel, item) == ("url", *(("https://img.test/own.jpg",) * 3))

        _upload(client, fid, _image(color=(1, 2, 3)))
        source, image, channel, item = state()
        assert source == "upload"
        assert channel == item == base + image
        assert fid in channel
        assert client.get(f"{API}/feeds/{fid}").json()["artwork_url"] == "https://img.test/own.jpg"

        client.delete(f"{API}/feeds/{fid}/artwork")
        assert state()[0] == "url"
        client.patch(f"{API}/feeds/{fid}", json={"artwork_url": None})
        assert state()[0] == "default_feed_upload"


def test_episode_cover_still_wins_over_the_feed_image(env: Path) -> None:
    with _client(env) as client:
        feed = _make_feed(client)
        _upload(client, feed["id"], _image())
        _publish(env, "epart2", feed["id"])
        channel, item = _rss_images(client, feed["slug"])
        assert channel == item


def test_key_enforcement_on_the_image_route(env: Path) -> None:
    with _client(env) as client:
        default_id = _default_id(client)
        feed = _make_feed(client)
        other = _make_feed(client, "Third Show")
        fid = feed["id"]
        key = client.put(f"{API}/feeds/{fid}/auth", json={"enabled": True}).json()["key"]
        other_key = client.put(f"{API}/feeds/{other['id']}/auth", json={"enabled": True}).json()["key"]
        url = _upload(client, fid, _image()).json()["artwork_image_url"]
        stem = url.removesuffix(".jpg")
        assert client.get(url).status_code == 401
        assert client.get(f"{stem}-{key}.jpg").status_code == 200
        assert client.get(f"{stem}-{other_key}.jpg").status_code == 401
        assert client.head(f"{stem}-{key}.jpg").status_code == 200
        assert client.get(f"{stem}-{key}.jpg").headers["cache-control"] == "private, no-store"
        _publish(env, "epart3", fid)
        channel, item = _rss_images(client, feed["slug"], key)
        assert channel.endswith(f"-{key}.jpg") and item == channel
        wrong_version = re.sub(r"-[0-9a-f]{16}-", "-" + "0" * 16 + "-", f"{stem}-{key}.jpg")
        assert client.get(wrong_version).status_code == 404

        # An inheriting feed links the default feed's image with the default feed's key.
        default_key = client.put(f"{API}/feeds/{default_id}/auth", json={"enabled": True}).json()["key"]
        _upload(client, default_id, _image(color=(9, 9, 9)))
        client.delete(f"{API}/feeds/{fid}/artwork")
        _publish(env, "epart4", other["id"])
        client.put(f"{API}/feeds/{other['id']}/auth", json={"enabled": False})
        out = client.get(f"{API}/feeds/{other['id']}").json()
        assert out["artwork_source"] == "default_feed_upload"
        channel, _ = _rss_images(client, out["slug"])
        assert channel.endswith(f"-{default_key}.jpg")
        assert client.get(_path(channel)).status_code == 200
        assert client.get(re.sub(r"-[0-9a-f]{64}\.jpg$", ".jpg", _path(channel))).status_code == 401


def test_unknown_feed_art_is_401_when_any_feed_is_protected_else_404(env: Path) -> None:
    with _client(env) as client:
        missing = "/media/feed-art/ffffffffffff-0123456789abcdef.jpg"
        assert client.get(missing).status_code == 404
        client.put(f"{API}/feeds/{_default_id(client)}/auth", json={"enabled": True})
        assert client.get(missing).status_code == 401


def test_admin_session_is_exempt_from_the_key(env: Path) -> None:
    database.run_migrations(env)
    conn = database.connect(database.db_path(env))
    try:
        auth.set_password(conn, "s3cret-pass")
    finally:
        conn.close()
    with TestClient(create_app()) as admin, TestClient(create_app()) as public:
        login = admin.post(f"{API}/auth/login", json={"password": "s3cret-pass"}).json()
        headers = {"X-CSRF-Token": login["csrf_token"]}
        feed = admin.post(f"{API}/feeds", json={"title": "Keyed"}, headers=headers).json()
        admin.put(f"{API}/feeds/{feed['id']}/auth", json={"enabled": True}, headers=headers)
        up = admin.post(
            f"{API}/feeds/{feed['id']}/artwork",
            files={"file": ("a.png", _image(), "image/png")},
            headers=headers,
        )
        assert up.status_code == 200
        url = up.json()["artwork_image_url"]
        assert admin.get(url).status_code == 200
        assert public.get(url).status_code == 401


def test_revision_bumps_for_the_feed_and_for_inheritors_when_default_changes(env: Path) -> None:
    with _client(env) as client:
        default_id = _default_id(client)
        feed = _make_feed(client)

        def revision(feed_id: str) -> int:
            conn = _db(env)
            try:
                return feed_revision.current(conn, feed_id).revision
            finally:
                conn.close()

        own_before = revision(feed["id"])
        default_before = revision(default_id)
        _upload(client, feed["id"], _image())
        assert revision(feed["id"]) > own_before
        assert revision(default_id) == default_before
        inheritor = _make_feed(client, "Inheritor")
        inheritor_before = revision(inheritor["id"])
        inheritor_etag = client.get(f"/rss/{inheritor['slug']}.xml").headers["etag"]
        _upload(client, default_id, _image(color=(5, 5, 5)))
        assert revision(inheritor["id"]) > inheritor_before
        assert client.get(f"/rss/{inheritor['slug']}.xml").headers["etag"] != inheritor_etag
        client.delete(f"{API}/feeds/{default_id}/artwork")
        assert revision(inheritor["id"]) > inheritor_before + 1


def test_feed_lifecycle_keeps_or_removes_the_file(env: Path) -> None:
    with _client(env) as client:
        feed = _make_feed(client)
        fid = feed["id"]
        _upload(client, fid, _image())
        path = feed_artwork_path(get_settings(), fid)
        client.patch(f"{API}/feeds/{fid}", json={"author": "Someone"})
        renamed = client.patch(f"{API}/feeds/{fid}", json={"title": "Renamed Show"}).json()
        assert renamed["artwork_uploaded"] is True
        assert client.post(f"{API}/feeds/{fid}/recreate?confirm=true").status_code == 200
        assert client.get(f"{API}/feeds/{fid}").json()["artwork_uploaded"] is True
        assert path.exists()
        assert client.delete(f"{API}/feeds/{fid}?confirm=true").status_code == 204
        assert not path.exists()


def test_orphan_sweep_leaves_feed_art_alone(env: Path) -> None:
    with _client(env) as client:
        feed = _make_feed(client)
        _upload(client, feed["id"], _image())
        retention.sweep_orphan_media(get_settings())
        assert feed_artwork_path(get_settings(), feed["id"]).exists()
