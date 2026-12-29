# Paywalled articles

Some sites serve a scraper only a teaser and hide the rest behind a paywall. The teaser looks like a real article but generates a 25-second junk episode. Settings > Content > Site overrides routes those hosts through a bypass strategy.

Select a default strategy (`googlebot`) and a teaser threshold (3000 characters), then add per-site overrides. The default applies to any host whose scrape is nearly empty (below `MIN_EXTRACTION_CHARS`, a hard block that returned almost nothing). A per-site rule overrides it with its strategy and a higher teaser threshold, so a partial teaser that clears the global floor still triggers a retry; set a host to `none` to opt out. If the retry still falls short, the job fails cleanly rather than narrating the stub. Articles above the floor remain unchanged. The same configuration underlies `GET`/`PUT /api/v1/source-fallbacks`.

## The strategies

- `googlebot` (the default): Re-fetches the same URL as Googlebot (crawler UA and `X-Forwarded-For`). SEO-metered paywalls serve the crawler the full article, so this works most often. The direct engine sends a second GET with those headers. Firecrawl includes them in the scrape request. Neither requires an extra container.
- `freedium`: Rewrites the URL to a Freedium reader proxy. Best for Medium.
- `custom`: Rewrites to your own reader-proxy template (any URL that contains `{url}`).
- `reader`: Fetches via the [Jina Reader](https://jina.ai/reader) proxy, which returns clean markdown and clears DataDome and PerimeterX bot walls that FlareSolverr cannot; those return a 401 challenge to a scrape rather than a real page. Set the endpoint with `READER_PROXY_TEMPLATE` (the template must contain `{url}`). The keyless public endpoint is rate-limited; if it returns empty or truncated bodies, get a free key at jina.ai/reader and set `READER_API_KEY`. Both are tunable live in Settings > Services > Connections (the key is stored masked). Audicle requests a live fetch from Jina every time, rather than a copy from its shared cache, which may be stale or belong to a different page.
- `wallhop`: Fetches via [wallhop.io](https://wallhop.io), which returns the full upstream HTML of the article and requires no key. If the site blocks it, wallhop serves the archive.today copy; if that fails as well, it returns the block page, which the usual length checks then reject. The HTML is parsed in-process like a direct fetch, so teaser detection still applies. Set the endpoint with `WALLHOP_PROXY_TEMPLATE` (the template must contain `{url}`). When wallhop.io returns a Cloudflare challenge, the fetch is retried via FlareSolverr if `FLARESOLVERR_URL` is set. A pasted `wallhop.io/https://...` link is replaced with the inner article URL when you submit it, so host rules for the real site apply.
- `flaresolverr`: Fetches via your FlareSolverr (a real browser) rather than the scraper, for hosts that hard-block the scraper's datacenter IP with a 403. Requires `FLARESOLVERR_URL`. Audicle already does this automatically on any hard block (below), so the per-host setting is mainly an explicit override, e.g., to force the solver on a host that returns a teaser rather than an empty page. A `flaresolverr` rule can include a cookie jar (below) for sites you subscribe to.
- `render`: Loads the page in the bundled render sidecar's headful browser, which clicks "EXPAND TO CONTINUE READING" gates until the body stops increasing. Some sites hide the second half behind that click (behind DataDome); FlareSolverr clears the challenge but its headless browser cannot click, so it returns only the front half. A render rule tries the render browser first, with its cookie jar if set. Without a rule, render is the last attempt on a hard block, a challenge, or a registration wall, and a page that still looks truncated triggers it as enrichment. Set `RENDER_URL` (an empty value disables it); the sidecar is internal-only and reaches the internet only via its egress proxy (see [Deployment](DEPLOYMENT.md)). DataDome is probabilistic, so a render that hits a CAPTCHA falls back to the front-half partial and logs it.
- `archive`: Pulls a saved copy from a public archive. Tries the [Wayback Machine](https://web.archive.org) first (a clean API, no bot wall, no cookies), then archive.today via FlareSolverr. Good for a metered or soft wall, or an old article archived while it was still free. Not a way past a hard subscriber wall: if no free copy was ever archived, there is nothing to fetch.
- `none`: Does not try anything. A matched host whose scrape is short fails, which suits a hard paywall that you would rather skip than narrate.

A Medium-to-Freedium rule, a 404media.co-to-wallhop rule, and render rules for a built-in list of news sites (`RENDER_BUILTIN_HOSTS` in `backend/app/config.py`, for example, nytimes.com, wsj.com, bloomberg.com) are included and enabled by default; your own rules apply on top and take precedence on a host collision. The whole feature is gated by `EXTRACTION_FALLBACKS_ENABLED` (set it to false for direct scrapes only, with no default-proxy retry).

## Teaser detection

Some sites pad a one-paragraph teaser with "Recommended For You" and "Latest News" rails, so the scraped text clears the threshold on chrome alone. For a host with a rule, Audicle measures the length of the page's JSON-LD `articleBody` instead, so the lede is caught and routed to the bypass. Pages recovered by FlareSolverr or the Wayback Machine get the same check. Every page is also measured by its sentence-like text. A result that is only menus, share links, or a bot-wall notice counts as empty, and the next method runs. The "test a URL" button runs your rules against a single link and returns the character count and the matched strategy, which is also the quickest way to confirm that a cookie jar still works.

## Hard blocks

On top of any per-host strategy, a short scrape escalates automatically. The cheap rungs go first:

1. The host's own strategy (for most hosts that is the `googlebot` default).
2. FlareSolverr, when the scrape came back nearly empty (a 403 or IP block) and `FLARESOLVERR_URL` is set. Audicle does not bundle a solver.
3. The reader proxy (`READER_AUTO_ENABLED`, on by default).
4. wallhop (`WALLHOP_AUTO_ENABLED`, on by default). Unlike the reader rung, it also runs when the page's declared article body exposed a teaser, because it returns HTML that is judged by its declared body.
5. A public archive: the latest Wayback captures, then archive.today via FlareSolverr (`ARCHIVE_FALLBACK_ENABLED`, on by default). This also runs for a teaser, and the capture must clear the host's teaser threshold.
6. The render sidecar, when `RENDER_URL` is set and the page was a hard block, a challenge, or a registration wall.

A host set to `none` skips every rung, the automatic ones included. The exception to the order is a Cloudflare challenge page ("Just a moment...", a Ray ID). That goes straight to FlareSolverr because Cloudflare checks that a Googlebot request comes from Google, so the header trick cannot pass.

The automatic reader and wallhop rungs send the article URL to a third party: Jina's hosted service and wallhop.io, unless you changed `READER_PROXY_TEMPLATE` or `WALLHOP_PROXY_TEMPLATE`. Disable them with `READER_AUTO_ENABLED` and `WALLHOP_AUTO_ENABLED` in Settings > Content > Extraction, via `PUT /api/v1/settings` (for example, `{"READER_AUTO_ENABLED": false}`), or in the environment. Hosts with an explicit `reader` or `wallhop` rule still use them.

## Registration walls

Some walls require only an email. A publisher shows two paragraphs, then "Continue Reading This Story for FREE!" and a signup form, and an anonymous reader never receives the rest. Audicle cuts the body at that prompt, so the signup form and the author bio are not narrated, and holds what remains to twice the usual floor; an article that does not survive that fails the job with a message that explains the reason, rather than publishing a 40-second stub.

Set `REGISTRATION_EMAIL` (Settings > Content > Extraction, or the environment), and the render sidecar responds to the form with that address in its browser, then re-reads the unlocked page. It requires `RENDER_URL`, runs only on a detected wall, and runs only after the ordinary bypasses fell short. The form must ask for an email, ask for no password, and mention registration, so a login, a comment box, or a footer newsletter signup never receives the address. Only one submission is made per article, however many times the render retries. Without an address, Audicle skips registration. Clear the field and save it in Settings to disable registration even when the environment supplies an address. Resetting the override restores the environment default. The address does reach the publisher, and a site that confirms by email before unlocking still will not open, so treat registration as best effort.

## Subscriber paywalls (cookie jar)

Some walls never serve the body to a logged-out request, no matter the IP: every anonymous reader receives the same teaser, so even a fresh FlareSolverr session receives nothing more. If you pay for the site, point the host to the `flaresolverr` or `render` strategy and paste your logged-in session cookies into its cookie jar (`name=value; name2=value2`, copied from your browser). The browser then fetches the article as you. Use `render` for sites behind DataDome, such as wsj.com. FlareSolverr cannot clear DataDome; the render sidecar's browser can. A render rule with cookies goes to the render sidecar first.

A session cookie is full account access, so use a dedicated login where the site allows one and treat the jar like a password. Audicle stores it encrypted with the other secrets (see [Secret encryption](secret-encryption.md)), never logs it, and displays it masked once saved. Saving the masked value leaves the stored jar unchanged, even with no encryption key, so changing another setting never requires one. A new or changed jar requires the key, and without one the save returns `409`. Omitting `cookies` from a rule in the API, or sending `null`, also retains the stored jar. Only an empty string deletes it, with or without a key.

Every rule includes an `id` that the server assigns. Include it with the rule, and its jar follows it through removals and reordering, even when two rules share a host. A jar remains with its host: changing the host of a rule with unchanged cookies returns `400`, so re-enter the cookies or clear them with an empty value. A jar that a loaded key cannot open (wrong key, or altered data) still displays as set, and the rule returns `cookies_unreadable: true`. With no key at all, the jar displays as set and is not flagged because a key would open it. Extraction sends no cookies for either. To remove an unreadable jar, enter new cookies to replace it, or save an empty value to delete it.

If a stored rule fails validation, for example, after an edit to the database, extraction skips only that rule and logs one warning that names its host. The other rules still apply. Settings > Site overrides and `GET /source-fallbacks` still list the rule, marked invalid with the reason. A save that includes the invalid rule is rejected with `400` until you fix it. A save that omits it removes it.

Requires `FLARESOLVERR_URL` or `RENDER_URL` to be set, to match the strategy.

## When it still fails

The job explains why: a hard block without a solver points to `FLARESOLVERR_URL`; a hard block that the solver could not clear means the site requires a login; a short teaser means a per-host bypass must be added.

## Credit

The bypass strategies are inspired by [Ladder](https://github.com/everywall/ladder). Audicle does not run Ladder or depend on it; the Googlebot fetch is reimplemented natively.

[< Docs index](README.md)
