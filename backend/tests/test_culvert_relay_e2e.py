"""The real client, dispatcher and relay app against the fake relay: a listener fetches a feed and a ranged mp3."""
import defusedxml.ElementTree as DET
from app.config import get_settings
from app.culvert.lifecycle import CulvertService
from app.culvert.slug import slug_hash
from app.culvert.status import CulvertStatus, State

from tests.helper_fake_culvert import SLUG_KEY, TOKEN, FakeRelay, Waiter, wait_for
from tests.test_culvert_client import frames_until_end
from tests.test_culvert_dispatch import KEY, MP3, enable_auth, seed
from tests.test_culvert_lifecycle import db, pointing_at, set_runtime  # noqa: F401

SERVER = 'https://culvert.minuspod.app'


def listener_req(stream_id, path, query='', headers=None, method='GET'):
    return {'type': 'req', 'id': stream_id, 'method': method, 'path': path, 'query': query,
            'headers': headers or {}, 'clientIp': '203.0.113.7'}


def test_a_listener_fetches_a_feed_and_a_ranged_mp3_through_the_relay(env, db):  # noqa: F811
    seed(env)
    enable_auth(env)
    set_runtime(env, 'CULVERT_ENABLED', True)
    waiter = Waiter(instant_calls=0)
    with FakeRelay() as relay:
        service = CulvertService(get_settings(), db, status=CulvertStatus(), client_factory=pointing_at(relay, waiter))
        try:
            service.reconcile()
            conn = relay.wait_conn(0)
            conn.send_ready()
            wait_for(lambda: service._status.snapshot().state is State.CONNECTED, what='connected')
            feed_path = f'/rss/{slug_hash(SLUG_KEY, "test_feed")}.xml'
            conn.send(listener_req(1, feed_path, f'key={KEY}', {'accept-encoding': 'identity'}))
            conn.send(listener_req(3, '/media/ep.mp3', f'key={KEY}', {'range': 'bytes=100-109'}))
            conn.send(listener_req(5, '/media/ep.mp3', ''))
            conn.send(listener_req(7, '/api/v1/settings', f'key={KEY}'))
            frames = frames_until_end(conn, [1, 3, 5, 7])
            feed = frames[1]
            assert feed['res']['status'] == 200 and feed['end']
            xml = b''.join(feed['chunks'])
            base = f'{SERVER}/r/{TOKEN}'
            assert f'{base}/rss/{slug_hash(SLUG_KEY, "test_feed")}.xml?key={KEY}'.encode() in xml
            assert b'audifeed.example.test/media' not in xml
            assert DET.fromstring(xml).find('channel/item/enclosure').get('url').startswith(f'{base}/media/ep.mp3')
            ranged = frames[3]
            assert ranged['res']['status'] == 206 and ranged['end']
            assert ranged['res']['headers']['content-range'] == f'bytes 100-109/{len(MP3)}'
            assert b''.join(ranged['chunks']) == MP3[100:110]
            assert frames[5]['res']['status'] == 401 and frames[7]['res']['status'] == 404
        finally:
            waiter.release()
            service.stop()
