from unittest import TestCase, mock

from keepercommander import utils
from keepercommander.nested_share_folder import (
    common as nsf_common,
    folder_record_api,
    record_api,
    removal_api,
)
from keepercommander.proto import folder_pb2, record_pb2, record_sharing_pb2, remove_pb2


def _make_params(nsf_folder_records=None):
    params = mock.MagicMock()
    params.data_key = b'\x01' * 32
    params.nested_share_folder_records = nsf_folder_records or {}
    params.nested_share_folders = {}
    params.nested_share_records = {}
    params.record_cache = {}
    params.sync_data = False
    return params


def _make_remove_response(items=(), token=b''):
    rs = remove_pb2.RemoveResponse()
    if token:
        rs.confirmation_token = token
    for item in items:
        if len(item) == 3:
            uid_str, status, folder_uid_str = item
        else:
            uid_str, status = item
            folder_uid_str = ''
        r = rs.results.add()
        r.item_uid = utils.base64_url_decode(uid_str)
        if folder_uid_str:
            r.folder_uid = utils.base64_url_decode(folder_uid_str)
        r.status = status
    return rs


class TestRemoveRecordV3Hardening(TestCase):
    def test_unlink_requires_folder_uid(self):
        params = _make_params()
        ruid = utils.generate_uid()
        with self.assertRaises(ValueError):
            removal_api.remove_record_v3(params, [{
                'record_uid': ruid,
                'operation_type': 'unlink',
            }])

    def test_folder_trash_requires_folder_uid(self):
        params = _make_params()
        ruid = utils.generate_uid()
        with self.assertRaises(ValueError):
            removal_api.remove_record_v3(params, [{
                'record_uid': ruid,
                'operation_type': 'folder-trash',
            }])

    def test_owner_trash_rejects_omitted_folder_uid_for_nested_record(self):
        ruid = utils.generate_uid()
        fuid = utils.generate_uid()
        params = _make_params(nsf_folder_records={fuid: {ruid}})
        with self.assertRaises(ValueError):
            removal_api.remove_record_v3(params, [{
                'record_uid': ruid,
                'operation_type': 'owner-trash',
            }])

    def test_owner_trash_allows_omitted_folder_uid_for_root_record(self):
        ruid = utils.generate_uid()
        params = _make_params()
        preview_rs = _make_remove_response([(ruid, remove_pb2.REMOVE_STATUS_SUCCESS)], token=b'tok')
        confirm_rs = _make_remove_response([(ruid, remove_pb2.REMOVE_STATUS_SUCCESS)])
        with mock.patch('keepercommander.nested_share_folder.removal_api.api.communicate_rest',
                        side_effect=[preview_rs, confirm_rs]) as mock_comm:
            res = removal_api.remove_record_v3(params, [{
                'record_uid': ruid,
                'operation_type': 'owner-trash',
            }])
        self.assertTrue(res['confirmed'])
        self.assertEqual(mock_comm.call_args_list[0][0][1].records[0].folder_uid, b'')

    def test_empty_confirm_results_fails_closed(self):
        ruid = utils.generate_uid()
        fuid = utils.generate_uid()
        params = _make_params(nsf_folder_records={fuid: {ruid}})
        preview_rs = _make_remove_response([(ruid, remove_pb2.REMOVE_STATUS_SUCCESS)], token=b'tok')
        confirm_rs = _make_remove_response([])
        with mock.patch('keepercommander.nested_share_folder.removal_api.api.communicate_rest',
                        side_effect=[preview_rs, confirm_rs]):
            res = removal_api.remove_record_v3(params, [{
                'record_uid': ruid,
                'folder_uid': fuid,
                'operation_type': 'owner-trash',
            }])
        self.assertFalse(res['confirmed'])

    def test_failed_confirm_status_fails_closed(self):
        ruid = utils.generate_uid()
        fuid = utils.generate_uid()
        params = _make_params(nsf_folder_records={fuid: {ruid}})
        preview_rs = _make_remove_response([(ruid, remove_pb2.REMOVE_STATUS_SUCCESS)], token=b'tok')
        confirm_rs = _make_remove_response([(ruid, remove_pb2.REMOVE_STATUS_ACCESS_DENIED)])
        with mock.patch('keepercommander.nested_share_folder.removal_api.api.communicate_rest',
                        side_effect=[preview_rs, confirm_rs]):
            res = removal_api.remove_record_v3(params, [{
                'record_uid': ruid,
                'folder_uid': fuid,
                'operation_type': 'owner-trash',
            }])
        self.assertFalse(res['confirmed'])

    def test_empty_preview_results_skips_confirm(self):
        ruid = utils.generate_uid()
        fuid = utils.generate_uid()
        params = _make_params(nsf_folder_records={fuid: {ruid}})
        preview_rs = _make_remove_response([], token=b'tok')
        with mock.patch('keepercommander.nested_share_folder.removal_api.api.communicate_rest',
                        return_value=preview_rs) as mock_comm:
            res = removal_api.remove_record_v3(params, [{
                'record_uid': ruid,
                'folder_uid': fuid,
                'operation_type': 'owner-trash',
            }])
        self.assertFalse(res['confirmed'])
        self.assertEqual(mock_comm.call_count, 1)

    def test_batch_same_record_duplicate_folder_confirm_fails_closed(self):
        ruid = utils.generate_uid()
        f1 = utils.generate_uid()
        f2 = utils.generate_uid()
        params = _make_params(nsf_folder_records={f1: {ruid}, f2: {ruid}})
        preview_rs = _make_remove_response([
            (ruid, remove_pb2.REMOVE_STATUS_SUCCESS, f1),
            (ruid, remove_pb2.REMOVE_STATUS_SUCCESS, f2),
        ], token=b'tok')
        confirm_rs = _make_remove_response([
            (ruid, remove_pb2.REMOVE_STATUS_SUCCESS, f1),
            (ruid, remove_pb2.REMOVE_STATUS_SUCCESS, f1),
        ])
        with mock.patch('keepercommander.nested_share_folder.removal_api.api.communicate_rest',
                        side_effect=[preview_rs, confirm_rs]) as mock_comm:
            res = removal_api.remove_record_v3(params, [
                {'record_uid': ruid, 'folder_uid': f1, 'operation_type': 'unlink'},
                {'record_uid': ruid, 'folder_uid': f2, 'operation_type': 'unlink'},
            ])
        self.assertFalse(res['confirmed'])
        self.assertEqual(mock_comm.call_count, 2)

    def test_batch_same_record_duplicate_folder_preview_skips_confirm(self):
        ruid = utils.generate_uid()
        f1 = utils.generate_uid()
        f2 = utils.generate_uid()
        params = _make_params(nsf_folder_records={f1: {ruid}, f2: {ruid}})
        preview_rs = _make_remove_response([
            (ruid, remove_pb2.REMOVE_STATUS_SUCCESS, f1),
            (ruid, remove_pb2.REMOVE_STATUS_SUCCESS, f1),
        ], token=b'tok')
        with mock.patch('keepercommander.nested_share_folder.removal_api.api.communicate_rest',
                        return_value=preview_rs) as mock_comm:
            res = removal_api.remove_record_v3(params, [
                {'record_uid': ruid, 'folder_uid': f1, 'operation_type': 'unlink'},
                {'record_uid': ruid, 'folder_uid': f2, 'operation_type': 'unlink'},
            ])
        self.assertFalse(res['confirmed'])
        self.assertEqual(mock_comm.call_count, 1)

    def test_batch_same_record_omitted_folder_uid_fails_closed(self):
        ruid = utils.generate_uid()
        f1 = utils.generate_uid()
        f2 = utils.generate_uid()
        params = _make_params(nsf_folder_records={f1: {ruid}, f2: {ruid}})
        preview_rs = _make_remove_response([
            (ruid, remove_pb2.REMOVE_STATUS_SUCCESS, f1),
            (ruid, remove_pb2.REMOVE_STATUS_SUCCESS, f2),
        ], token=b'tok')
        confirm_rs = _make_remove_response([
            (ruid, remove_pb2.REMOVE_STATUS_SUCCESS, ''),
            (ruid, remove_pb2.REMOVE_STATUS_SUCCESS, ''),
        ])
        with mock.patch('keepercommander.nested_share_folder.removal_api.api.communicate_rest',
                        side_effect=[preview_rs, confirm_rs]):
            res = removal_api.remove_record_v3(params, [
                {'record_uid': ruid, 'folder_uid': f1, 'operation_type': 'unlink'},
                {'record_uid': ruid, 'folder_uid': f2, 'operation_type': 'unlink'},
            ])
        self.assertFalse(res['confirmed'])

    def test_batch_same_record_partial_omitted_folder_uid_fails_closed(self):
        ruid = utils.generate_uid()
        f1 = utils.generate_uid()
        f2 = utils.generate_uid()
        params = _make_params(nsf_folder_records={f1: {ruid}, f2: {ruid}})
        preview_rs = _make_remove_response([
            (ruid, remove_pb2.REMOVE_STATUS_SUCCESS, f1),
            (ruid, remove_pb2.REMOVE_STATUS_SUCCESS, f2),
        ], token=b'tok')
        confirm_rs = _make_remove_response([
            (ruid, remove_pb2.REMOVE_STATUS_SUCCESS, f1),
            (ruid, remove_pb2.REMOVE_STATUS_SUCCESS, ''),
        ])
        with mock.patch('keepercommander.nested_share_folder.removal_api.api.communicate_rest',
                        side_effect=[preview_rs, confirm_rs]):
            res = removal_api.remove_record_v3(params, [
                {'record_uid': ruid, 'folder_uid': f1, 'operation_type': 'unlink'},
                {'record_uid': ruid, 'folder_uid': f2, 'operation_type': 'unlink'},
            ])
        self.assertFalse(res['confirmed'])

    def test_batch_same_record_matching_folders_confirmed_true(self):
        ruid = utils.generate_uid()
        f1 = utils.generate_uid()
        f2 = utils.generate_uid()
        params = _make_params(nsf_folder_records={f1: {ruid}, f2: {ruid}})
        preview_rs = _make_remove_response([
            (ruid, remove_pb2.REMOVE_STATUS_SUCCESS, f1),
            (ruid, remove_pb2.REMOVE_STATUS_SUCCESS, f2),
        ], token=b'tok')
        confirm_rs = _make_remove_response([
            (ruid, remove_pb2.REMOVE_STATUS_SUCCESS, f2),
            (ruid, remove_pb2.REMOVE_STATUS_SUCCESS, f1),
        ])
        with mock.patch('keepercommander.nested_share_folder.removal_api.api.communicate_rest',
                        side_effect=[preview_rs, confirm_rs]):
            res = removal_api.remove_record_v3(params, [
                {'record_uid': ruid, 'folder_uid': f1, 'operation_type': 'unlink'},
                {'record_uid': ruid, 'folder_uid': f2, 'operation_type': 'unlink'},
            ])
        self.assertTrue(res['confirmed'])

    def test_single_nested_record_omitted_folder_uid_preserved(self):
        ruid = utils.generate_uid()
        f1 = utils.generate_uid()
        params = _make_params(nsf_folder_records={f1: {ruid}})
        preview_rs = _make_remove_response([(ruid, remove_pb2.REMOVE_STATUS_SUCCESS)], token=b'tok')
        confirm_rs = _make_remove_response([(ruid, remove_pb2.REMOVE_STATUS_SUCCESS)])
        with mock.patch('keepercommander.nested_share_folder.removal_api.api.communicate_rest',
                        side_effect=[preview_rs, confirm_rs]):
            res = removal_api.remove_record_v3(params, [
                {'record_uid': ruid, 'folder_uid': f1, 'operation_type': 'owner-trash'},
            ])
        self.assertTrue(res['confirmed'])

    def test_single_nested_record_mismatched_folder_uid_fails_closed(self):
        ruid = utils.generate_uid()
        f1 = utils.generate_uid()
        f2 = utils.generate_uid()
        params = _make_params(nsf_folder_records={f1: {ruid}})
        preview_rs = _make_remove_response([(ruid, remove_pb2.REMOVE_STATUS_SUCCESS, f1)], token=b'tok')
        confirm_rs = _make_remove_response([(ruid, remove_pb2.REMOVE_STATUS_SUCCESS, f2)])
        with mock.patch('keepercommander.nested_share_folder.removal_api.api.communicate_rest',
                        side_effect=[preview_rs, confirm_rs]):
            res = removal_api.remove_record_v3(params, [
                {'record_uid': ruid, 'folder_uid': f1, 'operation_type': 'unlink'},
            ])
        self.assertFalse(res['confirmed'])

    def test_record_results_confirm_all_none_folder_uid_handling(self):
        ruid = utils.generate_uid()
        f1 = utils.generate_uid()
        f2 = utils.generate_uid()
        # Repeated record across multiple folders with folder_uid=None fails closed.
        self.assertFalse(removal_api._record_results_confirm_all(
            [
                {'record_uid': ruid, 'folder_uid': f1, 'status': 'REMOVE_STATUS_SUCCESS'},
                {'record_uid': ruid, 'folder_uid': None, 'status': 'REMOVE_STATUS_SUCCESS'},
            ],
            [(ruid, f1), (ruid, f2)],
        ))
        # Single-item with folder_uid=None stays allowed when record_uid is unambiguous.
        self.assertTrue(removal_api._record_results_confirm_all(
            [{'record_uid': ruid, 'folder_uid': None, 'status': 'REMOVE_STATUS_SUCCESS'}],
            [(ruid, f1)],
        ))


class TestRemoveFolderV3Hardening(TestCase):
    def test_empty_confirm_results_fails_closed(self):
        fuid = utils.generate_uid()
        params = _make_params()
        preview_rs = _make_remove_response([(fuid, remove_pb2.REMOVE_STATUS_SUCCESS)], token=b'tok')
        confirm_rs = _make_remove_response([])
        with mock.patch('keepercommander.nested_share_folder.removal_api.api.communicate_rest',
                        side_effect=[preview_rs, confirm_rs]):
            res = removal_api.remove_folder_v3(params, [{
                'folder_uid': fuid,
                'operation_type': 'folder-trash',
            }])
        self.assertFalse(res['confirmed'])

    def test_success_confirm_results_confirmed_true(self):
        fuid = utils.generate_uid()
        params = _make_params()
        preview_rs = _make_remove_response([(fuid, remove_pb2.REMOVE_STATUS_SUCCESS)], token=b'tok')
        confirm_rs = _make_remove_response([(fuid, remove_pb2.REMOVE_STATUS_SUCCESS)])
        with mock.patch('keepercommander.nested_share_folder.removal_api.api.communicate_rest',
                        side_effect=[preview_rs, confirm_rs]):
            res = removal_api.remove_folder_v3(params, [{
                'folder_uid': fuid,
                'operation_type': 'folder-trash',
            }])
        self.assertTrue(res['confirmed'])


class TestNSFEmptyResultHelpers(TestCase):
    def test_parse_folder_access_result_empty_fails_closed(self):
        rs = folder_pb2.FolderAccessResponse()
        parsed = nsf_common.parse_folder_access_result(rs, 'f1', 'u1', 'Done')
        self.assertFalse(parsed['success'])
        self.assertEqual(parsed['status'], 'NO_RESULTS')

    def test_parse_folder_record_response_empty_fails_closed(self):
        rs = folder_pb2.FolderRecordUpdateResponse()
        parsed = folder_record_api._parse_folder_record_response(rs, 'f1', 'r1', 'Done')
        self.assertFalse(parsed['success'])
        self.assertEqual(parsed['status'], 'NO_RESULTS')

    def test_move_record_v3_empty_remove_response_fails_closed(self):
        ruid = utils.generate_uid()
        f1 = utils.generate_uid()
        f2 = utils.generate_uid()
        params = _make_params()
        empty_rs = folder_pb2.FolderRecordUpdateResponse()
        with mock.patch('keepercommander.sync_down.sync_down'), \
             mock.patch('keepercommander.nested_share_folder.folder_record_api.resolve_folder_identifier',
                        side_effect=[f1, f2]), \
             mock.patch('keepercommander.nested_share_folder.folder_record_api.folder_record_update_v3',
                        return_value=empty_rs):
            res = folder_record_api.move_record_v3(params, ruid, from_folder_uid=f1, to_folder_uid=f2)
        self.assertFalse(res['success'])

    def test_move_record_v3_empty_add_response_fails_closed(self):
        ruid = utils.generate_uid()
        f2 = utils.generate_uid()
        params = _make_params()
        empty_rs = folder_pb2.FolderRecordUpdateResponse()
        with mock.patch('keepercommander.sync_down.sync_down'), \
             mock.patch('keepercommander.nested_share_folder.folder_record_api.resolve_folder_identifier',
                        return_value=f2), \
             mock.patch('keepercommander.nested_share_folder.folder_record_api.get_record_key',
                        return_value=b'\x02' * 32), \
             mock.patch('keepercommander.nested_share_folder.folder_record_api.get_record_key_type',
                        return_value=folder_pb2.encrypted_by_data_key_gcm), \
             mock.patch('keepercommander.nested_share_folder.folder_record_api.get_folder_key',
                        return_value=b'\x03' * 32), \
             mock.patch('keepercommander.nested_share_folder.folder_record_api.encrypt_record_key_for_folder',
                        return_value=(b'enc', folder_pb2.encrypted_by_data_key_gcm)), \
             mock.patch('keepercommander.nested_share_folder.folder_record_api.folder_record_update_v3',
                        return_value=empty_rs):
            res = folder_record_api.move_record_v3(params, ruid, from_folder_uid=None, to_folder_uid=f2)
        self.assertFalse(res['success'])

    def test_manage_folder_records_batch_empty_response_fails_closed(self):
        fuid = utils.generate_uid()
        ruid = utils.generate_uid()
        params = _make_params()
        empty_rs = folder_pb2.FolderRecordUpdateResponse()
        with mock.patch('keepercommander.nested_share_folder.folder_record_api.resolve_folder_identifier',
                        return_value=fuid), \
             mock.patch('keepercommander.nested_share_folder.folder_record_api.get_folder_key',
                        return_value=b'\x03' * 32), \
             mock.patch('keepercommander.nested_share_folder.folder_record_api.folder_record_update_v3',
                        return_value=empty_rs):
            results = folder_record_api.manage_folder_records_batch_v3(
                params, fuid, records_to_remove=[ruid])
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0]['success'])
        self.assertEqual(results[0]['status'], 'NO_RESULTS')

    def test_share_record_v3_empty_response_fails_closed(self):
        params = _make_params()
        empty_rs = record_sharing_pb2.Response()
        with mock.patch('keepercommander.nested_share_folder.record_api._build_share_permissions',
                        return_value=record_sharing_pb2.Permissions()), \
             mock.patch('keepercommander.nested_share_folder.record_api.api.communicate_rest',
                        return_value=empty_rs):
            res = record_api.share_record_v3(params, utils.generate_uid(), 'u@example.com', 1)
        self.assertFalse(res['success'])

    def test_update_record_share_v3_empty_response_fails_closed(self):
        ruid = utils.generate_uid()
        params = _make_params()
        empty_rs = record_sharing_pb2.Response()
        with mock.patch('keepercommander.sync_down.sync_down'), \
             mock.patch('keepercommander.nested_share_folder.record_api.get_record_from_cache',
                        return_value={'record_uid': ruid}), \
             mock.patch('keepercommander.nested_share_folder.record_api._build_share_permissions',
                        return_value=record_sharing_pb2.Permissions()), \
             mock.patch('keepercommander.nested_share_folder.record_api.api.communicate_rest',
                        return_value=empty_rs):
            res = record_api.update_record_share_v3(params, ruid, 'u@example.com', access_role_type=1)
        self.assertFalse(res['success'])

    def test_transfer_record_ownership_v3_empty_response_fails_closed(self):
        ruid = utils.generate_uid()
        params = _make_params()
        empty_rs = record_pb2.RecordsOnwershipTransferResponse()
        with mock.patch('keepercommander.sync_down.sync_down'), \
             mock.patch('keepercommander.nested_share_folder.record_api._build_transfer_record',
                        return_value=record_pb2.TransferRecord()), \
             mock.patch('keepercommander.nested_share_folder.record_api.api.communicate_rest',
                        return_value=empty_rs):
            res = record_api.transfer_record_ownership_v3(params, ruid, 'new@example.com')
        self.assertFalse(res['success'])

    def test_transfer_records_ownership_batch_v3_empty_response_fails_closed(self):
        ruid = utils.generate_uid()
        params = _make_params()
        empty_rs = record_pb2.RecordsOnwershipTransferResponse()
        with mock.patch('keepercommander.sync_down.sync_down'), \
             mock.patch('keepercommander.nested_share_folder.record_api._build_transfer_record',
                        return_value=record_pb2.TransferRecord()), \
             mock.patch('keepercommander.nested_share_folder.record_api.api.communicate_rest',
                        return_value=empty_rs):
            res = record_api.transfer_records_ownership_batch_v3(
                params, [{'record_uid': ruid, 'new_owner_email': 'new@example.com'}])
        self.assertFalse(res['success'])

    def test_batch_update_record_shares_recreate_empty_revoke_fails_closed(self):
        ruid = utils.generate_uid()
        params = _make_params()
        empty_rs = record_sharing_pb2.Response()
        with mock.patch('keepercommander.sync_down.sync_down'), \
             mock.patch('keepercommander.nested_share_folder.record_api._build_revoke_permission',
                        return_value=record_sharing_pb2.Permissions()), \
             mock.patch('keepercommander.nested_share_folder.record_api._communicate_share',
                        return_value=empty_rs), \
             mock.patch('keepercommander.nested_share_folder.record_api.batch_create_record_shares_v3') as mock_create:
            outcomes = record_api.batch_update_record_shares_v3(
                params,
                [{'record_uid': ruid, 'email': 'u@example.com', 'access_role_type': 1}],
                expiration_timestamp=1900000000000,
            )
        mock_create.assert_not_called()
        self.assertEqual(len(outcomes), 1)
        self.assertFalse(outcomes[0][1]['success'])
