from __future__ import annotations

import sqlite3
from pathlib import Path

import defusedxml.ElementTree as DET
import pytest
from app.config import get_settings
from app.core import database
from app.core.paths import media_dir
from app.main import create_app
from app.services import (
    books,
    episodes,
    feed_revision,
    feeds,
    jobs,
    pipeline,
    webhooks,
)
from fastapi.testclient import TestClient

from tests.conftest import simple_epub

API = "/api/v1"


def _client(env: Path) -> TestClient:
    database.run_migrations(env)
    return TestClient(create_app())


def _db(env: Path) -> sqlite3.Connection:
    database.run_migrations(env)
    return database.connect(database.db_path(env))


def _make_feed(client: TestClient, title: str = "Second Show", **fields) -> dict:
    response = client.post(f"{API}/feeds", json={"title": title, **fields})
    assert response.status_code == 201, response.text
    return response.json()


def _default_id(client: TestClient) -> str:
    return client.get(f"{API}/feeds").json()[0]["id"]


def _publish(env: Path, episode_id: str, feed_id: str, url: str | None = None) -> None:
    media = media_dir(get_settings())
    media.mkdir(parents=True, exist_ok=True)
    (media / f"{episode_id}.mp3").write_bytes(b"ID3fake")
    conn = _db(env)
    try:
        episodes.upsert(
            conn,
            id=episode_id,
            job_id=None,
            original_url=url or f"https://example.test/{episode_id}",
            title=f"Title {episode_id}",
            author="A",
            audio_path=str(media / f"{episode_id}.mp3"),
            artwork_path=None,
            transcript_vtt="WEBVTT\n",
            duration_secs=10,
        )
        conn.execute("UPDATE episodes SET feed_id = ? WHERE id = ?", (feed_id, episode_id))
    finally:
        conn.close()


def _guids(client: TestClient, slug: str) -> list[str]:
    root = DET.fromstring(client.get(f"/rss/{slug}.xml").content)
    return sorted(g.text for g in root.findall("channel/item/guid"))


def _submit(client: TestClient, url: str, **body):
    return client.post(f"{API}/submit", json={"url": url, **body})


# --- gating ---------------------------------------------------------------

_ROUTES = [
    ("GET", f"{API}/feeds", None),
    ("POST", f"{API}/feeds", {"title": "x"}),
    ("GET", f"{API}/feeds/abc", None),
    ("PATCH", f"{API}/feeds/abc", {"title": "x"}),
    ("DELETE", f"{API}/feeds/abc?confirm=true", None),
    ("POST", f"{API}/feeds/abc/recreate?confirm=true", None),
    ("GET", f"{API}/feeds/abc/auth", None),
    ("PUT", f"{API}/feeds/abc/auth", {"enabled": True}),
    ("POST", f"{API}/feeds/abc/auth/regenerate", None),
    ("POST", f"{API}/feeds/abc/artwork", None),
    ("DELETE", f"{API}/feeds/abc/artwork", None),
    ("GET", f"{API}/feed-rules", None),
    ("PUT", f"{API}/feed-rules", {"rules": []}),
    ("PATCH", f"{API}/episodes/abc", {"feed": "x"}),
]


@pytest.mark.parametrize(("method", "url", "body"), _ROUTES)
def test_feed_routes_require_a_session(locked: TestClient, method, url, body) -> None:
    assert locked.request(method, url, json=body).status_code == 401


@pytest.mark.parametrize(
    ("method", "url", "body"), [route for route in _ROUTES if route[0] != "GET"]
)
def test_feed_mutations_require_csrf(locked: TestClient, method, url, body) -> None:
    locked.post(f"{API}/auth/login", json={"password": "s3cret-pass"})
    assert locked.request(method, url, json=body).status_code == 403


# --- CRUD -----------------------------------------------------------------


def test_list_puts_default_first_with_effective_fields(env: Path) -> None:
    with _client(env) as client:
        second = _make_feed(client)
        rows = client.get(f"{API}/feeds").json()
    assert [r["is_default"] for r in rows] == [True, False]
    default = rows[0]
    assert default["title"] == "Test Feed"
    assert default["inherited"] == []
    assert rows[1]["id"] == second["id"]
    assert rows[1]["slug"] == "second_show"
    assert rows[1]["description"] == default["description"]
    assert set(rows[1]["inherited"]) == set(feeds.INHERITABLE)
    assert rows[1]["feed_url"].endswith("/rss/second_show.xml")
    assert rows[1]["episode_count"] == 0
    assert not any("auth_key" in r for r in rows)


def test_feed_url_is_keyed_only_when_auth_is_on(env: Path) -> None:
    with _client(env) as client:
        feed = _make_feed(client)
        assert "key=" not in feed["feed_url"]
        key = client.put(f"{API}/feeds/{feed['id']}/auth", json={"enabled": True}).json()["key"]
        keyed = client.get(f"{API}/feeds/{feed['id']}").json()
    assert keyed["auth_enabled"] is True
    assert keyed["feed_url"].endswith(f"?key={key}")
    assert "auth_key" not in keyed
    assert key not in [v for k, v in keyed.items() if k != "feed_url" and isinstance(v, str)]


def test_patch_default_auth_creates_a_key_and_preserves_it_on_reenable(env: Path) -> None:
    with _client(env) as client:
        default = client.get(f"{API}/feeds").json()[0]
        url = f"{API}/feeds/{default['id']}"
        keyed = client.patch(url, json={"auth_enabled": True}).json()
        key = client.get(f"{url}/auth").json()["key"]
        assert key and keyed["feed_url"].endswith(f"?key={key}")
        assert client.get(f"/rss/{default['slug']}.xml").status_code == 401
        assert client.get(f"/rss/{default['slug']}.xml?key={key}").status_code == 200
        assert client.patch(url, json={"auth_enabled": False}).status_code == 200
        assert client.put(f"{url}/auth", json={"enabled": True}).json()["key"] == key


def test_create_needs_only_a_title_and_rejects_the_rest(env: Path) -> None:
    with _client(env) as client:
        assert client.post(f"{API}/feeds", json={}).status_code == 400
        assert client.post(f"{API}/feeds", json={"title": "  "}).status_code == 400
        assert client.post(f"{API}/feeds", json={"title": "A", "auth_key": "x"}).status_code == 400
        assert client.post(f"{API}/feeds", json={"title": "A", "retention_days": -1}).status_code == 400
        made = _make_feed(client, "Own", author="Me", retention_days=7)
    assert made["author"] == "Me"
    assert made["retention_days"] == 7
    assert "author" not in made["inherited"]


def test_slug_collision_on_create_and_rename_is_409(env: Path) -> None:
    with _client(env) as client:
        _make_feed(client, "Same Name")
        assert client.post(f"{API}/feeds", json={"title": "Same Name"}).status_code == 409
        other = _make_feed(client, "Other")
        clash = client.patch(f"{API}/feeds/{other['id']}", json={"title": "Same Name"})
        assert clash.status_code == 409
        assert client.get(f"{API}/feeds/{other['id']}").json()["slug"] == "other"


@pytest.mark.parametrize("url", ["https://img.test/a.jpg", "http://img.test:8080/a.png"])
def test_artwork_url_accepts_absolute_http_and_https(env: Path, url: str) -> None:
    with _client(env) as client:
        fid = _make_feed(client)["id"]
        patched = client.patch(f"{API}/feeds/{fid}", json={"artwork_url": url})
        assert patched.status_code == 200
        assert patched.json()["artwork_url"] == url
        assert client.post(f"{API}/feeds", json={"title": "Third", "artwork_url": url}).status_code == 201


@pytest.mark.parametrize(
    "url",
    [
        "example.com/a.jpg",
        "javascript:alert(1)",
        "data:image/png;base64,AAAA",
        "ftp://img.test/a.jpg",
        "https://",
        "//img.test/a.jpg",
        "   ",
        " https://img.test/a.jpg",
        "https://img.test/a b.jpg",
        "https://img.test:invalid/a.jpg",
        "https://img.test:65536/a.jpg",
        "https://user:password@img.test/a.jpg",
        "https://img.test/a\x00.jpg",
    ],
)
def test_artwork_url_rejects_anything_but_an_absolute_http_url(env: Path, url: str) -> None:
    with _client(env) as client:
        fid = _make_feed(client)["id"]
        refused = client.patch(f"{API}/feeds/{fid}", json={"artwork_url": url})
        assert refused.status_code == 400
        assert refused.json()["error"] == "Artwork URL must be an absolute http or https URL with a host."
        assert client.post(f"{API}/feeds", json={"title": "Third", "artwork_url": url}).status_code == 400
        assert client.get(f"{API}/feeds/{fid}").json()["artwork_url"] != url


def test_artwork_url_empty_or_null_still_clears_it(env: Path) -> None:
    with _client(env) as client:
        fid = _make_feed(client, artwork_url="https://img.test/a.jpg")["id"]
        assert client.patch(f"{API}/feeds/{fid}", json={"artwork_url": ""}).status_code == 200
        assert client.patch(f"{API}/feeds/{fid}", json={"artwork_url": None}).status_code == 200


def test_patch_inherit_override_reset(env: Path) -> None:
    with _client(env) as client:
        feed = _make_feed(client)
        fid = feed["id"]
        default = client.get(f"{API}/feeds").json()[0]
        over = client.patch(f"{API}/feeds/{fid}", json={"author": "Own", "retention_days": 5}).json()
        assert (over["author"], over["retention_days"]) == ("Own", 5)
        assert "author" not in over["inherited"]
        again = client.patch(f"{API}/feeds/{fid}", json={"description": "D"}).json()
        assert again["author"] == "Own"  # absent field unchanged
        reset = client.patch(f"{API}/feeds/{fid}", json={"author": None}).json()
        assert reset["author"] == default["author"]
        assert "author" in reset["inherited"]
        assert reset["retention_days"] == 5
        bad = client.patch(f"{API}/feeds/{fid}", json={"retention_days": 10**9})
        assert bad.status_code == 400
        assert client.patch(f"{API}/feeds/{fid}", json={"title": None}).status_code == 400
        assert client.patch(f"{API}/feeds/nope", json={"author": "x"}).status_code == 404


def test_default_change_shows_through_inheriting_feeds_and_bumps_them(env: Path) -> None:
    with _client(env) as client:
        feed = _make_feed(client)
        conn = _db(env)
        before = feed_revision.current(conn, feed["id"]).revision
        conn.close()
        client.patch(f"{API}/feeds/{_default_id(client)}", json={"author": "New Default"})
        assert client.get(f"{API}/feeds/{feed['id']}").json()["author"] == "New Default"
        conn = _db(env)
        assert feed_revision.current(conn, feed["id"]).revision > before
        conn.close()


def test_rename_changes_slug_and_rotates_the_channel_guid(env: Path) -> None:
    with _client(env) as client:
        feed = _make_feed(client)
        conn = _db(env)
        before = feeds.get(conn, feed["id"]).podcast_guid
        conn.close()
        renamed = client.patch(f"{API}/feeds/{feed['id']}", json={"title": "Renamed"}).json()
        assert renamed["slug"] == "renamed"
        assert client.get("/rss/second_show.xml").status_code == 404
        assert client.get("/rss/renamed.xml").status_code == 200
    conn = _db(env)
    assert feeds.get(conn, feed["id"]).podcast_guid != before


def test_get_accepts_id_or_slug_and_404s_unknown(env: Path) -> None:
    with _client(env) as client:
        feed = _make_feed(client)
        assert client.get(f"{API}/feeds/{feed['slug']}").json()["id"] == feed["id"]
        assert client.get(f"{API}/feeds/zzz").status_code == 404


def test_delete_rules(env: Path) -> None:
    with _client(env) as client:
        default_id = _default_id(client)
        feed = _make_feed(client)
        client.put(f"{API}/feed-rules", json={"rules": [{"host": "x.test", "feed": feed["id"]}]})
        _publish(env, "epdel1", feed["id"])
        assert client.delete(f"{API}/feeds/{feed['id']}").status_code == 400
        assert client.delete(f"{API}/feeds/{default_id}?confirm=true").status_code == 409
        assert client.delete(f"{API}/feeds/nope?confirm=true").status_code == 404
        conn = _db(env)
        conn.execute(
            "INSERT INTO jobs (id, url, episode_id, status, feed_id) "
            "VALUES ('jbusy', 'https://b.test/', 'epbusy', 'processing', ?)",
            (feed["id"],),
        )
        conn.close()
        assert client.delete(f"{API}/feeds/{feed['id']}?confirm=true").status_code == 409
        conn = _db(env)
        conn.execute("UPDATE jobs SET status = 'done' WHERE id = 'jbusy'")
        conn.close()
        assert client.delete(f"{API}/feeds/{feed['id']}?confirm=true").status_code == 204
        assert client.get(f"{API}/feeds/{feed['id']}").status_code == 404
        assert client.get(f"{API}/feed-rules").json() == {"rules": []}
        assert client.get("/rss/second_show.xml").status_code == 404
    conn = _db(env)
    assert conn.execute("SELECT COUNT(*) FROM episodes WHERE id = 'epdel1'").fetchone()[0] == 0
    assert not (media_dir(get_settings()) / "epdel1.mp3").exists()


# --- recreate and auth ----------------------------------------------------


def test_per_feed_recreate_leaves_other_feeds_alone(env: Path) -> None:
    with _client(env) as client:
        feed = _make_feed(client)
        assert client.post(f"{API}/feeds/{feed['id']}/recreate").status_code == 400
        body = client.post(f"{API}/feeds/{feed['id']}/recreate?confirm=true").json()
        old = client.post(f"{API}/feed/recreate?confirm=true").json()
    assert body["guid_epoch"] == 1 and old["guid_epoch"] == 1
    assert body["podcast_guid"] != old["podcast_guid"]
    conn = _db(env)
    assert feeds.get(conn, feed["id"]).podcast_guid == body["podcast_guid"]
    assert feeds.get_default(conn).podcast_guid == old["podcast_guid"]


def test_per_feed_auth_routes(env: Path) -> None:
    with _client(env) as client:
        feed = _make_feed(client)
        fid = feed["id"]
        off = client.get(f"{API}/feeds/{fid}/auth").json()
        assert off["enabled"] is False
        assert client.post(f"{API}/feeds/{fid}/auth/regenerate").status_code == 409
        on = client.put(f"{API}/feeds/{fid}/auth", json={"enabled": True}).json()
        assert on["enabled"] is True and len(on["key"]) == 64
        assert on["keyed_feed_url"].endswith(f"/rss/second_show.xml?key={on['key']}")
        rotated = client.post(f"{API}/feeds/{fid}/auth/regenerate").json()
        assert rotated["key"] != on["key"]
        assert client.get(f"/rss/second_show.xml?key={on['key']}").status_code == 401
        assert client.get(f"/rss/second_show.xml?key={rotated['key']}").status_code == 200
        legacy = client.get(f"{API}/feed-auth").json()
        assert legacy["enabled"] is False  # the default feed is untouched
        assert set(legacy) == {"enabled", "key", "keyed_feed_url"}


# --- host rules -----------------------------------------------------------


def test_feed_rules_roundtrip_and_validation(env: Path) -> None:
    with _client(env) as client:
        feed = _make_feed(client)
        rules = {"rules": [{"host": "Example.COM", "feed": feed["slug"]}]}
        put = client.put(f"{API}/feed-rules", json=rules)
        assert put.status_code == 200
        out = put.json()["rules"]
        assert out == [
            {
                "host": "example.com",
                "feed": {"id": feed["id"], "slug": "second_show", "title": "Second Show"},
            }
        ]
        assert client.get(f"{API}/feed-rules").json()["rules"] == out
        for bad in (
            [{"host": "https://example.com/x", "feed": feed["id"]}],
            [{"host": "a.test", "feed": "nope"}],
            [{"host": "a.test", "feed": feed["id"]}, {"host": "A.test", "feed": feed["id"]}],
        ):
            assert client.put(f"{API}/feed-rules", json={"rules": bad}).status_code == 400
        assert client.get(f"{API}/feed-rules").json()["rules"] == out  # failed PUT changed nothing
        assert client.put(f"{API}/feed-rules", json={"rules": []}).json() == {"rules": []}


def test_match_host_parent_domain_and_longest_wins(env: Path) -> None:
    conn = _db(env)
    a = feeds.create(conn, get_settings(), title="A")
    b = feeds.create(conn, get_settings(), title="B")
    feeds.replace_host_rules(conn, [("example.com", a.id), ("news.example.com", b.id)])
    assert feeds.match_host(conn, "https://example.com/x").id == a.id
    assert feeds.match_host(conn, "https://www.example.com/x").id == a.id
    assert feeds.match_host(conn, "https://news.example.com/x").id == b.id
    assert feeds.match_host(conn, "https://m.news.example.com/x").id == b.id
    assert feeds.match_host(conn, "https://badexample.com/x") is None
    assert feeds.match_host(conn, "upload://example.com/file.pdf") is None


# --- assignment -----------------------------------------------------------


def test_submit_precedence_explicit_over_rule_over_default(env: Path) -> None:
    with _client(env) as client:
        default_id = _default_id(client)
        ruled = _make_feed(client, "Ruled")
        explicit = _make_feed(client, "Explicit")
        client.put(f"{API}/feed-rules", json={"rules": [{"host": "site.test", "feed": ruled["id"]}]})
        by_rule = _submit(client, "https://www.site.test/a")
        assert by_rule.status_code == 201
        assert by_rule.json()["feed"] == {"id": ruled["id"], "slug": "ruled", "title": "Ruled"}
        by_explicit = _submit(client, "https://www.site.test/b", feed=explicit["slug"])
        assert by_explicit.json()["feed"]["id"] == explicit["id"]
        by_default = _submit(client, "https://other.test/c")
        assert by_default.json()["feed"]["id"] == default_id
        assert _submit(client, "https://other.test/d", feed="nope").status_code == 404
    conn = _db(env)
    row = conn.execute(
        "SELECT feed_id FROM jobs WHERE id = ?", (by_rule.json()["job_id"],)
    ).fetchone()
    assert row["feed_id"] == ruled["id"]


def test_rule_never_moves_an_existing_episode(env: Path) -> None:
    with _client(env) as client:
        default_id = _default_id(client)
        ruled = _make_feed(client, "Ruled")
        url = "https://site.test/existing"
        _publish(env, jobs.compute_episode_id(url), default_id, url)
        client.put(f"{API}/feed-rules", json={"rules": [{"host": "site.test", "feed": ruled["id"]}]})
        again = _submit(client, url, reprocess=True)
        assert again.status_code == 201
        assert again.json()["feed"]["id"] == default_id
        dup = _submit(client, url)
        assert dup.status_code == 409  # plain duplicate, not a feed conflict
        assert "feed" not in dup.json()


def test_submit_to_another_feed_is_409_naming_the_owner(env: Path) -> None:
    with _client(env) as client:
        default_id = _default_id(client)
        other = _make_feed(client, "Other")
        url = "https://site.test/owned"
        _publish(env, jobs.compute_episode_id(url), default_id, url)
        clash = _submit(client, url, feed=other["id"], reprocess=True)
        assert clash.status_code == 409
        body = clash.json()
        assert set(body) == {"detail", "feed"}
        assert body["feed"]["id"] == default_id
        assert set(body["feed"]) == {"id", "slug", "title"}
        inflight = _submit(client, "https://site.test/flying")
        assert inflight.status_code == 201
        clash2 = _submit(client, "https://site.test/flying", feed=other["id"])
        assert clash2.status_code == 409 and clash2.json()["feed"]["id"] == default_id


def test_requeue_keeps_the_feed(env: Path) -> None:
    with _client(env) as client:
        feed = _make_feed(client)
        job = _submit(client, "https://site.test/q", feed=feed["id"]).json()
        conn = _db(env)
        conn.execute("UPDATE jobs SET status = 'failed' WHERE id = ?", (job["job_id"],))
        conn.close()
        again = client.post(f"{API}/jobs/{job['job_id']}/requeue")
    assert again.status_code == 201
    assert again.json()["feed"]["id"] == feed["id"]


def test_upload_uses_explicit_or_default_feed_and_conflicts(env: Path) -> None:
    with _client(env) as client:
        default_id = _default_id(client)
        feed = _make_feed(client)
        files = {"file": ("note.txt", b"hello upload world", "text/plain")}
        first = client.post(f"{API}/upload", files=files, data={"feed": feed["slug"]})
        assert first.status_code == 201
        assert first.json()["feed"]["id"] == feed["id"]
        clash = client.post(f"{API}/upload", files=files, data={"feed": default_id})
        assert clash.status_code == 409
        assert clash.json()["feed"]["id"] == feed["id"]
        plain = client.post(
            f"{API}/upload", files={"file": ("n2.txt", b"another document", "text/plain")}
        )
        assert plain.json()["feed"]["id"] == default_id
        assert (
            client.post(
                f"{API}/upload",
                files={"file": ("n3.txt", b"third", "text/plain")},
                data={"feed": "nope"},
            ).status_code
            == 404
        )


def test_book_goes_to_feed_and_chapters_follow_with_global_seasons(env: Path) -> None:
    with _client(env) as client:
        feed = _make_feed(client)
        one = client.post(
            f"{API}/upload",
            files={"file": ("a.epub", simple_epub(title="One"), "application/epub+zip")},
            data={"split_chapters": "true", "feed": feed["id"]},
        )
        assert one.status_code == 201, one.text
        book = one.json()
        assert book["feed"]["id"] == feed["id"]
        queued = client.post(
            f"{API}/books/{book['book_id']}/chapters", json={"chapters": [1, 2]}
        )
        assert queued.status_code == 201
        assert queued.json()["feed"]["id"] == feed["id"]
        two = client.post(
            f"{API}/upload",
            files={"file": ("b.epub", simple_epub(title="Two"), "application/epub+zip")},
            data={"split_chapters": "true"},
        ).json()
        assert [one.json()["season_number"], two["season_number"]] == [1, 2]
        assert two["feed"]["id"] == _default_id(client)
        listed = {b["book_id"]: b["feed"]["id"] for b in client.get(f"{API}/books").json()}
        assert listed == {book["book_id"]: feed["id"], two["book_id"]: _default_id(client)}
        wrong = client.post(
            f"{API}/books/{book['book_id']}/chapters",
            json={"chapters": [3], "feed": _default_id(client)},
        )
        assert wrong.status_code == 409 and wrong.json()["feed"]["id"] == feed["id"]
        reup = client.post(
            f"{API}/upload",
            files={"file": ("a.epub", simple_epub(title="One"), "application/epub+zip")},
            data={"split_chapters": "true", "feed": _default_id(client)},
        )
        assert reup.status_code == 409 and reup.json()["feed"]["id"] == feed["id"]
    conn = _db(env)
    rows = conn.execute("SELECT DISTINCT feed_id FROM jobs").fetchall()
    assert [r["feed_id"] for r in rows] == [feed["id"]]


# --- move -----------------------------------------------------------------


def test_move_keeps_guid_and_bumps_both_feeds(env: Path) -> None:
    with _client(env) as client:
        default_id = _default_id(client)
        feed = _make_feed(client)
        _publish(env, "epmove1", default_id)
        before = _guids(client, "test_feed")
        conn = _db(env)
        old_rev = feed_revision.current(conn, default_id).revision
        new_rev = feed_revision.current(conn, feed["id"]).revision
        conn.close()
        moved = client.patch(f"{API}/episodes/epmove1", json={"feed": feed["slug"]})
        assert moved.status_code == 200, moved.text
        assert moved.json()["feed"]["id"] == feed["id"]
        assert moved.json()["moved_episode_ids"] == ["epmove1"]
        assert _guids(client, "test_feed") == []
        assert _guids(client, "second_show") == before
        conn = _db(env)
        assert feed_revision.current(conn, default_id).revision > old_rev
        assert feed_revision.current(conn, feed["id"]).revision > new_rev
        conn.close()
        assert client.patch(f"{API}/episodes/epmove1", json={"feed": "nope"}).status_code == 404
        assert client.patch(f"{API}/episodes/nosuch", json={"feed": feed["id"]}).status_code == 404
        assert client.patch(f"{API}/episodes/epmove1", json={}).status_code == 400


def test_moving_a_chapter_moves_its_whole_book(env: Path) -> None:
    with _client(env) as client:
        default_id = _default_id(client)
        feed = _make_feed(client)
        book = client.post(
            f"{API}/upload",
            files={"file": ("a.epub", simple_epub(), "application/epub+zip")},
            data={"split_chapters": "true"},
        ).json()
        conn = _db(env)
        ids = [c.episode_id for c in books.get_chapters(conn, book["book_id"])]
        conn.close()
        for ep_id in ids[:2]:
            _publish(env, ep_id, default_id)
        moved = client.patch(f"{API}/episodes/{ids[0]}", json={"feed": feed["id"]}).json()
        assert sorted(moved["moved_episode_ids"]) == sorted(ids)
        assert client.get(f"{API}/books/{book['book_id']}").json()["feed"]["id"] == feed["id"]
    conn = _db(env)
    rows = conn.execute("SELECT feed_id FROM episodes").fetchall()
    assert {r["feed_id"] for r in rows} == {feed["id"]}


def test_move_retargets_an_in_flight_job(env: Path) -> None:
    with _client(env) as client:
        feed = _make_feed(client)
        job = _submit(client, "https://site.test/m").json()
        _publish(env, job["episode_id"], _default_id(client), "https://site.test/m")
        client.patch(f"{API}/episodes/{job['episode_id']}", json={"feed": feed["id"]})
    conn = _db(env)
    row = conn.execute("SELECT feed_id FROM jobs WHERE id = ?", (job["job_id"],)).fetchone()
    assert row["feed_id"] == feed["id"]


# --- episode list ---------------------------------------------------------


def test_episode_list_filters_by_feed_and_counts_respect_it(env: Path) -> None:
    with _client(env) as client:
        default_id = _default_id(client)
        feed = _make_feed(client)
        _publish(env, "epl1", default_id)
        _publish(env, "epl2", feed["id"])
        _publish(env, "epl3", feed["id"])
        everything = client.get(f"{API}/episodes")
        assert everything.headers["x-total-count"] == "3"
        assert {i["id"]: i["feed"]["slug"] for i in everything.json()} == {
            "epl1": "test_feed",
            "epl2": "second_show",
            "epl3": "second_show",
        }
        scoped = client.get(f"{API}/episodes?feed={feed['slug']}")
        assert scoped.headers["x-total-count"] == "2"
        assert {i["id"] for i in scoped.json()} == {"epl2", "epl3"}
        by_id = client.get(f"{API}/episodes?feed={default_id}&q=Title")
        assert by_id.headers["x-total-count"] == "1"
        paged = client.get(f"{API}/episodes?feed={feed['id']}&per_page=1&page=2")
        assert paged.headers["x-total-count"] == "2" and len(paged.json()) == 1
        assert client.get(f"{API}/episodes?feed=nope").status_code == 404
        counts = {f["id"]: f["episode_count"] for f in client.get(f"{API}/feeds").json()}
        assert counts == {default_id: 1, feed["id"]: 2}


# --- webhooks -------------------------------------------------------------


def test_webhook_payload_names_the_feed(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    database.run_migrations(env)
    monkeypatch.setenv("WEBHOOK_URL", "https://hook.test/x")
    get_settings.cache_clear()
    captured: dict = {}
    monkeypatch.setattr(webhooks, "fire", lambda _s, payload: captured.update(payload))
    conn = _db(env)
    feed = feeds.create(conn, get_settings(), title="Hooked")
    res = jobs.create_job(conn, "https://example.test/w", feed_id=feed.id)
    conn.close()
    pipeline._fire_webhook("episode.failed", res.job.id, get_settings())
    assert (captured["feed_id"], captured["feed_slug"], captured["feed_title"]) == (
        feed.id,
        "hooked",
        "Hooked",
    )
    conn = _db(env)
    episodes.upsert(
        conn,
        id=res.job.episode_id,
        job_id=res.job.id,
        original_url="https://example.test/w",
        title="W",
        author="x",
        audio_path=None,
        artwork_path=None,
        transcript_vtt=None,
        duration_secs=1,
    )
    conn.close()
    captured.clear()
    pipeline._fire_webhook("episode.processed", res.job.id, get_settings())
    assert captured["feed_slug"] == "hooked"
    assert webhooks.sample_payload()["feed_id"]


def test_jobs_list_carries_the_feed(env: Path) -> None:
    with _client(env) as client:
        feed = _make_feed(client)
        _submit(client, "https://site.test/jl", feed=feed["id"])
        items = client.get(f"{API}/jobs").json()
    assert items[0]["feed"]["id"] == feed["id"]


# --- adopted chapters and stale job feeds ---------------------------------


def _upload_book(client: TestClient, **form: str):
    return client.post(
        f"{API}/upload",
        files={"file": ("a.epub", simple_epub(), "application/epub+zip")},
        data={"split_chapters": "true", **form},
    )


def _deleted_book_in(env: Path, client: TestClient, feed_id: str) -> list[str]:
    """Upload a book into ``feed_id``, publish two chapters, delete the book row."""

    book = _upload_book(client, feed=feed_id).json()
    conn = _db(env)
    ids = [c.episode_id for c in books.get_chapters(conn, book["book_id"])]
    conn.close()
    for ep_id in ids[:2]:
        _publish(env, ep_id, feed_id)
    assert client.delete(f"{API}/books/{book['book_id']}").status_code == 204
    return ids


def _episode_feeds(env: Path, ids: list[str]) -> set[str]:
    conn = _db(env)
    try:
        marks = ",".join("?" for _ in ids)
        return {
            r["feed_id"]
            for r in conn.execute(f"SELECT feed_id FROM episodes WHERE id IN ({marks})", ids)
        }
    finally:
        conn.close()


def test_book_reupload_without_feed_keeps_adopted_chapters_in_their_feed(env: Path) -> None:
    with _client(env) as client:
        private = _make_feed(client, "Private")
        ids = _deleted_book_in(env, client, private["id"])
        again = _upload_book(client)
        assert again.status_code == 201, again.text
        assert again.json()["feed"]["id"] == private["id"]
    assert _episode_feeds(env, ids[:2]) == {private["id"]}


def test_book_reupload_with_other_explicit_feed_is_409_and_moves_nothing(env: Path) -> None:
    with _client(env) as client:
        private = _make_feed(client, "Private")
        other = _make_feed(client, "Other")
        ids = _deleted_book_in(env, client, private["id"])
        clash = _upload_book(client, feed=other["id"])
        assert clash.status_code == 409
        assert clash.json()["feed"]["id"] == private["id"]
        assert client.get(f"{API}/books").json() == []
        assert _upload_book(client, feed=_default_id(client)).status_code == 409
        same = _upload_book(client, feed=private["slug"])
        assert same.status_code == 201
        assert same.json()["feed"]["id"] == private["id"]
    assert _episode_feeds(env, ids[:2]) == {private["id"]}


def test_book_reupload_with_adopted_chapters_in_two_feeds_is_409(env: Path) -> None:
    with _client(env) as client:
        a = _make_feed(client, "A")
        b = _make_feed(client, "B")
        ids = _deleted_book_in(env, client, a["id"])
        conn = _db(env)
        conn.execute("UPDATE episodes SET feed_id = ? WHERE id = ?", (b["id"], ids[1]))
        conn.close()
        assert _upload_book(client).status_code == 409
        assert _upload_book(client, feed=a["id"]).status_code == 409
    assert _episode_feeds(env, ids[:2]) == {a["id"], b["id"]}


def test_requeue_chapter_job_lands_in_the_books_current_feed(env: Path) -> None:
    with _client(env) as client:
        default_id = _default_id(client)
        target = _make_feed(client, "Target")
        book = _upload_book(client).json()
        assert client.post(
            f"{API}/books/{book['book_id']}/chapters", json={"chapters": [1, 2]}
        ).status_code == 201
        conn = _db(env)
        ids = [c.episode_id for c in books.get_chapters(conn, book["book_id"])][:2]
        conn.execute("UPDATE jobs SET status = 'done' WHERE episode_id = ?", (ids[0],))
        conn.execute("UPDATE jobs SET status = 'failed' WHERE episode_id = ?", (ids[1],))
        conn.close()
        _publish(env, ids[0], default_id)
        moved = client.patch(f"{API}/episodes/{ids[0]}", json={"feed": target["id"]})
        assert moved.status_code == 200
        conn = _db(env)
        stale = conn.execute(
            "SELECT feed_id FROM jobs WHERE episode_id IN (?, ?)", ids
        ).fetchall()
        conn.close()
        assert {r["feed_id"] for r in stale} == {target["id"]}  # terminal jobs moved too
        conn = _db(env)
        failed = conn.execute("SELECT id FROM jobs WHERE episode_id = ?", (ids[1],)).fetchone()
        conn.execute("UPDATE jobs SET feed_id = ? WHERE id = ?", (default_id, failed["id"]))
        conn.close()
        again = client.post(f"{API}/jobs/{failed['id']}/requeue")
        assert again.status_code == 201, again.text
        assert again.json()["feed"]["id"] == target["id"]


def test_move_leaves_no_job_row_on_the_old_feed(env: Path) -> None:
    with _client(env) as client:
        default_id = _default_id(client)
        target = _make_feed(client, "Target")
        job = _submit(client, "https://site.test/old").json()
        _publish(env, job["episode_id"], default_id, "https://site.test/old")
        conn = _db(env)
        conn.execute("UPDATE jobs SET status = 'done' WHERE id = ?", (job["job_id"],))
        conn.close()
        client.patch(f"{API}/episodes/{job['episode_id']}", json={"feed": target["id"]})
    conn = _db(env)
    rows = conn.execute(
        "SELECT feed_id FROM jobs WHERE episode_id = ?", (job["episode_id"],)
    ).fetchall()
    assert {r["feed_id"] for r in rows} == {target["id"]}
