import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from openpyxl import Workbook

from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
from app.services import authoring_workspace_table as table
from app.services.authoring_form_assembler import assemble_form_candidate
from app.services.authoring_form_service import AuthoringFormError
from app.services.table_prescription_material import prepare_table_prescriptions
from app.services.table_review_entry_service import frozen_source_table
from app.services.table_submission_codec import table_cells


class WorkspaceTableTests(unittest.TestCase):
    def _mapping(self):
        return dict(sheet='明细', header_rows=[1], data_start_row=2,
                    column_mapping={'编号': 'A', '数值': 'B'}, mapping_version='user-table-coordinates/v1')

    def _workbook(self, path):
        book = Workbook()
        book.active.title = '明细'
        for row in [('编号', '数值'), ('A', '通过'), ('', '=1+1'), ('=A2', '待核'), ('', '归属未知')]:
            book.active.append(row)
        book.save(path)
        book.close()

    def test_formula_does_not_hide_other_rows_or_become_an_original(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'rows.xlsx')
            self._workbook(path)
            file_id = str(uuid4())
            mapping = self._mapping()
            obj = prepare_table_prescriptions(path, file_id=file_id, **mapping, group_key_field='编号',
                group_continuation='previous', allow_partial=True)['objects']
            self.assertEqual([o['row_indices'] for o in obj], [[2, 3], [4], [5]])
            self.assertEqual([o['group_unknown'] for o in obj], [False, True, True])
            self.assertEqual(len(table_cells(obj[0])), 3)
            self.assertNotIn('=1+1', repr(obj))
            with patch('app.services.table_review_entry_service.file_path', return_value=path):
                marker = dict(inputs=dict(file=file_id, mapping=mapping))
                source = frozen_source_table(None, marker, obj[0], user_id='actor', is_admin=False)
                self.assertEqual(source['rows'][1]['cells'][0]['coordinate'], 'A3')
                self.assertNotIn('cell_ref', source['rows'][1]['cells'][1])
                obj[0]['unreadable_cells'][0]['anchor'] = 'B2'
                self.assertIsNone(frozen_source_table(None, marker, obj[0], user_id='actor', is_admin=False))
            with self.assertRaisesRegex(ValueError, 'formula_cell_requires_verified_value'):
                prepare_table_prescriptions(path, file_id=file_id, **mapping)

    def test_tsv_all_formula_has_file_identity_without_any_refs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'rows.tsv')
            path.write_text('编号\t数值\n=A1\t=B1\n', encoding='utf-8')
            mapping = {**self._mapping(), 'sheet': 'TSV'}
            obj, = prepare_table_prescriptions(path, file_id='asset', **mapping, allow_partial=True)['objects']
            self.assertEqual(obj['file_hash'], hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual(obj['cell_refs'], {})
            self.assertEqual(table_cells(obj), [])
            marker = dict(inputs=dict(file='asset', mapping=mapping))
            with patch('app.services.table_review_entry_service.file_path', return_value=path):
                source = frozen_source_table(None, marker, obj, user_id='actor', is_admin=False)
                self.assertEqual(len(source['rows'][0]['cells']), 2)
                self.assertTrue(all(cell['unreadable_reason'] for cell in source['rows'][0]['cells']))

    def test_workspace_receipt_reuses_group_identity_and_does_not_reuse_a_different_group(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'rows.xlsx')
            self._workbook(path)
            file_id = str(uuid4())
            form = AuthoringFormInput(name='核对', authoring_entry=AuthoringEntry(original_text='核对数值'))
            row = {'form_json': form.model_dump()}
            for domain in ('药品', '收费', '检验'):
                policy = table.InputPolicy(grouping='row', check_fields={'check_1': ['数值']}).model_dump(
                    mode='json', exclude_none=True)
                ws = dict(adapter_draft=dict(settings=dict(policy=policy)), materials={})
                args = dict(file_id=file_id, mapping=self._mapping())
                def act(action, payload):
                    return table.perform_action(None, row, ws, action, payload, request_id='request',
                                                base=None, user_id=domain, is_admin=False)[1]
                with patch('app.services.user_table_review.read_material',
                    side_effect=lambda conn, inputs, user_id, **kw: prepare_table_prescriptions(
                        path, file_id=inputs['file'], **inputs['mapping'], **kw)):
                    preview = act('preview_material', args)
                    selection = {**args, 'rows': [2], 'material_hash': preview['material_hash']}
                    first = act('confirm_material', selection)
                    repeated = act('confirm_material', {**selection, 'slot': 'secondary'})
                    other = act('confirm_material', {**selection, 'rows': [3]})
                    self.assertEqual(first, repeated)
                    self.assertNotEqual(first['material_id'], other['material_id'])
                    self.assertEqual(table.resolve_workspace_material(None, ws, first, user_id=domain), first)
                    with path.open('ab') as handle:
                        handle.write(b'\n')
                    with self.assertRaises(AuthoringFormError):
                        table.resolve_workspace_material(None, ws, first, user_id=domain)

    def test_confirmed_ledger_compiles_same_in_both_checker_modes(self):
        text = '逐行核对收费，检查数量是否有原值。'
        quote = '检查数量是否有原值。'
        form = AuthoringFormInput(name='收费核对', processing='table', input='表格', purpose='核对',
            checks=quote, output='逐项结论', authoring_entry=AuthoringEntry(original_text=text, route='table'))
        checks = [dict(check_id='check_1', label='数量', instruction=quote, source_quote=quote)]
        policy = table.InputPolicy(grouping='row', check_fields={'check_1': ['数量']}).model_dump(
            mode='json', exclude_none=True)
        args = dict(checks=checks, bundle_files=[], resources=[], author_text=text,
                    confirmed_checklist=dict(policy=policy, labels=table.LABELS))
        results = []
        for enabled in (False, True):
            with patch('app.services.authoring_form_assembler.authoring_enabled', return_value=enabled):
                spec = assemble_form_candidate(form, **args)['skill_spec']
                results.append(spec)
                self.assertNotIn('check_runner', spec)
                self.assertEqual(spec['system_prompt'], text)
                self.assertTrue(any(bundle['content'] == text for bundle in spec['bundle_files']))
        self.assertEqual(*results)

    def test_unknown_object_is_pending_and_does_not_enter_item_denominator(self):
        from app.services import check_items_batch_report as batch

        def entry(rows, *, unknown=False, gaps=()):
            obj = dict(row_indices=rows, unreadable_cells=[], group_unknown=unknown, gaps=list(gaps))
            return (dict(frozen_input_json=obj, attempt=0), {}, None, None)

        entries = [entry([2]), entry([3, 4], unknown=True), entry([5],
            gaps=[dict(reason='formula_cell_requires_verified_value', coordinate='B5')])]
        contract = dict(checks=[dict(check_id='check_1', label='数量')])
        with patch.object(batch, '_verified_report', return_value=(None, '无已核结果')):
            summary = batch._summarize(contract, entries)
        self.assertEqual(summary.counts['physical_rows'], 4)
        self.assertEqual(summary.counts['scope_unconfirmed_rows'], 2)
        self.assertEqual(summary.counts['expected_checks'], 2)
        self.assertEqual(summary.counts['unfinished'], 3)
        self.assertEqual(summary.counts['manual'], 2)
        self.assertEqual(summary.counts['clear'] + summary.counts['empty'] + summary.counts['out_of_scope'], 0)
        self.assertIn('B5', summary.objects[2][2])
        self.assertGreater(len(batch.workbook(summary)), 0)
        self.assertGreater(len(batch.document(summary)), 0)

    def test_custom_word_dispatch_and_reference_validation(self):
        from types import SimpleNamespace
        from app.services import batch_report_service as reports

        schema = dict(table_input_policy=dict(grouping='row'), author_shape={'kind': 'row'},
                      batch_report={'requirement': '栏目为检查结果'},
                      result_contract={'schema_version': 'check_items/v1', 'kind': 'table_review_report'})
        kind = reports._report_kind(schema, 'user_table_review/v1')
        self.assertEqual(kind, 'check_items')
        self.assertEqual(reports.report_identity({}, schema, kind=kind)['requirement'], '栏目为检查结果')
        self.assertEqual(reports._report_kind({k: v for k, v in schema.items() if k != 'table_input_policy'},
                                             'user_table_review/v1'), 'author')
        target = 'app.services.general_task_service._call_llm_with_tools'
        for indices in ([1], [2], [True]):
            with self.subTest(indices=indices), patch(target, return_value=dict(content=__import__('json').dumps(
                    dict(sections=[dict(title='检查结果', aspects=indices)])))):
                if indices == [1] and type(indices[0]) is int:
                    self.assertEqual(reports._check_items_sections('test', '栏目为检查结果',
                        SimpleNamespace(aspects=[['数量']]))[0], [('检查结果', (1,))])
                else:
                    with self.assertRaisesRegex(ValueError, 'batch_report_custom_sections_invalid'):
                        reports._check_items_sections('test', '栏目为检查结果', SimpleNamespace(aspects=[['数量']]))
