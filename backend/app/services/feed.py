"""RSS feed generation.

feedgen renders the Atom + iTunes namespaces; the Podcasting 2.0 (``podcast:``)
namespace is layered on via string-level XML construction afterwards because
feedgen doesn't model it natively. That follows the MinusPod precedent.

Channel fields come from ``Settings`` (operator env vars); per-episode fields
come from the ``episodes`` table. ``podcast:guid`` is persisted via
``settings_store.get_or_init_podcast_guid`` so the identifier is stable across
restarts and feed-URL changes.
"""

from __future__ import annotations

import html
import logging
import re
from datetime import datetime
from xml.etree import ElementTree as ET

import defusedxml.ElementTree as DET
from feedgen.feed import FeedGenerator

from app.config import Settings
from app.core.timestamps import parse_iso
from app.services import slug
from app.services.episodes import Episode, audio_size

logger = logging.getLogger("app.services.feed")

# A GitHub *blob* URL (github.com/<o>/<r>/blob/<branch>/<path>) is the HTML web
# page, not the file -- an easy mistake when pasting a cover URL from the address
# bar. Rewrite it to the raw form so the artwork actually resolves to an image.
_GITHUB_BLOB_RE = re.compile(r"^https?://github\.com/([^/]+)/([^/]+)/blob/(.+)$", re.IGNORECASE)


def _raw_github_url(url: str) -> str:
    """Rewrite a GitHub blob page URL to its raw.githubusercontent.com form;
    return any other URL unchanged."""

    match = _GITHUB_BLOB_RE.match(url.strip())
    if not match:
        return url
    owner, repo, path = match.groups()
    path = path.split("?", 1)[0].split("#", 1)[0]  # raw URLs stay extension-clean
    return f"https://raw.githubusercontent.com/{owner}/{repo}/{path}"


_PODCAST_NS = "https://podcastindex.org/namespace/1.0"
_ITUNES_NS = "http://www.itunes.com/dtds/podcast-1.0.dtd"
_ATOM_NS = "http://www.w3.org/2005/Atom"

# Register the namespace prefixes ONCE at module load so the round-trip
# through ET.tostring re-emits ``podcast:`` / ``itunes:`` / ``atom:`` instead
# of stdlib ElementTree's auto-assigned ``ns0:`` / ``ns1:`` prefixes. Apple
# Podcasts and Cast Feed Validator reject the auto-prefixed forms.
ET.register_namespace("podcast", _PODCAST_NS)
ET.register_namespace("itunes", _ITUNES_NS)
ET.register_namespace("atom", _ATOM_NS)


def render(
    episodes: list[Episode],
    *,
    settings: Settings,
    podcast_guid: str,
    last_build: datetime,
    feed_guid_epoch: int = 0,
    feed_auth_key: str | None = None,
    season_names: dict[int, str] | None = None,
    self_slug: str | None = None,
    feed_id: str | None = None,
) -> bytes:
    """Render the full RSS document (channel + items + PC2 tags) as bytes.

    ``self_slug`` replaces the slug in the self link (a relayed request names the
    feed by its slug hash); the caller passes the relay address as ``BASE_URL``.

    ``last_build`` is the timestamp the operator wants to advertise as
    ``<lastBuildDate>``; the caller derives it from the newest episode's
    ``updated_at`` (and falls back to ``now``).

    ``feed_guid_epoch`` (when > 0) is appended to each episode ``<guid>`` so a
    force-recreate makes podcast apps re-download every episode. It only salts
    the RSS guid -- media/transcript URLs keep the bare episode id (real files).
    """

    fg = FeedGenerator()
    fg.load_extension("podcast")  # iTunes namespace shortcut

    # FEED_* are operator-set at runtime and may be empty on a fresh, unconfigured
    # install. Emit title (defaults to "Audicle") and description always; gate
    # author/owner/artwork on non-empty values so an empty feed still validates.
    # Compute title + author once so "which fields are present" lives in one spot.
    title = settings.FEED_TITLE or slug.DEFAULT_FEED_TITLE
    author = {
        key: value
        for key, value in (
            ("name", settings.FEED_AUTHOR),
            ("email", _clean_email(settings.FEED_EMAIL)),
        )
        if value
    }
    fg.title(title)
    fg.description(settings.FEED_DESCRIPTION.strip() or "Articles read aloud by Audicle.")
    # feedgen rejects an author without a name.
    if "name" in author:
        fg.author(author)
    fg.language(settings.FEED_LANGUAGE)
    # Order matters: feedgen's channel ``<link>`` is bound to the LAST link()
    # call. Call the atom ``rel="self"`` first so the channel ``<link>``
    # element ends up pointing at BASE_URL (the website) rather than at the
    # feed URL itself, which is the conventional rendering for podcast
    # players.
    # The self-link is the URL the client re-fetches, so it carries the key too.
    self_link = (
        _append_key(f"{settings.BASE_URL.rstrip('/')}/rss/{self_slug}.xml", feed_auth_key)
        if self_slug
        else self_feed_url(settings, feed_auth_key)
    )
    fg.link(href=self_link, rel="self")
    fg.link(href=settings.BASE_URL, rel="alternate")
    # Channel artwork precedence: operator FEED_ARTWORK_URL when set, then the
    # branded DEFAULT_ARTWORK_URL (raw-GitHub .jpg), then the server-local
    # /media/default.jpg seed as a final non-empty backstop. Both URL fields are
    # env-overridable and may be set to "", which would make feedgen reject an
    # empty cover ("Image file must be png or jpg"); the local seed guarantees a
    # non-empty .jpg so the feed always renders.
    # Only the server-local /media/default.jpg fallback is gated, so it is the
    # one that gets keyed (in the path -- it is an image URL). The operator/
    # branded URLs point off-origin at public images we don't serve or gate.
    artwork_url = _raw_github_url(settings.FEED_ARTWORK_URL) or fallback_cover_url(
        settings.DEFAULT_ARTWORK_URL, settings.BASE_URL, feed_id, feed_auth_key
    )
    # Artwork URLs stay extension-clean (no ?v=): Apple requires the cover URL to
    # end in .jpg/.png, and apps that validate this drop a query-string URL.
    fg.image(url=artwork_url, title=title, link=settings.BASE_URL)
    fg.podcast.itunes_image(artwork_url)
    fg.lastBuildDate(last_build)
    if settings.FEED_AUTHOR:
        fg.podcast.itunes_author(settings.FEED_AUTHOR)
    # itunes:owner is valid only with both a name and an email.
    if len(author) == 2:
        fg.podcast.itunes_owner(name=author["name"], email=author["email"])
    fg.podcast.itunes_category(settings.FEED_CATEGORY)
    fg.podcast.itunes_explicit("yes" if settings.FEED_EXPLICIT else "no")
    fg.podcast.itunes_summary(settings.FEED_DESCRIPTION)
    # Tell Apple Podcasts this is an episodic (not serial) feed so the UI
    # displays newest-first.
    fg.podcast.itunes_type("episodic")

    if episodes:
        # pubDate of the channel mirrors the newest episode per the build plan.
        newest_pub = _parse_iso(episodes[0].pub_date)
        if newest_pub is not None:
            fg.pubDate(newest_pub)

    for ep in episodes:
        item = fg.add_entry(order="append")
        representation_bust = ep.generation_token or _cache_bust(ep.updated_at)
        audio_bust = ep.audio_generation_token or representation_bust
        guid_bust = ep.guid_generation_token or audio_bust
        guid_value = f"{ep.id}-{feed_guid_epoch}" if feed_guid_epoch else ep.id
        # Append the version token so any audio regeneration gets a fresh GUID: an
        # in-place reprocess OR a delete-then-resubmit, which resets `revision` to 1
        # and would otherwise reuse the prior GUID. Podcast clients key "already
        # downloaded" on the GUID, so a stable GUID leaves them on the old enclosure.
        # The token moves only on finalize, so an unchanged episode keeps a stable
        # GUID across renders.
        if guid_bust is not None:
            guid_value = f"{guid_value}-v{guid_bust}"
        item.id(guid_value)
        item.guid(guid_value, permalink=False)
        if ep.title:
            item.title(ep.title)
        if ep.author:
            item.author({"name": ep.author})
        # An uploaded episode's original_url is a synthetic ``upload://`` id, not a
        # real link; only emit <link> for genuine URL sources.
        if ep.source_type != "upload":
            item.link(href=ep.original_url)
        item.description(_episode_description_html(ep))
        item.podcast.itunes_summary(_episode_summary(ep))
        item.pubDate(_parse_iso(ep.pub_date) or last_build)
        if ep.audio_path:
            audio_url = media_url(settings.BASE_URL, ep.id, "mp3", audio_bust, key=feed_auth_key)
            item.enclosure(
                url=audio_url,
                length=str(audio_size(ep) or 0),
                type="audio/mpeg",
            )
        if ep.duration_secs is not None:
            item.podcast.itunes_duration(_hms(ep.duration_secs))
        # Fall back to the same resolved channel artwork (operator URL or the
        # branded DEFAULT_ARTWORK_URL) rather than raw FEED_ARTWORK_URL: an unset
        # FEED_ARTWORK_URL is "", which feedgen rejects with "Image file must be
        # png or jpg", crashing the whole feed render with a 500. The URL is
        # extension-clean (no ?v=) so Apple/podcast apps accept the cover.
        item.podcast.itunes_image(
            media_url(settings.BASE_URL, ep.id, "jpg", representation_bust, key=feed_auth_key)
            if ep.artwork_path
            else artwork_url
        )
        item.podcast.itunes_explicit("yes" if settings.FEED_EXPLICIT else "no")
        if ep.season_number is not None:
            item.podcast.itunes_season(ep.season_number)
            item.podcast.itunes_episode(ep.episode_number)

    base_xml = fg.rss_str(pretty=False)
    return _inject_pc2_tags(
        base_xml,
        podcast_guid=podcast_guid,
        episodes=episodes,
        settings=settings,
        feed_auth_key=feed_auth_key,
        season_names=season_names,
    )


def _clean_email(value: str) -> str:
    """Trim whitespace and stray trailing separators from a configured email.

    Operators sometimes leave a trailing comma in ``FEED_EMAIL``; without this
    it renders straight into ``<itunes:email>`` and the ``podcast:locked``
    owner attribute (e.g. ``you@example.com,``).
    """

    return value.strip().strip(",;").strip()


def _source_label(ep: Episode) -> str:
    """Human label for the episode source: the uploaded filename for an upload
    episode (whose ``original_url`` is a synthetic ``upload://`` id), else the URL."""

    if ep.source_type == "upload":
        return ep.source_filename or "uploaded document"
    return ep.original_url


def _episode_description_html(ep: Episode) -> str:
    """HTML body for the per-episode ``<description>``: title, author (when
    known), the show-notes summary (when present), and a link back to the
    source article (the filename, not a link, for uploads). feedgen escapes the
    string, so podcast clients receive renderable HTML."""

    label = _source_label(ep)
    parts = [f"<p>{html.escape(ep.title or label)}</p>"]
    if ep.author:
        parts.append(f"<p>By {html.escape(ep.author)}</p>")
    if ep.summary:
        parts.append(f"<p>{html.escape(ep.summary)}</p>")
    if ep.source_type == "upload":
        parts.append(f"<p>Source: {html.escape(label)} (uploaded)</p>")
    else:
        url = html.escape(ep.original_url, quote=True)
        parts.append(f'<p>Source: <a href="{url}">{html.escape(ep.original_url)}</a></p>')
    if ep.voice_label:
        parts.append(f"<p>Voice: {html.escape(ep.voice_label)}</p>")
    return "".join(parts)


def _episode_summary(ep: Episode) -> str:
    """Plain-text counterpart to the HTML description for ``itunes:summary``."""

    label = _source_label(ep)
    lines = [ep.title or label]
    if ep.author:
        lines.append(f"By {ep.author}")
    if ep.summary:
        lines.append(ep.summary)
    lines.append(
        f"Source: {label} (uploaded)"
        if ep.source_type == "upload"
        else f"Source: {ep.original_url}"
    )
    if ep.voice_label:
        lines.append(f"Voice: {ep.voice_label}")
    return "\n".join(lines)


def _inject_pc2_tags(
    xml_bytes: bytes,
    *,
    podcast_guid: str,
    episodes: list[Episode],
    settings: Settings,
    feed_auth_key: str | None = None,
    season_names: dict[int, str] | None = None,
) -> bytes:
    """Append the PC2 namespace + channel-level + per-item PC2 elements.

    feedgen doesn't natively understand the ``podcast:`` namespace, so we
    re-parse the rendered RSS, register the namespace on the ``<rss>`` root,
    add channel-level PC2 tags (``guid``, ``txt purpose="ai-content"``,
    ``locked``), and a per-item ``podcast:transcript`` element pointing at
    the VTT handler.
    """

    # ``defusedxml.ElementTree.fromstring`` blocks XXE / billion-laughs / DTD
    # retrieval; the stdlib parser would happily expand them. feedgen's own
    # output never contains attacker input (we control every channel/item
    # field), but defense-in-depth is cheap.
    root = DET.fromstring(xml_bytes)
    channel = root.find("channel")
    if channel is None:
        return xml_bytes  # unreachable but keeps the type-checker happy

    # PC2 channel-level tags must precede ``<item>`` elements per the
    # Podcast Index reference feeds; some validators warn otherwise. Build
    # the tags up front, then ``insert`` them before the first item.
    insert_at = _first_item_index(channel)

    pc2_medium = ET.Element(f"{{{_PODCAST_NS}}}medium")
    pc2_medium.text = "podcast"
    channel.insert(insert_at, pc2_medium)
    insert_at += 1

    pc2_guid = ET.Element(f"{{{_PODCAST_NS}}}guid")
    pc2_guid.text = podcast_guid
    channel.insert(insert_at, pc2_guid)
    insert_at += 1

    pc2_locked = ET.Element(f"{{{_PODCAST_NS}}}locked")
    pc2_locked.text = "yes"
    pc2_locked.set("owner", _clean_email(settings.FEED_EMAIL))
    channel.insert(insert_at, pc2_locked)
    insert_at += 1

    # ``podcast:txt`` is free-form text gated by the ``purpose`` attribute.
    # Carry a human-readable disclosure so PC2-aware clients (Fountain,
    # Podverse) can surface the AI-content flag without parsing a sentinel.
    pc2_txt = ET.Element(f"{{{_PODCAST_NS}}}txt")
    pc2_txt.text = "This podcast contains AI-generated narration via TTS."
    pc2_txt.set("purpose", "ai-content")
    channel.insert(insert_at, pc2_txt)

    # NOTE: artwork URLs (channel itunes:image, legacy <image><url>, per-item
    # itunes:image) are left EXTENSION-CLEAN -- no ?v= cache-buster. Apple's spec
    # requires the artwork URL to end in .jpg/.png, and podcast apps that
    # validate/normalize this drop an image whose URL ends in a query string
    # (observed: audio/VTT loaded but artwork stayed blank). The audio enclosure
    # keeps its ?v= (it isn't extension-validated and re-download on reprocess is
    # the real need). Reprocessing changes the artwork file in place; apps refresh
    # it on their own cache cycle rather than via a URL change.

    items = channel.findall("item")
    # ``strict=True`` makes the assertion ``items align with episodes`` a
    # hard contract: if a future feedgen change drops or reorders entries
    # the build fails loudly rather than silently shipping wrong-episode
    # transcripts.
    for item_el, ep in zip(items, episodes, strict=True):
        if ep.season_number is not None:
            name = (season_names or {}).get(ep.season_number)
            season_el = ET.SubElement(
                item_el, f"{{{_PODCAST_NS}}}season", attrib={"name": name} if name else {}
            )
            season_el.text = str(ep.season_number)
            episode_el = ET.SubElement(item_el, f"{{{_PODCAST_NS}}}episode")
            episode_el.text = str(ep.episode_number)
        if ep.chapters_json:
            chapters_url = media_url(
                settings.BASE_URL,
                ep.id,
                "chapters.json",
                ep.generation_token or _cache_bust(ep.updated_at),
                key=feed_auth_key,
            )
            ET.SubElement(
                item_el,
                f"{{{_PODCAST_NS}}}chapters",
                attrib={"url": chapters_url, "type": "application/json+chapters"},
            )
        if not ep.transcript_vtt:
            continue
        transcript_url = media_url(
            settings.BASE_URL,
            ep.id,
            "vtt",
            ep.generation_token or _cache_bust(ep.updated_at),
            key=feed_auth_key,
        )
        ET.SubElement(
            item_el,
            f"{{{_PODCAST_NS}}}transcript",
            attrib={
                "url": transcript_url,
                "type": "text/vtt",
                "language": settings.FEED_LANGUAGE,
                "rel": "captions",
            },
        )

    # ``xml_declaration=True`` matches feedgen's default rss_str() output so
    # the response body has the same prolog clients are used to.
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True)


def _first_item_index(channel: ET.Element) -> int:
    """Index of the first ``<item>`` child, or len(channel) if there are
    none -- where PC2 channel-level tags should be inserted."""

    for index, child in enumerate(channel):
        if child.tag == "item":
            return index
    return len(channel)


def media_url(
    base_url: str,
    episode_id: str,
    ext: str,
    version: int | None = None,
    key: str | None = None,
) -> str:
    base = base_url.rstrip("/")
    if ext == "jpg":
        # Cover art: the key rides the path token, never a query string (Apple
        # and CDNs reject query-string image URLs -- the same reason there is no
        # ?v= here). Both id and key are hyphen-free hex, so the serving side
        # splits the token on the last hyphen.
        stem = f"{episode_id}-v{version}" if version is not None else episode_id
        stem = f"{stem}-{key}" if key else stem
        return f"{base}/media/{stem}.jpg"
    url = f"{base}/media/{episode_id}.{ext}"
    url = _append_version(url, version) or url
    return _append_key(url, key)


def fallback_cover_url(
    default_artwork_url: str, base_url: str, feed_id: str | None, key: str | None = None
) -> str:
    """The cover podcast apps get when nothing else applies: DEFAULT_ARTWORK_URL, else the built-in one."""

    return _raw_github_url(default_artwork_url) or default_cover_url(base_url, feed_id, key)


def default_cover_url(base_url: str, feed_id: str | None, key: str | None = None) -> str:
    """The built-in cover as ``feed_id`` links it. The id scopes the URL to that feed's
    auth state, so a public feed's cover stays public while another feed is protected."""

    return media_url(base_url, f"default-{feed_id}" if feed_id else "default", "jpg", key=key)


def _append_param(url: str, name: str, value: object) -> str:
    """Append ``name=value`` as a query parameter, choosing ``?`` or ``&``."""

    sep = "&" if "?" in url else "?"
    return f"{url}{sep}{name}={value}"


def _append_key(url: str, key: str | None) -> str:
    return _append_param(url, "key", key) if key else url


def feed_url_with_key(base_url: str, title: str | None, feed_auth_key: str | None) -> str:
    """The feed subscribe URL for ``title``, with the auth key appended when set.
    The single place the keyed-URL format lives -- reused by the RSS self-link,
    the /feed-auth status endpoint, and the settings response (so the Feed page's
    copy button matches)."""

    return _append_key(slug.feed_url(base_url, title), feed_auth_key)


def self_feed_url(settings: Settings, feed_auth_key: str | None) -> str:
    """The feed's own subscribe URL (RSS ``rel=self``), keyed when auth is on."""

    return feed_url_with_key(settings.BASE_URL, settings.FEED_TITLE, feed_auth_key)


def _cache_bust(updated_at: str | None) -> int | None:
    """An epoch derived from ``updated_at`` to append as ``?v=`` so podcast apps
    re-fetch media after a reprocess (the path -- and thus the guid -- is stable,
    but the URL changes, defeating the app's URL-keyed media cache)."""

    dt = _parse_iso(updated_at) if updated_at else None
    return int(dt.timestamp()) if dt else None


def _append_version(url: str | None, version: int | None) -> str | None:
    if not url or version is None:
        return url
    return _append_param(url, "v", version)


def _hms(seconds: int) -> str:
    """Render integer seconds as ``HH:MM:SS`` per itunes:duration spec."""

    secs = max(0, seconds)
    hours, remainder = divmod(secs, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _parse_iso(value: str) -> datetime | None:
    """Parse via the canonical helper; emit a WARN on parse failure since
    that means an episode row carries a malformed timestamp."""

    parsed = parse_iso(value)
    if parsed is None and value:
        logger.warning(
            "Could not parse episode timestamp",
            extra={"event": "feed_timestamp_parse_failed", "value": value},
        )
    return parsed
