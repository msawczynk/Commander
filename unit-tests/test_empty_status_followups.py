import json
from unittest import TestCase, mock

from keepercommander import api, utils
from keepercommander.commands.verify_records import VerifySharedFoldersCommand
from keepercommander.proto import record_pb2


def _make_add_record_dict(record_uid=None):
    uid = record_uid or utils.generate_uid()
    return {
        'record_uid': uid,
        'record_key_unencrypted': b'\x01' * 32,
        'data_unencrypted': json.dumps({
            'type': 'login',
            'title': 'Test Record',
            'fields': [],
        }),
        'client_modified_time': 1700000000000,
    }


def _make_params():
    params = mock.MagicMock()
    params.data_key = b'\x02' * 32
    params.enterprise_ec_key = None
    params.record_cache = {}
    params.shared_folder_cache = {}
    params.sync_data = False
    params.session_token = b'\x03' * 16
    params.client_version = '17.0.0'
    return params


def _make_modify_rs_bytes(entries=(), revision=42):
    rs = record_pb2.RecordsModifyResponse()
    rs.revision = revision
    for uid_str, status in entries:
        r = rs.records.add()
        r.record_uid = utils.base64_url_decode(uid_str)
        r.status = status
    return rs.SerializeToString()


class TestAddRecordV3Status(TestCase):
    def _run_add(self, rs_bytes):
        params = _make_params()
        rec = _make_add_record_dict()
        with mock.patch('keepercommander.api.communicate_rest', return_value=rs_bytes), \
             mock.patch('keepercommander.api.attach_security_data', side_effect=lambda _p, _r, ra: ra):
            result = api.add_record_v3(params, rec, silent=True)
        return result, rec

    def test_empty_records_response_returns_false(self):
        result, rec = self._run_add(_make_modify_rs_bytes(entries=(), revision=10))
        self.assertIs(result, False)
        self.assertNotIn('revision', rec)

    def test_mismatched_uid_returns_false(self):
        other_uid = utils.generate_uid()
        result, rec = self._run_add(_make_modify_rs_bytes(entries=[(other_uid, record_pb2.RS_SUCCESS)], revision=10))
        self.assertIs(result, False)
        self.assertNotIn('revision', rec)

    def test_extra_status_entry_returns_false(self):
        params = _make_params()
        rec = _make_add_record_dict()
        other_uid = utils.generate_uid()
        rs_bytes = _make_modify_rs_bytes(
            entries=[(rec['record_uid'], record_pb2.RS_SUCCESS), (other_uid, record_pb2.RS_SUCCESS)],
            revision=10,
        )
        with mock.patch('keepercommander.api.communicate_rest', return_value=rs_bytes), \
             mock.patch('keepercommander.api.attach_security_data', side_effect=lambda _p, _r, ra: ra):
            result = api.add_record_v3(params, rec, silent=True)
        self.assertIs(result, False)
        self.assertNotIn('revision', rec)

    def test_single_matching_success_returns_true_and_sets_revision(self):
        params = _make_params()
        rec = _make_add_record_dict()
        rs_bytes = _make_modify_rs_bytes(entries=[(rec['record_uid'], record_pb2.RS_SUCCESS)], revision=55)
        with mock.patch('keepercommander.api.communicate_rest', return_value=rs_bytes), \
             mock.patch('keepercommander.api.attach_security_data', side_effect=lambda _p, _r, ra: ra):
            result = api.add_record_v3(params, rec, silent=True)
        self.assertIs(result, True)
        self.assertEqual(rec['revision'], 55)


class TestGetRecordV3ResponseStatus(TestCase):
    def test_empty_response_returns_false_without_setting_sync(self):
        params = _make_params()
        uid = utils.generate_uid()
        rq_map = {uid: {'revision': 1}}
        rs_bytes = _make_modify_rs_bytes(entries=(), revision=2)
        with mock.patch('keepercommander.api.communicate_rest', return_value=rs_bytes):
            result = api.get_record_v3_response(params, mock.Mock(), 'vault/records_update', rq_map)
        self.assertIs(result, False)
        self.assertFalse(params.sync_data)
        self.assertEqual(rq_map[uid]['revision'], 1)

    def test_empty_request_map_returns_false(self):
        params = _make_params()
        rs_bytes = _make_modify_rs_bytes(entries=(), revision=2)
        with mock.patch('keepercommander.api.communicate_rest', return_value=rs_bytes):
            result = api.get_record_v3_response(params, mock.Mock(), 'vault/records_update', {})
        self.assertIs(result, False)
        self.assertFalse(params.sync_data)

    def test_partial_batch_response_returns_false_and_does_not_mutate_revisions(self):
        params = _make_params()
        uid1 = utils.generate_uid()
        uid2 = utils.generate_uid()
        rq_map = {uid1: {'revision': 1}, uid2: {'revision': 1}}
        rs_bytes = _make_modify_rs_bytes(entries=[(uid1, record_pb2.RS_SUCCESS)], revision=2)
        with mock.patch('keepercommander.api.communicate_rest', return_value=rs_bytes):
            result = api.get_record_v3_response(params, mock.Mock(), 'vault/records_update', rq_map)
        self.assertIs(result, False)
        self.assertFalse(params.sync_data)
        self.assertEqual(rq_map[uid1]['revision'], 1)
        self.assertEqual(rq_map[uid2]['revision'], 1)

    def test_unexpected_uid_returns_false_instead_of_keyerror(self):
        params = _make_params()
        uid1 = utils.generate_uid()
        other_uid = utils.generate_uid()
        rq_map = {uid1: {'revision': 1}}
        rs_bytes = _make_modify_rs_bytes(entries=[(other_uid, record_pb2.RS_SUCCESS)], revision=2)
        with mock.patch('keepercommander.api.communicate_rest', return_value=rs_bytes):
            result = api.get_record_v3_response(params, mock.Mock(), 'vault/records_update', rq_map)
        self.assertIs(result, False)
        self.assertFalse(params.sync_data)

    def test_duplicate_uid_returns_false(self):
        params = _make_params()
        uid1 = utils.generate_uid()
        rq_map = {uid1: {'revision': 1}}
        rs_bytes = _make_modify_rs_bytes(
            entries=[(uid1, record_pb2.RS_SUCCESS), (uid1, record_pb2.RS_SUCCESS)],
            revision=2,
        )
        with mock.patch('keepercommander.api.communicate_rest', return_value=rs_bytes):
            result = api.get_record_v3_response(params, mock.Mock(), 'vault/records_update', rq_map)
        self.assertIs(result, False)
        self.assertFalse(params.sync_data)

    def test_all_matching_success_returns_true_and_updates_revisions(self):
        params = _make_params()
        uid1 = utils.generate_uid()
        uid2 = utils.generate_uid()
        rq_map = {uid1: {'revision': 1}, uid2: {'revision': 3}}
        rs_bytes = _make_modify_rs_bytes(
            entries=[(uid1, record_pb2.RS_SUCCESS), (uid2, record_pb2.RS_SUCCESS)],
            revision=4,
        )
        with mock.patch('keepercommander.api.communicate_rest', return_value=rs_bytes):
            result = api.get_record_v3_response(params, mock.Mock(), 'vault/records_update', rq_map)
        self.assertIs(result, True)
        self.assertTrue(params.sync_data)
        self.assertEqual(rq_map[uid1]['revision'], 4)
        self.assertEqual(rq_map[uid2]['revision'], 4)


class TestVerifySharedFoldersV3Status(TestCase):
    def _run_verify(self, convert_rs):
        rec_uid = utils.generate_uid()
        sf_uid = utils.generate_uid()
        params = _make_params()
        params.shared_folder_cache = {
            sf_uid: {
                'shared_folder_uid': sf_uid,
                'name_unencrypted': 'Shared',
                'shared_folder_key_unencrypted': b'\x04' * 32,
            }
        }
        params.record_cache = {
            rec_uid: {
                'version': 3,
                'revision': 1,
                'data': utils.base64_url_encode(b'data'),
                'record_key_unencrypted': b'\x05' * 32,
            }
        }
        get_sf_rs = {
            'shared_folders': [{
                'shared_folder_uid': sf_uid,
                'records': [{
                    'record_uid': rec_uid,
                    'record_key': utils.base64_url_encode(b'\x06' * 32),  # wrong len != 60
                }],
            }]
        }
        cmd = VerifySharedFoldersCommand()
        with mock.patch('keepercommander.commands.verify_records.api.communicate', return_value=get_sf_rs), \
             mock.patch('keepercommander.commands.verify_records.api.communicate_rest', return_value=convert_rs), \
             mock.patch('keepercommander.commands.verify_records.user_choice', return_value='y'), \
             mock.patch('keepercommander.commands.verify_records.dump_report_data') as mock_report, \
             mock.patch('builtins.print'):
            cmd.execute(params)
        return rec_uid, mock_report

    def test_empty_convert3_response_reports_missing_status(self):
        rs = record_pb2.RecordsModifyResponse()
        rec_uid, mock_report = self._run_verify(rs)
        mock_report.assert_called_once()
        rows = mock_report.call_args[0][0]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], rec_uid)
        self.assertEqual(rows[0][1], 'missing_status')

    def test_failed_convert3_status_is_reported(self):
        rs = record_pb2.RecordsModifyResponse()
        rec_uid = utils.generate_uid()
        sf_uid = utils.generate_uid()
        params = _make_params()
        params.shared_folder_cache = {
            sf_uid: {
                'shared_folder_uid': sf_uid,
                'name_unencrypted': 'Shared',
                'shared_folder_key_unencrypted': b'\x04' * 32,
            }
        }
        params.record_cache = {
            rec_uid: {
                'version': 3,
                'revision': 1,
                'data': utils.base64_url_encode(b'data'),
                'record_key_unencrypted': b'\x05' * 32,
            }
        }
        r = rs.records.add()
        r.record_uid = utils.base64_url_decode(rec_uid)
        r.status = record_pb2.RS_ACCESS_DENIED
        r.message = 'Denied'
        get_sf_rs = {
            'shared_folders': [{
                'shared_folder_uid': sf_uid,
                'records': [{
                    'record_uid': rec_uid,
                    'record_key': utils.base64_url_encode(b'\x06' * 32),
                }],
            }]
        }
        cmd = VerifySharedFoldersCommand()
        with mock.patch('keepercommander.commands.verify_records.api.communicate', return_value=get_sf_rs), \
             mock.patch('keepercommander.commands.verify_records.api.communicate_rest', return_value=rs), \
             mock.patch('keepercommander.commands.verify_records.user_choice', return_value='y'), \
             mock.patch('keepercommander.commands.verify_records.dump_report_data') as mock_report, \
             mock.patch('builtins.print'):
            cmd.execute(params)
        mock_report.assert_called_once()
        rows = mock_report.call_args[0][0]
        self.assertEqual(rows, [[rec_uid, 'RS_ACCESS_DENIED', 'Denied']])

    def test_success_convert3_response_reports_no_errors(self):
        rs = record_pb2.RecordsModifyResponse()
        rec_uid = utils.generate_uid()
        sf_uid = utils.generate_uid()
        params = _make_params()
        params.shared_folder_cache = {
            sf_uid: {
                'shared_folder_uid': sf_uid,
                'name_unencrypted': 'Shared',
                'shared_folder_key_unencrypted': b'\x04' * 32,
            }
        }
        params.record_cache = {
            rec_uid: {
                'version': 3,
                'revision': 1,
                'data': utils.base64_url_encode(b'data'),
                'record_key_unencrypted': b'\x05' * 32,
            }
        }
        r = rs.records.add()
        r.record_uid = utils.base64_url_decode(rec_uid)
        r.status = record_pb2.RS_SUCCESS
        get_sf_rs = {
            'shared_folders': [{
                'shared_folder_uid': sf_uid,
                'records': [{
                    'record_uid': rec_uid,
                    'record_key': utils.base64_url_encode(b'\x06' * 32),
                }],
            }]
        }
        cmd = VerifySharedFoldersCommand()
        with mock.patch('keepercommander.commands.verify_records.api.communicate', return_value=get_sf_rs), \
             mock.patch('keepercommander.commands.verify_records.api.communicate_rest', return_value=rs), \
             mock.patch('keepercommander.commands.verify_records.user_choice', return_value='y'), \
             mock.patch('keepercommander.commands.verify_records.dump_report_data') as mock_report, \
             mock.patch('builtins.print'):
            cmd.execute(params)
        mock_report.assert_not_called()
