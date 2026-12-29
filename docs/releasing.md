# Releasing

Audicle ships one channel. Every release publishes four stack images under its version tag, and `latest` follows the newest release that has merged to main.

`scripts/publish_release.sh` creates the tag and the GitHub release page from one command (step 8).

| Docker tags | What they are |
|---|---|
| `<version>` | An immutable release: `ttlequals0/audicle`, `ttlequals0/audicle-tts`, `ttlequals0/audicle-render`, and `ttlequals0/audicle-render-egress` all use it |
| `<version>-cpu` | The CPU-only wrapper build (`ttlequals0/audicle-tts` only), for deployments without a CUDA GPU |
| `latest-cpu` | The CPU-only wrapper build of the newest released version on main (`ttlequals0/audicle-tts` only); repointed with `latest` |
| `latest` | The newest released version on main; repointed after merge, never from an unmerged branch |

Deployments should pin `<version>` (the stack passes it as `BUILD_VERSION`), so repointing `latest` never changes a running deployment.

## Versioning

The repo-root `VERSION` file is the single source of truth and the only file a human edits. Bump it, then propagate:

```bash
echo "X.Y.Z" > VERSION
uv run python scripts/sync_version.py        # writes the three pyprojects
uv lock && (cd tts-wrapper && uv lock) && (cd render && uv lock)   # each lockfile records the package version
uv run python scripts/sync_version.py --check  # a test fails on drift too
```

Every release gets a CHANGELOG.md section. If a branch bumps the version more than once before merging, each bump keeps its own section.

## Per-release flow

1. Gate locally with all three test suites, `uv run ruff check`, and `cd frontend && npm run build`. The suites are `uv run pytest`, `cd tts-wrapper && uv run pytest`, and `cd render && uv run pytest`. Run `uv run python scripts/dump_openapi.py` after API changes. CI repeats lint and all four test suites (including frontend), builds the app, render egress proxy and arm64 images, and runs the renderer egress integration test. CodeQL and dependency review run separately.
2. Check disk before building with `df -h /` and `docker system df`, and prune only if usage requires it.
3. Build all four stack images (plus the `-cpu` wrapper) for linux/amd64 with `--pull`, sequentially. These local builds are the gate: trivy and the smoke test run against them.

   ```bash
   docker build --pull --platform linux/amd64 -t ttlequals0/audicle:X.Y.Z .
   docker build --pull --platform linux/amd64 --build-arg WRAPPER_VERSION=$(cat VERSION) -t ttlequals0/audicle-tts:X.Y.Z tts-wrapper/
   docker build --pull --platform linux/amd64 --build-arg WRAPPER_VERSION=$(cat VERSION) -t ttlequals0/audicle-tts:X.Y.Z-cpu -f tts-wrapper/Dockerfile.cpu tts-wrapper/
   docker build --pull --platform linux/amd64 -t ttlequals0/audicle-render:X.Y.Z render/
   docker build --pull --platform linux/amd64 -t ttlequals0/audicle-render-egress:X.Y.Z render/egress-proxy/
   ```

   The wrapper builds need the version passed in: their build context is `tts-wrapper/`, which cannot read the repo-root `VERSION`, and without the arg the wrapper reports 0.0.0 in its `/health`.
   The GPU wrapper uses CUDA 12.6 wheels. Confirm the deployment host driver
   exposes CUDA 12.6 or newer before promoting the GPU tag.

   If `python -m camoucat fetch` hits the GitHub API rate limit while building the render image, pass a token as an optional BuildKit secret: `GITHUB_TOKEN=<token> docker build --secret id=github_token,env=GITHUB_TOKEN ... render/`. It is mounted for that one step only and never stored in the image. Plain builds without it work as before.

   Never retag an old build as a new version: retagging freezes the apt-upgrade security layer.
4. Run the CVE gate. `scripts/trivy_gate.sh X.Y.Z` scans all five tags (the four stack images plus the `-cpu` wrapper) with the correct per-image ignorefile. Read the output before treating a failure as a CVE because Trivy also returns a failure for scan errors. This gate runs locally, not in CI.
5. Smoke the images as containers, not just the code. Run the app image and hit `/health/live`; confirm `import main` works inside the wrapper image. Tests import from the source tree, so a file missing from a Dockerfile COPY line only surfaces here.
6. Publish multi-arch manifests for the four non-GPU images (app, render, render-egress, tts `-cpu`); the GPU wrapper is amd64 only. The arm64 half runs under QEMU. A Linux build host needs the emulator registered once (`docker run --privileged --rm tonistiigi/binfmt --install arm64`) and a buildx builder (`docker buildx create --use`).

   ```bash
   docker buildx build --pull --platform linux/amd64,linux/arm64 --push -t ttlequals0/audicle:X.Y.Z .
   docker buildx build --pull --platform linux/amd64,linux/arm64 --push -t ttlequals0/audicle-render:X.Y.Z render/
   docker buildx build --pull --platform linux/amd64,linux/arm64 --push -t ttlequals0/audicle-render-egress:X.Y.Z render/egress-proxy/
   docker buildx build --pull --platform linux/amd64,linux/arm64 --push --build-arg WRAPPER_VERSION=$(cat VERSION) -t ttlequals0/audicle-tts:X.Y.Z-cpu -f tts-wrapper/Dockerfile.cpu tts-wrapper/
   docker push ttlequals0/audicle-tts:X.Y.Z
   ```

   Verify the manifests exist on Docker Hub before deploying (`docker buildx imagetools inspect <image>:X.Y.Z` lists both platforms). `publish_release.sh` checks the four stack images with `docker manifest inspect`, which accepts a multi-arch manifest list unchanged; the CPU tag is not a stack dependency.
7. Deploy by updating the stack's `BUILD_VERSION` to X.Y.Z. Verify the version through `GET /health/live`, podcast delivery through `/health/ready`, and selected processing dependencies through `/health/ingestion`.
8. Merge the release PR to main, then publish from up-to-date main:

   ```bash
   git checkout main && git pull --ff-only
   scripts/publish_release.sh X.Y.Z --dry-run   # preview the notes
   scripts/publish_release.sh X.Y.Z
   ```

   The script refuses to run off main, on a dirty tree, behind origin, when
   `VERSION` disagrees with the argument, when the tag already exists, or when
   the four stack images are not yet on Docker Hub. It creates the annotated tag and
   a GitHub release whose notes come from CHANGELOG.md, rolling up every section
   since the previous tag so a branch that bumped the version more than once
   publishes all of them.
9. Repoint `latest` for all four stack images, and `latest-cpu` for the CPU wrapper, to the just-merged version. This is the last step because `latest` represents main. A fresh install with no `.env` pulls these tags.

   ```bash
   for image in audicle audicle-tts audicle-render audicle-render-egress; do
     docker buildx imagetools create -t ttlequals0/$image:latest ttlequals0/$image:X.Y.Z
   done
   docker buildx imagetools create -t ttlequals0/audicle-tts:latest-cpu ttlequals0/audicle-tts:X.Y.Z-cpu
   ```

## How releases feed the update check

The daily update check reads this project's GitHub releases, so a published release decides what installs announce:

- A draft is never announced. A published release is announced on the Edge channel, and on the Stable channel only when it is not marked as a pre-release.
- The tag must be three integers with an optional leading `v` (for example, `v1.2.3`). Any other tag is never announced.
- The Mac app announces a release only once an asset named exactly `Audicle-<version>-arm64.dmg` is attached to it.

After a release is published, `.github/workflows/macos-app.yml` builds the Mac app and attaches the DMG to that release. A schedule retries a release that still has no DMG.

## Rolling back

Previous version tags stay on Docker Hub. Point the stack's `BUILD_VERSION` back at the last good version; the [runbook](DEPLOYMENT.md#rolling-back) covers it.

## Housekeeping

Keep the deployed version and one rollback candidate locally; everything older remains on Docker Hub. Run an unfiltered `trivy image --ignorefile /dev/null` scan for each image during releases, then remove ignore entries for vulnerabilities that are now fixed.

[< Docs index](README.md)
