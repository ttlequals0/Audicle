"""Culvert settings: defaults, allowlisting and server URL validation."""
import pytest
from app.config import Settings, get_settings
from app.culvert.identity import IDENTITY_KEYS, PENDING_SECRET_KEY
from app.services import runtime_settings
from pydantic import ValidationError


def test_defaults(env):
    settings = get_settings()
    assert settings.CULVERT_ENABLED is False
    assert settings.CULVERT_SERVER_URL == 'https://culvert.minuspod.app'


def test_both_settings_are_runtime_tunable():
    assert {'CULVERT_ENABLED', 'CULVERT_SERVER_URL'} <= runtime_settings.ALLOWED_KEYS


def test_identity_values_are_not_settings():
    for key in (*IDENTITY_KEYS, PENDING_SECRET_KEY):
        assert key.upper() not in runtime_settings.ALLOWED_KEYS
        assert key.upper() not in Settings.model_fields


@pytest.mark.parametrize('url', ['https://culvert.minuspod.app', 'https://relay.example.com/', 'https://relay.example.com:8443'])
def test_server_url_accepts_https_with_no_path(env, url):
    assert url == Settings(CULVERT_ENABLED=True, CULVERT_SERVER_URL=url).CULVERT_SERVER_URL


@pytest.mark.parametrize('url', [
    'http://relay.example.com', 'http://localhost:8787', 'ftp://relay.example.com', 'relay.example.com', 'https://',
    'https://relay.example.com/?x=1', 'https://user:pw@relay.example.com', 'https://relay.example.com/base', '',
])
def test_server_url_rejects_other_values(env, url):
    with pytest.raises(ValidationError):
        Settings(CULVERT_ENABLED=True, CULVERT_SERVER_URL=url)


def test_a_bad_stored_url_is_rejected_by_the_overlay(env):
    with pytest.raises(ValidationError):
        runtime_settings.validated_overlay(get_settings(), {'CULVERT_ENABLED': 'true', 'CULVERT_SERVER_URL': 'http://relay.example.com'})
    overlaid = runtime_settings.validated_overlay(
        get_settings(), {'CULVERT_ENABLED': 'true', 'CULVERT_SERVER_URL': 'https://relay.example.com'})
    assert overlaid.CULVERT_ENABLED is True and overlaid.CULVERT_SERVER_URL == 'https://relay.example.com'


def test_a_bad_url_is_ignored_with_one_warning_while_culvert_is_off(env, caplog):
    import app.config as config
    config._culvert_url_warned = False
    with caplog.at_level('WARNING', logger='app.config'):
        assert Settings(CULVERT_SERVER_URL='http://relay.example.com').CULVERT_ENABLED is False
        Settings(CULVERT_SERVER_URL='http://relay.example.com')
    assert len([r for r in caplog.records if 'CULVERT_SERVER_URL' in r.getMessage()]) == 1
