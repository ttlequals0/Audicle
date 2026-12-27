"""Operator config for source-extraction paywall fallbacks.

Stored as one JSON blob in the ``settings`` table (key ``source_fallbacks``):
``{default_proxy, min_chars, rules: [{host, proxy, custom_template, cookies}]}``, each non-empty
``cookies`` held as an ``enc:v1:`` envelope (see ``secrets_crypto``). A rule's
``proxy`` may be "" -- meaning "use the global default" -- so the operator's default
proxy can change without re-pinning every row. Built-in rules live in
``source_fallbacks.BUILTIN``; operator rules layer on top at extraction time via
``source_fallbacks.build_registry``.
"""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from app.config import Settings
from app.core import database
from app.services import secrets_crypto, settings_store
from app.services.source_fallbacks import PROXY_KEYS, SourceFallback, build_registry

_KEY = secrets_crypto.SOURCE_FALLBACKS_KEY
CRYPTO_MESSAGE = (
    "Secret encryption must be set up before cookie jars can be saved. "
    "Set AUDICLE_MASTER_PASSPHRASE and restart."
)
_DEFAULT_PROXY = "googlebot"
_DEFAULT_MIN_CHARS = 3000
# A bare host after lowercasing: letters/digits/dots/hyphens only (no scheme, path,
# port, or whitespace). Guards against an operator pasting a full article URL.
_HOST_RE = re.compile(r"^[a-z0-9.-]+$")
# A real session cookie header is a few KB at most; cap well above that so a
# pasted blob can't bloat the settings row, but don't reject a legitimate session.
_MAX_COOKIE_CHARS = 16384


def validate_host(raw: object) -> str:
    """Lowercase and check a bare host; raises ValueError otherwise."""

    host = str(raw or "").strip().lower()
    if not host:
        raise ValueError("each rule needs a non-empty host")
    if not _HOST_RE.match(host):
        raise ValueError("host must be a bare domain, e.g. example.com (no scheme, path, or port)")
    return host


def _defaults() -> dict[str, Any]:
    return {"default_proxy": _DEFAULT_PROXY, "min_chars": _DEFAULT_MIN_CHARS, "rules": []}


def _normalize_rule(raw: dict[str, Any]) -> dict[str, str]:
    return {
        "host": str(raw.get("host", "")).strip().lower(),
        # "" -> use the global default (resolved by build_registry).
        "proxy": str(raw.get("proxy") or "").strip(),
        "custom_template": str(raw.get("custom_template", "")).strip(),
        # Operator session cookies for the host, forwarded only to the browser engines
        # (flaresolverr, render). A secret -- masked by the API; the store keeps it verbatim.
        "cookies": str(raw.get("cookies", "")).strip(),
    }


def _validate_custom_template(template: str) -> None:
    """Reject a custom proxy template that won't render at extraction time.

    Dry-runs ``.format(url=...)`` so a template with a stray brace or any placeholder
    other than ``{url}`` (e.g. ``.../{url}?k={key}``) fails at save time with a 400
    instead of raising KeyError/ValueError out of ``extract()`` while narrating.
    """

    if not template.startswith(("http://", "https://")):
        raise ValueError("a custom proxy needs an http(s) template containing {url}")
    try:
        rendered = template.format(url="https://example.test/probe")
    except (KeyError, IndexError, ValueError) as exc:
        raise ValueError("custom template must contain only the {url} placeholder") from exc
    if rendered == template:  # {url} absent, so nothing was substituted
        raise ValueError("a custom proxy needs an http(s) template containing {url}")


def _validate(config: dict[str, Any]) -> dict[str, Any]:
    default_proxy = config.get("default_proxy") or _DEFAULT_PROXY
    if default_proxy not in PROXY_KEYS:
        raise ValueError(f"default_proxy must be one of {list(PROXY_KEYS)}")
    if default_proxy == "custom":
        # There is no global template field, so a custom default can never render.
        raise ValueError("default_proxy cannot be 'custom'; set custom per-site instead")
    if default_proxy == "flaresolverr":
        # FlareSolverr runs a real browser; as a global default it would route every
        # below-floor scrape through an expensive solve, defeating the challenge gate.
        # It is a per-host remedy for hosts that hard-block the scraper IP.
        raise ValueError("default_proxy cannot be 'flaresolverr'; set it per-site instead")
    if default_proxy == "render":
        # Same reasoning: the render sidecar drives a headful browser per page. As a global
        # default it would render every article. It is a per-host strategy for click-gated sites.
        raise ValueError("default_proxy cannot be 'render'; set it per-site instead")
    raw_min = config.get("min_chars", _DEFAULT_MIN_CHARS)
    if isinstance(raw_min, bool):  # bool is an int subclass; True would coerce to 1
        raise ValueError("min_chars must be an integer")
    try:
        min_chars = int(raw_min)
    except (TypeError, ValueError) as exc:
        raise ValueError("min_chars must be an integer") from exc
    if min_chars < 1:
        raise ValueError("min_chars must be >= 1")

    rules_in = config.get("rules") or []
    if not isinstance(rules_in, list):
        raise ValueError("rules must be a list")
    rules: list[dict[str, str]] = []
    for raw in rules_in:
        if not isinstance(raw, dict):
            raise ValueError("each rule must be an object")
        rule = _normalize_rule(raw)
        rule["host"] = validate_host(rule["host"])
        if rule["proxy"] and rule["proxy"] not in PROXY_KEYS:
            raise ValueError(f"rule proxy must be one of {list(PROXY_KEYS)} (or empty for default)")
        if rule["proxy"] == "custom":
            _validate_custom_template(rule["custom_template"])
        if len(rule["cookies"]) > _MAX_COOKIE_CHARS:
            raise ValueError(f"cookies for {rule['host']} exceed {_MAX_COOKIE_CHARS} chars")
        rules.append(rule)
    return {"default_proxy": default_proxy, "min_chars": min_chars, "rules": rules}


def _rules(config: object) -> list[dict[str, Any]]:
    rules = config.get("rules") if isinstance(config, dict) else None
    return [rule for rule in rules if isinstance(rule, dict)] if isinstance(rules, list) else []


def _load(conn: sqlite3.Connection) -> tuple[dict[str, Any], list[bool]]:
    """The config with readable jars decrypted, and per rule whether its stored jar cannot be opened."""
    raw = settings_store.get(conn, _KEY)
    if not raw:
        return _defaults(), []
    try:
        config = json.loads(raw)
        unreadable = []
        for rule in _rules(config):
            sealed = rule.get("cookies")
            decoded = secrets_crypto.decode_secret(conn, sealed, _KEY) if isinstance(sealed, str) else None
            if isinstance(sealed, str):
                # An unreadable jar reads as no cookies, with one warning and never the value.
                rule["cookies"] = decoded or ""
            unreadable.append(bool(sealed) and decoded is None)
        return _validate(config), unreadable
    except (ValueError, TypeError, json.JSONDecodeError):
        # A corrupt stored blob must never break extraction.
        return _defaults(), []


def load(conn: sqlite3.Connection) -> dict[str, Any]:
    return _load(conn)[0]


def load_view(conn: sqlite3.Connection) -> dict[str, Any]:
    """``load`` plus a ``cookies_unreadable`` flag on each rule whose stored jar cannot be opened."""
    config, unreadable = _load(conn)
    rules = [{**rule, "cookies_unreadable": flag} for rule, flag in zip(config["rules"], unreadable, strict=True)]
    return {**config, "rules": rules}


def load_registry(settings: Settings) -> tuple[SourceFallback, ...]:
    """Open the DB, load the operator config, and build the effective fallback registry
    (operator rules over built-ins, plus the global-default catch-all when a default
    proxy is set). Shared by the pipeline and the /source-fallbacks/test endpoint so the
    two can't drift; ``global_floor`` is the hard ``MIN_EXTRACTION_CHARS`` trigger."""

    with database.connection(settings.DATA_DIR) as conn:
        cfg = load(conn)
    return build_registry(
        cfg["rules"], cfg["default_proxy"], cfg["min_chars"], settings.MIN_EXTRACTION_CHARS
    )


def _seal_cookies(conn: sqlite3.Connection, validated: dict[str, Any]) -> dict[str, Any]:
    """The config ready to store: a mask sentinel keeps that rule's stored jar as it is, a new jar is encrypted."""
    stored: dict[str, list[str]] = {}
    for rule in _rules(_stored_config(conn)):
        stored.setdefault(str(rule.get("host", "")).strip().lower(), []).append(str(rule.get("cookies") or ""))
    seen: dict[str, int] = {}
    rules = []
    for rule in validated["rules"]:
        host = rule["host"]
        # Match by position among the rules with the same host, so duplicate hosts never swap jars.
        slot = seen[host] = seen.get(host, -1) + 1
        if rule["cookies"] == secrets_crypto.MASK_SENTINEL:
            jars = stored.get(host, [])
            rule = {**rule, "cookies": jars[slot] if slot < len(jars) else ""}
        elif rule["cookies"]:
            if not secrets_crypto.is_available():
                raise secrets_crypto.SecretWriteRejected(CRYPTO_MESSAGE)
            rule = {**rule, "cookies": secrets_crypto.encrypt(conn, rule["cookies"])}
        rules.append(rule)
    return {**validated, "rules": rules}


def _stored_config(conn: sqlite3.Connection) -> object:
    try:
        return json.loads(settings_store.get(conn, _KEY) or "{}")
    except ValueError:
        return {}


def _keep_omitted_cookies(config: dict[str, Any]) -> dict[str, Any]:
    """A rule with no ``cookies`` field (or null) is unchanged, like the mask; only "" clears."""
    rules = config.get("rules")
    if not isinstance(rules, list):
        return config
    kept = [
        {**rule, "cookies": secrets_crypto.MASK_SENTINEL}
        if isinstance(rule, dict) and rule.get("cookies") is None
        else rule
        for rule in rules
    ]
    return {**config, "rules": kept}


def save(conn: sqlite3.Connection, config: dict[str, Any]) -> dict[str, Any]:
    validated = _validate(_keep_omitted_cookies(config))
    settings_store.set_(conn, _KEY, json.dumps(_seal_cookies(conn, validated)))
    return validated
