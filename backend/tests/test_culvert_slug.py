"""Culvert slug hashes: known answer, feed lookup and collision refusal."""
import pytest
from app.culvert import slug as cs

KEY = '00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff'
SLUGS = ['example-podcast', 'another-show', 'third-feed']


def test_known_answer_vector():
    assert cs.slug_hash(KEY, 'example-podcast') == '2cea965037f17f75'


def test_hash_is_16_lowercase_hex_and_stable():
    first = cs.slug_hash(KEY, 'example-podcast')
    assert first == cs.slug_hash(KEY, 'example-podcast')
    assert len(first) == 16 and first == first.lower() and int(first, 16) >= 0


def test_hash_depends_on_key_and_slug():
    assert cs.slug_hash(KEY, 'a') != cs.slug_hash(KEY, 'b')
    assert cs.slug_hash(KEY, 'a') != cs.slug_hash('f' * 64, 'a')


@pytest.mark.parametrize('candidate', ['', 'abc', '0' * 15, '0' * 17, 'A' * 16, 'g' * 16, 'café' * 4, None, 5])
def test_malformed_candidate_never_reaches_the_cache(candidate, monkeypatch):
    monkeypatch.setattr(cs, '_by_hash', None)
    monkeypatch.setattr(cs, 'slug_hash', lambda *a: pytest.fail('hashed a malformed candidate'))
    assert cs.resolve_feed_slug(['example-podcast'], KEY, candidate) is None
    assert cs._by_hash is None


def test_unknown_hash_returns_none():
    assert cs.resolve_feed_slug(['example-podcast'], KEY, '0' * 16) is None


def test_feed_lookup_resolves_a_real_slug():
    assert cs.resolve_feed_slug(SLUGS, KEY, cs.slug_hash(KEY, 'example-podcast')) == 'example-podcast'
    assert cs.resolve_feed_slug(SLUGS, KEY, cs.slug_hash(KEY, 'not-a-feed')) is None


def test_feed_lookup_follows_added_removed_and_renamed_feeds():
    first = cs.slug_hash(KEY, 'example-podcast')
    second = cs.slug_hash(KEY, 'another-show')
    assert cs.resolve_feed_slug(['example-podcast'], KEY, second) is None
    assert cs.resolve_feed_slug(['example-podcast', 'another-show'], KEY, second) == 'another-show'
    assert cs.resolve_feed_slug(['another-show'], KEY, first) is None
    assert cs.resolve_feed_slug(['renamed-show'], KEY, second) is None
    assert cs.resolve_feed_slug(['renamed-show'], KEY, cs.slug_hash(KEY, 'renamed-show')) == 'renamed-show'


def test_feed_lookup_follows_a_rotated_slug_key():
    other = 'f' * 64
    slugs = ['example-podcast']
    old = cs.slug_hash(KEY, 'example-podcast')
    assert cs.resolve_feed_slug(slugs, KEY, old) == 'example-podcast'
    assert cs.resolve_feed_slug(slugs, other, old) is None
    assert cs.resolve_feed_slug(slugs, other, cs.slug_hash(other, 'example-podcast')) == 'example-podcast'


def test_feed_lookup_hashes_only_when_the_slug_set_changes(monkeypatch):
    calls = []
    real = cs.slug_hash
    monkeypatch.setattr(cs, 'slug_hash', lambda key, slug: calls.append(slug) or real(key, slug))
    slugs = ['cache-one', 'cache-two']
    target = real(KEY, 'cache-two')
    cs.resolve_feed_slug(slugs, KEY, target)
    built = len(calls)
    cs.resolve_feed_slug(slugs, KEY, target)
    assert built == 2 and len(calls) == built


def test_feed_lookup_refuses_a_collision(monkeypatch, caplog):
    monkeypatch.setattr(cs, 'slug_hash', lambda key, slug: 'abcdef0123456789')
    assert cs.resolve_feed_slug(['collide-a', 'collide-b'], KEY, 'abcdef0123456789') is None
    assert 'collision' in caplog.text
