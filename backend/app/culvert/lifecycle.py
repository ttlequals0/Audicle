"""Runs the Culvert client inside the worker process and follows the enable and server URL settings."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
import threading
import time

from starlette.types import ASGIApp

from app.config import Settings
from app.core import database
from app.culvert import status as store
from app.culvert.client import CulvertClient, RotationOutcome, RotationResult
from app.culvert.dispatch import dispatch
from app.culvert.identity import IdentityState, load_identity
from app.culvert.relay_app import create_relay_app
from app.culvert.state import culvert_state, settings_db
from app.culvert.status import CulvertStatus, State
from app.culvert.urls import remote_base
from app.services import feeds, runtime_settings

logger = logging.getLogger("app.culvert")

POLL_SECONDS = 5
DISABLED_POLL_SECONDS = 30
SLUG_TTL_SECONDS = 5.0
LOOP_STOP_SECONDS = 5.0

STATUS = CulvertStatus()
_active_lock = threading.Lock()
_active: CulvertService | None = None


class CulvertService:
    """Reconciles the running client with the settings; never creates or repairs identity values."""

    def __init__(
        self,
        settings: Settings,
        db,
        *,
        status: CulvertStatus = STATUS,
        client_factory=CulvertClient,
        asgi_app: ASGIApp | None = None,
    ):
        self._settings = settings
        self._db = db
        self._status = status
        self._factory = client_factory
        self._app = asgi_app
        self._client = None
        self._url = None
        self._lock = threading.Lock()
        self._closed = False
        self._publisher = store.StatusPublisher(db)
        self._fingerprint = None
        self._rotation_thread = None
        self._loop = None
        self._loop_thread = None
        self._idle = False
        self._slug_cache: tuple[float, list[str]] | None = None

    def reconcile(self) -> bool:
        """Follow the settings; False once stopped."""
        with self._lock:
            if self._closed:
                return False
            self._reconcile()
            return True

    def tick(self) -> float:
        """One iteration: follow the settings, publish the status, serve rotation and reconnect requests.

        Returns the seconds to wait before the next one. While Culvert is off and has
        reported that, an iteration reads only the switch and the reconnect request.
        """
        if self._idle and not self._wanted():
            return DISABLED_POLL_SECONDS
        self._slug_cache = None
        self.reconcile()
        snapshot = self._status.snapshot()
        self._publisher.publish(snapshot, self._fingerprint)
        self._serve_rotation_request(self._db.get_setting(store.ROTATE_SETTING))
        if self._db.get_setting(store.RECONNECT_SETTING) and store.claim_reconnect(self._db):
            self.reconnect_now()
        self._idle = self._client is None and snapshot.state is State.DISABLED
        return DISABLED_POLL_SECONDS if self._idle else POLL_SECONDS

    def _wanted(self) -> bool:
        """True when Culvert is switched on or someone asked for a reconnect."""
        return bool(
            runtime_settings.overlay(self._settings).CULVERT_ENABLED
            or self._db.get_setting(store.RECONNECT_SETTING)
        )

    def reconnect_now(self) -> None:
        """Wake the current client out of its backoff; nothing when none is running."""
        with self._lock:
            client = self._client
        if client is not None:
            client.reconnect_now()

    def restore_history(self) -> None:
        """Seed the last connect time from the stored status so it survives a restart."""
        self._fingerprint = store.fingerprint(load_identity(self._db).identity)
        self._status.restore(*store.load_history(self._db, self._fingerprint))

    def _track_identity(self, result) -> None:
        """Forget the connection history once the address it belongs to is replaced or removed."""
        current = store.fingerprint(result.identity)
        replaced = current is not None or result.state is IdentityState.MISSING
        if self._fingerprint is not None and replaced and current != self._fingerprint:
            self._status.forget_connection()
        if replaced:
            self._fingerprint = current

    def _serve_rotation_request(self, raw) -> None:
        if (
            self._rotation_thread is not None and self._rotation_thread.is_alive()
        ) or not store.rotation_requested(raw):
            return
        request_id = store.claim_rotation(self._db)
        if request_id is None:
            return
        self._rotation_thread = threading.Thread(
            target=self._run_rotation, args=(request_id,), name="culvert-rotation", daemon=True
        )
        self._rotation_thread.start()

    def _run_rotation(self, request_id) -> None:
        try:
            result = self.rotate_secret()
            outcome, reason = result.outcome.value, result.reason
        except Exception:
            logger.exception("Culvert secret rotation failed")
            outcome, reason = RotationOutcome.FAILED.value, "internal_error"
        store.finish_rotation(self._db, request_id, outcome, reason)

    def _read(self, client):
        """The settings state and the running client's identity, read together under its guard."""
        # a rotation updates the stored and the client's identity under this guard, so they are compared as one
        with client.identity_guard if client is not None else contextlib.nullcontext():
            state = culvert_state(self._settings, self._db, identity_when_off=True)
            running = client.identity if client is not None else None
        return state, running

    def _reconcile(self) -> None:
        client = self._client
        state, running = self._read(client)
        result = state.identity
        if not state.enabled:
            self._track_identity(result)
            self._stop_client()
            self._status.set(State.DISABLED)
            return
        self._track_identity(result)
        if result.state is not IdentityState.OK:
            self._stop_client()
            self._status.set(State.ADDRESS_LOST, f"identity_{result.state.value}")
        elif not state.url_valid:
            self._stop_client()
            self._status.set(State.OFFLINE, "bad_url")
        elif client is None or state.server_url != self._url or result.identity != running:
            self._start_client(state.server_url, result.identity)

    def _slugs(self) -> list[str]:
        """Feed slugs for the hash lookup; kept a few seconds so a feed fetch costs no query."""
        cached = self._slug_cache
        if cached is not None and time.monotonic() < cached[0]:
            return cached[1]
        with database.connection(self._settings.DATA_DIR) as conn:
            slugs = [feed.slug for feed in feeds.list_feeds(conn)]
        self._slug_cache = (time.monotonic() + SLUG_TTL_SECONDS, slugs)
        return slugs

    def _start_client(self, url, identity) -> None:
        self._stop_client()
        if self._app is None:
            self._app = create_relay_app()
        dispatcher = functools.partial(
            dispatch,
            self._app,
            self._ensure_loop(),
            self._slugs,
            identity.slug_key,
            remote_base(url, identity.route_token),
        )
        try:
            client = self._factory(url, identity, dispatcher, status=self._status, db=self._db)
        except ValueError:
            self._status.set(State.OFFLINE, "bad_url")
            return
        self._client, self._url = client, url
        client.start()

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        """The event loop relayed requests run on, in its own thread so a long job never stalls them."""
        if self._loop is None:
            loop = asyncio.new_event_loop()
            thread = threading.Thread(target=loop.run_forever, name="culvert-asgi", daemon=True)
            thread.start()
            self._loop, self._loop_thread = loop, thread
        return self._loop

    def _stop_loop(self) -> None:
        loop, thread = self._loop, self._loop_thread
        self._loop = self._loop_thread = None
        if loop is None:
            return

        async def cancel_all() -> None:
            tasks = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await loop.shutdown_default_executor(timeout=LOOP_STOP_SECONDS)

        try:
            asyncio.run_coroutine_threadsafe(cancel_all(), loop).result(LOOP_STOP_SECONDS + 2)
        except Exception:
            logger.warning("Culvert event loop did not drain cleanly")
        loop.call_soon_threadsafe(loop.stop)
        thread.join(LOOP_STOP_SECONDS)
        if not thread.is_alive():
            loop.close()

    def rotate_secret(self) -> RotationResult:
        """Rotate on the current client; the wait for the relay happens outside the reconcile lock."""
        with self._lock:
            client = self._client
        if client is None:
            return RotationResult(RotationOutcome.NOT_CONNECTED, "not_running")
        return client.rotate_secret()

    def stop(self) -> None:
        """Stop the client and its event loop for good; later reconciles do nothing."""
        with self._lock:
            self._closed = True
            self._stop_client()
            self._stop_loop()

    def _stop_client(self) -> None:
        client, self._client, self._url = self._client, None, None
        if client is not None:
            client.stop()


def culvert_loop(settings: Settings, shutdown_event: threading.Event, service: CulvertService | None = None) -> None:
    """Thread target: poll the settings and keep one client in step with them. Never raises."""
    global _active
    try:
        service = service or CulvertService(settings, settings_db(settings))
        with _active_lock:
            _active = service
        try:
            service.restore_history()
        except Exception:
            logger.exception("Culvert status history restore failed")
        while not shutdown_event.is_set():
            wait = POLL_SECONDS
            try:
                wait = service.tick() or POLL_SECONDS
            except Exception:
                logger.exception("Culvert lifecycle iteration failed")
            shutdown_event.wait(wait)
        service.stop()
    except Exception:
        logger.exception("Culvert lifecycle stopped")


def stop_active() -> None:
    """Close the relay socket now; called as shutdown starts."""
    with _active_lock:
        service = _active
    if service is not None:
        try:
            service.stop()
        except Exception:
            logger.exception("Culvert stop failed")
