"""The Culvert service in the worker: it follows the settings, publishes status and survives its own errors."""
import asyncio
import contextlib
import logging
import threading
import time

import pytest
from app.config import get_settings
from app.core import database
from app.culvert import identity as culvert_identity
from app.culvert import lifecycle
from app.culvert import status as store
from app.culvert.client import CulvertClient, RotationOutcome, RotationResult
from app.culvert.lifecycle import CulvertService
from app.culvert.state import build_remote_address, culvert_active, culvert_state, settings_db
from app.culvert.status import CulvertStatus, State
from app.services import runtime_settings

from tests.helper_fake_culvert import FakeRelay, Waiter, open_db, wait_for
from tests.test_culvert_rotation import OLD, begin, connect


def set_runtime(env, key, value):
    with database.connection(env) as conn:
        runtime_settings.set_value(conn, key, value)


@pytest.fixture
def db(culvert_db):
    for key, value in zip(culvert_identity.IDENTITY_KEYS, OLD, strict=True):
        culvert_db.set_setting(key, value)
    return culvert_db


@pytest.fixture
def pair(culvert_db, env):
    """Two handles on one database file, standing in for the leader and a web worker."""
    return culvert_db, open_db(env)


def service_for(db, **kwargs):
    return CulvertService(get_settings(), db, status=CulvertStatus(), **kwargs)


def pointing_at(relay, waiter, **client_kwargs):
    """A client factory that dials the fake relay, since the server URL setting must be https."""

    def factory(_url, identity, dispatcher, **kwargs):
        client = CulvertClient(relay.url, identity, dispatcher, wait=waiter, rng=lambda: 0.5, **client_kwargs, **kwargs)
        waiter.client = client
        return client

    return factory


class RotatingClient:
    def __init__(self, *args, **kwargs):
        self.identity_guard = threading.RLock()
        self.identity = args[1]

    def start(self):
        pass

    def stop(self):
        pass

    def rotate_secret(self):
        return RotationResult(RotationOutcome.ROTATED)


class ReconnectingClient(RotatingClient):
    reconnects = 0

    def reconnect_now(self):
        type(self).reconnects += 1


def test_a_rotation_does_not_restart_the_client_under_the_lifecycle(env, db):
    set_runtime(env, 'CULVERT_ENABLED', True)
    waiter = Waiter(instant_calls=0)
    made = []
    with FakeRelay() as relay:
        inner = pointing_at(relay, waiter, rotate_timeout=5.0)

        def recording(*args, **kwargs):
            made.append(inner(*args, **kwargs))
            return made[-1]

        service = service_for(db, client_factory=recording)
        try:
            service.reconcile()
            client = made[0]
            conn = connect(relay, client)
            rotation, _ = begin(relay, client, db)
            conn.send({'type': 'rotated'})
            assert rotation.wait().outcome is RotationOutcome.ROTATED
            service.reconcile()
            service.reconcile()
            assert made == [client] and not conn.closed.is_set() and len(relay.attempts) == 1
        finally:
            waiter.release()
            service.stop()


def test_the_lifecycle_rotates_the_running_client(env, db):
    set_runtime(env, 'CULVERT_ENABLED', True)
    waiter = Waiter(instant_calls=0)
    with FakeRelay() as relay:
        service = service_for(db, client_factory=pointing_at(relay, waiter))
        assert service.rotate_secret().outcome is RotationOutcome.NOT_CONNECTED
        try:
            service.reconcile()
            conn = relay.wait_conn(0)
            conn.send_ready()
            wait_for(lambda: service._status.snapshot().state is State.CONNECTED, what='connected')
            outcome = []
            thread = threading.Thread(target=lambda: outcome.append(service.rotate_secret()), name='test-rotate')
            thread.start()
            conn.recv_text('rotate')
            conn.send({'type': 'rotated'})
            thread.join(10)
            assert outcome and outcome[0].outcome is RotationOutcome.ROTATED
        finally:
            waiter.release()
            service.stop()


def test_the_leader_tick_publishes_and_serves_a_queued_rotation(env, pair):
    leader, worker = pair
    culvert_identity.ensure_identity(leader)
    set_runtime(env, 'CULVERT_ENABLED', True)
    service = service_for(leader, client_factory=RotatingClient)
    try:
        service.tick()
        service._status.connected(30)
        service.tick()
        assert store.status_view(worker, True, True)['state'] == 'connected'
        assert store.request_rotation(worker) == 'accepted'
        service.tick()
        service._rotation_thread.join(5)
        view = store.status_view(worker, True, True)['rotation']
        assert view['status'] == 'done' and view['outcome'] == 'rotated'
    finally:
        service.stop()


def test_history_survives_a_restart_and_is_dropped_with_the_address(env, pair):
    leader, _ = pair
    culvert_identity.ensure_identity(leader)
    first = service_for(leader, client_factory=RotatingClient)
    first.restore_history()
    first._status.connected(30)
    first.tick()
    second = service_for(leader, client_factory=RotatingClient)
    second.restore_history()
    assert second._status.snapshot().idle_expiry_days == 30
    culvert_identity.reset_identity(leader)
    second.tick()
    assert second._status.snapshot().last_connected_at is None
    first.stop()
    second.stop()


def test_leader_tick_wakes_the_client_for_a_reconnect_request(env, pair):
    leader, worker = pair
    culvert_identity.ensure_identity(leader)
    set_runtime(env, 'CULVERT_ENABLED', True)
    service = service_for(leader, client_factory=ReconnectingClient)
    ReconnectingClient.reconnects = 0
    try:
        service.tick()
        assert ReconnectingClient.reconnects == 0
        store.request_reconnect(worker)
        service.tick()
        service.tick()
        assert ReconnectingClient.reconnects == 1
    finally:
        service.stop()


# -- following the settings ------------------------------------------------------------------------

def test_the_service_follows_the_enable_switch(env, db):
    waiter = Waiter(instant_calls=0)
    with FakeRelay() as relay:
        service = service_for(db, client_factory=pointing_at(relay, waiter))
        try:
            service.reconcile()
            assert service._status.snapshot().state is State.DISABLED and not relay.attempts
            set_runtime(env, 'CULVERT_ENABLED', True)
            service.reconcile()
            relay.wait_attempts(1)
            conn = relay.wait_conn(0)
            set_runtime(env, 'CULVERT_ENABLED', False)
            service.reconcile()
            assert conn.wait_closed() is not None and service._status.snapshot().state is State.DISABLED
        finally:
            waiter.release()
            service.stop()


def test_a_missing_identity_is_address_lost_and_never_repaired(env, culvert_db):
    set_runtime(env, 'CULVERT_ENABLED', True)
    service = service_for(culvert_db, client_factory=RotatingClient)
    service.reconcile()
    snapshot = service._status.snapshot()
    assert snapshot.state is State.ADDRESS_LOST and snapshot.last_error == 'identity_missing'
    assert not culvert_identity.identity_exists(culvert_db)


def test_a_changed_server_url_restarts_the_client(env, db):
    set_runtime(env, 'CULVERT_ENABLED', True)
    started = []

    class Counting(RotatingClient):
        def __init__(self, url, *args, **kwargs):
            super().__init__(url, *args, **kwargs)
            started.append(url)

    service = service_for(db, client_factory=Counting)
    try:
        service.reconcile()
        service.reconcile()
        set_runtime(env, 'CULVERT_SERVER_URL', 'https://relay.other.example')
        service.reconcile()
        assert started == ['https://culvert.minuspod.app', 'https://relay.other.example']
    finally:
        service.stop()


def test_the_remote_address_is_built_from_the_overlay_and_the_identity(env, db):
    settings = get_settings()
    assert not culvert_active(settings, db) and build_remote_address(settings, db) is None
    set_runtime(env, 'CULVERT_ENABLED', True)
    state = culvert_state(settings, db)
    assert state.enabled and state.url_valid and state.address.base == 'https://culvert.minuspod.app/r/' + OLD.route_token
    assert culvert_active(settings, db)
    assert culvert_state(settings, db, identity_when_off=True).identity.identity == OLD
    empty = settings_db(settings)
    for key in culvert_identity.IDENTITY_KEYS:
        empty.clear_setting(key)
    assert not culvert_active(settings, empty)


# -- the thread body -------------------------------------------------------------------------------

class ScriptedService:
    def __init__(self, failures):
        self.failures = failures
        self.ticks = 0
        self.stopped = threading.Event()

    def restore_history(self):
        raise RuntimeError('history unreadable')

    def tick(self):
        self.ticks += 1
        if self.ticks <= self.failures:
            raise RuntimeError('boom')

    def stop(self):
        self.stopped.set()


def test_a_tick_that_raises_is_logged_and_the_loop_continues(env, monkeypatch, caplog):
    monkeypatch.setattr(lifecycle, 'POLL_SECONDS', 0.01)
    service = ScriptedService(failures=3)
    shutdown = threading.Event()
    thread = threading.Thread(target=lifecycle.culvert_loop, args=(get_settings(), shutdown, service), daemon=True)
    with caplog.at_level(logging.ERROR, logger='app.culvert'):
        thread.start()
        wait_for(lambda: service.ticks >= 6, what='ticks after the failures')
        assert thread.is_alive()
        shutdown.set()
        thread.join(5)
    assert not thread.is_alive() and service.stopped.is_set()
    messages = [r.getMessage() for r in caplog.records]
    assert messages.count('Culvert lifecycle iteration failed') == 3
    assert 'Culvert status history restore failed' in messages


def test_the_loop_never_raises_even_when_the_service_cannot_be_built(env, monkeypatch, caplog):
    def broken(*args, **kwargs):
        raise RuntimeError('cannot build')

    monkeypatch.setattr(lifecycle, 'CulvertService', broken)
    with caplog.at_level(logging.ERROR, logger='app.culvert'):
        lifecycle.culvert_loop(get_settings(), threading.Event())
    assert 'Culvert lifecycle stopped' in [r.getMessage() for r in caplog.records]


def test_stop_closes_the_socket_and_the_event_loop_thread(env, db):
    set_runtime(env, 'CULVERT_ENABLED', True)
    waiter = Waiter(instant_calls=0)
    with FakeRelay() as relay:
        service = service_for(db, client_factory=pointing_at(relay, waiter))
        try:
            service.reconcile()
            conn = relay.wait_conn(0)
            conn.send_ready()
            wait_for(lambda: service._status.snapshot().state is State.CONNECTED, what='connected')
            assert any(t.name == 'culvert-asgi' for t in threading.enumerate())
            service.stop()
            assert conn.wait_closed() is not None
            assert not any(t.name == 'culvert-asgi' for t in threading.enumerate())
            assert service.reconcile() is False and len(relay.attempts) == 1
        finally:
            waiter.release()
            service.stop()


def test_stop_active_stops_the_running_service(env, db):
    set_runtime(env, 'CULVERT_ENABLED', True)
    waiter = Waiter(instant_calls=0)
    shutdown = threading.Event()
    with FakeRelay() as relay:
        service = service_for(db, client_factory=pointing_at(relay, waiter))
        thread = threading.Thread(target=lifecycle.culvert_loop, args=(get_settings(), shutdown, service), daemon=True)
        thread.start()
        try:
            conn = relay.wait_conn(0)
            lifecycle.stop_active()
            assert conn.wait_closed() is not None
        finally:
            shutdown.set()
            waiter.release()
            thread.join(10)
            assert not thread.is_alive()


def test_disabled_by_default_opens_no_socket_and_starts_no_thread(env, db):
    assert get_settings().CULVERT_ENABLED is False
    shutdown = threading.Event()
    with FakeRelay() as relay:
        before = {t.name for t in threading.enumerate()}
        service = service_for(db, client_factory=pointing_at(relay, Waiter()))
        thread = threading.Thread(target=lifecycle.culvert_loop, args=(get_settings(), shutdown, service), daemon=True)
        thread.start()
        try:
            wait_for(lambda: service._status.snapshot().state is State.DISABLED, what='the first tick')
            time.sleep(0.2)
            assert not relay.attempts and service._loop is None and service._app is None and service._client is None
            started = {t.name for t in threading.enumerate()} - before
            assert started == {thread.name}
        finally:
            shutdown.set()
            thread.join(10)


# -- worker integration ----------------------------------------------------------------------------

async def _run_worker_briefly(monkeypatch):
    from app import worker
    from app.services import reachability

    async def _stub_run_all(_settings):
        return []

    monkeypatch.setattr(reachability, 'run_all', _stub_run_all)
    task = asyncio.create_task(worker.run())
    await asyncio.sleep(0.3)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


async def test_the_worker_starts_the_loop_in_a_daemon_thread_and_stops_it(env, monkeypatch):
    seen = {}
    stopped = []

    def loop_stub(settings, shutdown_event):
        seen['thread'] = threading.current_thread()
        seen['event'] = shutdown_event
        shutdown_event.wait(10)

    monkeypatch.setattr(lifecycle, 'culvert_loop', loop_stub)
    monkeypatch.setattr(lifecycle, 'stop_active', lambda: stopped.append(seen['event'].is_set()))
    await _run_worker_briefly(monkeypatch)
    thread = seen['thread']
    assert thread.daemon and thread.name == 'culvert-lifecycle'
    assert stopped == [True]
    thread.join(5)
    assert not thread.is_alive()


async def test_a_worker_with_culvert_off_runs_only_the_idle_poller(env, monkeypatch):
    before = {t.name for t in threading.enumerate()}
    await _run_worker_briefly(monkeypatch)
    wait_for(lambda: not any(t.name == 'culvert-lifecycle' for t in threading.enumerate()), what='the thread to end')
    extra = {t.name for t in threading.enumerate()} - before
    assert not any(name.startswith('culvert') for name in extra), extra


def test_a_disabled_service_idles_and_wakes_when_turned_on(env, db):
    service = service_for(db)
    assert service.tick() == lifecycle.DISABLED_POLL_SECONDS
    reads = []
    original = service._reconcile
    service._reconcile = lambda: (reads.append(1), original())[1]
    assert service.tick() == lifecycle.DISABLED_POLL_SECONDS and reads == []
    set_runtime(env, 'CULVERT_ENABLED', True)
    service._factory = RotatingClient
    try:
        assert service.tick() == lifecycle.POLL_SECONDS and reads == [1]
    finally:
        service.stop()


def test_the_slug_table_is_reused_until_the_next_tick(env, db):
    service = service_for(db)
    first = service._slugs()
    with database.connection(env) as conn:
        conn.execute("UPDATE feeds SET slug = 'renamed' WHERE is_default = 1")
        conn.commit()
    assert service._slugs() == first
    service.tick()
    assert service._slugs() == ['renamed']
