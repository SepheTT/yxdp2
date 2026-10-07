"""S1: common host exit and thin wrappers, using no real model."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from app.services.common_result_exit_service import (
    submit_result, adopt_child_result, verify_submission, terminal_status, RULE_CHANGE,
)
from app.services import general_task_service as tasks
from app.services.user_table_review import _extract_child_floor, DEFAULT_RESULT_FORMAT, capture_child
from app.services.chat_inline_artifact_service import build_skill_tool_result
from app.services.batch_check_service import project_item
from tests.unit.test_evidence_floors import CASES, INPUT, REQUIRE, SOURCE, registry


class CommonResultExitTests(TestCase):
    def test_single_table_workflow_and_chat_keep_identical_findings(self):
        for name, text, config, manual in CASES:
            with self.subTest(case=name):
                version = {**config, 'skill_version_id': 'sv-child'}
                raw = '总体结论：不合理\n' + text
                single = tasks._finalize_default_result(raw, receipt_registry=registry('child-1'),
                    evidence_version=version, evidence_input=INPUT)
                single.update(run_id='child-1', status='success')
                with patch('app.services.evidence_floor_service.child_basis', side_effect=AssertionError('wrapper re-matched citation')):
                    workflow = adopt_child_result(single, run_id='child-1', version_id='sv-child')
                    table = _extract_child_floor({**INPUT, 'item_key':'one', 'gaps':[]}, workflow['output'],
                        {'run_id':'child-1', 'status':'success', 'evidence_floor':workflow['trace']['evidence_floor']},
                        DEFAULT_RESULT_FORMAT)
                    chat = build_skill_tool_result('检查', workflow)
                expected = single['trace']['evidence_floor']
                self.assertEqual(workflow['trace']['evidence_floor'], expected)
                self.assertEqual(chat['evidence_floor'], expected)
                self.assertEqual(expected['needs_manual'], manual)
                self.assertEqual([f['floor_verdict'] for f in table['findings']],
                    [f['verdict'] for f in expected['findings']])
                self.assertEqual([f['gap_reasons'] for f in table['findings']],
                    [f['gap_reasons'] for f in expected['findings']])

    def test_actual_workflow_node_adopts_submission_without_parent_kb_remint(self):
        from tests.support.workflow_v2_graphs import definition, start, node, output, ref, edge, workflow_v2_harness, run
        from tests.unit.test_general_workflow_v2_runtime import _child_skill
        from app.services import general_workflow_v2_executors as executor
        from uuid import UUID
        identity=UUID('11111111-1111-4111-8111-111111111111')
        child=submit_result({'run_id':str(identity),'output':'剂量不合理，原剂量80mg','artifacts':[]},
            version={'skill_version_id':'sv-child'},original_input=INPUT,run_id=str(identity))
        graph=definition([start(),node('skill','skill',{'skill_id':'sk-child','input_mapping':{}}),output(value=ref('skill','text'))],
            [edge('a','start','skill'),edge('b','skill','out')],
            frozen={'skills':{'skill':{'skill_id':'sk-child','skill_version_id':'sv-child'}}})
        row=dict(parent_run_id='run-1',skill_id='sk-child',skill_version_id='sv-child')
        with workflow_v2_harness() as harness,_child_skill(child), \
             patch.object(executor.uuid,'uuid4',return_value=identity), \
             patch.object(executor,'fetch_one',return_value=row), \
             patch('app.services.general_workflow_runtime._remint_child_grounding',side_effect=AssertionError('parent remint')):
            result=run(harness,graph)
        self.assertEqual(result['status'],'success')
        self.assertEqual(result['trace']['evidence_floor']['findings'],child['trace']['evidence_floor']['findings'])

    def test_seal_rejects_run_version_original_object_and_modified_decision(self):
        result = submit_result({'output':'剂量不合理，原剂量80mg'}, version={'skill_version_id':'v1'},
            original_input=INPUT, run_id='r1')
        self.assertTrue(verify_submission(result, run_id='r1', version_id='v1', original_input=INPUT, check_input=True))
        for args in ({'run_id':'r2'}, {'run_id':'r1','version_id':'v2'},
                     {'run_id':'r1','original_input':{'剂量':'20mg'},'check_input':True}):
            self.assertFalse(verify_submission(result, **args))
        for key in ('output', 'output_object', 'trace'):
            changed=deepcopy(result)
            if key=='trace': changed[key]['evidence_floor']['needs_manual']=True
            else: changed[key]='forged'
            with self.assertRaisesRegex(ValueError, 'invalid'):
                adopt_child_result(changed, run_id='r1', version_id='v1')

    def test_candidate_unread_foreign_receipt_and_wrong_object_refused(self):
        r=registry('r1')
        cases=[('剂量不合理 [[source:candidate-unread]]', INPUT, r),
               ('剂量不合理 [[source:'+registry('r2').receipts[0].source_ref+']]', INPUT, r),
               ('剂量不合理，原剂量80mg', {'剂量':'20mg'}, r)]
        for text, original, receipts in cases:
            result=submit_result({'output':text}, original_input=original, registry=receipts, run_id='r1')
            self.assertTrue(result['trace']['evidence_floor']['needs_manual'])
            self.assertIn(RULE_CHANGE,result['warnings'])
        # Even a host-provided source inventory cannot import another run's receipt.
        result=submit_result({'output':'剂量不合理\n原文：'+SOURCE}, sources=[s.to_public() for s in registry('r2').receipts],run_id='r1')
        self.assertTrue(result['trace']['evidence_floor']['needs_manual'])

    def test_wrapper_tightens_item_requirement_without_matching_again(self):
        child=submit_result({'output':'剂量不合理，原剂量80mg'}, original_input=INPUT, run_id='r1')
        with patch('app.services.evidence_floor_service.child_basis',side_effect=AssertionError('recheck')):
            adopted=adopt_child_result(child, run_id='r1',parent_version=REQUIRE)
        self.assertTrue(adopted['trace']['evidence_floor']['needs_manual'])
        self.assertIn('source_text_required',adopted['trace']['evidence_floor']['findings'][0]['gap_reasons'])
        self.assertIn('需人工',adopted['output'])
        self.assertEqual(child['trace']['evidence_floor']['needs_manual'],False)

    def test_old_workflow_retains_child_original_basis_without_wrapper_recheck(self):
        from unittest.mock import MagicMock
        child=submit_result({'run_id':'child-run','output':'剂量不合理，原剂量80mg','artifacts':[]},
            version={'skill_version_id':'child-v1'},original_input=INPUT,run_id='child-run')
        workflow=dict(format='workflow_v1',nodes=[dict(id='start',type='start'),
            dict(id='skill',type='skill',data=dict(skill_id='child-skill')),dict(id='end',type='end')],
            edges=[dict(source='start',target='skill'),dict(source='skill',target='end')],
            frozen_versions={'skill':dict(skill_id='child-skill',skill_version_id='child-v1')})
        with patch('app.services.workflow_service.assert_child_skill_access'), \
             patch.object(tasks,'run_skill_sync',return_value=child), \
             patch.object(tasks,'fetch_one',return_value=dict(skill_version_id='child-v1',runtime_mode='default')), \
             patch.object(tasks,'_read_workflow_child_grounding',return_value=None):
            wrapped=tasks._execute_workflow(MagicMock(),workflow_def=workflow,input_text='外层调用说明',
                user_id='u1',is_admin=False,parent_run_id='parent',lifecycle_enforcement='allow_non_active',run_purpose='eval')
        wrapped=submit_result(wrapped,run_id='parent',original_input='外层调用说明')
        self.assertEqual(wrapped['trace']['evidence_floor']['findings'],child['trace']['evidence_floor']['findings'])

    def test_legacy_trace_list_keeps_diagnostics_and_submits(self):
        steps=[{'tool':'read','status':'success'}]
        result=submit_result({'output':'整理完成','trace':steps},run_id='r1')
        self.assertEqual(result['trace']['steps'],steps)
        self.assertTrue(verify_submission(result,run_id='r1'))

    def test_normal_budget_recovery_failure_and_cancel_share_exit(self):
        outputs=[]
        for status in ('success','failed','cancelled'):
            result=submit_result({'status':status,'output':'剂量不合理，原剂量80mg'}, original_input=INPUT,run_id='r1')
            self.assertEqual(result['status'],status)
            outputs.append(result['trace']['evidence_floor'])
            self.assertTrue(verify_submission(result,run_id='r1'))
        self.assertEqual(outputs[0],outputs[1]);self.assertEqual(outputs[0],outputs[2])
        self.assertEqual(terminal_status({'status':'success'},cancel_requested=True),'cancelled')
        self.assertEqual(terminal_status({'status':'FAILED'}),'failed')

    def test_output_object_cannot_bypass_text_floor(self):
        result=submit_result({'output':'整理完成','output_object':{'checks':[{'item':'剂量','verdict':'不合理','reason':'无依据'}]}},run_id='r1')
        self.assertTrue(result['trace']['evidence_floor']['needs_manual'])
        self.assertIn('需人工',result['output_object']['checks'][0]['verdict'])

    def test_table_capture_rejects_cross_version_and_tampered_submission(self):
        child=submit_result({'output':'剂量不合理，原剂量80mg'},version={'skill_version_id':'v1'},original_input=INPUT,run_id='r1')
        row=dict(status='success',parent_run_id='parent',skill_id='s1',skill_version_id='v1',
            trace_json=json.dumps({'agent_trace':child['trace']}),output_text=child['output'],
            output_object_json=json.dumps(child['output_object']))
        ctx=SimpleNamespace(parent_run_id='parent',evidence_version={},user_table_child={'run_id':'r1'},user_table_calls=[])
        frozen=dict(skill_id='s1',skill_version_id='v1')
        with patch('app.services.user_table_review.fetch_one',return_value=row):
            self.assertEqual(capture_child(ctx,None,child_run_id='r1',frozen=frozen)['evidence_floor'],child['trace']['evidence_floor'])
            with self.assertRaises(Exception): capture_child(ctx,None,child_run_id='r1',frozen={**frozen,'skill_version_id':'v2'})
            row['output_text']='伪造结果'
            with self.assertRaises(Exception): capture_child(ctx,None,child_run_id='r1',frozen=frozen)


class PatientCommonExitTests(TestCase):
    def setUp(self):
        from tests.unit.test_patient_record_result_contract import fixture
        from app.services import patient_record_result_contract as gate
        self.gate=gate
        self.context,self.source,self.registry,self.draft=fixture('r1')
        for p in (patch.object(gate.contexts,'start_run_context',return_value=(self.context,{},{})),
                  patch.object(gate.contexts,'receipt_context',return_value=(self.context,{},{})),
                  patch.object(gate.evidence,'lookup',side_effect=lambda *a:self.source)):
            p.start();self.addCleanup(p.stop)

    def checked(self, draft=None,version=None):
        result=self.gate.validate_report(None,'r1',json.dumps(draft or self.draft),self.registry)
        return submit_result(result, version=version,run_id='r1')

    def test_single_record_and_batch_adopt_same_source_and_manual_decisions(self):
        for source_required in (False,True):
            draft=deepcopy(self.draft);draft['issues'][0].update(problem='剂量不合理',reasoning='{fact:f1}',basis_refs=[])
            version=REQUIRE if source_required else {}
            single=self.checked(draft,version)
            generic=submit_result({'output':'剂量不合理，未使用阿司匹林'},version=version,
                original_input={'用药':'未使用阿司匹林'},run_id='generic')
            # Patient issues require their contract's guideline verification;
            # ordinary skills retain their record/source item requirements.
            self.assertTrue(single['trace']['evidence_floor']['needs_manual'])
            self.assertIn('basis_not_found', single['trace']['evidence_floor']['findings'][0]['gap_reasons'])
            self.assertEqual(generic['trace']['evidence_floor']['needs_manual'], source_required)
            report=single['output_object']; single.update(run_id='r1')
            item=dict(item_index=0,encounter_id='e',version_id='v',child_run_id='r1',status='success')
            saved=dict(run_id='r1',status='success',output=single['output'],skill_version_id='',
                trace_json=json.dumps({'agent_trace':single['trace']}))
            with patch('app.services.evidence_floor_service.child_basis',side_effect=AssertionError('batch recheck')):
                batch=project_item(item,saved,report)
                chat=build_skill_tool_result('病历核验',single)
            self.assertEqual(batch['evidence_floor'],single['trace']['evidence_floor'])
            self.assertEqual(chat['evidence_floor'],single['trace']['evidence_floor'])
            if source_required:
                self.assertIn(RULE_CHANGE,single['output'])
                self.assertIn('需人工',batch['issues'][0]['problem'])
            wrong={**item,'version_id':'wrong'}
            self.assertEqual(project_item(wrong,saved,report)['error_code'],'workflow_batch_report_identity_invalid')

    def test_patient_source_identity_gate_still_rejects_foreign_run_patient_version_unread(self):
        for field,value in (('general_run_id','foreign'),('encounter_id','other'),('version_id','old'),('returned',False)):
            with self.subTest(field=field):
                original=deepcopy(self.source);self.source[field]=value
                checked=self.checked()
                self.assertEqual(checked['status'],'failed')
                self.assertNotEqual(checked['output_object']['record_evidence_status'],'verified')
                self.source.clear();self.source.update(original)
