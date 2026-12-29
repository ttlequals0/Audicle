# syntax=docker/dockerfile:1.7

# Global arg for the ffmpeg stages below (see Stage 2b). TARGETARCH is a
# BuildKit built-in; declaring it here would blank it in FROM lines.
ARG FFMPEG_MIRROR_BASE=https://github.com/ttlequals0/Audicle/releases/download/ffmpeg-static-n9.1-34-g0cad0744d7

# ---- Stage 1: frontend builder (Vite + React + Tailwind). ----
FROM node:26-alpine AS frontend
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json* ./
# ``--ignore-scripts`` blocks dependency lifecycle hooks from running with
# the npm install -- defense-in-depth against malicious postinstall scripts
# in transitive deps.
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY frontend/ ./
COPY branding/tokens.json branding/tokens.css /build/branding/
COPY scripts/sync_design_tokens.mjs /build/scripts/
RUN npm run build

# ---- Stage 2: uv builder ----
# Pin uv to a single tag for reproducibility; bump deliberately.
FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

# ---- Stage 2b: static ffmpeg ----
# Pinned BtbN GPL static build per arch, sha256-verified. Audicle
# runs only the ffmpeg and ffprobe binaries (probe_duration for the M4B export),
# both taken from this tarball, so a static build is a drop-in, and it removes
# apt ffmpeg's mesa/GL/SDL/pango/mbedcrypto dependency tree. ffplay is not
# shipped (nothing uses it). The tarballs (BtbN
# autobuild-2026-12-12-12-49, linux64 and linuxarm64) are mirrored to this
# repo's releases: BtbN deletes daily autobuilds after ~14 days. To bump:
# mirror both new BtbN assets to a new release tag, update the tag/version in
# FFMPEG_MIRROR_BASE and both URLs and both sha256s together.
FROM debian:trixie-slim AS ffmpeg-amd64
ARG FFMPEG_MIRROR_BASE
ADD --checksum=sha256:29d92882cb45732da4e9fb569b130c14dffb64da025a522b32337a46c063facf \
    ${FFMPEG_MIRROR_BASE}/ffmpeg-n9.1-34-g0cad0744d7-linux64-gpl-9.1.tar.xz \
    /tmp/ffmpeg.tar.xz

FROM debian:trixie-slim AS ffmpeg-arm64
ARG FFMPEG_MIRROR_BASE
ADD --checksum=sha256:3e150ed88256c05a728ecc8a41ab3f3285e5a13bb70ab014a5efbe6502510558 \
    ${FFMPEG_MIRROR_BASE}/ffmpeg-n9.1-34-g0cad0744d7-linuxarm64-gpl-9.1.tar.xz \
    /tmp/ffmpeg.tar.xz

# An arch with no ffmpeg-<arch> stage fails here ("ffmpeg-<arch>: not found").
FROM ffmpeg-${TARGETARCH} AS ffmpeg
RUN apt-get update && apt-get install -y --no-install-recommends xz-utils \
    && tar -xJf /tmp/ffmpeg.tar.xz -C /tmp \
    && mv /tmp/ffmpeg-*/bin/ffmpeg /ffmpeg \
    && mv /tmp/ffmpeg-*/bin/ffprobe /ffprobe \
    && /ffmpeg -version \
    && /ffprobe -version \
    && rm -rf /tmp/ffmpeg.tar.xz /tmp/ffmpeg-* /var/lib/apt/lists/*

# ---- Stage 3: Python runtime ----
FROM python:3.14-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH

RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends \
         ca-certificates \
         libsndfile1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 audicle \
    # The runtime venv is built by uv; the base image's pip (whose vendored
    # msgpack/pkg_resources copies keep sprouting CVEs) is unused -- remove it.
    && rm -rf /usr/local/lib/python3.14/site-packages/pip* \
       /usr/local/lib/python3.14/ensurepip

# libsqlite3-0 from Debian sid clears CVE-2026-119373, CVE-2026-119374 and CVE-2026-119379.
# Drop this block when trixie ships the fix.
# The build enforces the fixed versions and fails if the sid install adds, removes or changes any other package.
RUN pkgs='libsqlite3-0=3.54.1-2' \
    && printf 'Types: deb\nURIs: http://deb.debian.org/debian\nSuites: sid\nComponents: main\nSigned-By: /usr/share/keyrings/debian-archive-keyring.pgp\n' > /etc/apt/sources.list.d/sid.sources \
    && printf 'Package: *\nPin: release a=unstable\nPin-Priority: 100\n' > /etc/apt/preferences.d/sid \
    && apt-get update \
    && dpkg-query -W -f='${Package} ${Version}\n' > /tmp/pkgs.before \
    && apt-get install -y --no-install-recommends $(for e in $pkgs; do printf '%s/sid ' "${e%%=*}"; done) \
    && dpkg-query -W -f='${Package} ${Version}\n' > /tmp/pkgs.after \
    && rm -f /etc/apt/sources.list.d/sid.sources /etc/apt/preferences.d/sid \
    && rm -rf /var/lib/apt/lists/* \
    && for e in $pkgs; do \
         dpkg --compare-versions "$(dpkg-query -W -f='${Version}' "${e%%=*}")" ge "${e#*=}" || exit 1; \
       done \
    && unexpected="$(diff /tmp/pkgs.before /tmp/pkgs.after | sed -n 's/^[<>] \([^ ]*\) .*/\1/p' | sort -u | grep -vxF $(for e in $pkgs; do printf -- '-e %s ' "${e%%=*}"; done) || true)" \
    && if [ -n "$unexpected" ]; then echo "ERROR: the sid install changed other packages: $unexpected" >&2; exit 1; fi \
    && rm -f /tmp/pkgs.before /tmp/pkgs.after

COPY --from=ffmpeg /ffmpeg /usr/local/bin/ffmpeg
COPY --from=ffmpeg /ffprobe /usr/local/bin/ffprobe
COPY --from=uv /uv /usr/local/bin/uv

WORKDIR /app

# Install dependencies first so source edits don't bust the layer cache.
# --locked requires uv.lock; if it's missing or stale the build fails loudly
# (reproducibility is the whole point of committing the lockfile).
COPY pyproject.toml uv.lock ./
RUN uv sync --no-dev --locked

COPY backend/app ./app
COPY VERSION ./
COPY scripts/rotate_master_passphrase.py ./scripts/
COPY --from=frontend /build/frontend/dist ./static/ui
COPY entrypoint.sh ./
RUN chmod +x entrypoint.sh && chown -R audicle:audicle /app

USER audicle
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --retries=3 --start-period=20s \
    CMD python -I -c "import os,urllib.request,sys; sys.exit(0 if 200 <= urllib.request.urlopen('http://localhost:%s/health/live' % (os.environ.get('APP_PORT','').strip() or 8000), timeout=4).status < 300 else 1)"

ENTRYPOINT ["/app/entrypoint.sh"]
