"""Cutover gates for the signed cell-text operation only."""
from contextlib import ExitStack
from copy import deepcopy
import hashlib
import unittest
from unittest.mock import MagicMock, patch

from app.retrieval import vector_qdrant
from app.services import canonical_ingest_service as canonical
from app.services import document_ingest_contract as contract
from app.services import document_local_table_repair as local
from app.services import document_page_text_repair_service as page
from app.services import document_table_cell_readback as readback
from app.services.document_structure_repair_service import DocumentStructureRepairError
from backend.tests.unit.test_canonical_ingest_v3 import _projection


class StrictReadbackTests(unittest.TestCase):
    def test_actual_rows_and_vector_readback(self):
        projection = {'source_document_id': 'doc', 'parse_run_id': 'parse', 'projection_id': 'projection',
                      'projection_hash': 'projection-hash', 'semantic_parents': [], 'chunks': [
                          {'chunk_id': 'c', 'evidence_text': 'm²', 'search_text': 'dose m²',
                           'evidence_text_hash': 'e', 'search_text_hash': 's', 'source_ref': {'cell_ids': ['cell']}}]}
        ir = {'ir_hash': 'ir-hash', 'parse_run_id': 'parse', 'tables': [], 'table_cells': []}
        local_rows, pg = readback.expected_chunk_rows(projection, 'token')
        local_rows[0]['projection_status'] = 'staged'
        pg[0].update(is_searchable=False, lifecycle_status='staged', retrieval_tier='canonical')
        point = {'id': int(hashlib.sha1(b'c').hexdigest()[:15], 16), 'vector': [1.0], 'payload': {
            'chunk_id': 'c', 'doc_id': 'doc', 'run_id': 'parse', 'projection_id': 'projection',
            'source_scope': 'kb', 'projection_write_token': 'token', 'text_hash': 'e',
            'evidence_text_hash': 'e', 'search_text_hash': 's', 'source_ref': {'cell_ids': ['cell']}}}
        scenarios = [
            ('valid', None, None, None, [point]),
            ('local literal', 'local', {'search_text': 'dose m3'}, 'readback_literal_changed', [point]),
            ('pg literal', 'pg', {'search_text': 'dose m3'}, 'readback_literal_changed', [point]),
            ('fts', 'lexical', {'matches': False}, 'readback_tsvector_changed', [point]),
            ('early searchable', 'pg', {'is_searchable': True}, 'readback_search_state_changed', [point]),
            ('wrong lifecycle', 'pg', {'lifecycle_status': 'active'}, 'readback_search_state_changed', [point]),
            ('qdrant disabled', None, None, 'vector_readback_unavailable', None),
            ('qdrant empty', None, None, 'vector_readback_changed', []),
            ('qdrant inaccessible', None, None, 'vector_readback_unavailable', RuntimeError('unavailable')),
            ('wrong qdrant token', None, None, 'vector_readback_changed',
             [{**point, 'payload': {**point['payload'], 'projection_write_token': 'other'}}]),
        ]
        for name, target, changes, error, points in scenarios:
            with self.subTest(name=name), ExitStack() as stack:
                rows = {'local': deepcopy(local_rows), 'pg': deepcopy(pg), 'lexical': [{'chunk_id': 'c', 'matches': True}]}
                if target:
                    rows[target][0].update(changes)
                def fetch(_conn, sql, params):
                    if 'document_tables' in sql or 'document_table_cells' in sql:
                        return []
                    if 'kb_chunks' in sql:
                        self.assertEqual(params, ('projection',))
                        return rows['local']
                    if 'unnest' in sql:
                        self.assertEqual(params[0], ['c'])
                        self.assertEqual(params[2], 'projection')
                        return rows['lexical']
                    self.assertEqual(params, ('projection',))
                    return rows['pg']
                stack.enter_context(patch.object(page, '_projection_record', return_value={'write_token': 'token', 'chunk_count': 1, 'parent_count': 0}))
                stack.enter_context(patch.object(page, '_load_ir', return_value={'document_ir': ir, 'raw_artifact_hash': 'raw'}))
                stack.enter_context(patch.object(page, '_load_projection', return_value=projection))
                stack.enter_context(patch.object(readback, 'fetch_all', side_effect=fetch))
                vector = stack.enter_context(patch.object(vector_qdrant, 'read_qdrant_projection_points'))
                if isinstance(points, Exception):
                    vector.side_effect = points
                else:
                    vector.return_value = points
                args = (MagicMock(), 'doc', 'parse', 'projection')
                if error:
                    with self.assertRaisesRegex(DocumentStructureRepairError, error):
                        readback.read_pair(*args, state='verified', expected_projection=projection)
                else:
                    self.assertEqual(readback.read_pair(*args, state='verified')['chunk_count'], 1)
                    vector.assert_called_once_with('projection', expected_count=1)

    def test_qdrant_scroll_requires_actual_vectors_and_unfiltered_token_scope(self):
        settings = MagicMock(vector_backend='qdrant', qdrant_url='http://localhost:6333', qdrant_collection='docs')
        schema = (200, {'result': {'config': {'params': {'vectors': {'size': 2}}}}})
        def response(points, offset=None):
            return (200, {'result': {'points': points, 'next_page_offset': offset}})
        points = [{'id': 1, 'vector': [1.0, 2.0]}, {'id': 2, 'vector': [3.0, 4.0]}]
        with patch.object(vector_qdrant, 'get_settings', return_value=settings), patch.object(
            vector_qdrant, '_qdrant_request', side_effect=[schema, response(points[:1], 2), response(points[1:])]
        ) as http:
            self.assertEqual(vector_qdrant.read_qdrant_projection_points('p', expected_count=2), points)
            payload = http.call_args_list[1].args[2]
            self.assertEqual(payload['filter'], {'must': [{'key': 'projection_id', 'match': {'value': 'p'}}]})
            self.assertIs(payload['with_vector'], True)
            self.assertIs(payload['with_payload'], True)
        with patch.object(vector_qdrant, 'get_settings', return_value=settings), patch.object(
            vector_qdrant, '_qdrant_request', side_effect=[schema, response([{'id': 1, 'vector': [1.0]}])]
        ):
            with self.assertRaisesRegex(RuntimeError, 'schema mismatch'):
                vector_qdrant.read_qdrant_projection_points('p', expected_count=1)


class CellTextCutoverTests(unittest.TestCase):
    def setUp(self):
        self.conn = MagicMock()
        self.old = dict(parse_run_id='old-parse', projection_id='old-proj', ir_hash='old-ir',
                        projection_hash='old-hash', write_token='old-token', chunk_count=1, raw_artifact_hash='raw')
        self.new = dict(parse_run_id='prun-1', projection_id='drp-1', ir_hash='new-ir',
                        projection_hash='new-hash', write_token='new-token', chunk_count=1, raw_artifact_hash='raw')
        self.old_pair = {k: self.old[k] for k in ('parse_run_id', 'projection_id')}
        self.new_pair = {k: self.new[k] for k in ('parse_run_id', 'projection_id')}
        self.fence = dict(request_id='req', lease_owner_token='owner', lease_epoch=2)
        self.request = dict(request_id='req', expected_old_active_parse_run_id='old-parse',
                            expected_old_active_retrieval_projection_id='old-proj', target_parse_run_id='prun-1',
                            target_projection_id='drp-1', structure_repair_id='repair',
                            operation_kind=contract.OPERATION_STRUCTURE_REPAIR)
        self.pre = {'old': self.old, 'new': self.new}

    def test_pre_gate_blocks_before_retiring_or_making_searchable_and_defers_success(self):
        projection = _projection()
        target = {**projection, 'status': 'verified', 'write_token': 'new-token',
                  'chunk_count': len(projection['chunks']), 'parent_count': len(projection['semantic_parents'])}
        payload = {'schema_version': local.VERSION, 'edit': {'operation': local.cell_text.OPERATION},
                   'base': {'base_projection_hash': 'old-hash', 'base_document_ir_hash': 'old-ir', 'raw_artifact_hash': 'raw'}}
        def fetch(_conn, sql, params=()):
            if 'FROM kb_documents' in sql:
                return {'active_parse_run_id': 'old-parse', 'active_retrieval_projection_id': 'old-proj',
                        'current_ingest_request_id': 'req'}
            if 'FROM document_retrieval_projections' in sql:
                return target
            if 'FROM document_structure_annotations' in sql:
                return {'status': 'verified'}
            if 'FROM document_structure_repairs' in sql:
                return {'repair_kind': 'table', 'repair_payload_json': payload}
            if 'COUNT(*) AS n FROM kb_chunks' in sql:
                return {'n': len(projection['chunks'])}
            return None
        for code in ('readback_literal_changed', 'readback_tsvector_changed', 'vector_readback_unavailable', None):
            with self.subTest(code=code), ExitStack() as stack:
                for obj, name, value in ((canonical, 'fetch_one', None), (canonical, '_load_document', {}),
                                         (canonical.requests, 'assert_lease', self.request),
                                         (canonical.requests, 'load_stage_receipts', {}),
                                         (canonical, '_verify_three_way_v3', {}), (contract, 'replay_stage_receipt', {}),
                                         (local, 'guard_activation', {})):
                    mock = stack.enter_context(patch.object(obj, name, return_value=value))
                    if name == 'fetch_one':
                        mock.side_effect = fetch
                stack.enter_context(patch('app.services.text_supplement_service.guard_activation'))
                stack.enter_context(patch('app.services.document_identity_service.refresh_after_activation'))
                stack.enter_context(patch('app.services.document_distillation_lifecycle_service.reconcile_reuploaded_source_document', return_value={}))
                searchable = stack.enter_context(patch('app.retrieval.pg_fts.set_retrieval_chunks_searchable_by_run', return_value=len(projection['chunks'])))
                reads = stack.enter_context(patch.object(readback, 'read_pair', side_effect=[
                    self.old, DocumentStructureRepairError('local_table_cell_' + code) if code else self.new]))
                retire = stack.enter_context(patch.object(canonical, '_supersede_active_projection'))
                execute = stack.enter_context(patch.object(canonical, 'execute'))
                stage = stack.enter_context(patch.object(canonical.requests, 'record_stage'))
                finish = stack.enter_context(patch.object(canonical.requests, 'finish_request_fenced'))
                args = dict(**self.fence, doc_id='doc-1', parse_run_id='prun-1', projection=projection,
                            write_token='new-token', warning_codes=[], graph_status='not_applicable')
                if code:
                    with self.assertRaisesRegex(canonical.CanonicalIngestError, code):
                        canonical.activate_projection_pair(self.conn, **args)
                    retire.assert_not_called()
                    searchable.assert_not_called()
                    execute.assert_not_called()
                else:
                    result = canonical.activate_projection_pair(self.conn, **args)
                    self.assertEqual(result['cell_text_readback'], self.pre)
                    retire.assert_called_once()
                    searchable.assert_called_once()
                    self.assertEqual(stage.call_args.kwargs['outputs']['cell_text_pre_cutover_readback'], self.pre)
                finish.assert_not_called()
                self.assertEqual([c.kwargs['state'] for c in reads.call_args_list], ['active', 'verified'])

    def run_post(self, pairs, reads):
        inputs = {'expected_old_parse_run_id': 'old-parse', 'expected_old_projection_id': 'old-proj',
                  'target_parse_run_id': 'prun-1', 'target_projection_id': 'drp-1'}
        receipt = contract.stage_receipt(stage=contract.STAGE_ACTIVATED, **self.fence, inputs=inputs,
            outputs={'cell_text_pre_cutover_readback': self.pre, 'availability_state': 'ready'}, completed_at='now')
        with ExitStack() as stack:
            stack.enter_context(patch.object(canonical.requests, 'assert_lease', return_value=self.request))
            stack.enter_context(patch.object(canonical.requests, 'load_stage_receipts', return_value={contract.STAGE_ACTIVATED: receipt}))
            stack.enter_context(patch.object(canonical, '_locked_active_pair', side_effect=pairs))
            verify = stack.enter_context(patch.object(readback, 'verify_retained_pair', side_effect=reads))
            rollback = stack.enter_context(patch.object(canonical, 'rollback_active_projection_pair'))
            record = stack.enter_context(patch.object(canonical.requests, 'record_stage'))
            finish = stack.enter_context(patch.object(canonical.requests, 'finish_request_fenced'))
            result = canonical._cell_text_post_cutover(self.conn, doc_id='doc-1', request_id='req', owner_token='owner', lease_epoch=2)
            return result, verify, rollback, record, finish

    def test_post_cutover_success_reads_new_active_and_old_retained_before_final_success(self):
        result, verify, rollback, record, finish = self.run_post([self.new_pair], [self.new, self.old])
        self.assertEqual(result['status'], 'success')
        self.assertEqual([(c.args[2], c.kwargs['state']) for c in verify.call_args_list],
                         [(self.new, 'active'), (self.old, 'superseded')])
        rollback.assert_not_called()
        self.assertEqual(record.call_args.kwargs['outputs']['cell_text_post_cutover_readback'], self.pre)
        self.assertEqual(finish.call_args.kwargs['status'], contract.REQUEST_SUCCESS)

    def test_post_cutover_failure_rolls_back_only_exact_pair_and_rechecks(self):
        failure = DocumentStructureRepairError('local_table_cell_readback_tsvector_changed')
        result, verify, rollback, _, finish = self.run_post(
            [self.new_pair, self.new_pair, self.old_pair], [failure, self.old, self.old, self.old])
        rollback.assert_called_once_with(self.conn, doc_id='doc-1', target_parse_run_id='old-parse',
            target_projection_id='old-proj', expected_current_active_parse_run_id='prun-1',
            expected_current_active_projection_id='drp-1')
        self.assertEqual([c.kwargs['state'] for c in verify.call_args_list], ['active', 'superseded', 'active', 'active'])
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['actual_pair'], self.old_pair)
        self.assertEqual(result['rollback_status'], 'restored_and_verified')
        self.assertEqual(finish.call_args.kwargs['status'], contract.REQUEST_FAILED)

    def test_post_cutover_third_party_advance_is_preserved(self):
        third = {'parse_run_id': 'third-parse', 'projection_id': 'third-proj'}
        failure = DocumentStructureRepairError('local_table_cell_vector_readback_unavailable')
        result, _, rollback, _, _ = self.run_post([self.new_pair, third], [failure])
        rollback.assert_not_called()
        self.assertEqual(result['actual_pair'], third)
        self.assertEqual(result['rollback_status'], 'skipped_active_pair_changed')

    def test_post_cutover_unavailable_old_pair_refuses_rollback(self):
        failure = DocumentStructureRepairError('local_table_cell_vector_readback_unavailable')
        result, _, rollback, _, _ = self.run_post([self.new_pair] * 3, [failure, failure])
        rollback.assert_not_called()
        self.assertEqual(result['actual_pair'], self.new_pair)
        self.assertIn('rollback_or_readback_failed', result['rollback_status'])
