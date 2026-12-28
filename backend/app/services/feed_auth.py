"""Optional per-feed key auth for the public feed + media surface.

When a feed has auth on, every public URL of that feed requires the feed's own
key. RSS, mp3, vtt, and txt carry it as ``?key=``; cover art embeds it in the path token (``/media/<episode_id>-<key>.jpg``) because
podcast apps and CDNs reject image URLs that end in a query string. The key is
64 lowercase hex chars (``secrets.token_hex(32)``); hex has no hyphens, so the
cover token splits unambiguously on the last hyphen.

Auth state lives on the feeds row, read per request (no caching) so a rotation
applies with no restart. This module holds the pure helpers; the effective
per-feed state is ``feeds.effective_auth`` and the route guard is
``app.api.deps.require_feed_key``.
"""

from __future__ import annotations

import hmac
import re
import secrets

from app.config import Settings

# A stored key is always 64 lowercase hex chars. The serving side uses this to
# tell a cover token's optional key suffix from the episode id (hyphen-free hex)
# and to prefilter a supplied key before the constant-time compare.
KEY_RE = re.compile(r"[0-9a-f]{64}")
FEED_ID_RE = re.compile(r"[0-9a-f]{12}")
GENERATION_RE = re.compile(r"(?:[0-9a-f]{32}|[0-9]{1,20})")


def generate_key() -> str:
    """64 lowercase hex chars; the charset keeps the cover token unambiguous."""

    return secrets.token_hex(32)


def active_key(settings: Settings) -> str | None:
    """The enforced key, or ``None`` when auth is off or no key is stored.

    URL builders and the route guard both call this, so serving reverts to
    keyless the instant the toggle flips off -- the stored key is retained for
    re-enable, but no URL carries it and the guard stops requiring it.
    """

    if not settings.FEED_AUTH_ENABLED:
        return None
    return settings.FEED_AUTH_KEY or None


def split_cover_token(token: str | None) -> tuple[str | None, str | None]:
    """Split a cover-art path stem into ``(episode_id, key)``.

    The stem is ``<episode_id>-<key>`` or a keyless ``<episode_id>``. The key
    (when present) is the final hyphen-separated segment and fullmatches
    ``KEY_RE``; episode ids are hyphen-free hex, so the split is unambiguous.
    Returns ``(None, None)`` for an empty token and ``(episode_id, None)`` when
    there is no valid key suffix. The guard reads the key half, the media handler
    reads the id half -- two views of the one parse.
    """

    if not token:
        return None, None
    head, sep, tail = token.rpartition("-")
    if sep and KEY_RE.fullmatch(tail):
        return head, tail
    return token, None


def split_feed_art_stem(stem: str | None) -> tuple[str | None, str | None, str | None]:
    """Split an uploaded feed artwork stem into ``(feed_id, version, key)``.

    The stem is ``<feed_id>-<version>`` plus the optional ``-<key>`` token of a
    cover URL. Feed ids and versions are hyphen-free hex.
    """

    head, key = split_cover_token(stem)
    feed_id, sep, version = (head or "").rpartition("-")
    if not sep or not feed_id or not version:
        return None, None, key
    return feed_id, version, key


def split_cover_generation(token: str | None) -> tuple[str | None, str | None]:
    """Split an optional ``-v<generation>`` suffix from a cover-art stem."""

    if not token:
        return None, None
    head, sep, tail = token.rpartition("-v")
    if sep and head and GENERATION_RE.fullmatch(tail):
        return head, tail
    return token, None


def split_default_cover(stem: str | None) -> tuple[bool, str | None]:
    """Parse a built-in cover stem: ``(is_default_cover, feed_id)``.

    ``default`` is the shared cover (any feed's key opens it). ``default-<feed id>``
    is the same file scoped to one feed, so that feed's own auth state decides.
    Callers pass a stem with the key and generation already split off."""

    if stem == "default":
        return True, None
    head, sep, tail = (stem or "").partition("-")
    if head == "default" and sep and FEED_ID_RE.fullmatch(tail):
        return True, tail
    return False, None


def verify(supplied: str | None, expected: str | None) -> bool:
    """Constant-time key check.

    The ``KEY_RE`` prefilter is load-bearing: ``hmac.compare_digest`` raises
    ``TypeError`` on non-ASCII input, which would turn a garbage ``?key=`` into
    a 500 instead of the intended 401. Anything not 64-hex can never match a
    stored key anyway.
    """

    return bool(
        expected
        and supplied
        and KEY_RE.fullmatch(supplied)
        and hmac.compare_digest(supplied, expected)
    )
