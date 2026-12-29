# syntax=docker/dockerfile:1.7

# Plain slim base plus the official PyTorch CUDA wheel avoids carrying an
# unrelated conda environment and its operating-system packages.
# Operators on CPU-only hosts should use ``Dockerfile.cpu`` and TTS_DEVICE=cpu.
#
# PYVER single-sources the Python version for the FROM line AND the nvidia
# wheel paths in LD_LIBRARY_PATH below -- bump it in one place.
ARG PYVER=3.14
FROM ghcr.io/astral-sh/uv:0.14.0 AS uv
FROM python:${PYVER}-slim AS runtime
ARG PYVER
COPY --from=uv /uv /uvx /bin/

# The GPU image is amd64-only by construction: on arm64, pip resolves the
# CPU-only aarch64 torch wheel (no nvidia-* deps) and the build would silently
# produce a CUDA-less "GPU" image. The old pytorch base failed at FROM on
# arm64; keep that fail-fast, with a clearer message.
ARG TARGETARCH
RUN [ "$TARGETARCH" = "amd64" ] || { \
      echo "ERROR: the GPU wrapper image is amd64-only (arm64 pip torch has no CUDA); build with --platform linux/amd64 or use Dockerfile.cpu" >&2; \
      exit 1; \
    }

# Cache locations target writable paths so the image runs as a non-root user
# (the compose ``user: 1000:1000``). The model caches live on the persistent
# ``/data`` volume (multi-GB HF weights survive container recreation); the rest
# go to image-local ``/tmp``. The old ``/root/.cache`` defaults are mode-700
# root-owned and crash uid 1000 -- Numba "no locator available" and a
# "Permission denied: '/root/.cache'" both trace back to that.
#
# NVIDIA_VISIBLE_DEVICES / NVIDIA_DRIVER_CAPABILITIES replace what the CUDA
# base image declared. NVIDIA_REQUIRE_CUDA is NEW (the base had none): it
# fails the container start on drivers below the CUDA 12.6 floor instead of
# erroring mid-job. LD_LIBRARY_PATH: ctranslate2 (faster-whisper) dlopens
# cuDNN/cuBLAS from the pip nvidia wheels; torch finds its own libs without
# help. The wheel paths derive from PYVER (single-sourced with FROM); the
# trailing /usr/local/nvidia entries preserve the old base's legacy
# nvidia-docker driver-mount paths.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/data/hf_cache \
    TTS_HOME=/data/tts_home \
    HOME=/tmp \
    XDG_CACHE_HOME=/tmp/.cache \
    NUMBA_CACHE_DIR=/tmp/numba_cache \
    MPLCONFIGDIR=/tmp/mpl \
    NVIDIA_VISIBLE_DEVICES=all \
    NVIDIA_DRIVER_CAPABILITIES=compute,utility \
    NVIDIA_REQUIRE_CUDA="cuda>=12.6" \
    LD_LIBRARY_PATH=/usr/local/lib/python${PYVER}/site-packages/nvidia/cudnn/lib:/usr/local/lib/python${PYVER}/site-packages/nvidia/cublas/lib:/usr/local/nvidia/lib:/usr/local/nvidia/lib64

# OS deps: libsndfile for soundfile WAV IO (the healthcheck uses Python, not curl). git is
# installed later, only for the engine install, and removed in the same layer.
# ``apt-get upgrade`` pulls every available base-image security patch.
RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends ca-certificates libsndfile1 \
    && rm -rf /var/lib/apt/lists/*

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

# Install torch first so the CUDA wheel only downloads when its pin changes.
RUN pip install --no-cache-dir torch==2.13.0 torchaudio==2.11.0 \
        --index-url https://download.pytorch.org/whl/cu126

WORKDIR /app

# Install the remaining Python dependencies from the reviewed lock. The
# preinstalled CUDA torch satisfies the version exported from that lock.
COPY pyproject.toml uv.lock LICENSE ./
# Every module main.py imports must be listed here. A missing one is not caught
# by tests (they import from the source tree) and only surfaces as an
# ImportError crash-loop after deploy.
COPY config.py engine.py log_setup.py main.py memory.py memory_devices.py chatterbox_engine.py mlx_engine.py whisper_verify.py install_engine.sh entrypoint.sh listen.py ./
# install_engine.sh is shared with Dockerfile.cpu.
# spacy-pkuseg (a chatterbox dependency for Chinese segmentation) publishes no
# cp314 wheel, so it is compiled from the locked sdist. git is needed so the
# engine install can fetch resemble-perth (a git+https dependency). Both g++ and
# git are purged in this same layer; git carries unpatched CVEs and is not needed
# at runtime. The runtime packages are pinned manual so autoremove keeps them.
RUN apt-get update \
    && apt-get install -y --no-install-recommends g++ git \
    && sh install_engine.sh \
    && apt-mark manual libstdc++6 libgcc-s1 ca-certificates libsndfile1 \
    && apt-get purge -y --auto-remove g++ git \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 1000 audicle \
    && mkdir -p /data /tmp/.cache/torch/kernels /tmp/numba_cache /tmp/mpl \
    && chown -R audicle:audicle /data /tmp/.cache /tmp/numba_cache /tmp/mpl
USER audicle

EXPOSE 8000

# Single-source version: the build passes the repo-root VERSION value here
# (`--build-arg WRAPPER_VERSION=$(cat VERSION)`) since this build context is
# tts-wrapper/ and can't read the root file. main.py reads AUDICLE_WRAPPER_VERSION.
ARG WRAPPER_VERSION=0.0.0
ENV AUDICLE_WRAPPER_VERSION=${WRAPPER_VERSION}

# start-period is generous: the first boot downloads multi-GB model weights from
# HuggingFace before the model loads and /health/live turns 200.
HEALTHCHECK --interval=30s --timeout=10s --retries=5 --start-period=300s \
    CMD python -I -c "import os,urllib.request,sys; sys.exit(0 if 200 <= urllib.request.urlopen('http://localhost:%s/health/live' % (os.environ.get('TTS_PORT','').strip() or 8000), timeout=4).status < 300 else 1)"

# ``--factory`` so create_app() is called once with the configured engine.
# ``--workers 1`` because the model holds GPU resources that don't survive
# forking; the asyncio.Lock inside the app serializes per-process /generate calls.
CMD ["sh", "/app/entrypoint.sh"]
