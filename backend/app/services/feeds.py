"""Multiple feeds: storage, inheritance and the per-feed ``Settings`` view.

The default feed owns every field. Any other feed stores NULL for a field it
inherits and a value for one it overrides. ``as_settings`` folds a feed's
effective values into a ``Settings`` copy, so rendering, fingerprints and the
feed-key guard read ``FEED_*``/``RETENTION_DAYS`` exactly as they did when the
install had one feed.

Functions here do not commit: callers own the transaction (the connection is in
autocommit mode, so a lone statement is atomic).
"""

from __future__ import annotations

import secrets
import sqlite3
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from app.config import RUNTIME_SETTING_BOUNDS, Settings, get_settings
from app.core import database
from app.core.paths import feed_artwork_path
from app.services import (
    auth,
    books,
    feed,
    feed_auth,
    feed_revision,
    jobs,
    retention,
    settings_store,
    slug,
    source_fallbacks_store,
)
from app.services.atomic_write import write_bytes_atomic
from app.services.jobs import UnknownFeedError as UnknownFeedError

# Settings key -> feeds column, for every feed-backed field except the auth key.
SETTING_FIELDS: dict[str, str] = {
    "FEED_TITLE": "title",
    "FEED_DESCRIPTION": "description",
    "FEED_AUTHOR": "author",
    "FEED_EMAIL": "email",
    "FEED_LANGUAGE": "language",
    "FEED_CATEGORY": "category",
    "FEED_EXPLICIT": "explicit",
    "FEED_ARTWORK_URL": "artwork_url",
    "FEED_AUTH_ENABLED": "auth_enabled",
    "RETENTION_DAYS": "retention_days",
}
AUTH_KEY_SETTING = "FEED_AUTH_KEY"
_FIELD_SETTINGS = {column: key for key, column in SETTING_FIELDS.items()}

INHERITABLE = (
    "description",
    "author",
    "email",
    "language",
    "category",
    "artwork_url",
    "explicit",
    "auth_enabled",
    "retention_days",
)
_BOOL_FIELDS = frozenset({"explicit", "auth_enabled"})
_TEXT_FIELDS = frozenset({"description", "author", "email", "language", "category", "artwork_url"})

_COLUMNS = (
    "id, is_default, title, slug, description, author, email, language, category, "
    "artwork_url, artwork_version, explicit, auth_enabled, auth_key, retention_days, "
    "podcast_guid, guid_epoch, created_at"
)
_IN_FLIGHT = ("staging", "queued", "processing")


class SlugConflictError(Exception):
    def __init__(self, feed_slug: str) -> None:
        super().__init__(f"another feed already uses the slug {feed_slug!r}")
        self.slug = feed_slug


class InvalidFeedValueError(ValueError):
    """A feed field value outside what the column accepts."""


class DefaultFeedError(Exception):
    """The default feed cannot be deleted."""


class FeedBusyError(Exception):
    """A feed with queued or processing jobs cannot be deleted."""


class CulvertAuthRequiredError(Exception):
    """Authenticated feeds cannot be turned off while Culvert is enabled."""

    def __init__(self) -> None:
        super().__init__(
            "authenticated feeds cannot be turned off while Culvert is enabled; "
            "turn Culvert off first"
        )


@dataclass(frozen=True)
class Feed:
    """One feeds row, raw: ``None`` in an inheritable field means "inherit"."""

    id: str
    is_default: bool
    title: str
    slug: str
    description: str | None
    author: str | None
    email: str | None
    language: str | None
    category: str | None
    artwork_url: str | None
    artwork_version: str | None  # NULL: no uploaded file; never inherited
    explicit: bool | None
    auth_enabled: bool | None
    auth_key: str
    retention_days: int | None
    podcast_guid: str
    guid_epoch: int
    created_at: str


def new_feed_id() -> str:
    return secrets.token_hex(6)


def _optional_bool(value: object) -> bool | None:
    return None if value is None else bool(value)


def _row_to_feed(row: sqlite3.Row) -> Feed:
    return Feed(
        id=row["id"],
        is_default=bool(row["is_default"]),
        title=row["title"],
        slug=row["slug"],
        description=row["description"],
        author=row["author"],
        email=row["email"],
        language=row["language"],
        category=row["category"],
        artwork_url=row["artwork_url"],
        artwork_version=row["artwork_version"],
        explicit=_optional_bool(row["explicit"]),
        auth_enabled=_optional_bool(row["auth_enabled"]),
        auth_key=row["auth_key"],
        retention_days=row["retention_days"],
        podcast_guid=row["podcast_guid"],
        guid_epoch=int(row["guid_epoch"]),
        created_at=row["created_at"],
    )


def get_default(conn: sqlite3.Connection) -> Feed:
    row = conn.execute(f"SELECT {_COLUMNS} FROM feeds WHERE is_default = 1").fetchone()
    if row is None:
        raise RuntimeError("no default feed; migration 034_feeds has not run")
    return _row_to_feed(row)


def get(conn: sqlite3.Connection, feed_id: str) -> Feed | None:
    row = conn.execute(f"SELECT {_COLUMNS} FROM feeds WHERE id = ?", (feed_id,)).fetchone()
    return None if row is None else _row_to_feed(row)


def get_by_slug(conn: sqlite3.Connection, feed_slug: str) -> Feed | None:
    row = conn.execute(f"SELECT {_COLUMNS} FROM feeds WHERE slug = ?", (feed_slug,)).fetchone()
    return None if row is None else _row_to_feed(row)


def get_by_ref(conn: sqlite3.Connection, ref: str) -> Feed | None:
    return get(conn, ref) or get_by_slug(conn, ref)


def of_episode(conn: sqlite3.Connection, episode_id: str) -> Feed | None:
    """The feed an episode belongs to; ``None`` for an unknown episode or a dangling ``feed_id``."""

    row = conn.execute(
        f"SELECT {_COLUMNS} FROM feeds WHERE id = (SELECT feed_id FROM episodes WHERE id = ?)",
        (episode_id,),
    ).fetchone()
    return None if row is None else _row_to_feed(row)


def list_feeds(conn: sqlite3.Connection) -> list[Feed]:
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM feeds ORDER BY is_default DESC, title COLLATE NOCASE, id"
    ).fetchall()
    return [_row_to_feed(row) for row in rows]


def culvert_enabled(conn: sqlite3.Connection) -> bool:
    """CULVERT_ENABLED: the stored runtime override, else the environment value."""

    row = conn.execute("SELECT value FROM runtime_settings WHERE key = 'CULVERT_ENABLED'").fetchone()
    if row is None:
        return get_settings().CULVERT_ENABLED
    return str(row["value"]).strip().lower() in {"true", "1", "yes"}


def ensure_auth_change_allowed(conn: sqlite3.Connection, value: object, *, is_default: bool) -> None:
    """Refuse an ``auth_enabled`` value that would leave a feed unauthenticated
    while Culvert is on. ``None`` means inherit: always fine for a non-default
    feed (the default stays on), and for the default feed only when the
    environment turns auth on. Every path that writes ``auth_enabled`` calls this."""

    if not culvert_enabled(conn):
        return
    if value is None:
        if not is_default or get_settings().FEED_AUTH_ENABLED:
            return
    elif value:
        return
    raise CulvertAuthRequiredError


def apply_culvert_auth_rule(conn: sqlite3.Connection) -> bool:
    """Make the feeds satisfy the Culvert auth rule: the default feed has auth on
    with a key, and no other feed overrides auth off. Does not commit. Returns
    whether anything changed (feed revisions are bumped when it did)."""

    default = get_default(conn)
    changed = False
    if default.auth_enabled is not True:
        conn.execute("UPDATE feeds SET auth_enabled = 1 WHERE id = ?", (default.id,))
        changed = True
    if not with_env_auth(default).auth_key:
        set_auth_key(conn, default.id, feed_auth.generate_key())
        changed = True
    cleared = conn.execute(
        "UPDATE feeds SET auth_enabled = NULL WHERE is_default = 0 AND auth_enabled = 0"
    )
    changed = changed or bool(cleared.rowcount)
    if changed:
        feed_revision.bump_all(conn)
    return changed


def with_env_auth(default: Feed) -> Feed:
    """The default feed with its unset auth fields taken from the environment.

    ``auth_enabled`` NULL and ``auth_key`` '' mean "no operator override", so
    ``FEED_AUTH_ENABLED``/``FEED_AUTH_KEY`` from the environment still apply.
    This is the one place that fallback is resolved.
    """

    env = get_settings()
    return replace(
        default,
        auth_enabled=env.FEED_AUTH_ENABLED if default.auth_enabled is None else default.auth_enabled,
        auth_key=default.auth_key or env.FEED_AUTH_KEY or "",
    )


def effective(feed: Feed, default: Feed) -> Feed:
    """``feed`` with every inherited (NULL) field filled from the default feed."""

    resolved_default = with_env_auth(default)
    if feed.is_default:
        return resolved_default
    return replace(
        feed,
        **{
            field: getattr(resolved_default, field)
            for field in INHERITABLE
            if getattr(feed, field) is None
        },
    )


def default_auth_enabled(conn: sqlite3.Connection) -> bool:
    """Whether the default feed requires a key, environment fallback included."""

    default = get_default(conn)
    return bool(effective(default, default).auth_enabled)


def effective_auth(feed: Feed, default: Feed) -> tuple[bool, str | None]:
    """Effective ``(enabled, key)`` of ``feed`` for the route guard.

    The key is the feed's own (the default feed's falls back to the environment);
    only the on/off toggle inherits from the default feed.
    """

    if feed.is_default:
        feed = with_env_auth(feed)
    enabled = feed.auth_enabled if feed.auth_enabled is not None else with_env_auth(default).auth_enabled
    return bool(enabled), feed.auth_key or None


def ui_key(feed: Feed, default: Feed, *, password_set: bool) -> str | None:
    """The key to put in ``feed``'s media URLs handed to the web app, or None.

    Only in open mode: a logged-in session passes the key check without one, so with a
    password set the URLs stay keyless and keys stay out of history and proxy logs."""

    if password_set:
        return None
    enabled, key = effective_auth(feed, default)
    return key if enabled else None


@dataclass(frozen=True)
class UiMedia:
    key: str | None
    cover_url: str


def ui_media_by_id(conn: sqlite3.Connection, default_artwork_url: str) -> dict[str, UiMedia]:
    """Each feed's UI key and the cover URL it shows, from one read of the feeds."""

    rows = list_feeds(conn)
    default = next(row for row in rows if row.is_default)
    password_set = auth.is_password_set(conn)
    media: dict[str, UiMedia] = {}
    for row in rows:
        key = ui_key(row, default, password_set=password_set)
        media[row.id] = UiMedia(
            key, ui_cover_url(row.id, resolve_artwork(row, default), key, default_artwork_url)
        )
    return media


def cache_control(feed: Feed, default: Feed, public_max_age: int) -> str:
    """``Cache-Control`` for a public response: private while the feed has auth on."""

    enabled, _ = effective_auth(feed, default)
    return "private, no-store" if enabled else f"public, max-age={public_max_age}"


@dataclass(frozen=True)
class Artwork:
    """Where a feed's cover comes from; ``resolve_artwork`` is the one place that decides.

    ``owner`` is the feed whose uploaded file is used (``source`` ends in ``upload``);
    ``url`` is the configured artwork URL when ``source`` ends in ``url``.
    """

    source: str
    owner: Feed | None = None
    url: str = ""


def resolve_artwork(feed: Feed, default: Feed) -> Artwork:
    """Own upload, own URL, default feed's upload, default feed's URL, then the built-in cover.

    An empty own URL (as opposed to NULL, which inherits) means "no URL here" and
    skips the default feed's layers.
    """

    if feed.artwork_version:
        return Artwork("upload", owner=feed)
    if feed.artwork_url is not None:
        return Artwork("url", url=feed.artwork_url) if feed.artwork_url else Artwork("builtin")
    if feed.is_default:
        return Artwork("builtin")
    if default.artwork_version:
        return Artwork("default_feed_upload", owner=default)
    if default.artwork_url:
        return Artwork("default_feed_url", url=default.artwork_url)
    return Artwork("builtin")


def artwork_path(feed_id: str, artwork: Artwork, key: str | None = None) -> str:
    """The path feed ``feed_id`` links its uploaded cover at; the key rides the path.

    The stem names the requesting feed and the version of the file served, and
    ``key`` is that same feed's own key, so no feed's output carries another's key.
    """

    owner = artwork.owner
    if owner is None:
        raise ValueError("artwork has no uploaded file")
    stem = f"{feed_id}-{owner.artwork_version}"
    return f"/media/feed-art/{f'{stem}-{key}' if key else stem}.jpg"


def ui_cover_url(feed_id: str, image: Artwork, key: str | None, default_artwork_url: str) -> str:
    """The cover link the web app loads for a feed's resolved ``image``, else the one podcast apps get."""

    if image.owner is not None:
        return artwork_path(feed_id, image, key)
    return image.url or feed.fallback_cover_url(default_artwork_url, "", feed_id, key)


def remove_artwork_file(settings: Settings, feed_id: str, version: str) -> None:
    feed_artwork_path(settings, feed_id, version).unlink(missing_ok=True)


def remove_artwork_files(settings: Settings, feed_id: str, *, keep: str | None = None) -> None:
    """Delete every image file of a feed except the one of version ``keep``."""

    directory = feed_artwork_path(settings, feed_id, "x").parent
    keep_name = None if keep is None else feed_artwork_path(settings, feed_id, keep).name
    for path in directory.glob(f"{feed_id}-*.jpg"):
        if path.name != keep_name:
            path.unlink(missing_ok=True)


def store_artwork(conn: sqlite3.Connection, settings: Settings, feed_id: str, jpeg: bytes) -> Feed:
    """Write the image under a fresh version, then point the row at it.

    The old file stays until the caller's commit succeeds, so a failed commit leaves
    the row and its file intact. Call inside the write transaction: files of a
    version the row does not name are orphans of an earlier crash and are swept here.
    """

    feed = _require(conn, feed_id)
    remove_artwork_files(settings, feed_id, keep=feed.artwork_version)
    version = secrets.token_hex(8)
    write_bytes_atomic(feed_artwork_path(settings, feed_id, version), jpeg, prefix=".artwork-")
    try:
        conn.execute("UPDATE feeds SET artwork_version = ? WHERE id = ?", (version, feed_id))
    except Exception:
        remove_artwork_file(settings, feed_id, version)
        raise
    return _require(conn, feed_id)


def clear_artwork(conn: sqlite3.Connection, feed_id: str) -> Feed:
    """Drop the row's image; the caller deletes the file after its commit succeeds."""

    conn.execute("UPDATE feeds SET artwork_version = NULL WHERE id = ?", (feed_id,))
    return _require(conn, feed_id)


def _require(conn: sqlite3.Connection, feed_id: str) -> Feed:
    feed = get(conn, feed_id)
    if feed is None:
        raise UnknownFeedError(feed_id)
    return feed


def as_settings(base: Settings, feed: Feed, default: Feed) -> Settings:
    """``base`` with the feed's effective values as ``FEED_*``/``RETENTION_DAYS``.

    ``FEED_AUTH_KEY`` is the feed's own key (the default feed's falls back to
    the environment) whether auth is on or off, which is what the fingerprint reads.
    """

    resolved = effective(feed, default)
    update: dict[str, Any] = {AUTH_KEY_SETTING: resolved.auth_key}
    for key, column in SETTING_FIELDS.items():
        value = getattr(resolved, column)
        if value is not None:
            update[key] = value
    artwork = resolve_artwork(feed, default)
    if artwork.owner is not None:
        update["FEED_ARTWORK_URL"] = base.BASE_URL.rstrip("/") + artwork_path(
            feed.id, artwork, resolved.auth_key if resolved.auth_enabled else None
        )
    return base.model_copy(update=update)


def _validate_slug_free(conn: sqlite3.Connection, feed_slug: str, feed_id: str | None) -> None:
    row = conn.execute("SELECT id FROM feeds WHERE slug = ?", (feed_slug,)).fetchone()
    if row is not None and row["id"] != feed_id:
        raise SlugConflictError(feed_slug)


def _clean_title(title: object) -> str:
    if not isinstance(title, str) or not title.strip():
        raise InvalidFeedValueError("title must not be empty")
    return title.strip()


def _clean_artwork_url(value: str) -> str:
    """Empty clears the URL; anything else must be an absolute http(s) URL with a host."""

    if not value:
        return value
    problem = InvalidFeedValueError("Artwork URL must be an absolute http or https URL with a host.")
    if any(ch.isspace() or ord(ch) < 32 or ch == "\x7f" for ch in value):
        raise problem
    try:
        parts = urlsplit(value)
        host = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise problem from exc
    if parts.scheme not in ("http", "https") or not host or port == 0 or parts.username is not None:
        raise problem
    return value


def _clean_field(field: str, value: object) -> object:
    if value is None:
        return None
    if field in _BOOL_FIELDS:
        return int(bool(value))
    if field in _TEXT_FIELDS:
        if not isinstance(value, str):
            raise InvalidFeedValueError(f"{field} must be a string")
        return _clean_artwork_url(value) if field == "artwork_url" else value
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidFeedValueError("retention_days must be an integer")
    bounds = RUNTIME_SETTING_BOUNDS.get("RETENTION_DAYS", {})
    low, high = bounds.get("ge", 0), bounds.get("le", 100_000)
    if not low <= value <= high:
        raise InvalidFeedValueError(f"retention_days must be between {int(low)} and {int(high)}")
    return value


def create(conn: sqlite3.Connection, settings: Settings, *, title: str, **fields: Any) -> Feed:
    unknown = set(fields) - set(INHERITABLE)
    if unknown:
        raise InvalidFeedValueError(f"unknown feed fields: {sorted(unknown)}")
    if "auth_enabled" in fields:
        ensure_auth_change_allowed(conn, fields["auth_enabled"], is_default=False)
    clean_title = _clean_title(title)
    feed_slug = slug.feed_slug(clean_title)
    _validate_slug_free(conn, feed_slug, None)
    feed_id = new_feed_id()
    values = {field: _clean_field(field, fields.get(field)) for field in INHERITABLE}
    columns = ["id", "is_default", "title", "slug", *INHERITABLE]
    row_values = [feed_id, 0, clean_title, feed_slug, *values.values()]
    now = datetime.now(UTC).isoformat(timespec="microseconds")
    columns += ["auth_key", "podcast_guid", "modified_at", "created_at"]
    row_values += [
        feed_auth.generate_key(),
        settings_store.derive_podcast_guid(settings.BASE_URL, f"feed:{feed_id}"),
        now,
        now,
    ]
    try:
        conn.execute(
            f"INSERT INTO feeds ({', '.join(columns)}) "
            f"VALUES ({', '.join('?' for _ in columns)})",
            row_values,
        )
    except sqlite3.IntegrityError as exc:
        raise SlugConflictError(feed_slug) from exc
    created = get(conn, feed_id)
    if created is None:
        raise RuntimeError(f"feed {feed_id} missing after insert")
    return created


def _env_default(field: str) -> object:
    """What a reset stores on the default feed, which has nothing to inherit from."""

    if field == "auth_enabled":
        return None  # stays NULL and is resolved against the environment on read
    value = getattr(get_settings(), _FIELD_SETTINGS[field])
    return (value or slug.DEFAULT_FEED_TITLE) if field == "title" else value


def update(conn: sqlite3.Connection, feed_id: str, changes: dict[str, Any]) -> Feed:
    """Apply ``changes``; ``None`` returns a field to inherit (on the default feed,
    to the environment default, since that feed has nothing to inherit from;
    ``auth_enabled`` stays NULL there and is resolved against the environment on read)."""

    feed = get(conn, feed_id)
    if feed is None:
        raise UnknownFeedError(feed_id)
    unknown = set(changes) - {"title", *INHERITABLE}
    if unknown:
        raise InvalidFeedValueError(f"unknown feed fields: {sorted(unknown)}")
    if "auth_enabled" in changes:
        ensure_auth_change_allowed(conn, changes["auth_enabled"], is_default=feed.is_default)
    assignments: dict[str, object] = {}
    for field, value in changes.items():
        if value is None and feed.is_default:
            value = _env_default(field)
        if field == "title":
            assignments["title"] = _clean_title(value)
            assignments["slug"] = slug.feed_slug(assignments["title"])
        else:
            assignments[field] = _clean_field(field, value)
    if "auth_enabled" in assignments:
        resolved = with_env_auth(feed) if feed.is_default else feed
        enabled = assignments["auth_enabled"]
        if enabled is None and feed.is_default:
            enabled = get_settings().FEED_AUTH_ENABLED
        if enabled and not resolved.auth_key:
            assignments["auth_key"] = feed_auth.generate_key()
    if "slug" in assignments:
        _validate_slug_free(conn, str(assignments["slug"]), feed_id)
    if assignments:
        try:
            conn.execute(
                f"UPDATE feeds SET {', '.join(f'{column} = ?' for column in assignments)} "
                "WHERE id = ?",
                [*assignments.values(), feed_id],
            )
        except sqlite3.IntegrityError as exc:
            raise SlugConflictError(str(assignments.get("slug"))) from exc
    updated = get(conn, feed_id)
    if updated is None:
        raise UnknownFeedError(feed_id)
    return updated


def set_auth_key(conn: sqlite3.Connection, feed_id: str, key: str) -> None:
    conn.execute("UPDATE feeds SET auth_key = ? WHERE id = ?", (key, feed_id))


def regenerate_key(conn: sqlite3.Connection, feed_id: str) -> str:
    key = feed_auth.generate_key()
    set_auth_key(conn, feed_id, key)
    return key


def rotate_guids(conn: sqlite3.Connection, feed: Feed, base_url: str) -> tuple[str, int]:
    """Bump the feed's GUID epoch and rotate its channel ``podcast:guid``.

    The default feed keeps the original single-feed formula so its identity
    history is unchanged; every other feed also salts with its id.
    """

    epoch = feed.guid_epoch + 1
    salt = str(epoch) if feed.is_default else f"feed:{feed.id}#{epoch}"
    guid = settings_store.derive_podcast_guid(base_url, salt)
    conn.execute(
        "UPDATE feeds SET podcast_guid = ?, guid_epoch = ? WHERE id = ?", (guid, epoch, feed.id)
    )
    return guid, epoch


def delete(conn: sqlite3.Connection, settings: Settings, feed_id: str) -> None:
    """Remove a feed with its episodes, media, artwork, books, jobs and host rules.

    Episode purging and book removal open their own write transactions, so the
    steps are sequential rather than one transaction; the feed row goes last,
    and a failure part way leaves a feed that can simply be deleted again.
    """

    feed = get(conn, feed_id)
    if feed is None:
        raise UnknownFeedError(feed_id)
    if feed.is_default:
        raise DefaultFeedError("the default feed cannot be deleted")

    def ensure_idle() -> None:
        placeholders = ",".join("?" for _ in _IN_FLIGHT)
        busy = conn.execute(
            f"SELECT 1 FROM jobs WHERE feed_id = ? AND status IN ({placeholders}) "
            "UNION ALL SELECT 1 FROM books b JOIN book_m4b m ON b.id = m.book_id "
            "WHERE b.feed_id = ? AND m.state = 'building' LIMIT 1",
            (feed_id, *_IN_FLIGHT, feed_id),
        ).fetchone()
        if busy is not None:
            raise FeedBusyError("Wait for jobs and audiobook builds to finish before deleting this feed.")

    ensure_idle()
    retention.purge_older_than(settings, 0, feed_id=feed_id)
    for row in conn.execute("SELECT id FROM books WHERE feed_id = ?", (feed_id,)).fetchall():
        with database.upload_staging_lock(settings.DATA_DIR, row["id"]):
            books.delete_book(conn, settings, row["id"], feed_id=feed_id)
    with database.write_transaction(conn):
        # A job, upload, or move may have arrived during the purge.
        ensure_idle()
        if conn.execute(
            "SELECT 1 FROM episodes WHERE feed_id = ? UNION ALL SELECT 1 FROM books WHERE feed_id = ? LIMIT 1",
            (feed_id, feed_id),
        ).fetchone():
            raise FeedBusyError("The feed changed during deletion. Review its contents and try again.")
        conn.execute(
            "DELETE FROM jobs WHERE feed_id = ? "
            "AND id NOT IN (SELECT job_id FROM episodes WHERE job_id IS NOT NULL)",
            (feed_id,),
        )
        conn.execute("DELETE FROM feed_host_rules WHERE feed_id = ?", (feed_id,))
        conn.execute("DELETE FROM feeds WHERE id = ?", (feed_id,))
    remove_artwork_files(settings, feed_id)


def host_rules(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """Every ``(host, feed_id)`` rule, sorted by host."""

    rows = conn.execute("SELECT host, feed_id FROM feed_host_rules ORDER BY host").fetchall()
    return [(row["host"], row["feed_id"]) for row in rows]


def replace_host_rules(conn: sqlite3.Connection, rules: list[tuple[str, str]]) -> None:
    """Replace every rule with ``rules``, a list of ``(host, feed id or slug)``.

    Atomic: an invalid host, a duplicate host or an unknown feed leaves the stored
    rules untouched. Rules never move existing episodes."""

    resolved: dict[str, str] = {}
    with database.write_transaction(conn):
        for raw_host, ref in rules:
            try:
                host = source_fallbacks_store.validate_host(raw_host)
            except ValueError as exc:
                raise InvalidFeedValueError(str(exc)) from exc
            if host in resolved:
                raise InvalidFeedValueError(f"duplicate host rule for {host}")
            feed = get_by_ref(conn, ref)
            if feed is None:
                raise UnknownFeedError(ref)
            resolved[host] = feed.id
        conn.execute("DELETE FROM feed_host_rules")
        conn.executemany(
            "INSERT INTO feed_host_rules (host, feed_id) VALUES (?, ?)", list(resolved.items())
        )


def match_host(conn: sqlite3.Connection, url: str) -> Feed | None:
    """The feed of the rule whose host equals the URL's host or is a parent
    domain of it; the longest such host wins. Non-http(s) sources never match."""

    parts = urlsplit(url)
    host = (parts.hostname or "").lower() if parts.scheme in ("http", "https") else ""
    if not host:
        return None
    best: tuple[str, str] | None = None
    for rule_host, feed_id in host_rules(conn):
        if (host == rule_host or host.endswith("." + rule_host)) and (
            best is None or len(rule_host) > len(best[0])
        ):
            best = (rule_host, feed_id)
    return None if best is None else get(conn, best[1])


def resolve_for_submit(conn: sqlite3.Connection, *, explicit_ref: str | None, url: str) -> Feed:
    """The feed a submission lands in: an explicit ref, else the feed the URL's
    episode (or in-flight job) already belongs to, else a host rule, else the
    default. A rule never moves an existing episode."""

    if explicit_ref:
        feed = get_by_ref(conn, explicit_ref)
        if feed is None:
            raise UnknownFeedError(explicit_ref)
        return feed
    existing = jobs.existing_feed_id(conn, jobs.compute_episode_id(url))
    if existing is not None and (feed := get(conn, existing)) is not None:
        return feed
    return match_host(conn, url) or get_default(conn)


def move_episode(conn: sqlite3.Connection, episode_id: str, feed_id: str) -> list[str]:
    """Move an episode, or the whole book when it is a chapter, to ``feed_id``.

    GUIDs are untouched. Every feed the rows leave and the target feed bump.
    Returns the ids of every episode that moved."""

    with database.write_transaction(conn):
        _require(conn, feed_id)
        if not jobs.episode_exists(conn, episode_id):
            raise LookupError(f"unknown episode {episode_id}")
        chapter = books.chapter_for_episode(conn, episode_id)
        if chapter is not None:
            book = chapter[0]
            ids = [
                row["episode_id"]
                for row in conn.execute(
                    "SELECT episode_id FROM book_chapters WHERE book_id = ?", (book.id,)
                )
            ]
            conn.execute("UPDATE books SET feed_id = ? WHERE id = ?", (feed_id, book.id))
            touched = {book.feed_id}
        else:
            ids = [episode_id]
            touched = set()
        placeholders = ",".join("?" for _ in ids)
        touched |= {
            row["feed_id"]
            for row in conn.execute(
                f"SELECT DISTINCT feed_id FROM episodes WHERE id IN ({placeholders})", ids
            )
        }
        conn.execute(f"UPDATE episodes SET feed_id = ? WHERE id IN ({placeholders})", [feed_id, *ids])
        # Every job row follows, so a requeue or a late finalize never lands in the old feed.
        conn.execute(f"UPDATE jobs SET feed_id = ? WHERE episode_id IN ({placeholders})", [feed_id, *ids])
        for touched_id in (touched | {feed_id}) - {None}:
            feed_revision.bump(conn, touched_id)
    return ids
