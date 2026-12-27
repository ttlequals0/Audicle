"""Culvert identity: generation, storage, partial states, rotate and reset."""
import re

import pytest
from app.config import get_settings
from app.core import database
from app.culvert import identity as ident
from app.culvert.identity import IdentityState, SettingsDb
from app.services import secrets_crypto

HEX64 = re.compile(r'[0-9a-f]{64}')


@pytest.fixture
def db(culvert_db):
    return culvert_db


def _values(result):
    assert result.state is IdentityState.OK
    return result.identity


def test_missing_identity_is_reported_not_created(db):
    result = ident.load_identity(db)
    assert result.state is IdentityState.MISSING and result.identity is None
    assert db.get_setting(ident.ROUTE_TOKEN_KEY) is None


def test_ensure_generates_three_distinct_hex_values(db):
    identity = _values(ident.ensure_identity(db))
    values = list(identity)
    assert all(HEX64.fullmatch(v) for v in values) and len(set(values)) == 3
    assert _values(ident.load_identity(db)) == identity


def test_loading_the_identity_opens_two_connections_whatever_the_secret_count(env, db):
    ident.ensure_identity(db)
    ident.begin_rotation(db)
    opened = []

    def counting():
        opened.append(1)
        return database.connect(database.db_path(env))

    assert ident.load_identity(SettingsDb(counting)).pending is not None
    assert len(opened) == 2


def test_values_are_stored_encrypted(db):
    identity = _values(ident.ensure_identity(db))
    for key, value in zip(ident.IDENTITY_KEYS, identity, strict=True):
        stored = db.get_setting(key)
        assert stored.startswith('enc:v1:') and value not in stored
        assert db.decode_secret(stored) == value


def test_ensure_does_not_overwrite(db):
    first = _values(ident.ensure_identity(db))
    assert _values(ident.ensure_identity(db)) == first


@pytest.mark.parametrize('missing', ident.IDENTITY_KEYS)
def test_partial_set_is_reported_and_never_regenerated(db, missing):
    _values(ident.ensure_identity(db))
    db.clear_setting(missing)
    kept = {key: db.get_setting(key) for key in ident.IDENTITY_KEYS}
    assert ident.load_identity(db).state is IdentityState.PARTIAL
    assert ident.ensure_identity(db).state is IdentityState.PARTIAL
    assert {key: db.get_setting(key) for key in ident.IDENTITY_KEYS} == kept


def test_unreadable_value_is_reported_and_never_regenerated(db):
    _values(ident.ensure_identity(db))
    db.set_setting(ident.SLUG_KEY_KEY, 'not-a-real-value')
    before = {key: db.get_setting(key) for key in ident.IDENTITY_KEYS}
    assert ident.load_identity(db).state is IdentityState.UNREADABLE
    assert ident.ensure_identity(db).state is IdentityState.UNREADABLE
    assert {key: db.get_setting(key) for key in ident.IDENTITY_KEYS} == before


def test_malformed_plaintext_is_unreadable(db):
    _values(ident.ensure_identity(db))
    db.set_setting(ident.ROUTE_TOKEN_KEY, 'not-hex')
    assert ident.load_identity(db).state is IdentityState.UNREADABLE


def _stored(db):
    return {key: db.get_setting(key) for key in (*ident.IDENTITY_KEYS, ident.PENDING_SECRET_KEY)}


def test_begin_stores_a_pending_secret_and_leaves_the_identity_alone(db):
    before = _values(ident.ensure_identity(db))
    candidate = ident.begin_rotation(db)
    result = ident.load_identity(db)
    assert result.state is IdentityState.OK and result.identity == before
    assert result.pending == candidate and result.pending_state is ident.PendingState.PRESENT
    assert HEX64.fullmatch(candidate) and candidate != before.instance_secret
    assert db.get_setting(ident.PENDING_SECRET_KEY).startswith('enc:v1:')
    assert db.decode_secret(db.get_setting(ident.PENDING_SECRET_KEY)) == candidate


def test_without_a_pending_value_the_identity_is_ok(db):
    _values(ident.ensure_identity(db))
    result = ident.load_identity(db)
    assert result.state is IdentityState.OK and result.pending is None
    assert result.pending_state is ident.PendingState.NONE


def test_commit_promotes_the_pending_secret_only(db):
    before = _values(ident.ensure_identity(db))
    candidate = ident.begin_rotation(db)
    ident.commit_rotation(db, candidate)
    result = ident.load_identity(db)
    assert result.identity == before._replace(instance_secret=candidate)
    assert result.pending_state is ident.PendingState.NONE and db.get_setting(ident.PENDING_SECRET_KEY) is None


def test_commit_twice_is_a_no_op(db):
    _values(ident.ensure_identity(db))
    candidate = ident.begin_rotation(db)
    ident.commit_rotation(db, candidate)
    ident.commit_rotation(db, candidate)
    assert _values(ident.load_identity(db)).instance_secret == candidate


def test_commit_refuses_a_secret_that_is_not_the_pending_one(db):
    before = _values(ident.ensure_identity(db))
    ident.begin_rotation(db)
    stored = _stored(db)
    with pytest.raises(ident.RotationMismatchError):
        ident.commit_rotation(db, 'e' * 64)
    assert _stored(db) == stored and _values(ident.load_identity(db)) == before


def test_abort_clears_only_the_pending_secret(db):
    before = _values(ident.ensure_identity(db))
    ident.begin_rotation(db)
    ident.abort_rotation(db)
    result = ident.load_identity(db)
    assert result.identity == before and result.pending_state is ident.PendingState.NONE
    ident.abort_rotation(db)


def test_a_second_begin_is_refused_and_keeps_the_first_candidate(db):
    _values(ident.ensure_identity(db))
    first = ident.begin_rotation(db)
    with pytest.raises(ident.RotationPendingError) as exc:
        ident.begin_rotation(db)
    assert exc.value.pending_state is ident.PendingState.PRESENT
    assert ident.load_identity(db).pending == first


def test_an_unreadable_pending_value_is_reported_and_never_replaced(db):
    before = _values(ident.ensure_identity(db))
    db.set_setting(ident.PENDING_SECRET_KEY, 'not-a-real-value')
    result = ident.load_identity(db)
    assert result.state is IdentityState.OK and result.identity == before
    assert result.pending is None and result.pending_state is ident.PendingState.UNREADABLE
    with pytest.raises(ident.RotationPendingError) as exc:
        ident.begin_rotation(db)
    assert exc.value.pending_state is ident.PendingState.UNREADABLE
    assert db.get_setting(ident.PENDING_SECRET_KEY) == 'not-a-real-value'


def test_a_malformed_plaintext_pending_value_is_unreadable(db):
    _values(ident.ensure_identity(db))
    db.set_setting(ident.PENDING_SECRET_KEY, 'not-hex')
    assert ident.load_identity(db).pending_state is ident.PendingState.UNREADABLE


@pytest.mark.parametrize('step', [
    lambda db: ident.begin_rotation(db),
    lambda db: ident.commit_rotation(db, 'e' * 64),
    lambda db: ident.abort_rotation(db),
])
@pytest.mark.parametrize('prepare, state', [
    (lambda db: None, IdentityState.MISSING),
    (lambda db: (ident.ensure_identity(db), db.clear_setting(ident.SLUG_KEY_KEY)), IdentityState.PARTIAL),
    (lambda db: (ident.ensure_identity(db), db.set_setting(ident.ROUTE_TOKEN_KEY, 'not-hex')),
     IdentityState.UNREADABLE),
])
def test_rotation_steps_refuse_an_unusable_identity(db, step, prepare, state):
    prepare(db)
    before = _stored(db)
    with pytest.raises(ident.IdentityStateError) as exc:
        step(db)
    assert exc.value.state is state and _stored(db) == before


def test_reset_drops_a_pending_secret(db):
    _values(ident.ensure_identity(db))
    ident.begin_rotation(db)
    ident.reset_identity(db)
    assert ident.load_identity(db).pending_state is ident.PendingState.NONE


def test_reset_changes_all_three(db):
    before = _values(ident.ensure_identity(db))
    after = _values(ident.reset_identity(db))
    assert not set(before) & set(after) and len(set(after)) == 3


def test_reset_replaces_a_partial_set(db):
    ident.ensure_identity(db)
    db.clear_setting(ident.ROUTE_TOKEN_KEY)
    assert ident.reset_identity(db).state is IdentityState.OK


def test_writes_roll_back_together(db, monkeypatch):
    calls = []
    real = db.set_secret

    def flaky(key, value):
        calls.append(key)
        if len(calls) == 2:
            raise RuntimeError('boom')
        real(key, value)

    monkeypatch.setattr(db, 'set_secret', flaky)
    with pytest.raises(RuntimeError):
        ident.ensure_identity(db)
    assert ident.load_identity(db).state is IdentityState.MISSING


def test_a_transaction_commits_together_and_nested_ones_join(db):
    with db.settings_transaction():
        db.set_setting('culvert_a', '1')
        with db.settings_transaction():
            db.set_setting('culvert_b', '2')
        assert db.get_setting('culvert_b') == '2'
    assert db.settings_with_prefix('culvert_') == {'culvert_a': '1', 'culvert_b': '2'}


def test_a_failed_transaction_rolls_every_write_back(db):
    db.set_setting('culvert_a', '1')
    with pytest.raises(RuntimeError), db.settings_transaction():
        db.set_setting('culvert_a', '2')
        db.clear_setting('culvert_a')
        db.set_setting('culvert_b', '3')
        raise RuntimeError('boom')
    assert db.settings_with_prefix('culvert_') == {'culvert_a': '1'}


def test_conditional_writes_only_apply_to_the_expected_value(db):
    db.set_setting('culvert_a', 'old')
    assert db.replace_setting_if_equal('culvert_a', 'other', 'new') == 'old'
    assert db.replace_setting_if_equal('culvert_a', 'old', 'new') == 'new'
    assert db.clear_setting_if_equal('culvert_a', 'old') is False
    assert db.clear_setting_if_equal('culvert_a', 'new') is True
    assert db.get_setting('culvert_a') is None
    assert db.replace_setting_if_equal('culvert_a', 'old', 'new') == ''


def test_merge_setting_reads_and_writes_in_one_step(db):
    assert db.merge_setting('culvert_a', lambda raw: f'{raw}-1') == 'None-1'
    assert db.merge_setting('culvert_a', lambda raw: f'{raw}-2') == 'None-1-2'
    assert db.get_setting('culvert_a') == 'None-1-2'


def test_prefix_read_ignores_other_keys(db):
    db.set_setting('culvert_a', '1')
    db.set_setting('other_a', '2')
    assert db.settings_with_prefix('culvert_') == {'culvert_a': '1'}


def _rows(db):
    return db.settings_with_prefix('culvert_')


def _drop_key(monkeypatch):
    monkeypatch.delenv('AUDICLE_MASTER_PASSPHRASE', raising=False)
    get_settings.cache_clear()
    secrets_crypto.reset_cache()


@pytest.fixture
def unkeyed(env):
    database.run_migrations(env)
    return SettingsDb(lambda: database.connect(database.db_path(env)))


def test_without_encryption_every_write_step_refuses_and_writes_nothing(unkeyed):
    db = unkeyed
    for step in (ident.ensure_identity, ident.reset_identity, ident.begin_rotation, lambda d: ident.commit_rotation(d, 'a' * 64),
                 ident.abort_rotation):
        with pytest.raises(secrets_crypto.SecretWriteRejected):
            step(db)
    assert _rows(db) == {}


def test_rotation_steps_refuse_once_the_key_is_gone_and_change_nothing(db, monkeypatch):
    _values(ident.ensure_identity(db))
    candidate = ident.begin_rotation(db)
    before = _rows(db)
    _drop_key(monkeypatch)
    for step in (ident.begin_rotation, lambda d: ident.commit_rotation(d, candidate), ident.abort_rotation,
                 ident.reset_identity, ident.ensure_identity):
        with pytest.raises(secrets_crypto.SecretWriteRejected):
            step(db)
    assert _rows(db) == before


def test_a_lost_key_makes_the_identity_unreadable_and_nothing_is_regenerated(db, monkeypatch):
    _values(ident.ensure_identity(db))
    before = _rows(db)
    _drop_key(monkeypatch)
    assert ident.load_identity(db).state is IdentityState.UNREADABLE
    assert _rows(db) == before


def test_a_wrong_key_is_unreadable_and_ensure_leaves_the_rows_alone(db, monkeypatch):
    _values(ident.ensure_identity(db))
    ident.begin_rotation(db)
    before = _rows(db)
    monkeypatch.setenv('AUDICLE_MASTER_PASSPHRASE', 'a-different-passphrase')
    get_settings.cache_clear()
    secrets_crypto.reset_cache()
    result = ident.load_identity(db)
    assert result.state is IdentityState.UNREADABLE and result.pending_state is ident.PendingState.UNREADABLE
    assert ident.ensure_identity(db).state is IdentityState.UNREADABLE
    assert _rows(db) == before


def test_plain_hex_stored_before_encryption_still_loads_and_is_then_encrypted(db, env):
    values = {key: f'{i}' * 64 for i, key in enumerate(ident.IDENTITY_KEYS)}
    for key, value in values.items():
        db.set_setting(key, value)
    assert ident.load_identity(db).identity == ident.Identity(*values.values())
    with database.connection(env) as conn:
        assert secrets_crypto.migrate_plaintext_secrets(conn)['migrated'] == 3
    assert all(db.get_setting(key).startswith('enc:v1:') for key in ident.IDENTITY_KEYS)
    assert ident.load_identity(db).identity == ident.Identity(*values.values())


def test_only_an_explicit_reset_replaces_an_unreadable_identity(db, monkeypatch):
    first = _values(ident.ensure_identity(db))
    monkeypatch.setenv('AUDICLE_MASTER_PASSPHRASE', 'a-different-passphrase')
    get_settings.cache_clear()
    secrets_crypto.reset_cache()
    assert ident.load_identity(db).state is IdentityState.UNREADABLE
    fresh = _values(ident.reset_identity(db))
    assert fresh != first and ident.load_identity(db).pending_state is ident.PendingState.NONE
