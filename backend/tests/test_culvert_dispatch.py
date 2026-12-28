"""The ASGI dispatcher and the relay app: which paths a relayed request may reach and what it gets back."""
import asyncio
import json
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path

import defusedxml.ElementTree as DET
import pytest
from app.config import get_settings
from app.core import database
from app.core.paths import media_dir
from app.culvert.dispatch import QUEUE_BOUND, dispatch
from app.culvert.relay_app import create_relay_app
from app.culvert.slug import slug_hash
from app.main import create_app
from app.services import episodes, feeds, runtime_settings
from fastapi.testclient import TestClient

from tests.helper_fake_culvert import SLUG_KEY, wait_for

BASE = 'https://relay.example.test/r/' + 'a1' * 32
KEY = 'c' * 64
KEY2 = 'd' * 64
MP3 = bytes(range(256)) * 8
PODCAST_NS = 'https://podcastindex.org/namespace/1.0'
ITUNES_NS = 'http://www.itunes.com/dtds/podcast-1.0.dtd'
ATOM_NS = 'http://www.w3.org/2005/Atom'
FEED_HASH = slug_hash(SLUG_KEY, 'test_feed')


class Loop:
    """An event loop on its own thread, as the lifecycle owns one."""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name='test-asgi', daemon=True)
        self.thread.start()

    def stop(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(5)
        self.loop.close()


@pytest.fixture
def loop():
    holder = Loop()
    yield holder.loop
    holder.stop()


def seed(env: Path, *, chapters=True) -> None:
    database.run_migrations(env)
    media = media_dir(get_settings())
    media.mkdir(parents=True, exist_ok=True)
    (media / 'ep.mp3').write_bytes(MP3)
    (media / 'ep.jpg').write_bytes(b'\xff\xd8\xff' + b'j' * 100)
    (media / 'default.jpg').write_bytes(b'\xff\xd8\xff' + b'd' * 100)
    with database.connection(env) as conn:
        episodes.upsert(
            conn, id='ep', job_id=None, original_url='https://example.test/a', title='An Article',
            author='Author', audio_path=str(media / 'ep.mp3'), artwork_path=str(media / 'ep.jpg'),
            transcript_vtt='WEBVTT\n\n1\n00:00:00.000 --> 00:00:01.000\nhi\n', duration_secs=10,
            cleaned_text='cleaned')
        if chapters:
            episode = episodes.get_by_id(conn, 'ep')
            episodes.publish_generation(conn, 'ep', episode.generation_token,
                                        {'chapters_json': json.dumps({'version': '1.2.0', 'chapters': []})})
        conn.execute("UPDATE episodes SET pub_date='2026-05-28T18:00:00Z' WHERE id='ep'")
        conn.commit()


def enable_auth(env: Path, key: str = KEY) -> None:
    with database.connection(env) as conn:
        runtime_settings.set_value(conn, 'FEED_AUTH_KEY', key)
        runtime_settings.set_value(conn, 'FEED_AUTH_ENABLED', True)


class Relay:
    """Calls the real dispatcher against the real relay app, as the client does."""

    def __init__(self, env, loop):
        self.env = env
        self.app = create_relay_app()
        self.loop = loop
        self.responses = []

    def slugs(self):
        with database.connection(self.env) as conn:
            return [f.slug for f in feeds.list_feeds(conn)]

    def __call__(self, path, *, method='GET', query='', headers=None, ip='203.0.113.7', chunk_bytes=262144):
        response = dispatch(self.app, self.loop, self.slugs, SLUG_KEY, BASE, method, path, query,
                            headers or {}, ip, chunk_bytes)
        self.responses.append(response)
        return response

    def fetch(self, path, **kwargs):
        response = self(path, **kwargs)
        return response, b''.join(response)


@pytest.fixture
def relay(env, loop):
    seed(env)
    holder = Relay(env, loop)
    yield holder
    for response in holder.responses:
        response.close()


FEED = f'/rss/{FEED_HASH}.xml'


def test_a_feed_is_served_through_its_slug_hash(relay):
    response, body = relay.fetch(FEED)
    assert response.status == 200
    assert response.headers['content-type'].startswith('application/rss+xml')
    assert response.headers['etag'] and 'last-modified' in response.headers
    assert DET.fromstring(body).tag == 'rss'


def test_an_unknown_slug_hash_is_404(relay):
    assert relay.fetch('/rss/' + '0' * 16 + '.xml')[0].status == 404


@pytest.mark.parametrize('path', [
    '/', '/api/v1/settings', '/health', '/health/ready', '/rss/test_feed.xml', f'/rss/{FEED_HASH}.xml/',
    '/rss/../api/v1/settings', f'/rss/{FEED_HASH}.xml/../../api/v1/settings', '/media/../../etc/passwd',
    '/media/a%2Fb.mp3', '/media/ep%2F..%2F..%2Fx.mp3', '/media/ep.mp3%0a', '/media/ep.mp3%00', '/media/ep.png',
    '/media/.mp3', '/media/ep.exe', '/rss/%0a.xml', 'media/ep.mp3', '//media/ep.mp3', '/media/ep.mp3/',
    f'/rss/{FEED_HASH.upper()}.xml', '/assets/index.js', '/docs', '/openapi.json', '',
])
def test_a_path_outside_the_allowlist_is_404(relay, path):
    response, body = relay.fetch(path)
    assert response.status == 404 and body == b''


@pytest.mark.parametrize('method', ['POST', 'PUT', 'DELETE', 'PATCH', 'OPTIONS', 'get', ''])
def test_a_method_other_than_get_and_head_is_405(relay, method):
    assert relay.fetch(FEED, method=method)[0].status == 405


@pytest.mark.parametrize('ip', ['not-an-ip', '', 'fe80::1%eth0', '203.0.113.7:80', '203.0.113.256', '1.2.3.4\n'])
def test_a_bad_client_ip_is_400(relay, ip):
    assert relay.fetch(FEED, ip=ip)[0].status == 400


def test_ipv6_client_ips_are_accepted(relay):
    assert relay.fetch(FEED, ip='2001:db8::1')[0].status == 200


def test_a_range_on_an_mp3_is_206_with_content_range(relay):
    response, body = relay.fetch('/media/ep.mp3', headers={'range': 'bytes=10-19'})
    assert response.status == 206
    assert response.headers['content-range'] == f'bytes 10-19/{len(MP3)}'
    assert body == MP3[10:20]


def test_a_full_mp3_is_chunked_to_the_negotiated_size(relay):
    response = relay('/media/ep.mp3', chunk_bytes=100)
    chunks = list(response)
    assert b''.join(chunks) == MP3 and max(map(len, chunks)) <= 100 and len(chunks) == 21


def test_a_conditional_get_on_the_feed_is_304(relay):
    first, _ = relay.fetch(FEED)
    second, body = relay.fetch(FEED, headers={'if-none-match': first.headers['etag']})
    assert second.status == 304 and body == b''
    assert relay.fetch(FEED, headers={'if-none-match': '"other"'})[0].status == 200


@pytest.mark.parametrize('path', [FEED, '/media/ep.mp3', '/media/ep.jpg', '/media/ep.vtt'])
def test_head_has_the_headers_and_no_body(relay, path):
    get, body = relay.fetch(path)
    head, head_body = relay.fetch(path, method='HEAD')
    assert head.status == 200 and head_body == b''
    assert head.headers['content-type'] == get.headers['content-type']
    assert body


def test_vtt_chapters_and_text_are_served(relay):
    assert relay.fetch('/media/ep.vtt')[0].status == 200
    assert relay.fetch('/media/ep.chapters.json')[0].status == 200
    assert relay.fetch('/media/ep.txt')[1] == b'cleaned'


class CustomApp:
    """An ASGI app with scripted behaviour, for the paths a real route cannot take."""

    def __init__(self, chunks=3, headers=(), size=10):
        self.chunks, self.headers, self.size = chunks, list(headers), size
        self.sent = 0
        self.cancelled = threading.Event()
        self.finished = threading.Event()
        self.scope = None

    async def __call__(self, scope, receive, send):
        self.scope = scope
        await send({'type': 'http.response.start', 'status': 200,
                    'headers': [(b'content-type', b'audio/mpeg'), *self.headers]})
        try:
            for _ in range(self.chunks):
                self.sent += 1
                await send({'type': 'http.response.body', 'body': b'x' * self.size, 'more_body': True})
            await send({'type': 'http.response.body', 'body': b'', 'more_body': False})
            self.finished.set()
        except asyncio.CancelledError:
            self.cancelled.set()
            raise


def custom(loop, app, path='/media/ep.mp3', **kwargs):
    return dispatch(app, loop, lambda: ['test_feed'], SLUG_KEY, BASE, 'GET', path, '', {}, '203.0.113.7', **kwargs)


def test_close_mid_stream_cancels_the_task(loop):
    app = CustomApp(chunks=10_000)
    response = custom(loop, app)
    iterator = iter(response)
    assert next(iterator) == b'x' * 10
    response.close()
    response.close()
    assert app.cancelled.wait(5)
    assert list(iterator) == []


def test_close_wakes_a_consumer_blocked_on_an_idle_stream(loop):
    class Idle:
        async def __call__(self, scope, receive, send):
            await send({'type': 'http.response.start', 'status': 200, 'headers': []})
            await asyncio.sleep(30)

    response = custom(loop, Idle())
    done = threading.Event()
    threading.Thread(target=lambda: (list(response), done.set()), daemon=True).start()
    response.close()
    assert done.wait(5)


def test_a_slow_consumer_never_buffers_more_than_the_queue_bound(loop):
    app = CustomApp(chunks=60)
    response = custom(loop, app)
    wait_for(lambda: app.sent >= QUEUE_BOUND, what='the queue to fill')
    threading.Event().wait(0.4)
    assert app.sent <= QUEUE_BOUND + 1  # the queue plus the one put waiting for room
    assert not app.finished.is_set()
    assert len(b''.join(response)) == 600 and app.finished.is_set()


def test_many_slow_consumers_do_not_block_a_small_request(loop):
    slow = [custom(loop, CustomApp(chunks=1000)) for _ in range(40)]
    done = threading.Event()
    result = []
    threading.Thread(target=lambda: (result.append(b''.join(custom(loop, CustomApp(chunks=2)))), done.set()),
                     daemon=True).start()
    assert done.wait(5) and result == [b'xxxxxxxxxxxxxxxxxxxx']
    for response in slow:
        response.close()


def test_a_reader_waiting_for_data_is_released_when_the_loop_stops():
    holder = Loop()

    class Idle:
        async def __call__(self, scope, receive, send):
            await send({'type': 'http.response.start', 'status': 200, 'headers': []})
            await asyncio.sleep(30)

    response = custom(holder.loop, Idle())
    done = threading.Event()
    threading.Thread(target=lambda: (list(response), done.set()), daemon=True).start()
    asyncio.run_coroutine_threadsafe(_cancel_all(), holder.loop).result(5)
    assert done.wait(5)
    holder.stop()


async def _cancel_all():
    for task in asyncio.all_tasks():
        if task is not asyncio.current_task():
            task.cancel()


def test_response_headers_are_filtered_to_the_allowlist(loop):
    app = CustomApp(headers=[(b'ETag', b'"v1"'), (b'Set-Cookie', b'sid=1'), (b'X-Internal', b'1'),
                             (b'Cache-Control', b'no-store'), (b'Server', b'uvicorn')])
    response = custom(loop, app)
    assert response.headers == {'content-type': 'audio/mpeg', 'etag': '"v1"', 'cache-control': 'no-store'}
    response.close()


def test_the_scope_is_the_relay_scope(loop):
    app = CustomApp()
    response = dispatch(app, loop, lambda: ['test_feed'], SLUG_KEY, BASE, 'GET', FEED, 'key=abc',
                        {'range': 'bytes=0-1', 'cookie': 'sid=1', 'host': 'evil.test', 'x-forwarded-for': '9.9.9.9',
                         'user-agent': 'Pod/1'}, '203.0.113.7')
    b''.join(response)
    scope = app.scope
    assert scope['method'] == 'GET' and scope['scheme'] == 'https' and scope['http_version'] == '1.1'
    assert scope['path'] == '/rss/test_feed.xml' and scope['query_string'] == b'key=abc'
    assert scope['client'] == ('203.0.113.7', 0) and scope['server'] == ('culvert.invalid', 443)
    assert scope['state'] == {'culvert_base': BASE, 'culvert_slug': FEED_HASH}
    assert dict(scope['headers']) == {b'range': b'bytes=0-1', b'user-agent': b'Pod/1', b'host': b'culvert.invalid'}


def test_an_app_that_raises_before_responding_is_500_and_never_raises(loop):
    async def broken(scope, receive, send):
        raise RuntimeError('boom')

    response = custom(loop, broken)
    assert response.status == 500 and b''.join(response) == b''


def test_an_app_that_fails_mid_stream_marks_the_response_failed(loop):
    async def broken(scope, receive, send):
        await send({'type': 'http.response.start', 'status': 200, 'headers': []})
        await send({'type': 'http.response.body', 'body': b'abc', 'more_body': True})
        raise RuntimeError('boom')

    response = custom(loop, broken)
    assert b''.join(response) == b'abc' and response.failed


@pytest.mark.parametrize('args', [
    {'path': None}, {'path': 5}, {'query': None}, {'headers': None}, {'chunk_bytes': 'x'}, {'chunk_bytes': 0},
])
def test_dispatch_never_raises_on_malformed_input(loop, args):
    params = {'path': '/media/ep.mp3', 'query': '', 'headers': {}, 'chunk_bytes': 100} | args
    response = dispatch(CustomApp(), loop, lambda: ['test_feed'], SLUG_KEY, BASE, 'GET', params['path'],
                        params['query'], params['headers'], '203.0.113.7', params['chunk_bytes'])
    b''.join(response)
    response.close()


def test_a_failing_slug_lookup_is_500(loop):
    def boom():
        raise RuntimeError('db down')

    response = dispatch(CustomApp(), loop, boom, SLUG_KEY, BASE, 'GET', FEED, '', {}, '203.0.113.7')
    assert response.status == 500


def test_one_access_line_per_request_never_carries_a_key(relay, caplog):
    caplog.set_level(logging.INFO, logger='app.access')
    relay.fetch(FEED, query=f'key={KEY}')
    relay.fetch('/api/v1/settings', query=f'key={KEY}')
    lines = [r for r in caplog.records if r.name == 'app.access']
    assert [(r.status, r.path) for r in lines] == [(200, '/rss/test_feed.xml'), (404, '/api/v1/settings')]
    assert all(r.client == '203.0.113.7' and KEY not in json.dumps(r.__dict__, default=str) for r in lines)
    assert lines[0].bytes > 0


def test_a_keyed_cover_path_is_redacted_in_the_access_line(relay, caplog):
    caplog.set_level(logging.INFO, logger='app.access')
    relay.fetch(f'/media/0123456789ab-{KEY}.jpg')
    assert all(KEY not in json.dumps(r.__dict__, default=str) for r in caplog.records)


# -- links and keys in the relayed feed ------------------------------------------------------------

def _links(root):
    found = {}
    channel = root.find('channel')
    for link in channel.findall(f'{{{ATOM_NS}}}link'):
        found['self'] = link.get('href')
    found['link'] = channel.find('link').text
    found['image'] = channel.find('image/url').text
    found['image_link'] = channel.find('image/link').text
    found['itunes_image'] = channel.find(f'{{{ITUNES_NS}}}image').get('href')
    item = channel.find('item')
    found['enclosure'] = item.find('enclosure').get('url')
    found['item_image'] = item.find(f'{{{ITUNES_NS}}}image').get('href')
    found['transcript'] = item.find(f'{{{PODCAST_NS}}}transcript').get('url')
    found['chapters'] = item.find(f'{{{PODCAST_NS}}}chapters').get('url')
    return found


def _identity(root):
    channel = root.find('channel')
    return (channel.find(f'{{{PODCAST_NS}}}guid').text, [i.find('guid').text for i in channel.findall('item')])


def test_a_relayed_feed_has_every_link_on_the_remote_base_and_unchanged_guids(env, relay, monkeypatch):
    monkeypatch.setenv('FEED_ARTWORK_URL', '')
    monkeypatch.setenv('DEFAULT_ARTWORK_URL', '')
    get_settings.cache_clear()
    with database.connection(env) as conn:
        conn.execute('UPDATE feeds SET artwork_url = NULL')
        conn.commit()
    enable_auth(env)
    local = TestClient(create_app())
    local_root = DET.fromstring(local.get('/rss/test_feed.xml', params={'key': KEY}).content)
    remote = relay.fetch(FEED, query=f'key={KEY}')[1]
    remote_root = DET.fromstring(remote)
    links = _links(remote_root)
    assert set(links) == {'self', 'link', 'image', 'itunes_image', 'image_link', 'enclosure', 'item_image',
                          'transcript', 'chapters'}
    assert {k: v for k, v in links.items() if not (v.startswith(BASE + '/') or v == BASE)} == {}
    assert links['self'] == f'{BASE}/rss/{FEED_HASH}.xml?key={KEY}'
    with database.connection(env) as conn:
        feed_id = feeds.get_default(conn).id
    assert links['itunes_image'] == f'{BASE}/media/default-{feed_id}-{KEY}.jpg'
    assert links['enclosure'].startswith(f'{BASE}/media/ep.mp3') and f'key={KEY}' in links['enclosure']
    assert 'test_feed' not in links['self']
    assert BASE.encode() not in local.get('/rss/test_feed.xml', params={'key': KEY}).content
    assert _identity(remote_root) == _identity(local_root)


def test_the_local_feed_is_unchanged_by_the_relay_render(env, relay):
    local = TestClient(create_app())
    relay.fetch(FEED)
    body = local.get('/rss/test_feed.xml').content
    assert BASE.encode() not in body and b'https://audifeed.example.test/media/ep.mp3' in body
    relay.fetch(FEED)
    assert local.get('/rss/test_feed.xml').content == body


def test_a_relayed_feed_is_not_served_from_the_local_render_cache(env, relay):
    local = TestClient(create_app())
    local.get('/rss/test_feed.xml')
    assert BASE.encode() in relay.fetch(FEED)[1]


def test_the_feed_key_is_enforced_per_feed_on_relayed_requests(env, relay):
    enable_auth(env)
    with database.connection(env) as conn:
        other = feeds.create(conn, get_settings(), title='Open Feed', auth_enabled=False)
        other_key = other.auth_key
    other_hash = slug_hash(SLUG_KEY, other.slug)
    assert relay.fetch(FEED)[0].status == 401
    assert relay.fetch(FEED, query='key=' + KEY2)[0].status == 401
    assert relay.fetch(FEED, query='key=' + other_key)[0].status == 401
    assert relay.fetch(FEED, query='key=' + KEY)[0].status == 200
    assert relay.fetch(f'/rss/{other_hash}.xml')[0].status == 200
    assert relay.fetch('/media/ep.mp3')[0].status == 401
    assert relay.fetch('/media/ep.mp3', query='key=' + other_key)[0].status == 401
    assert relay.fetch('/media/ep.mp3', query='key=' + KEY, headers={'range': 'bytes=0-3'})[0].status == 206
    assert relay.fetch(f'/media/ep-{KEY}.jpg')[0].status == 200
    assert relay.fetch('/media/ep.jpg')[0].status == 401


def test_the_relay_app_treats_a_missing_session_as_not_an_admin(env):
    seed(env)
    enable_auth(env)
    client = TestClient(create_relay_app())
    assert client.get('/rss/test_feed.xml').status_code == 401
    assert client.get('/rss/test_feed.xml', params={'key': KEY}).status_code == 200
    assert client.get('/media/ep.mp3').status_code == 401


def test_the_relay_app_has_only_the_rss_and_media_routes(env):
    paths = set(create_relay_app().openapi()['paths'])
    assert all(p.startswith(('/rss/', '/media/')) for p in paths), paths
    client = TestClient(create_relay_app())
    for path in ('/', '/health', '/api/v1/auth/login', '/docs', '/openapi.json'):
        assert client.get(path).status_code == 404


def test_the_worker_side_modules_do_not_import_the_web_app():
    backend = str(Path(create_relay_app.__code__.co_filename).resolve().parents[2])
    code = ('import sys, app.culvert.relay_app, app.culvert.lifecycle, app.worker\n'
            'assert "app.main" not in sys.modules, "app.main imported"')
    env = {**os.environ, 'PYTHONPATH': backend}
    result = subprocess.run([sys.executable, '-c', code], env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr




def test_a_relayed_per_feed_default_cover_follows_that_feeds_key(env, relay):
    with database.connection(env) as conn:
        public = feeds.get_default(conn)
        protected = feeds.create(conn, get_settings(), title='Protected', auth_enabled=True)
        key = feeds.get(conn, protected.id).auth_key
    default_bytes = b'\xff\xd8\xff' + b'd' * 100

    response, body = relay.fetch(f'/media/default-{public.id}.jpg')
    assert (response.status, body) == (200, default_bytes)
    response, body = relay.fetch(f'/media/default-{protected.id}-{key}.jpg')
    assert (response.status, body) == (200, default_bytes)
    assert relay.fetch(f'/media/default-{protected.id}.jpg')[0].status == 401
    assert relay.fetch(f'/media/default-{protected.id}-{"e" * 64}.jpg')[0].status == 401
