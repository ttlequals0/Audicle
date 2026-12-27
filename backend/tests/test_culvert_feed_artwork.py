"""Per-feed artwork through the Culvert relay: relay base in the image URL, key guard, auth always on."""
import re

import defusedxml.ElementTree as DET
import pytest
from app.config import get_settings
from app.core import database
from app.services import feeds, runtime_settings

from tests.test_culvert_dispatch import (
    BASE,
    FEED,
    ITUNES_NS,
    KEY,
    KEY2,
    Loop,
    Relay,
    enable_auth,
    seed,
)


@pytest.fixture
def relay(env):
    seed(env)
    holder_loop = Loop()
    holder = Relay(env, holder_loop.loop)
    yield holder
    for response in holder.responses:
        response.close()
    holder_loop.stop()


LOCAL = 'audifeed.example.test'
ART = re.compile(r'/media/feed-art/[0-9a-f]+-[0-9a-f]{16}(?:-([0-9a-f]{64}))?\.jpg$')
JPEG = b'\xff\xd8\xff' + b'a' * 200


def upload_default(env):
    with database.connection(env) as conn:
        default = feeds.get_default(conn)
        feeds.store_artwork(conn, get_settings(), default.id, JPEG)
        conn.commit()
        return default.id


def channel_image(body):
    return DET.fromstring(body).find(f'channel/{{{ITUNES_NS}}}image').get('href')


def test_feed_art_url_in_relay_rss_uses_the_relay_base_and_only_the_feeds_key(env, relay):
    enable_auth(env)
    upload_default(env)
    response, body = relay.fetch(FEED, query=f'key={KEY}')
    assert response.status == 200
    href = channel_image(body)
    assert href.startswith(f'{BASE}/media/feed-art/')
    assert LOCAL not in body.decode()
    assert ART.search(href).group(1) == KEY


def test_relay_serves_feed_art_only_with_the_key_and_ignores_sessions(env, relay):
    enable_auth(env)
    upload_default(env)
    _, body = relay.fetch(FEED, query=f'key={KEY}')
    path = '/media/feed-art/' + channel_image(body).split('/media/feed-art/')[1]
    assert path.startswith('/media/feed-art/')
    ok, data = relay.fetch(path)
    assert ok.status == 200 and data == JPEG
    wrong = path.replace(KEY, KEY2)
    assert relay.fetch(wrong)[0].status == 401
    bare = re.sub(r'-[0-9a-f]{64}', '', path)
    assert relay.fetch(bare)[0].status == 401
    assert relay.fetch(path, headers={'cookie': 'session=anything'})[0].status == 200
    assert relay.fetch(bare, headers={'cookie': 'session=anything'})[0].status == 401


def test_with_culvert_on_every_feed_links_a_keyed_image(env, relay):
    upload_default(env)
    with database.connection(env) as conn:
        runtime_settings.set_value(conn, 'CULVERT_ENABLED', True)
        feeds.apply_culvert_auth_rule(conn)
        conn.commit()
        assert all(feeds.effective_auth(f, feeds.get_default(conn))[0] for f in feeds.list_feeds(conn))
        key = feeds.get_default(conn).auth_key
    _, body = relay.fetch(FEED, query=f'key={key}')
    assert ART.search(channel_image(body)).group(1) == key


@pytest.mark.parametrize('path', [
    '/media/feed-art/../ep.jpg', '/media/feed-art/a/b.jpg', '/media/feed-art/.jpg', '/media/feed-art/x.mp3/',
    '/media/feed-art/x.mp3', '/media/feed-art/x.vtt', '/media/feed-art/x.chapters.json', '/media/feed-art/x.txt',
])
def test_relay_allowlist_rejects_odd_feed_art_paths(relay, path):
    assert relay.fetch(path)[0].status == 404
