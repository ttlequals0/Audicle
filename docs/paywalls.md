# Paywalled articles

Some sites serve a scraper only a teaser and hide the rest behind a paywall. The teaser looks like a real article but makes a 25-second junk episode. Settings > Content > Site overrides routes those hosts through a bypass strategy.

Pick a default strategy (`googlebot`) and a teaser threshold (3000 characters), then add per-site overrides. The default applies to any host whose scrape comes back near-empty (below `MIN_EXTRACTION_CHARS`, a hard block that returned almost nothing). A per-site rule overrides it with its own strategy and a higher teaser threshold, so a partial teaser that clears the global floor still triggers a retry; set a host to `none` to opt out. If the retry still falls short, the job fails cleanly instead of narrating the stub. Articles above the floor are left alone. The same config sits behind `GET`/`PUT /api/v1/source-fallbacks`.

## The strategies

- `googlebot` (the default): re-fetch the same URL as Googlebot (crawler UA + `X-Forwarded-For`). SEO-metered paywalls serve the crawler the full article, so this works most often. With the default direct engine it is a second in-process GET carrying those headers; with Firecrawl it rides the scrape. No extra container.
- `freedium`: rewrite the URL to a Freedium reader proxy. Best for Medium.
- `custom`: rewrite to your own reader-proxy template (any URL containing `{url}`).
- `reader`: fetch through the [Jina Reader](https://jina.ai/reader) proxy, which returns clean markdown and clears DataDome/PerimeterX bot walls that FlareSolverr cannot; those answer a scrape with a 401 challenge, not a real page. Set the endpoint with `READER_PROXY_TEMPLATE` (must contain `{url}`). The keyless public endpoint is rate limited; if it returns empty or truncated bodies, get a free key at jina.ai/reader and set `READER_API_KEY`. Both are live-tunable in Settings > Services > Connections (the key is stored masked). Audicle asks Jina for a live fetch every time, not a copy from its shared cache, which can be stale or belong to a different page.
- `wallhop`: fetch through [wallhop.io](https://wallhop.io), which returns the full upstream HTML of the article and needs no key. If the site blocks it, wallhop serves the archive.today copy; if that fails too it returns the block page, which the usual length checks then reject. The HTML is parsed in-process like a direct fetch, so teaser detection still applies. Set the endpoint with `WALLHOP_PROXY_TEMPLATE` (must contain `{url}`). When wallhop.io answers with a Cloudflare challenge, the fetch is retried through FlareSolverr if `FLARESOLVERR_URL` is set. A pasted `wallhop.io/https://...` link is replaced by the inner article URL when you submit it, so host rules for the real site apply.
- `flaresolverr`: fetch through your FlareSolverr (a real browser) instead of the scraper, for hosts that hard-block the scraper's datacenter IP with a 403. Needs `FLARESOLVERR_URL`. Audicle already does this automatically on any hard block (below), so the per-host setting is mainly an explicit override, e.g. to force the solver on a host that returns a teaser rather than an empty page. A `flaresolverr` rule can carry a cookie jar (below) for sites you subscribe to.
- `render`: load the page in the bundled render sidecar's headful browser, which clicks "EXPAND TO CONTINUE READING" gates until the body stops growing. Some sites hide the second half behind that click (behind DataDome); FlareSolverr clears the challenge but its headless browser cannot click, so it returns only the front half. A render rule tries the render browser first, with its cookie jar if set. Without a rule, render is the last attempt on a hard block, a challenge, or a registration wall, and a page that still looks truncated triggers it as enrichment. Set `RENDER_URL` (empty disables it); the sidecar is internal-only and reaches the internet only through its egress proxy (see [Deployment](DEPLOYMENT.md)). DataDome is probabilistic, so a render that hits a CAPTCHA falls back to the front-half partial and logs it.
- `archive`: pull a saved copy from a public archive. Tries the [Wayback Machine](https://web.archive.org) first (a clean API, no bot wall, no cookies), then archive.today through FlareSolverr. Good for a metered or soft wall, or an old article archived while it was still free. Not a way past a hard subscriber wall: if no free copy was ever archived, there is nothing to fetch.
- `none`: do not try anything. A matched host that comes back short just fails, which is what you want for a hard paywall you would rather skip than narrate.

A Medium-to-Freedium rule, a 404media.co-to-wallhop rule, and render rules for a built-in list of news sites (`RENDER_BUILTIN_HOSTS` in `backend/app/config.py`, for example nytimes.com, wsj.com, bloomberg.com) ship on by default; your own rules layer on top and win on host collision. The whole feature is gated by `EXTRACTION_FALLBACKS_ENABLED` (set it false for direct scrapes only, no default-proxy retry).

## Teaser detection

Some sites pad a one-paragraph teaser with "Recommended For You" and "Latest News" rails, so the scraped text clears the threshold on chrome alone. For a host with a rule, Audicle measures the page's JSON-LD `articleBody` length instead, so the lede is caught and routed to the bypass. Pages recovered by FlareSolverr or the Wayback Machine get the same check. Every page is also measured by its sentence-like text. A result that is only menus, share links, or a bot-wall notice counts as empty, and the next method runs. The "test a URL" button runs your rules against one link and reports the character count and matched strategy, which is also the quickest way to confirm a cookie jar still works.

## Hard blocks

On top of any per-host strategy, a short scrape escalates on its own. The cheap rungs go first:

1. The host's own strategy (for most hosts that is the `googlebot` default).
2. FlareSolverr, when the scrape came back near-empty (a 403 or IP block) and `FLARESOLVERR_URL` is set. Audicle does not bundle a solver.
3. The reader proxy (`READER_AUTO_ENABLED`, on by default).
4. wallhop (`WALLHOP_AUTO_ENABLED`, on by default). Unlike the reader rung it also runs when the page's declared article body exposed a teaser, because it returns HTML that is judged by its own declared body.
5. A public archive: the newest Wayback captures, then archive.today through FlareSolverr (`ARCHIVE_FALLBACK_ENABLED`, on by default). This also runs for a teaser, and the capture has to clear the host's teaser threshold.
6. The render sidecar, when `RENDER_URL` is set and the page was a hard block, a challenge, or a registration wall.

A host set to `none` skips every rung, the automatic ones included. The exception to the order is a Cloudflare challenge page ("Just a moment...", a Ray ID). That goes straight to FlareSolverr, because Cloudflare checks that a Googlebot request really comes from Google, so the header trick cannot get through.

The automatic reader and wallhop rungs send the article URL to a third party: Jina's hosted service and wallhop.io, unless you changed `READER_PROXY_TEMPLATE` or `WALLHOP_PROXY_TEMPLATE`. Turn them off with `READER_AUTO_ENABLED` and `WALLHOP_AUTO_ENABLED` in Settings > Content > Extraction, through `PUT /api/v1/settings` (for example `{"READER_AUTO_ENABLED": false}`), or in the environment. Hosts with an explicit `reader` or `wallhop` rule still use them.

## Registration walls

Some walls only want an email. A publisher shows two paragraphs, then "Continue Reading This Story for FREE!" and a signup form, and an anonymous reader never gets the rest. Audicle cuts the body at that prompt, so the signup furniture and the author bio are not narrated, and holds what remains to twice the usual floor; an article that does not survive that fails the job with a message saying so, instead of publishing a 40-second stub.

Set `REGISTRATION_EMAIL` (Settings > Content > Extraction, or env) and the render sidecar answers the form with that address in its own browser, then re-reads the unlocked page. It needs `RENDER_URL`, runs only on a detected wall, and only after the ordinary bypasses came up short. The form has to ask for an email, ask for no password, and carry registration wording, so a login, a comment box, or a footer newsletter signup never receives the address. One submission per article, however many times the render retries. With no address set anywhere, nothing is ever submitted; clearing and saving the field in Settings disables registration, including when the environment provides an address. Resetting the override restores the environment default. The address does reach the publisher, and a site that confirms by email before unlocking still will not open, so treat it as best effort.

## Subscriber paywalls (cookie jar)

Some walls never serve the body to a logged-out request, no matter the IP: every anonymous reader gets the same teaser, so even a fresh FlareSolverr session gets nothing more. If you pay for the site, point the host at the `flaresolverr` or `render` strategy and paste your logged-in session cookies into its cookie jar (`name=value; name2=value2`, copied from your browser). The browser then fetches the article as you. Use `render` for sites behind DataDome, such as wsj.com. FlareSolverr cannot clear DataDome; the render sidecar's browser can. A render rule with cookies goes to it first.

A session cookie is full account access, so use a dedicated login where the site allows one and treat the jar like a password. Audicle stores it encrypted with the other secrets (see [Secret encryption](secret-encryption.md)), never logs it, and reads it back masked once saved. Saving the masked value leaves the stored jar exactly as it is, even with no encryption key, so changing another setting never needs one. A new or changed jar needs the key, and without one the save returns `409`. Leaving `cookies` out of a rule in the API, or sending `null`, also keeps the stored jar. Only an empty string deletes it, with or without a key.

Every rule has an `id` that the server assigns. Send it back with the rule and its jar follows it through removals and reordering, even when two rules share a host. A jar stays with its host: changing the host of a rule with unchanged cookies returns `400`, so enter the cookies again or clear them with an empty value. A jar that a loaded key cannot open (wrong key, or altered data) still shows as set, and the rule reports `cookies_unreadable: true`. With no key at all the jar shows as set and is not flagged, because a key would open it. Extraction sends no cookies for either. To get rid of an unreadable jar, enter new cookies to replace it, or save an empty value to delete it.

If a stored rule fails validation, for example after an edit to the database, extraction skips only that rule and logs one warning naming its host. The other rules still apply. Settings > Site overrides and `GET /source-fallbacks` still list the rule, marked invalid with the reason. A save that includes the invalid rule is refused with `400` until you fix it. A save that leaves it out removes it.

Needs `FLARESOLVERR_URL` or `RENDER_URL` set, to match the strategy.

## When it still fails

The job says why: a hard block with no solver points you at `FLARESOLVERR_URL`; a hard block the solver could not clear means the site needs a login; a short teaser means add a per-host bypass.

## Credit

The bypass strategies are inspired by [Ladder](https://github.com/everywall/ladder). Audicle does not run Ladder or depend on it; the Googlebot fetch is reimplemented natively here.

[< Docs index](README.md)
