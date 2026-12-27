"""Culvert address helpers: the relay base, the hashed feed URL and the server URL rules."""
import pytest
from app.culvert import urls as cu
from app.culvert.slug import slug_hash

SERVER = 'https://culvert.example.com'
TOKEN = 'ab' * 32
SLUG_KEY = 'cd' * 32
KEY = 'e' * 64
ADDRESS = cu.RemoteAddress(SERVER, TOKEN, SLUG_KEY)


def test_remote_base_replaces_the_local_base():
    assert cu.remote_base(SERVER + '/', TOKEN) == f'{SERVER}/r/{TOKEN}'
    assert ADDRESS.base == f'{SERVER}/r/{TOKEN}'


def test_remote_feed_url_hashes_the_slug():
    hashed = slug_hash(SLUG_KEY, 'example-podcast')
    assert cu.remote_feed_url(ADDRESS, 'example-podcast', KEY) == f'{ADDRESS.base}/rss/{hashed}.xml?key={KEY}'
    assert cu.remote_feed_url(ADDRESS, 'example-podcast') == f'{ADDRESS.base}/rss/{hashed}.xml'
    assert 'example-podcast' not in cu.remote_feed_url(ADDRESS, 'example-podcast', KEY)


@pytest.mark.parametrize('url', [
    'https://culvert.minuspod.app', 'https://relay.example.com', 'https://relay.example.com:8443/base',
    'http://localhost:8787', 'http://127.0.0.1:8787', 'http://[::1]:8787',
])
def test_server_url_accepts_https_and_loopback_http(url):
    assert cu.valid_server_url(url)


@pytest.mark.parametrize('url', [
    'http://relay.example.com', 'http://192.0.2.1', 'ftp://relay.example.com', 'relay.example.com', 'https://',
    'https://relay.example.com/?x=1', 'https://user:pw@relay.example.com', 'https://relay.example.com/a/../b',
    'https://relay.example.com:0', 'javascript:alert(1)', '', None, 5,
])
def test_server_url_rejects_other_values(url):
    assert not cu.valid_server_url(url)


@pytest.mark.parametrize('url, expected', [
    ('https://culvert.minuspod.app', True), ('https://relay.example.com/', True),
    ('https://relay.example.com:8443', True), ('https://relay.example.com/base', False),
    ('http://localhost:8787', False), ('http://relay.example.com', False), ('', False), (None, False),
])
def test_setting_url_is_https_with_no_path(url, expected):
    assert cu.valid_setting_url(url) is expected
