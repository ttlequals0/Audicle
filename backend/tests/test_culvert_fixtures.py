"""The vendored Culvert contract fixtures: provenance, version and the replay coverage table."""
import json
import re
from pathlib import Path

from app.culvert import client as culvert_client
from app.culvert.contract import version_compatible

from tests.culvert_replay_table import PLAYED, RELAY_ONLY, SKIPPED

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'culvert'
NOT_TRANSCRIPTS = ('index.json',)


def _load(name):
    return json.loads((FIXTURES / name).read_text())


def _source():
    lines = (FIXTURES / 'SOURCE').read_text().splitlines()
    return dict(line.split(': ', 1) for line in lines if line)


def _transcripts():
    return sorted(p.stem for p in FIXTURES.glob('*.json') if p.name not in NOT_TRANSCRIPTS)


def test_source_records_the_commit_and_contract_version():
    source = _source()
    assert set(source) == {'commit', 'contract_version'}
    assert re.fullmatch(r'[0-9a-f]{40}', source['commit'])
    assert source['contract_version'] == _load('index.json')['contract']


def test_vendored_contract_is_accepted_by_the_pinned_one():
    assert version_compatible(_source()['contract_version'], culvert_client.PINNED_CONTRACT_VERSION) is True


def test_every_transcript_carries_the_vendored_contract():
    for name in _transcripts():
        assert _load(f'{name}.json')['contract'] == _source()['contract_version'], name


def test_index_lists_every_transcript():
    listed = sorted(entry['name'] for entry in _load('index.json')['fixtures'])
    assert listed == _transcripts()
    for entry in _load('index.json')['fixtures']:
        assert (FIXTURES / entry['file']).is_file()


def test_every_fixture_is_replayed_skipped_or_relay_only():
    tables = (set(PLAYED), set(SKIPPED), set(RELAY_ONLY))
    assert sum(len(t) for t in tables) == len(set().union(*tables)), 'a fixture is in more than one list'
    assert set().union(*tables) == set(_transcripts())


def test_relay_only_transcripts_have_no_app_step():
    for name in RELAY_ONLY:
        assert not [s for s in _load(f'{name}.json')['steps'] if s['actor'] == 'app'], name


def test_skipped_transcripts_name_a_reason():
    assert all(reason.strip() for reason in SKIPPED.values())
