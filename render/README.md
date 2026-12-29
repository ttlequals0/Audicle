# Audicle render sidecar

A small internal service that fetches the full article body for pages gated
behind an "EXPAND TO CONTINUE READING" click (inc.com and similar, which run
DataDome). FlareSolverr clears the JS challenge but runs a headless browser that
cannot click, so it returns only the visible front half. This sidecar loads the
page in a headful Camoucat (anti-fingerprint Firefox) under xvfb and clicks the
expander until the body stops growing. It then returns the final HTML. The backend
turns that HTML into article markdown with the same trafilatura path it uses for
FlareSolverr. It retains the markdown only when it is longer than what the cascade already
had. Audicle's own names (`CAMOUFOX_BROWSER`, `camoufox_renderer.py`, the monitor workflow) keep the old spelling while the package is Camoucat.

## API

| Method | Path | Purpose |
|--------|------|---------|
| POST | /render | Body: `{url, expand}` (`expand` defaults to true). Returns `{status, html, clicks, word_estimate}` where `status` is `ok`, `captcha`, or `error`. |
| GET | /health/live | `{ok, version}` |
| GET, PUT | /runtime-config | Read the render defaults and effective values, or change `LOG_LEVEL` and `LOG_FORMAT` live. |

`/render` also accepts optional `email`, `cookies`, and `budget_seconds` fields and
per-request overrides of the `RENDER_*` tuning values (navigation, click, and settle
timeouts, attempts, and total budget). The backend sends these from Settings; the
defaults and units are in [Renderer settings](../docs/environment-variables.md#renderer-settings).

The backend calls the sidecar only for a host whose Site-override rule is the `render`
strategy (or a solved page that still looks truncated). It never calls it on the request
path of a normal extraction.

## Network

The container listens on port 8000 by default (set `RENDER_PORT` to change it). It is dual-stack (IPv6 plus IPv4) when it can bind
`::`, and IPv4 only (`0.0.0.0`) otherwise. `listen.py` opens the socket at startup,
logs the address, and serves uvicorn on it. Never publish this port; the backend accesses it on the internal
network.

The browser has no direct route out. `entrypoint.sh` runs as root with only the
capabilities it needs and installs a default-drop `iptables` OUTPUT policy. It then drops
privileges before starting Xvfb and uvicorn as UID 1000 (`render`). UID 1000 may
reach only the egress proxy (`RENDER_PROXY_IP`, port `RENDER_PROXY_PORT`, default
3128) and Docker's embedded DNS; all IPv6 egress is dropped. UID 1001
(`healthcheck`) may reach only port 8000 on loopback.

The proxy is the separate `render-egress` image (`egress-proxy/`, tinyproxy):

- It accepts connections only from `RENDER_CLIENT_IP` and listens on IPv4. The leg
  from this service to the proxy is IPv4-only by design: a pinned address on an
  internal Docker network.
- Its firewall rejects loopback, private, link-local, shared, multicast, and
  other special-use IPv4 ranges and allows only outbound TCP 80 and 443. A public
  name that resolves to a private address is therefore rejected at the proxy.
- The proxy runs as the `proxy` user with all capabilities dropped; only root's
  DNS forwarding is allowed in addition to web traffic.

`RENDER_PROXY_IP`, `RENDER_PROXY_PORT`, `RENDER_NETWORK_SUBNET`, and
`RENDER_CLIENT_IP` are described in
[Renderer settings](../docs/environment-variables.md#renderer-settings). The
compose service also requires `shm_size: "1gb"`; headful Firefox crashes with the
64 MB default.

`RENDER_BIND_HOST` binds the sidecar to a single IP address rather than every interface; an empty value retains the default. `RENDER_PORT` sets the listening port (1 to 65535, default 8000). Set `RENDER_URL` on the app to match this port. `RENDER_SERVICE_SECRET` requires the `X-Audicle-Service-Secret` header on every route except `/health/live`; an empty value disables the check.

`RENDER_HEADLESS=true` runs the browser headless, for a host without xvfb. `RENDER_EGRESS_FILTER=true` replaces the egress proxy container on a host that cannot run it, such as the Mac app. The sidecar then starts a proxy on loopback (`egress_filter.py`) and sends the browser through it. The proxy tunnels `CONNECT` on port 443 only if every address of the host is public, and it connects to an address that it checked. It redirects plain HTTP on port 80 to HTTPS and rejects everything else. The browser also blocks WebRTC and sends loopback requests through the proxy. This filter relies on the browser using its proxy setting, so it is weaker than the firewall of the egress container. Setting `RENDER_EGRESS_FILTER=true` together with `RENDER_PROXY_URL` stops startup with an error.

## Layout

- `renderer.py`: the result shape and the browser-agnostic helpers (expand-control
  matcher, CAPTCHA detector, public-host guard). The helpers are pure and unit tested.
- `camoufox_renderer.py`: the real Camoucat driver. It is imported lazily so the app and
  its tests run without a browser installed.
- `main.py`: the FastAPI app factory.
- `log_config.py`: logging setup.
- `egress_filter.py`: the loopback proxy that `RENDER_EGRESS_FILTER` starts.
- `entrypoint.sh`: firewall rules, Xvfb, uvicorn.
- `egress-proxy/`: the `render-egress` image.

## Build and run

The `render` service pulls the published image and has no `build:` stanza, so build
directly:

```
docker build -t audicle-render:dev -f render/Dockerfile render/
```

Then pin that tag in `docker-compose.yml` and `docker compose up render`. The
`render` service depends on `render-egress`.

The egress proxy has a separate image:

```
docker build -t audicle-render-egress:dev render/egress-proxy/
```

The image includes the Camoucat browser at build time (`camoucat fetch`). If that
step exceeds the GitHub API rate limit, pass a token as an optional BuildKit secret:
`GITHUB_TOKEN=<token> docker build --secret id=github_token,env=GITHUB_TOKEN ... render/`.
The token is mounted only for that step and is not stored in the image. DataDome is
probabilistic and aware of IP reputation, so a fraction of renders still encounter a CAPTCHA
that the sidecar cannot pass; those return `status: "captcha"` and the backend retains
what the cascade already had.

## Tests

```
cd render && uv run pytest
```

Tests inject a fake renderer and exercise the pure helpers, so they require no
browser. The live click-through is validated manually against a real gated page
after deploy.

`sh render/tests/egress_integration.sh` (requires Docker) starts the proxy and a renderer
container against local public and private servers and checks the firewall.
