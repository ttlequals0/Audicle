"""Culvert status and rotation requests cross workers through the settings table."""
import json
from datetime import timedelta

import pytest
from app.culvert import identity as culvert_identity
from app.culvert import status as store
from app.culvert.status import ISO_FORMAT, CulvertStatus, State, utc_now

from tests.helper_fake_culvert import open_db


@pytest.fixture
def pair(culvert_db, env):
    """Two handles on one database file, standing in for the leader and another worker."""
    return culvert_db, open_db(env)


def _identity_fingerprint(db):
    return store.fingerprint(culvert_identity.ensure_identity(db).identity)


def publish(db, status):
    store.StatusPublisher(db).publish(status.snapshot(), 'abc')


def test_another_worker_reads_what_the_leader_published(pair):
    leader, worker = pair
    status = CulvertStatus()
    status.connected(21)
    status.set(State.OFFLINE, 'connect_OSError')
    publish(leader, status)
    view = store.status_view(worker, True, True)
    assert view['state'] == 'offline' and view['lastError'] == 'connect_OSError'
    assert view['idleExpiryDays'] == 21 and view['lastConnectedAt']
    assert 'abc' not in json.dumps(view)


def test_a_silent_leader_reads_as_unknown(pair):
    leader, worker = pair
    publish(leader, CulvertStatus(State.CONNECTED))
    old = (utc_now() - timedelta(seconds=store.STALE_SECONDS + 5)).strftime(ISO_FORMAT)
    leader.set_setting(store.STATUS_SETTING, json.dumps({'state': 'connected', 'observedAt': old}))
    assert store.status_view(worker, True, True)['state'] == 'unknown'
    assert store.status_view(worker, False, True)['state'] == 'disabled'


def test_disabled_expiry_is_last_connect_plus_idle_days(pair):
    leader, worker = pair
    leader.set_setting(store.STATUS_SETTING, json.dumps({
        'state': 'disabled', 'lastConnectedAt': '2026-03-01T12:00:00Z', 'idleExpiryDays': 14,
        'observedAt': '2026-03-02T00:00:00Z'}))
    assert store.status_view(worker, False, True)['expiresAt'] == '2026-03-15T12:00:00Z'
    assert store.status_view(worker, False, False)['expiresAt'] is None
    assert store.status_view(worker, True, True)['expiresAt'] is None


@pytest.mark.parametrize('days', [10**9, 2**70, 3651])
def test_out_of_range_stored_idle_expiry_is_clamped_on_load_and_view(pair, days):
    leader, worker = pair
    leader.set_setting(store.STATUS_SETTING, json.dumps({
        'state': 'disabled', 'lastConnectedAt': '2026-03-01T12:00:00Z', 'idleExpiryDays': days,
        'identity': 'abc', 'observedAt': '2026-03-02T00:00:00Z'}))
    assert store.load_history(worker, 'abc') == ('2026-03-01T12:00:00Z', 3650, None)
    view = store.status_view(worker, False, True)
    assert view['idleExpiryDays'] == 3650 and view['expiresAt']


def test_expiry_past_the_last_representable_date_is_none_not_an_error():
    assert store._expires_at('9999-12-31T00:00:00Z', 3650) is None


def test_publisher_skips_unchanged_status_until_the_heartbeat(culvert_db):
    status = CulvertStatus(State.CONNECTING)
    publisher = store.StatusPublisher(culvert_db)
    publisher.publish(status.snapshot(), 'abc')
    first = culvert_db.get_setting(store.STATUS_SETTING)
    publisher.publish(status.snapshot(), 'abc')
    assert culvert_db.get_setting(store.STATUS_SETTING) == first
    status.set(State.CONNECTED)
    publisher.publish(status.snapshot(), 'abc')
    assert json.loads(culvert_db.get_setting(store.STATUS_SETTING))['state'] == 'connected'


def test_publisher_writes_the_heartbeat_only_while_enabled(culvert_db, monkeypatch):
    now = [utc_now()]
    monkeypatch.setattr(store, 'utc_now', lambda: now[0])
    status = CulvertStatus(State.DISABLED)
    publisher = store.StatusPublisher(culvert_db)
    publisher.publish(status.snapshot(), None)
    first = culvert_db.get_setting(store.STATUS_SETTING)
    now[0] += timedelta(seconds=store.HEARTBEAT_SECONDS + 1)
    publisher.publish(status.snapshot(), None)
    assert culvert_db.get_setting(store.STATUS_SETTING) == first
    status.set(State.CONNECTING)
    publisher.publish(status.snapshot(), None)
    second = culvert_db.get_setting(store.STATUS_SETTING)
    assert second != first
    now[0] += timedelta(seconds=store.HEARTBEAT_SECONDS + 1)
    publisher.publish(status.snapshot(), None)
    assert culvert_db.get_setting(store.STATUS_SETTING) != second


def test_current_state_matches_the_status_view(pair):
    leader, worker = pair
    publish(leader, CulvertStatus(State.CONNECTED))
    for enabled in (True, False):
        assert store.current_state(worker, enabled) == store.status_view(worker, enabled, True)['state']


def test_rotation_request_needs_a_connected_leader_and_is_single_flight(pair):
    leader, worker = pair
    assert store.request_rotation(worker) == 'not_connected'
    publish(leader, CulvertStatus(State.CONNECTED))
    assert store.request_rotation(worker) == 'accepted'
    assert store.request_rotation(leader) == 'busy'
    request_id = store.claim_rotation(leader)
    assert request_id and store.claim_rotation(leader) is None
    assert store.rotation_view(worker)['status'] == 'running'
    store.finish_rotation(leader, request_id, 'rotated', None)
    view = store.rotation_view(worker)
    assert view['status'] == 'done' and view['outcome'] == 'rotated' and 'requestId' not in view
    assert store.request_rotation(worker) == 'accepted'


def test_an_abandoned_request_expires(pair):
    leader, worker = pair
    old = (utc_now() - timedelta(seconds=store.REQUEST_EXPIRY_SECONDS + 5)).strftime(ISO_FORMAT)
    leader.set_setting(store.ROTATE_SETTING, json.dumps({'requestId': 'x', 'status': 'running', 'requestedAt': old}))
    view = store.rotation_view(worker)
    assert view['status'] == 'done' and view['outcome'] == 'failed' and view['reason'] == 'expired'


def test_reconnect_request_is_served_once_and_a_stale_one_is_dropped(pair):
    leader, worker = pair
    assert store.claim_reconnect(leader) is False
    store.request_reconnect(worker)
    assert store.claim_reconnect(leader) is True
    assert store.claim_reconnect(leader) is False
    old = (utc_now() - timedelta(seconds=store.REQUEST_EXPIRY_SECONDS + 5)).strftime(ISO_FORMAT)
    leader.set_setting(store.RECONNECT_SETTING, json.dumps({'requestId': 'x', 'requestedAt': old}))
    assert store.claim_reconnect(leader) is False
    assert leader.get_setting(store.RECONNECT_SETTING) in (None, '')


@pytest.mark.parametrize('contract, expected', [
    ('0.1.0', False), ('0.2.0', True), ('0.10.0', True), ('1.0.0', False), ('junk', False), (None, False)])
def test_add_page_needs_a_reported_contract_of_0_2_0_or_newer_in_the_same_major(pair, contract, expected):
    leader, worker = pair
    address = _identity_fingerprint(leader)
    status = CulvertStatus()
    status.connected(21, contract)
    store.StatusPublisher(leader).publish(status.snapshot(), address)
    assert store.status_view(worker, True, True)['addPage'] is expected
    assert store.add_page(worker, True) is expected
    assert store.status_view(worker, False, True)['addPage'] is False
    assert store.load_history(worker, address)[2] == contract


def test_add_page_is_false_once_the_address_changes_until_the_leader_republishes(pair):
    leader, worker = pair
    status = CulvertStatus()
    status.connected(21, '0.2.0')
    store.StatusPublisher(leader).publish(status.snapshot(), _identity_fingerprint(leader))
    assert store.add_page(worker, True) is True
    culvert_identity.reset_identity(leader)
    assert store.add_page(worker, True) is False
    assert store.status_view(worker, True, True)['addPage'] is False


def test_add_page_is_false_before_the_leader_reports_anything(pair):
    assert store.status_view(pair[1], True, True)['addPage'] is False


def test_forgetting_the_connection_forgets_the_relay_contract():
    status = CulvertStatus()
    status.connected(21, '0.2.0')
    status.forget_connection()
    assert status.snapshot().relay_contract is None


def test_expired_pending_rotation_is_not_executed(pair):
    leader, worker = pair
    publish(leader, CulvertStatus(State.CONNECTED))
    assert store.request_rotation(worker) == 'accepted'
    row = json.loads(leader.get_setting(store.ROTATE_SETTING))
    row['requestedAt'] = (utc_now() - timedelta(
        seconds=store.REQUEST_EXPIRY_SECONDS + 5)).strftime(ISO_FORMAT)
    leader.set_setting(store.ROTATE_SETTING, json.dumps(row))
    assert store.claim_rotation(leader) is None
    assert store.rotation_view(worker)['reason'] == 'expired'
    assert store.request_rotation(worker) == 'accepted'
    assert store.claim_rotation(leader) is not None
