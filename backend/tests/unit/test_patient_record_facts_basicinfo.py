"""Synthetic reproductions of round-one admin no_fact loss and source safety."""
from tests.support import test_env  # noqa: F401
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from app.services import patient_record_facts as f
from app.services.patient_record_facts_replay import Replay, request_key, sha
from app.services.patient_record_fact_schema import Extraction
from tests.unit.test_patient_record_facts import META, unit, snapshot


class BasicInfoRegressionTests(unittest.TestCase):
    def run_source(self, text, document='检验报告', status='no_fact', facts=(), task=None):
        snap = snapshot([unit(text)])
        snap['documents'][0]['document_type'] = document
        work = json.loads(f.encode(f.build_work(snap)[0]))
        def call(name, context, *args):
            return {'facts': copy.deepcopy(list(facts)),
                    **{s: [u['ref'] for u in context['units']] if s == status else []
                       for s in ('no_fact', 'needs_review', 'failed')}}, META
        result = f.advance(work, {}, 'v', {}, call, _task=task or f.FACT_GROUPS[2][0])
        atoms = {a['atom_id']: a for a in work['atoms']}
        for fact in result['facts']:
            f.revalidate_stored_fact(fact, atoms)
        return result, atoms

    def test_empty_inventory_no_fact_cannot_erase_labelled_metadata(self):
        result, _ = self.run_source('样 本 号: TEST-001\n标本类型: 血清\n报告时间: 2026-01-01 09:30')
        self.assertEqual([x['fields'] for x in result['facts']], [
            {'name': '样 本 号', 'value': 'TEST-001'},
            {'name': '标本类型', 'value': '血清'},
            {'name': '报告时间', 'value': '2026-01-01 09:30'}])
        self.assertEqual(result['outcomes'][0]['status'], 'extracted')

    def test_inline_boundaries_keep_values_and_zero(self):
        result, _ = self.run_source('样本号: TEST-002 标本类型: 血清 签名: 医师甲')
        self.assertEqual([x['fields']['value'] for x in result['facts']], ['TEST-002', '血清'])
        result, _ = self.run_source('ASA分级：0', '麻醉记录')
        self.assertEqual(result['facts'][0]['fields']['value'], '0')
        result, _ = self.run_source('标本说明: 合格检测系统: TEST-DEVICE')
        self.assertEqual([x['fields']['value'] for x in result['facts']], ['合格', 'TEST-DEVICE'])

    def test_unreadable_ambiguous_and_conflicting_receipts_are_not_promoted(self):
        for status in ('failed', 'needs_review'):
            result, _ = self.run_source('样本号: TEST-003', status=status)
            self.assertFalse(result['facts'])
        candidate = {'ref':'u1', 'dimension':'basic_info', 'fields':{'name':'样本号', 'value':'TEST-003'}}
        result, _ = self.run_source('样本号: TEST-003', facts=[candidate])
        self.assertFalse(result['facts'])
        self.assertEqual(result['outcomes'][0]['reason_code'], 'COVERAGE_INVALID')

    def test_placeholders_scales_signatures_and_prose_stay_excluded(self):
        for text, document in [('样本号: /\n标本类型: -', '检验报告'),
                               ('标本类型:\n签名: 医师甲', '检验报告'),
                               ('标本类型: 签名: 医师甲', '检验报告'),
                               ('活动评分: 3\n签名: 医师甲', '手术记录'),
                               ('样本号: □已选', '检验报告'),
                               ('建议检查设备: 新设备', '入院记录'),
                               ('大小: 正常', '风险评估量表')]:
            result, _ = self.run_source(text, document)
            self.assertFalse(result['facts'], (text, document))

    def test_other_groups_and_existing_lab_fact_are_unchanged(self):
        text = '样本号: TEST-004\n钠: 140 mmol/L'
        lab = {'ref':'u1', 'dimension':'lab_result', 'fields':{'name':'钠', 'result':'140', 'unit':'mmol/L'}}
        result, _ = self.run_source(text, status='extracted', facts=[lab], task=f.FACT_GROUPS[1][0])
        self.assertEqual(len(result['facts']), 1)
        self.assertEqual(result['facts'][0]['fields'], lab['fields'])
        self.assertEqual(result['facts'][0]['quality'], 'confirmed')

    def count_matrix(self):
        headers = ['品名', '手术开始前', '术中添加', '关闭体腔前', '关闭体腔后', '缝合皮肤后']
        rows = [headers+headers,
                ['器械甲', '0', '', '2', '2', '2', '器械乙', '1', '', '1', '1', '1'],
                ['器械名称', *headers[1:], '器械名称', *headers[1:]],
                ['器械丙', '3', '', '3', '3', '3', '', '', '', '', '', '']]
        u = unit(); u.update(unit_type='table', table_rows=[
            [{'text':v,'col_span':1,'row_span':1} for v in row] for row in rows],
            full_text='\n'.join(' '.join(row) for row in rows))
        snap = snapshot([u]); snap['documents'][0]['document_type'] = '手术核查表'
        return json.loads(f.encode(f.build_work(snap)[0]))

    def test_surgical_counts_survive_no_fact_with_phase_provenance(self):
        work = self.count_matrix()
        def no_fact(task, context, *args):
            return {'facts':[], 'no_fact':[u['ref'] for u in context['units']], 'needs_review':[], 'failed':[]}, META
        result = f.advance(work, {}, 'v', {}, no_fact)
        atoms = {a['atom_id']:a for a in work['atoms']}
        self.assertEqual(len(result['facts']), 12)
        self.assertTrue(all(x['quality']=='needs_review' for x in result['facts']))
        self.assertEqual(result['facts'][0]['fields'], {'name':'器械甲（手术开始前）','value':'0'})
        for fact in result['facts']:
            f.revalidate_stored_fact(fact, atoms)
            forged = copy.deepcopy(fact); forged['field_columns']['phase'] = [2]
            with self.assertRaisesRegex(ValueError, 'SOURCE_MEMBERSHIP_INVALID'):
                f.revalidate_stored_fact(forged, atoms)

    def test_count_recovery_rejects_unaligned_rows_and_non_counts(self):
        from app.services.patient_record_fact_admin_rules import repair
        work = self.count_matrix(); atom = work['atoms'][1]
        for change in ({'rule_aligned':False}, {'irregular':True}, {'document_type':'风险评估量表'},
                       {'cells':['器械甲', '已核对', '', '2', '2', '2', '', '', '', '', '', '']}):
            changed = {**atom, **change}
            result = repair({'facts':[], 'outcomes':[{'atom_id':atom['atom_id'], 'status':'no_fact'}]}, {'u1':changed}, ['basic_info'])
            self.assertFalse(result['facts'])

    def test_duplicate_model_metadata_is_not_added_or_replaced(self):
        fact = {'ref':'u1', 'dimension':'basic_info','fields':{'name':'标本类型','value':'血清'}}
        result, _ = self.run_source('标本类型: 血清', status='extracted', facts=[fact, fact])
        self.assertEqual(len(result['facts']), 2)


class InventoryPromptReplayTests(unittest.TestCase):
    def test_prompt_only_drift_with_inventory_is_diagnostic_and_source_bound(self):
        context = {'units':[{'ref':'u1', 'text':'样本号: TEST-001', 'source_items':[]}]}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'calls.jsonl'
            with patch('app.services.patient_record_facts_replay.prompt_hash', return_value='old'):
                row = {'format':1, **request_key('admin', context, Extraction, 'v'),
                       'result':{'facts':[]}, 'meta':META}
            path.write_text(json.dumps({**row,'record_hash':sha(row)}))
            with patch('app.services.patient_record_facts_replay.prompt_hash', return_value='new'):
                with self.assertRaisesRegex(ValueError, 'REPLAY_MISSING'):
                    Replay(path)('admin', context, Extraction, 'v', {})
                diagnostic = Replay(path, recorded_responses=True)
                diagnostic('admin', context, Extraction, 'v', {})
                self.assertEqual(len(diagnostic.contract_drift), 1)
                changed = {'units':[{**context['units'][0], 'text':'样本号: DIFFERENT'}]}
                with self.assertRaisesRegex(ValueError, 'REPLAY_MISSING'):
                    Replay(path, recorded_responses=True)('admin', changed, Extraction, 'v', {})
