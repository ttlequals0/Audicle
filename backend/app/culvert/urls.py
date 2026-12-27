"""Culvert remote addresses: the relay base and the hashed feed URL."""

from __future__ import annotations

from typing import NamedTuple
from urllib.parse import urlsplit

from app.culvert.slug import slug_hash

_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def valid_server_url(value: object) -> bool:
    """True for an https URL (http for loopback) with a host and no credentials, query, fragment or dot segments."""
    if not isinstance(value, str) or not value or any(c in value for c in "?# \t\r\n"):
        return False
    try:
        parts = urlsplit(value)
        if parts.port == 0:  # above 65535 raises ValueError below
            return False
        scheme_ok = parts.scheme == "https" or (
            parts.scheme == "http" and parts.hostname in _LOOPBACK_HOSTS
        )
        return (
            scheme_ok
            and bool(parts.hostname)
            and not parts.username
            and parts.password is None
            and not {".", ".."} & set(parts.path.split("/"))
        )
    except ValueError:
        return False


def valid_setting_url(value: object) -> bool:
    """The CULVERT_SERVER_URL setting: https with a host and no path beyond a trailing slash."""
    return (
        valid_server_url(value)
        and urlsplit(value).scheme == "https"
        and urlsplit(value).path in ("", "/")
    )


class RemoteAddress(NamedTuple):
    server_url: str
    route_token: str
    slug_key: str

    @property
    def base(self) -> str:
        return remote_base(self.server_url, self.route_token)


def remote_base(server_url: str, route_token: str) -> str:
    """The address that replaces the instance's local base for relayed requests."""
    return f"{server_url.rstrip('/')}/r/{route_token}"


def remote_feed_url(address: RemoteAddress, slug: str, key: str | None = None) -> str:
    url = f"{address.base}/rss/{slug_hash(address.slug_key, slug)}.xml"
    return f"{url}?key={key}" if key else url
