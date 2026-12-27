"""Regression tests for strict per-record status validation."""
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from keepercommander import crypto, utils, vault
from keepercommander import record_management
from keepercommander.commands.ksm import KSMCommand
from keepercommander.commands.record import RecordHistoryCommand
from keepercommander.error import CommandError, KeeperApiError
from keepercommander.params import LAST_RECORD_UID
from keepercommander.proto import record_pb2

RECORD_UID = utils.base64_url_encode(b'\x01' * 16)
OTHER_UID = utils.base64_url_encode(b'\x02' * 16)
RECORD_KEY = b'k' * 32


def _make_modify_response(entries, revision=42):
    """Build a RecordsModifyResponse from (uid_str, status, message) tuples."""
    rs = record_pb2.RecordsModifyResponse()
    rs.revision = revision
    for uid_str, status, message in entries:
        item = rs.records.add()
        item.record_uid = utils.base64_url_decode(uid_str)
        item.status = status
        item.message = message
    return rs


def _typed_params(include_cached=False, revision=10):
    data = {'type': 'login', 'title': 'Test Record', 'fields': [], 'custom': []}
    plain = json.dumps(data).encode('utf-8')
    record_cache = {}
    if include_cached:
        record_cache[RECORD_UID] = {
            'record_uid': RECORD_UID,
            'version': 3,
            'revision': revision,
            'client_modified_time': 1000,
            'shared': False,
            'data': utils.base64_url_encode(crypto.encrypt_aes_v2(plain, RECORD_KEY)),
            'data_unencrypted': plain,
            'record_key_unencrypted': RECORD_KEY,
        }
    events = []
    return SimpleNamespace(
        data_key=b'd' * 32,
        folder_cache={},
        shared_folder_cache={},
        record_cache=record_cache,
        enterprise_ec_key=None,
        enterprise_rsa_key=None,
        breach_watch=None,
        sync_data=False,
        forbid_rsa=False,
        environment_variables={},
        queue_audit_event=lambda event, **kwargs: events.append((event, kwargs)),
        _events=events,
    )


def _password_params(revision=10):
    data = {
        'title': 'Legacy Record',
        'secret1': 'alice',
        'secret2': 'secret',
        'link': 'https://example.test',
        'notes': '',
    }
    plain = json.dumps(data).encode('utf-8')
    extra = json.dumps({'files': [], 'fields': []}).encode('utf-8')
    events = []
    return SimpleNamespace(
        data_key=b'd' * 32,
        folder_cache={},
        shared_folder_cache={},
        record_cache={
            RECORD_UID: {
                'record_uid': RECORD_UID,
                'version': 2,
                'revision': revision,
                'client_modified_time': 1000,
                'shared': False,
                'data': utils.base64_url_encode(crypto.encrypt_aes_v1(plain, RECORD_KEY)),
                'data_unencrypted': plain,
                'extra': utils.base64_url_encode(crypto.encrypt_aes_v1(extra, RECORD_KEY)),
                'extra_unencrypted': extra,
                'record_key_unencrypted': RECORD_KEY,
            }
        },
        enterprise_ec_key=None,
        enterprise_rsa_key=None,
        breach_watch=None,
        sync_data=False,
        forbid_rsa=False,
        environment_variables={},
        queue_audit_event=lambda event, **kwargs: events.append((event, kwargs)),
        _events=events,
    )


def _app_record():
    data = {'title': 'old-app', 'type': 'app', 'fields': [], 'custom': []}
    return {
        'record_uid': RECORD_UID,
        'record_key_unencrypted': RECORD_KEY,
        'revision': 7,
        'data_unencrypted': json.dumps(data).encode('utf-8'),
    }


INVALID_PB_CASES = [
    pytest.param([], id='empty'),
    pytest.param(
        [(RECORD_UID, record_pb2.RS_SUCCESS, ''),
         (RECORD_UID, record_pb2.RS_SUCCESS, '')],
        id='duplicate-uid',
    ),
    pytest.param(
        [(OTHER_UID, record_pb2.RS_SUCCESS, '')],
        id='wrong-uid',
    ),
    pytest.param(
        [(RECORD_UID, record_pb2.RS_SUCCESS, ''),
         (OTHER_UID, record_pb2.RS_SUCCESS, '')],
        id='extra-uid',
    ),
    pytest.param(
        [(RECORD_UID, record_pb2.RS_OUT_OF_SYNC, 'stale revision')],
        id='non-success',
    ),
]


INVALID_JSON_CASES = [
    pytest.param({'revision': 42, 'update_records': []}, id='empty'),
    pytest.param({'revision': 42}, id='missing-list'),
    pytest.param(
        {'revision': 42, 'update_records': [
            {'record_uid': RECORD_UID, 'status': 'success'},
            {'record_uid': RECORD_UID, 'status': 'success'},
        ]},
        id='duplicate-uid',
    ),
    pytest.param(
        {'revision': 42, 'update_records': [
            {'record_uid': OTHER_UID, 'status': 'success'},
        ]},
        id='wrong-uid',
    ),
    pytest.param(
        {'revision': 42, 'update_records': [
            {'record_uid': RECORD_UID, 'status': 'success'},
            {'record_uid': OTHER_UID, 'status': 'success'},
        ]},
        id='extra-uid',
    ),
    pytest.param(
        {'revision': 42, 'update_records': [
            {'record_uid': RECORD_UID},
        ]},
        id='missing-status',
    ),
    pytest.param(
        {'revision': 42, 'update_records': [
            {'record_uid': RECORD_UID, 'status': 'out_of_sync', 'message': 'stale revision'},
        ]},
        id='non-success',
    ),
]


@pytest.mark.parametrize('entries', INVALID_PB_CASES)
def test_add_record_to_folder_typed_rejects_invalid_status(entries):
    params = _typed_params()
    rec = vault.TypedRecord(version=3)
    rec.type_name = 'login'
    rec.record_uid = RECORD_UID
    rec.record_key = RECORD_KEY
    rec.title = 'New Record'
    rec.revision = 0
    rs = _make_modify_response(entries, revision=99)

    with patch('keepercommander.record_management.api.communicate_rest', return_value=rs):
        with pytest.raises(KeeperApiError):
            record_management.add_record_to_folder(params, rec)

    assert rec.revision == 0
    assert LAST_RECORD_UID not in params.environment_variables
    assert params._events == []


def test_add_record_to_folder_typed_accepts_single_matching_success():
    params = _typed_params()
    rec = vault.TypedRecord(version=3)
    rec.type_name = 'login'
    rec.record_uid = RECORD_UID
    rec.record_key = RECORD_KEY
    rec.title = 'New Record'
    rec.revision = 0
    rs = _make_modify_response([(RECORD_UID, record_pb2.RS_SUCCESS, '')], revision=99)

    with patch('keepercommander.record_management.api.communicate_rest', return_value=rs):
        record_management.add_record_to_folder(params, rec)

    assert rec.revision == 99
    assert params.environment_variables[LAST_RECORD_UID] == RECORD_UID


@pytest.mark.parametrize('rs', INVALID_JSON_CASES)
def test_update_record_password_rejects_invalid_status(rs):
    params = _password_params(revision=10)
    before = dict(params.record_cache[RECORD_UID])
    rec = vault.KeeperRecord.load(params, RECORD_UID)
    rec.title = 'Updated Legacy Record'

    with patch('keepercommander.record_management.api.communicate', return_value=rs), \
            patch('keepercommander.record_management.api.resolve_record_write_path', return_value=None), \
            patch('keepercommander.record_management.add_record_audit_data') as audit_mock, \
            patch('keepercommander.record_management.BreachWatch.scan_and_update_security_data'):
        with pytest.raises(KeeperApiError):
            record_management.update_record(params, rec)

    assert rec.revision == 10
    assert params.record_cache[RECORD_UID] == before
    audit_mock.assert_not_called()
    assert params._events == []


def test_update_record_password_accepts_single_matching_success():
    params = _password_params(revision=10)
    rec = vault.KeeperRecord.load(params, RECORD_UID)
    rec.title = 'Updated Legacy Record'
    rs = {
        'revision': 42,
        'update_records': [{'record_uid': RECORD_UID, 'status': 'success'}],
    }

    with patch('keepercommander.record_management.api.communicate', return_value=rs), \
            patch('keepercommander.record_management.api.resolve_record_write_path', return_value=None), \
            patch('keepercommander.record_management.add_record_audit_data'), \
            patch('keepercommander.record_management.BreachWatch.scan_and_update_security_data'):
        record_management.update_record(params, rec)

    assert rec.revision == 42
    assert params.record_cache[RECORD_UID]['revision'] == 42


@pytest.mark.parametrize('entries', INVALID_PB_CASES)
def test_update_record_typed_rejects_invalid_status(entries):
    params = _typed_params(include_cached=True, revision=10)
    before = dict(params.record_cache[RECORD_UID])
    rec = vault.KeeperRecord.load(params, RECORD_UID)
    rec.title = 'Updated Typed Record'
    rs = _make_modify_response(entries, revision=42)

    with patch('keepercommander.record_management.api.communicate_rest', return_value=rs), \
            patch('keepercommander.record_management.attach_security_data',
                  side_effect=lambda _p, _r, ru: ru), \
            patch('keepercommander.record_management.BreachWatch.scan_and_update_security_data'):
        with pytest.raises(KeeperApiError):
            record_management.update_record(params, rec)

    assert rec.revision == 10
    assert params.record_cache[RECORD_UID] == before
    assert params._events == []


def test_update_record_typed_accepts_single_matching_success():
    params = _typed_params(include_cached=True, revision=10)
    rec = vault.KeeperRecord.load(params, RECORD_UID)
    rec.title = 'Updated Typed Record'
    rs = _make_modify_response([(RECORD_UID, record_pb2.RS_SUCCESS, '')], revision=42)

    with patch('keepercommander.record_management.api.communicate_rest', return_value=rs), \
            patch('keepercommander.record_management.attach_security_data',
                  side_effect=lambda _p, _r, ru: ru), \
            patch('keepercommander.record_management.BreachWatch.scan_and_update_security_data'):
        record_management.update_record(params, rec)

    assert rec.revision == 42
    assert params.record_cache[RECORD_UID]['revision'] == 42


@pytest.mark.parametrize('entries', INVALID_PB_CASES)
def test_ksm_update_app_rejects_invalid_status(entries, caplog):
    params = _typed_params()
    app = _app_record()
    rs = _make_modify_response(entries, revision=42)

    with patch.object(KSMCommand, 'get_app_record', side_effect=[app, None]), \
            patch('keepercommander.commands.ksm.api.communicate_rest', return_value=rs):
        result = KSMCommand.update_app(params, RECORD_UID, 'new-app', format_type='json')

    assert result is None
    assert params.sync_data is False
    assert 'Failed to update application' in caplog.text


def test_ksm_update_app_accepts_single_matching_success():
    params = _typed_params()
    app = _app_record()
    rs = _make_modify_response([(RECORD_UID, record_pb2.RS_SUCCESS, '')], revision=42)

    with patch.object(KSMCommand, 'get_app_record', side_effect=[app, None]), \
            patch('keepercommander.commands.ksm.api.communicate_rest', return_value=rs):
        result = KSMCommand.update_app(params, RECORD_UID, 'new-app', format_type='json')

    payload = json.loads(result)
    assert payload['app_uid'] == RECORD_UID
    assert payload['old_name'] == 'old-app'
    assert payload['new_name'] == 'new-app'
    assert params.sync_data is True


def _history_params(revision=10):
    params = _typed_params(include_cached=True, revision=revision)
    params.record_history = {RECORD_UID: []}
    return params


def _history_entries(revision=10):
    historical_data = {
        'type': 'login',
        'title': 'Historical Record',
        'fields': [],
        'custom': [],
    }
    return [
        {'record_uid': RECORD_UID, 'revision': revision, 'version': 3},
        {
            'record_uid': RECORD_UID,
            'revision': revision - 1,
            'version': 3,
            'record_key_unencrypted': RECORD_KEY,
            'data_unencrypted': json.dumps(historical_data).encode('utf-8'),
        },
    ]


@pytest.mark.parametrize('entries', INVALID_PB_CASES)
def test_record_history_restore_rejects_invalid_status(entries):
    params = _history_params(revision=10)
    command = RecordHistoryCommand()
    rs = _make_modify_response(entries, revision=42)

    with patch.object(command, 'load_record_history', return_value=_history_entries(revision=10)), \
            patch('keepercommander.commands.record.api.communicate_rest', return_value=rs):
        with pytest.raises(CommandError):
            command.execute(params, record=RECORD_UID, action='restore', revision=1)

    assert RECORD_UID in params.record_history
    assert params.sync_data is False
    assert params._events == []


def test_record_history_restore_accepts_single_matching_success():
    params = _history_params(revision=10)
    command = RecordHistoryCommand()
    rs = _make_modify_response([(RECORD_UID, record_pb2.RS_SUCCESS, '')], revision=42)

    with patch.object(command, 'load_record_history', return_value=_history_entries(revision=10)), \
            patch('keepercommander.commands.record.api.communicate_rest', return_value=rs):
        command.execute(params, record=RECORD_UID, action='restore', revision=1)

    assert RECORD_UID not in params.record_history
    assert params.sync_data is True
    assert params._events == [('revision_restored', {'record_uid': RECORD_UID})]
