"""Operator config for source-extraction paywall fallbacks.

Stored as one JSON blob in the ``settings`` table (key ``source_fallbacks``):
``{default_proxy, min_chars, rules: [{id, host, proxy, custom_template, cookies}]}``, each non-empty
``cookies`` held as an ``enc:v1:`` envelope (see ``secrets_crypto``). A rule's stable ``id`` ties a stored jar to its rule. A rule's
``proxy`` may be "" -- meaning "use the global default" -- so the operator's default
proxy can change without re-pinning every row. Built-in rules live in
``source_fallbacks.BUILTIN``; operator rules layer on top at extraction time via
``source_fallbacks.build_registry``.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import re
import secrets
import sqlite3
from typing import Any

from app.config import Settings
from app.core import database
from app.core.masking import MASK_SENTINEL
from app.services import secrets_crypto, settings_store
from app.services.source_fallbacks import PROXY_KEYS, SourceFallback, build_registry

logger = logging.getLogger("app.source_fallbacks_store")

_KEY = secrets_crypto.SOURCE_FALLBACKS_KEY
_invalid_warned: set[str] = set()
_DEFAULT_PROXY = "googlebot"
_DEFAULT_MIN_CHARS = 3000
# A bare host after lowercasing: letters/digits/dots/hyphens only (no scheme, path,
# port, or whitespace). Guards against an operator pasting a full article URL.
_HOST_RE = re.compile(r"^[a-z0-9.-]+$")
# A real session cookie header is a few KB at most; cap well above that so a
# pasted blob can't bloat the settings row, but don't reject a legitimate session.
_MAX_COOKIE_CHARS = 16384
_ID_RE = re.compile(r"[0-9a-f]{1,32}")
_ID_BYTES = 4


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
    rule_id = str(raw.get("id") or "").strip()
    cookies = raw.get("cookies")
    return {
        "id": rule_id if _ID_RE.fullmatch(rule_id) else "",
        "host": str(raw.get("host", "")).strip().lower(),
        # "" -> use the global default (resolved by build_registry).
        "proxy": str(raw.get("proxy") or "").strip(),
        "custom_template": str(raw.get("custom_template", "")).strip(),
        # Absent, null and the mask all mean "keep the stored jar"; only "" clears it.
        "cookies": MASK_SENTINEL if cookies is None else str(cookies).strip(),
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


def _validate_globals(config: dict[str, Any]) -> tuple[str, int]:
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
    return default_proxy, min_chars


def _validate_rule(raw: object) -> dict[str, str]:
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
    return rule


def _validate(config: dict[str, Any]) -> dict[str, Any]:
    default_proxy, min_chars = _validate_globals(config)
    rules_in = config.get("rules") or []
    if not isinstance(rules_in, list):
        raise ValueError("rules must be a list")
    return {"default_proxy": default_proxy, "min_chars": min_chars, "rules": [_validate_rule(r) for r in rules_in]}


def _warn_key(raw: dict[str, Any], sealed: str) -> str:
    """One warning per jar, naming its host and never the value; the envelope's digest keeps the key stable when an id is assigned."""
    digest = hashlib.sha256(sealed.encode()).hexdigest()[:12]
    return f"{_KEY} rule for {str(raw.get('host', ''))[:80]} ({digest})"


def _warn_invalid(label: str, reason: str) -> None:
    key = f"{label}: {reason}"
    if key not in _invalid_warned:
        _invalid_warned.add(key)
        logger.warning("a stored site override is invalid and is skipped for extraction (%s): %s", label, reason)


def _read(conn: sqlite3.Connection) -> dict[str, Any]:
    """The config with readable jars decrypted. Each rule says whether a jar is stored and whether the loaded
    key cannot open it; a rule that fails validation carries ``invalid_reason`` instead of failing the config."""
    blob = secrets_crypto.load_blob(conn)
    if blob is None:
        return _defaults()
    try:
        default_proxy, min_chars = _validate_globals(blob)
        if not isinstance(blob.get("rules") or [], list):
            raise ValueError("rules must be a list")
    except ValueError:
        # A corrupt stored blob must never break extraction.
        return _defaults()
    rules = []
    for index, raw in enumerate(secrets_crypto.blob_rules(blob)):
        if not isinstance(raw, dict):
            _warn_invalid(f"rule {index + 1}", "not an object")
            continue
        sealed = raw.get("cookies")
        sealed = sealed if isinstance(sealed, str) else ""
        plain = secrets_crypto.decode_secret(conn, sealed, _warn_key(raw, sealed))
        try:
            rule: dict[str, Any] = _validate_rule({**raw, "cookies": plain or ""})
        except ValueError as exc:
            rule = {**_normalize_rule({**raw, "cookies": ""}), "invalid_reason": str(exc)}
            _warn_invalid(rule["host"] or f"rule {index + 1}", str(exc))
        rule["cookies_stored"] = bool(sealed)
        # With no key a jar is merely locked, not unreadable.
        rule["cookies_unreadable"] = bool(sealed) and plain is None and secrets_crypto.is_available()
        rules.append(rule)
    return {"default_proxy": default_proxy, "min_chars": min_chars, "rules": rules}


def _load(conn: sqlite3.Connection) -> dict[str, Any]:
    """What extraction uses: the valid rules only."""
    config = _read(conn)
    return {**config, "rules": [r for r in config["rules"] if not r.get("invalid_reason")]}


def load(conn: sqlite3.Connection) -> dict[str, Any]:
    return _load(conn)


def _fresh_id(used: set[str]) -> str:
    while (rule_id := secrets.token_hex(_ID_BYTES)) in used:
        pass
    used.add(rule_id)
    return rule_id


def _ensure_ids(conn: sqlite3.Connection) -> None:
    """Give stored rules without an id one and persist it in the same transaction, so no id is ever returned unstored."""
    def lacking(blob: dict | None) -> bool:
        return any(isinstance(r, dict) and not r.get("id") for r in secrets_crypto.blob_rules(blob))

    if not lacking(secrets_crypto.load_blob(conn)):
        return
    with database.write_transaction(conn):
        blob = secrets_crypto.load_blob(conn)
        if blob is None or not lacking(blob):
            return
        rules = [r for r in secrets_crypto.blob_rules(blob) if isinstance(r, dict)]
        used = {str(r["id"]) for r in rules if r.get("id")}
        for rule in rules:
            if not rule.get("id"):
                rule["id"] = _fresh_id(used)
        settings_store.set_without_commit(conn, _KEY, json.dumps(blob))


def load_view(conn: sqlite3.Connection) -> dict[str, Any]:
    """The config as the API returns it: ids stored, each jar masked and flagged unreadable only when a loaded key cannot open it,
    and an invalid stored rule kept in the list, flagged with its reason, so the editor can fix or remove it."""
    _ensure_ids(conn)
    config = _read(conn)
    rules = [
        {
            **{k: v for k, v in rule.items() if k not in ("cookies_stored", "invalid_reason")},
            "cookies": MASK_SENTINEL if rule["cookies_stored"] else "",
            "invalid": bool(rule.get("invalid_reason")),
            "invalid_reason": rule.get("invalid_reason", ""),
        }
        for rule in config["rules"]
    ]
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


def _stored_rules(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [rule for rule in secrets_crypto.blob_rules(secrets_crypto.load_blob(conn)) if isinstance(rule, dict)]


def _match_stored(rules: list[dict[str, str]], stored: list[dict[str, Any]]) -> list[dict[str, Any] | None]:
    """The stored rule each submitted rule continues: by id, else the only unclaimed rule with its host when its jar is unchanged."""
    by_id = {str(rule["id"]): index for index, rule in enumerate(stored) if rule.get("id")}
    claimed: set[int] = set()
    matched: list[int | None] = []
    for rule in rules:
        index = by_id.get(rule["id"]) if rule["id"] else None
        if index is not None and index in claimed:
            index = None
        if index is not None:
            claimed.add(index)
        matched.append(index)
    waiting: dict[str, list[int]] = {}
    for position, rule in enumerate(rules):
        if matched[position] is None and rule["cookies"] == MASK_SENTINEL:
            waiting.setdefault(rule["host"], []).append(position)
    for host, positions in waiting.items():
        free = [
            index
            for index, rule in enumerate(stored)
            if index not in claimed and str(rule.get("host", "")).strip().lower() == host
        ]
        if not free:
            continue  # a new rule: nothing stored to keep
        if len(free) > 1 or len(positions) > 1:
            raise ValueError(
                f"ambiguous cookie jar for {host}: resend the rule with its id or with the cookie value"
            )
        matched[positions[0]] = free[0]
        claimed.add(free[0])
    return [None if index is None else stored[index] for index in matched]


def _seal_rules(conn: sqlite3.Connection, rules: list[dict[str, str]]) -> list[dict[str, str]]:
    """The rules ready to store: ids kept or assigned, an unchanged jar carried over as stored, a new one encrypted."""
    stored = _stored_rules(conn)
    used = {str(rule["id"]) for rule in stored if rule.get("id")}
    assigned: set[str] = set()
    sealed = []
    for rule, previous in zip(rules, _match_stored(rules, stored), strict=True):
        cookies = rule["cookies"]
        if cookies == MASK_SENTINEL:
            if previous and str(previous.get("host", "")).strip().lower() != rule["host"]:
                raise ValueError(
                    f"the host changed from {previous.get('host')} to {rule['host']}: enter the cookies again, "
                    "or send an empty value to clear them"
                )
            kept = previous.get("cookies") if previous else ""
            cookies = kept if isinstance(kept, str) else ""
        elif cookies:
            secrets_crypto.require_available("cookie jars can be saved")
            cookies = secrets_crypto.encrypt(conn, cookies)
        rule_id = str(previous.get("id") or "") if previous else ""
        if not rule_id or rule_id in assigned:
            rule_id = _fresh_id(used)
        assigned.add(rule_id)
        sealed.append({**rule, "id": rule_id, "cookies": cookies})
    return sealed


def save(conn: sqlite3.Connection, config: dict[str, Any]) -> dict[str, Any]:
    """Validate and store the config; the read of the stored blob and the write are one immediate transaction."""
    validated = _validate(config)
    # A salt cannot be created inside the transaction, so derive the key first.
    with contextlib.suppress(secrets_crypto.CryptoUnavailableError):
        secrets_crypto.warm(conn)
    with database.write_transaction(conn):
        stored = {**validated, "rules": _seal_rules(conn, validated["rules"])}
        settings_store.set_without_commit(conn, _KEY, json.dumps(stored))
    return stored
