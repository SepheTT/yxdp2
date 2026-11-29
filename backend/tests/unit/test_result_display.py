from tests.support import test_env  # noqa: F401
from copy import deepcopy
import hashlib
import json
import unittest
from unittest.mock import patch

from app.services.result_display import (ResultDisplay, display_for, normalize_display,
    partition_items, display_instruction, issue_count)
from app.schemas.general_authoring import ResultContract
from app.schemas.authoring_form import AuthoringFormInput


class ResultDisplayTests(unittest.TestCase):
    def test_defaults_for_all_check_contracts(self):
        for marker in ({'kind':'patient_record_report'}, {'schema_version':'check_items/v1'}, {'schema_version':'check_runner/v1'}):
            c = normalize_display(dict(marker))
            self.assertEqual(c['display'], ResultDisplay().model_dump())

    def test_explicit_normal_details_preserved(self):
        policy = {'shown':['issue','manual_required','not_checked','no_concern'], 'counts':['not_applicable','out_of_scope']}
        self.assertEqual(normalize_display({'kind':'patient_record_report','display':policy})['display'],policy)
        parsed = ResultContract(kind='patient_record_report',description='检查',display=policy)
        self.assertEqual(parsed.model_dump()['display'],policy)

    def test_optional_labels_roundtrip_in_nested_contract(self):
        policy = display_for()
        for saved, expected in ((dict(policy, labels=None), policy),
                                (dict(policy, labels={'issue': '有差异'}), dict(policy, labels={'issue': '有差异'}))):
            with self.subTest(labels=saved['labels']):
                contract = ResultContract(kind='patient_record_report', description='检查', display=saved)
                self.assertEqual(json.loads(contract.model_dump_json())['display'], expected)
                self.assertEqual(display_for({'display': saved}), expected)

    def test_text_contract_and_saved_json_unchanged(self):
        c = {'kind':'text','description':'原样回答'}
        self.assertEqual(normalize_display(deepcopy(c)),c)
        self.assertNotIn('display', ResultContract(**c).model_dump())

    def test_missing_form_field_preserves_hash(self):
        old = AuthoringFormInput().model_dump()
        self.assertNotIn('show_normal_items',old)
        explicit_false = AuthoringFormInput(show_normal_items=False).model_dump()
        digest = lambda v: hashlib.sha256(json.dumps(v,sort_keys=True).encode()).hexdigest()
        self.assertEqual(digest(old),digest(explicit_false))
        self.assertTrue(AuthoringFormInput(show_normal_items=True).model_dump()['show_normal_items'])

    def test_incomplete_and_unknown_status_never_hidden(self):
        rows=[{'conclusion_code':'no_concern'}, {'conclusion_code':'no_concern','completion_state':'not_checked'},
              {'verdict':'class_confirmation_required'}, {'verdict':'future_state'}]
        before=deepcopy(rows)
        shown, counts=partition_items(rows)
        self.assertEqual(shown,rows[1:])
        self.assertEqual(counts['not_checked'],1)
        self.assertEqual(rows,before)

    def test_partition_requires_all_statuses_and_failures_visible(self):
        with self.assertRaises(ValueError):
            ResultDisplay(shown=['issue'],counts=['no_concern'])
        with self.assertRaises(ValueError):
            ResultDisplay(shown=['issue','manual_required'],counts=['no_concern','not_checked','not_applicable','out_of_scope'])

    def test_patient_normalizer_keeps_display(self):
        from app.services.patient_record_result_contract import normalize_result_contract
        display=ResultDisplay(shown=['issue','manual_required','not_checked','no_concern'],counts=['not_applicable','out_of_scope']).model_dump()
        schema={'result_contract':{'kind':'patient_record_report','display':display}}
        normalize_result_contract({'fields':[{'key':'record','type':'encounter'}]},schema)
        self.assertEqual(schema['result_contract']['display'],display)

    def test_checker_schema_accepts_display(self):
        from app.services.check_runner.contract import validate_contract
        c=dict(kind='check_runner_report',schema_version='check_runner/v1',scopes=[dict(scope_id='s',text='每项',mode='each')],
               checks=[dict(check_id='c',label='核对',instruction='核对',source_quote='核对',scope_id='s')])
        self.assertEqual(validate_contract(c)['display'],display_for())

    def test_form_assembler_writes_user_choice_for_both_record_variants(self):
        from app.services.authoring_form_assembler import assemble_form_candidate
        for variant in ('general_record_check','medication_review'):
            for flag in (False,True):
                form=AuthoringFormInput(processing='encounter',record_variant=variant,name='检查',purpose='检查',input='病历',output='报告',show_normal_items=flag)
                spec=assemble_form_candidate(form,checks=[],bundle_files=[dict(path="README.md",content="说明")],resources=[])['skill_spec']
                self.assertEqual('no_concern' in spec['output_schema']['result_contract']['display']['shown'],flag)

    def test_form_assembler_writes_user_choice_for_table_and_material_checks(self):
        from app.services.authoring_form_assembler import assemble_form_candidate
        check=dict(check_id='c',label='核对',instruction='核对',source_quote='核对',no_concern_basis_roles=['object_original'])
        for processing in ('table','material'):
            for flag in (False,True):
                form=AuthoringFormInput(processing=processing,name='检查',purpose='检查',input='输入',checks='核对',output='报告',show_normal_items=flag)
                with patch.dict('os.environ',{'CHECK_RUNNER_AUTHORING':'0'}):
                    spec=assemble_form_candidate(form,checks=[check],bundle_files=[dict(path="README.md",content="说明")],resources=[])['skill_spec']
                self.assertEqual('no_concern' in spec['output_schema']['result_contract']['display']['shown'],flag)

    def test_model_instruction_and_item_loop(self):
        from app.services.check_items_contract import item_prompt
        prompt=item_prompt(dict(checks=[],object_collection='table_objects'))
        self.assertIn('只计数的状态不要展开写理由',prompt)
        self.assertIn('逐项台账照常记录每一项',prompt)
        custom=display_for();custom['counts'].remove('no_concern');custom['shown'].append('no_concern')
        self.assertIn('逐条列出状态：issue、manual_required、not_checked、no_concern',display_instruction(custom))

    def test_packet_model_instruction(self):
        from app.services.per_check_packet_service import messages
        resource=dict(check={'check_id':'c','label':'核对','instruction':'核对'},object={'object_id':'o'},input=dict(originals=[],fields={},gaps=[]))
        self.assertIn('逐项台账照常记录每一项',messages(resource)[0]['content'])

    def test_saved_report_and_plain_text_apply_policy_without_losing_coverage(self):
        from app.services.check_items_contract import freeze, build_check_items_report, render
        from app.services.evidence_floor_service import qualify_item
        checks=[dict(check_id='c',label='核对',assessed_basis_roles=['object_original','reference_original'],scope_basis_roles=['object_original'])]
        contract=dict(kind='patient_record_report',object_collection='medication_entries',checks=checks)
        snapshot=freeze(contract,{'o':{'name':'对象','sources':[]}},complete=True,generation={},context=dict(encounter_id='e',version_id='v',general_run_id='r'),version_id='sv')
        # No model result: the host must expose the missing pair, never call it normal.
        report,_=build_check_items_report(snapshot,{}, {})
        self.assertEqual(len(report['items']),1)
        self.assertEqual(report['display'],display_for())
        self.assertEqual(report['completion']['expected_pairs'],1)
        self.assertIn('未检查',render(report))

    def test_run_list_counts_actual_issues(self):
        self.assertEqual(issue_count({'schema_version':'check_items/v1','items':[{'conclusion_code':'issue'},{'conclusion_code':'not_checked'}]}),1)
        self.assertEqual(issue_count({'issues':[{'record_evidence_status':'verified'},{'record_evidence_status':'blocked'}]}),1)

    def test_checker_model_receives_resolved_policy(self):
        from unittest.mock import Mock
        from app.services.check_runner.cells import run_group
        from app.services.check_runner.model import Group, Unit, Scope, ScopeDecision, CheckItem
        call=Mock(return_value={'cells':[dict(check_id='c',target_id='u',conclusion_code='no_concern',explanation='简短结论',unit_ids=[],basis_ids=[],pair_ids=[])]})
        policy=ResultDisplay(shown=['issue','manual_required','not_checked','no_concern'],counts=['not_applicable','out_of_scope']).model_dump()
        run_group(Group('g','组',('u',)),[Unit('u','g','原文',{}, {})],[CheckItem('c','核对','按原文','s')],
            [Scope('s','每项','each')],[ScopeDecision('u',['s'],'纳入','范围内')],[('c','u')],[],[],'按原文检查',call=call,result_scope='all',display=policy)
        messages=call.call_args_list[0].args[0]
        text=''.join(m['content'] for m in messages)
        self.assertIn('逐项台账照常记录每一项',text)
        self.assertIn('逐条列出状态：issue、manual_required、not_checked、no_concern',text)

    def test_describe_and_form_review_know_platform_default(self):
        from pathlib import Path
        from app.services.authoring_form_describe_service import _INSTRUCTION
        self.assertIn('不要求用户补写',_INSTRUCTION)
        self.assertIn('不设置展示勾选',_INSTRUCTION)
        prompt=(Path(__file__).parents[2]/'app/llm/prompts/tasks/authoring_annotations_v1.md').read_text()
        self.assertIn('不要把用户没有重写这条规矩当作缺项',prompt)

    def test_new_report_keeps_custom_display_from_frozen_contract(self):
        from app.services.check_items_contract import freeze, build_check_items_report
        policy=ResultDisplay(shown=['issue','manual_required','not_checked','no_concern'],counts=['not_applicable','out_of_scope']).model_dump()
        checks=[dict(check_id='c',label='核对',assessed_basis_roles=['object_original','reference_original'],scope_basis_roles=['object_original'])]
        snapshot=freeze(dict(display=policy,kind='patient_record_report',object_collection='medication_entries',checks=checks),
            {'o':{'name':'对象','sources':[]}},complete=True,generation={},context=dict(encounter_id='e',version_id='v',general_run_id='r'),version_id='sv')
        report,_=build_check_items_report(snapshot,{}, {})
        self.assertEqual(report['display'],policy)
        self.assertEqual(report['completion']['expected_pairs'],1)
