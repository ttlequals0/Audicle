"""Culvert slug hashes: the relay path carries HMAC(slug_key, slug), never the slug."""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
from collections.abc import Iterable
from functools import lru_cache

logger = logging.getLogger("app.culvert.slug")

SLUG_HASH_LENGTH = 16


@lru_cache(maxsize=4096)
def slug_hash(slug_key: str, slug: str) -> str:
    """First 16 hex characters of HMAC-SHA256 over the slug, keyed by the slug key."""
    digest = hmac.new(slug_key.encode("ascii"), slug.encode("utf-8"), hashlib.sha256).hexdigest()
    return digest[:SLUG_HASH_LENGTH]


def _only(matches: list[str]) -> str | None:
    if len(matches) > 1:
        logger.error("Culvert slug hash collision: %d feeds share a hash, refusing them", len(matches))
        return None
    return matches[0] if matches else None


_HASH_RE = re.compile(r"[0-9a-f]{16}")


# (slug key, slugs, {hash: slugs}) for the one key in use; rebuilt when the key or the slug set differs.
_by_hash: tuple[str, frozenset, dict[str, list[str]]] | None = None


def resolve_feed_slug(slugs: Iterable[str], slug_key: str, remote: str) -> str | None:
    """The one feed slug whose hash equals remote; hashes are rebuilt only when the slug set changes."""
    global _by_hash
    if not isinstance(remote, str) or not _HASH_RE.fullmatch(remote):
        return None
    current = frozenset(slugs)
    cached = _by_hash
    if cached is None or cached[0] != slug_key or cached[1] != current:
        table: dict[str, list[str]] = {}
        for slug in current:
            table.setdefault(slug_hash(slug_key, slug), []).append(slug)
        cached = _by_hash = (slug_key, current, table)
    # Plain lookup is fine: full-length candidate, and the values are keyed HMACs of our own slugs.
    return _only(list(cached[2].get(remote, ())))
