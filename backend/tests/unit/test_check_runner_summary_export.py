"""Synthetic accounting, saved reports, exports and exact-version trial state."""
from copy import deepcopy
from io import BytesIO
import unittest
from unittest.mock import patch
import json
import uuid
import tempfile
from pathlib import Path
from types import SimpleNamespace

from openpyxl import load_workbook
from app.services.check_runner import report
from backend.tests.unit.test_check_runner_report import sample


def item(index, state='success', value=None, unassigned=False):
    row = index + 2
    value = deepcopy(value)
    if value:
        value['binding']['table_ref'].update(item_key=f'item{index}', row_indices=[row])
        value['units'][0]['source'] = dict(file_id='file1', file_hash='hash1', sheet='表1', row=row)
    return dict(item_index=index, item_key=f'item{index}', group_key=None if unassigned else f'组{index}',
        row_indices=[row], rows=[dict(row=row, fields={'名称': f'名称{index}'})],
        gaps=[dict(reason='group_key_missing', row=row)] if unassigned else [],
        execution_status=state, status=state, tool_calls=[], deliveries=[],
        result=dict(verdict='已通过', findings=[], check_runner_report=value) if value else None)


def projection():
    partial = sample()
    partial['cells'][0].update(code='not_checked', code_label='未检查', gap='not_submitted', gap_label='未提交')
    partial['checks'].append(dict(check_id='c2', label='检查二', scope_id='s1'))
    partial['cells'].append(dict(sample()['cells'][0], check_id='c2'))
    pending = sample()
    pending['units'][0].update(status='pending', scope_ids=[])
    pending['coverage']['scope_pending'] = ['u1']
    pending['cells'] = []
    zero = sample()
    zero['units'][0]['scope_ids'] = []
    zero['cells'] = []
    return dict(kind='user_table_review/v1', status='running', items=[
        item(0, unassigned=True), item(1, 'pending'), item(2, 'running'), item(3, 'failed'),
        item(4, 'failed', partial), item(5, value=pending), item(6, value=zero), item(7, value=sample())])


class SummaryExportTests(unittest.TestCase):
    def test_complete_zero_manual_and_unavailable_pairs_are_separate(self):
        p = dict(items=[item(0, value=sample())])
        self.assertEqual(report.table_summary(p)['status'], 'complete')
        value = p['items'][0]['result']['check_runner_report']
        value['pairs'] = [dict(status='db_unavailable', source=None)]
        summary = report.table_summary(p)
        self.assertEqual(summary['pairs']['counts']['db_unavailable'], 1)
        self.assertNotEqual(summary['status'], 'complete')
        value['cells'][0].update(code='manual_required', code_label='需人工')
        self.assertEqual(report.table_summary(p)['cells']['manual_required'], 1)
        value['pairs'] = []; value['cells'] = []; value['units'][0]['scope_ids'] = []
        summary = report.table_summary(p)
        self.assertEqual(summary['zero_cell_objects'], 1)
        self.assertEqual(summary['cells']['expected'], 0)
        self.assertEqual(summary['status'], 'complete')

    def test_frozen_rows_conserve_and_known_cells_do_not_expand(self):
        value = report.table_summary(projection())
        self.assertEqual(value['rows'], dict(total=8, unassigned=1, unchecked=3,
            scope_pending=1, included=2, reference=1))
        self.assertEqual(sum(v for k, v in value['rows'].items() if k != 'total'), 8)
        self.assertEqual(value['cells']['expected'], 3)
        self.assertEqual(value['cells']['judged'], 2)
        self.assertEqual(value['cells']['not_checked'], 1)
        self.assertEqual(value['cells']['technical_incomplete'], 1)
        self.assertEqual(value['pending_scope'], dict(objects=4, rows=4))
        self.assertEqual(value['zero_cell_objects'], 1)
        self.assertNotEqual(value['status'], 'complete')
        from app.services.runtime_limits import table_completion
        done = table_completion({**projection(), 'check_runner_summary': value}, {'kind': 'user_table_review/v1'})
        self.assertEqual(done['expected'], 3)
        self.assertEqual(len(done['items']), 3)
        self.assertNotEqual(done['status'], 'complete')

    def test_row_priority_uses_frozen_coordinates_not_report_counts(self):
        value = projection()
        value['items'][7]['result']['check_runner_report']['coverage']['included'] = 999
        value['items'][7]['result']['check_runner_report']['units'] *= 2
        self.assertEqual(report.table_summary(value)['rows']['total'], 8)
        self.assertEqual(report.table_summary(value)['rows']['included'], 2)

    def test_gaps_are_host_labels_and_unknown_code_is_retained(self):
        value = sample()
        value['basis_gaps'] = dict(module_missing={'drug_label': {'u1': [
            'label_access_denied', 'no_drug_label', 'label_package_unavailable',
            'section_heading_missing', 'module_error', 'future_reason']}})
        details = report.basis_gap_details(value)
        self.assertEqual([d['reason_label'] for d in details], ['对应说明书当前不可读',
            '没找到这个药的说明书', '说明书数据包未安装', '说明书缺所需章节', '资料模块出错', '其他原因'])
        self.assertEqual(details[-1]['reason_code'], 'future_reason')

    def test_export_new_report_headers_rows_and_saved_text(self):
        from app.services.table_review_export_service import workbook_bytes
        from app.services.check_runner.tools import REGISTRY
        value = sample()
        value['display'] = {'shown':['issue','manual_required','not_checked','no_concern'], 'counts':['not_applicable','out_of_scope']}
        value['pairs'] = [dict(pair_id='p1', check_id='c1', unit_a='u1', unit_b='u2',
            status='hit', status_label='命中', level='Major', level_label='严重',
            mechanism='机制原文', source='资料集一 · 许可一 · v1')]
        value['basis'][0]['title'] = '资料一〔匹配说明〕'
        value['basis_gaps'] = dict(module_missing={'drug_label': {'u1': ['future_reason']}})
        p = dict(kind='user_table_review/v1', items=[item(0, value=value), item(1, 'pending')])
        book = load_workbook(BytesIO(workbook_bytes(p)))
        module_label = REGISTRY['drug_interaction_db'].label
        self.assertEqual(book.sheetnames, ['检查完成情况', '检查结果', '核查清单', module_label])
        self.assertEqual(book['检查结果'].max_row, 3)
        self.assertEqual(book['核查清单'].max_row, 2)
        self.assertEqual(book[module_label].max_row, 2)
        self.assertIn('检查一', [c.value for c in book['检查结果'][1]])
        text = str(list(book['核查清单'].values))
        self.assertIn('原文一', text)
        self.assertIn('资料一〔匹配说明〕', text)
        self.assertIn('其他原因', text)
        self.assertIn('future_reason', text)
        self.assertIn('资料集一 · 许可一 · v1', str(list(book[module_label].values)))
        obj = load_workbook(BytesIO(workbook_bytes(value)))
        self.assertEqual(obj.sheetnames, book.sheetnames)

    def test_legacy_export_dispatch_is_unchanged(self):
        from app.services import user_table_review_export_service as exports
        book = load_workbook(BytesIO(exports.render_workbook(dict(items=[], counts={}, status='success'))))
        self.assertEqual(book.sheetnames, ['检查完成情况', '点评结果', '逐对象汇总', '技术明细'])

    def test_source_coordinates_and_hash_must_match_before_showing_rows(self):
        value = sample()
        value['units'][0]['source'] = dict(file_id='file1', file_hash='hash1', sheet='表1', row=2)
        self.assertTrue(report.source_matches(value, value['units'][0]))
        for key, bad in [('file_hash', 'other'), ('row', 99), ('sheet', 'other')]:
            altered = deepcopy(value['units'][0]); altered['source'][key] = bad
            self.assertFalse(report.source_matches(value, altered))

    def test_trial_validation_rejects_failed_or_incomplete_results(self):
        from app.api.v1.skill_test import _valid_check_runner_trial
        trial = dict(schema_version='check_runner/v1', kind='trial', stage='list',
            coverage=dict(total=1, unassigned=[], scope_pending=[]), groups=[],
            units=[dict(unit_id='u1', status='decided')], objects=[],
            material=dict(file_id='file1', file_hash='hash1', mapping_hash='map1', scope_decl_hash='scope1'))
        row = dict(status='success', output_object_json=trial,
            options_json={'check_runner_trial': {'stage': 'list'}})
        self.assertEqual(_valid_check_runner_trial(row)['stage'], 'list')
        for changed in ({'status': 'failed'}, {'output_object_json': {}},
                        {'options_json': {'check_runner_trial': {'stage': 'fill'}}}):
            self.assertIsNone(_valid_check_runner_trial({**row, **changed}))
        trial['stage'] = 'fill'; row['options_json']['check_runner_trial']['stage'] = 'fill'
        trial['list_run_id'] = 'list1'; trial['objects'] = [sample()]
        self.assertEqual(_valid_check_runner_trial(row)['stage'], 'fill')
        trial['objects'][0]['completion']['technical_incomplete'] = True
        self.assertIsNone(_valid_check_runner_trial(row))

    def test_object_runtime_registers_downloadable_workbook(self):
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        with tempfile.TemporaryDirectory() as root, \
                patch('app.services.check_runner._host_object', return_value={}), \
                patch('app.services.check_runner.contract.declaration', return_value={}), \
                patch('app.services.common_result_exit_service.submission_input', return_value={}), \
                patch('app.services.check_runner.run_table_object', return_value={'output_object': sample()}), \
                patch('app.services.deep_agent_tool_runtime_service.get_settings', return_value=SimpleNamespace(sandbox_staged_dir=root)), \
                patch('app.services.deep_agent_tool_runtime_service._persist_artifacts', side_effect=lambda r, p, a: a):
            result = run_tool_runtime_agent(run_id='run1', system_prompt='核对名称', user_input='合成输入',
                bound_files=[], agent_policy={}, version_meta={})
            self.assertEqual(result['artifacts'][0]['name'], '检查结果.xlsx')
            self.assertTrue((Path(root) / 'run1' / 'output' / '检查结果.xlsx').is_file())

    def test_more_original_uses_host_receipts_persisted_with_result(self):
        from app.services.check_runner import run_table_object
        from app.services.knowledge_source_projection_service import HostReceiptRegistry
        from backend.tests.unit.test_check_runner_report import object_input, version
        from backend.tests.unit.test_check_runner_table_object import deps
        registry = HostReceiptRegistry(request_id='run1', scope='skill_kb', run_id='run1')
        receipt = registry.mint(document_id='doc1', document_name='资料一', chunk_id='chunk1', page_no=1,
            usage='citation', runtime_owner='tool_runtime', origin_run_id='run1',
            exact_evidence_scope=dict(doc_id='doc1', retrieval_tier='canonical', active_parse_run_id='parse1', active_projection_id='projection1'),
            excerpt='实际交付正文')
        search = lambda *a: [dict(title='资料一', section=None, page_no=1, text='实际交付正文',
            source_ref=receipt.source_ref, locator={'provider': 'skill_kb', 'doc_id': 'doc1', 'chunk_id': 'chunk1'})]
        injected = deps(registry=registry, kb_search=search)
        injected['cells_call'].return_value['cells'][0]['basis_ids'] = ['b1']
        result = run_table_object(None, run_id='run1', version_meta=version(), obj=object_input(),
            user_id='author', emit=lambda *a: None, deps=injected)
        source = result['trace']['knowledge_grounding']['sources'][0]
        self.assertEqual(source['source_ref'], receipt.source_ref)
        self.assertEqual(source['document_id'], 'doc1')
        self.assertEqual(result['output_object']['basis'][0]['text'], '实际交付正文')
        from app.services.trace_view_service import build_general_run_trace_payload
        persisted = build_general_run_trace_payload(runtime_mode='deep_agent', agent_trace=result['trace'],
            knowledge_grounding=result['knowledge_grounding'])
        self.assertEqual(persisted['knowledge_grounding']['sources'][0]['source_ref'], receipt.source_ref)

    def test_unavailable_module_keeps_pair_denominator(self):
        from app.services.check_runner import run_table_object
        from backend.tests.unit.test_check_runner_report import object_input, version
        from backend.tests.unit.test_check_runner_table_object import deps
        v=version(); v['output_schema_json']['result_contract']['checks'][0]['tools']=['drug_interaction_db']
        obj=object_input(); obj['row_indices'].append(3); obj['rows'].append(dict(row=3,fields={'名称':'名称二'}))
        injected=deps()
        injected['scope_call'].return_value['decisions'].append(dict(unit_id='u2',scope_ids=['s1'],reason_label='纳入',reason='在范围内'))
        result=run_table_object(None,run_id='run1',version_meta=v,obj=obj,user_id='author',emit=lambda *a:None,deps=injected)
        pairs=result['output_object']['pairs']
        self.assertEqual(len(pairs),1)
        self.assertEqual(pairs[0]['status'],'db_unavailable')


class TrialStatusPGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.unit.test_patient_record_api import PatientRecordApiTests
        PatientRecordApiTests.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        from tests.unit.test_patient_record_api import PatientRecordApiTests
        PatientRecordApiTests.tearDownClass.__func__(cls)

    def test_exact_owner_version_and_valid_latest_stage(self):
        from tests.unit.test_patient_record_api import PatientRecordApiTests
        from app.api.v1.skill_test import _project_check_runner_trial_status
        owner, other, sid, vid, old = [uuid.uuid4().hex for _ in range(5)]
        with PatientRecordApiTests.connection(self) as conn:
            for user in (owner, other):
                conn.execute("""INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at)
                    VALUES(%s,%s,'test-only','member','fixture','fixture')""", (user, user))
            conn.execute("""INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,
                applicable_review_type,execution_profile,skill_scope,status,owner_user_id,
                visibility_scope,created_at,updated_at) VALUES(%s,'能力一',%s,'general',
                'general','general_flexible','general','draft',%s,'user','fixture','fixture')""", (sid, sid, owner))
            for version_id in (vid, old):
                conn.execute("""INSERT INTO skill_versions(skill_version_id,skill_id,version_label,
                    runtime_mode,created_at) VALUES(%s,%s,%s,'deep_agent','fixture')""", (version_id, sid, version_id))
            sequence = 0
            def save(stage, status='success', user=owner, version_id=vid, valid=True, mapping=None):
                nonlocal sequence
                sequence += 1
                run_id = uuid.uuid4().hex
                value = dict(schema_version='check_runner/v1', kind='trial', stage=stage,
                    coverage=dict(total=1, scope_pending=[], unassigned=[]), groups=[],
                    units=[dict(unit_id='u1', status='decided')], objects=[sample()] if stage == 'fill' else [],
                    material=dict(file_id='file1', file_hash='hash1', mapping_hash='map1', scope_decl_hash='scope1'),
                    list_run_id='list1' if stage == 'fill' else None)
                if not valid: value['coverage']['scope_pending'] = ['u1']
                for obj in value['objects']:
                    obj['binding']['skill_version_id'] = version_id
                conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,status,input_text,
                    run_purpose,created_at,options_json,output_object_json) VALUES(%s,%s,%s,%s,%s,
                    '合成输入','studio_eval',%s,%s,%s)""", (run_id, sid, version_id, user, status, f'2026-10-15T00:00:{sequence:02d}Z',
                    json.dumps({'check_runner_trial': {'stage': stage, **({'mapping': mapping} if mapping else {})}}), json.dumps(value)))
                return run_id
            self.assertIsNone(_project_check_runner_trial_status(conn, sid, vid, user_id=owner)['status'])
            save('list', status='failed'); save('list', user=other); save('fill', version_id=old)
            self.assertIsNone(_project_check_runner_trial_status(conn, sid, vid, user_id=owner)['status'])
            mapping = dict(sheet='表1', header_rows=[1], data_start_row=2, column_mapping={'名称': 'A', '编号': 'B'},
                           mapping_version='user-table-coordinates/v1', group_key_field='编号', group_continuation='previous',
                           tool_inputs={'module1': {'name': '名称'}})
            saved_list = save('list', mapping=mapping)
            with patch('app.services.patient_record_run_access.bound_run_read_access', return_value=({}, None)):
                result = _project_check_runner_trial_status(conn, sid, vid, user_id=owner)
                self.assertEqual((result['status'], result['label']), ('list', '列过清单'))
                self.assertEqual(result['list_run']['run_id'], saved_list)
                # A reload restores the exact grouping/continuation/module columns the run used.
                self.assertEqual(result['list_run']['mapping'], mapping)
                save('fill', valid=False)
                self.assertEqual(_project_check_runner_trial_status(conn, sid, vid, user_id=owner)['status'], 'list')
                saved_fill = save('fill')
                result = _project_check_runner_trial_status(conn, sid, vid, user_id=owner)
                self.assertEqual((result['status'], result['label']), ('fill', '试填完成'))
                self.assertEqual(result['fill_run']['run_id'], saved_fill)
            with patch('app.services.patient_record_run_access.bound_run_read_access', return_value=({}, 'unavailable')):
                self.assertIsNone(_project_check_runner_trial_status(conn, sid, vid, user_id=owner)['status'])
            from fastapi import HTTPException
            with self.assertRaises(HTTPException):
                _project_check_runner_trial_status(conn, sid, vid, user_id=other)


class ManualIsDeliveredTests(unittest.TestCase):
    def test_needs_manual_cells_do_not_make_coverage_partial(self):
        from app.services.check_runner.report import table_summary
        report = dict(units=[dict(source=dict(row=2), status='decided', scope_ids=['s1'], reason='')],
            checks=[dict(check_id='c1', label='检查一')], pairs=[],
            cells=[dict(check_id='c1', target_id='u1', code='manual_required', explanation='需人工', gap=None)])
        summary = table_summary(dict(items=[dict(item_index=0, row_indices=[2], gaps=[], execution_status='success',
                                                 result=dict(check_runner_report=report))]))
        self.assertEqual((summary['status'], summary['cells']['manual_required']), ('complete', 1))
