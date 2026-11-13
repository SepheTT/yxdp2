# -*- coding: utf-8 -*-
"""Offline composition regressions: coverage is separate from execution and issue evidence."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import patch
from app.services.check_result_completion import for_saved_run, derive
from app.services.workflow_result_completion import compose, workflow_parts, project_saved
from app.services.common_result_exit_service import inherit_floors, adopt_child_result


def part(state='complete', *, expected=2, issues=0, manual=0, clear=True, child='child'):
    c=derive({'schema_version':'check_items/v1','items':[], 'completion':{'expected_pairs':0}},status='success')
    c.update(state=state, expected=expected,checked=expected if state=='complete' else 0,
        issue_count=issues,manual_count=manual,can_claim_clear=clear and state=='complete' and not issues and not manual)
    return dict(node_id=child,type='skill',label='检查部分',status='success',child_run_id=child,result_completion=c)


class WorkflowCompletionTests(unittest.TestCase):
    def test_real_coordinator_adopts_empty_issue_completion_without_rewriting_child(self):
        from tests.unit.test_record_floor_adopt import checked_report
        from tests.support.workflow_v2_graphs import definition, node, start, output, ref, edge, run, workflow_v2_harness
        from app.services.common_result_exit_service import submit_result, verify_submission
        report=checked_report();report['issues']=[]
        child=submit_result(dict(run_id='child',status='success',patient_record_report_active=True,
            output='合成未完报告',output_object=report),run_id='child',version={'skill_version_id':'sv-child'})
        original=deepcopy(child)
        fields=[dict(key='record',label='材料',type='encounter',required=True)]
        graph=definition([start(fields=fields),node('skill','skill',dict(skill_id='sk-child',input_mapping={'record':ref('start','record')})),
            output(value=ref('skill','object'))],[edge('a','start','skill'),edge('b','skill','out')],
            frozen={'skills':{'skill':dict(skill_id='sk-child',skill_version_id='sv-child')}})
        version=dict(skill_id='sk-child',skill_version_id='sv-child',input_schema_json=json.dumps(dict(fields=fields)))
        with workflow_v2_harness() as harness, \
             patch('app.services.general_workflow_service._accessible_frozen_child',return_value=version), \
             patch('app.services.encounter_skill_run_launch.create_child',return_value={'run_id':'child'}), \
             patch('app.services.encounter_skill_run_launch.execute_child',return_value=child), \
             patch('app.services.general_workflow_v2_executors._ChildCancelForwarder'), \
             patch('app.services.general_workflow_v2_executors._assert_child_writes_confirmed'):
            result=run(harness,graph,workflow_inputs={'record':dict(encounter_id='synthetic-e',version_id='synthetic-v')})
        self.assertEqual(result['status'],'success')
        self.assertEqual(result['result_completion']['state'],'incomplete')
        self.assertTrue(result['output_object']['evidence_floor']['needs_manual'])
        self.assertEqual(result['output_object']['evidence_floor']['findings'],[])
        self.assertEqual(child,original)
        self.assertTrue(verify_submission(child,run_id='child',version_id='sv-child'))
        skill=next(n for n in result['workflow_trace']['nodes'] if n['type']=='skill')
        self.assertEqual(skill['result_completion']['state'],'incomplete')

    def test_weakest_part_wins_without_summing_different_denominators(self):
        parts=[part(expected=2),part('incomplete',expected=32,clear=False,child='other')]
        parts[1]['result_completion'].update(stop_reasons=['已达到使用限额'],
            pending=[dict(label='未查范围',reason='合成检查尚有32项未查',next_step='补查')])
        original=deepcopy(parts)
        c=compose(parts)
        self.assertEqual(c['state'],'incomplete');self.assertFalse(c['can_claim_clear'])
        self.assertIsNone(c['expected']);self.assertEqual(c['checked'],0)
        self.assertEqual([p['result_completion']['expected'] for p in c['parts']],[2,32])
        self.assertIn('已达到使用限额',c['stop_reasons']);self.assertIn('32项',c['pending'][0]['reason'])
        self.assertEqual(parts,original)
        self.assertEqual(compose([part(),part('coverage_unknown')])['state'],'coverage_unknown')
        from app.services.check_result_completion import list_summary
        small=list_summary(c)
        self.assertEqual(small['parts'][1]['result_completion']['pending'],[])
        self.assertNotIn('runtime_limits',small['parts'][1]['result_completion'])
        self.assertEqual(c['parts'][1]['result_completion']['pending'],parts[1]['result_completion']['pending'])

    def test_clear_requires_all_parts_and_manual_never_becomes_clear(self):
        self.assertTrue(compose([part(),part(expected=0)])['can_claim_clear'])
        self.assertFalse(compose([part(),part(manual=1)])['can_claim_clear'])
        self.assertFalse(compose([part(),part(issues=1)])['can_claim_clear'])
        self.assertEqual(compose([part()],status='failed')['state'],'incomplete')
        self.assertEqual(compose([{**part(),'status':'failed'}],status='success')['state'],'incomplete')
        self.assertEqual(compose([part()],status='running')['state'],'processing')

    def test_persistence_reads_completion_from_workflow_trace_not_output_prose(self):
        trace={'format':'general_workflow_v2','nodes':[part('incomplete')]}
        row=dict(status='success',output_object_json='{}',trace_json=json.dumps({'workflow_trace':trace}))
        c=for_saved_run(row)
        self.assertEqual(c['state'],'incomplete');self.assertEqual(row['status'],'success')
        self.assertEqual(for_saved_run({**row,'trace_json':json.dumps({'workflow_trace':{
            **trace,'nodes':[{k:v for k,v in part().items() if k!='result_completion'}]}})})['state'],'coverage_unknown')

    def test_batch_entries_keep_their_existing_projection(self):
        trace={'format':'general_workflow_v2','nodes':[part('incomplete')]}
        for marker in ('_batch_check','_table_review'):
            self.assertEqual(workflow_parts(dict(workflow_trace=trace,inputs={marker:{'kind':'batch'}})),[])
        self.assertIsNone(for_saved_run(dict(status='success',workflow_trace=trace,inputs={'_batch_check':True})))
        from app.services.general_run_persistence import project_completion, SOURCE_COLUMNS
        self.assertIn('inputs_json',SOURCE_COLUMNS)
        row=dict(status='success',trace_json=json.dumps({'workflow_trace':trace}),
            inputs_json=json.dumps({'_table_review':{'kind':'user_table_review/v1'}}))
        summary=project_completion(row)[2]
        self.assertNotIn('parts',summary)
        self.assertEqual(summary['state'],'coverage_unknown')

    def test_retries_replace_but_iteration_and_untaken_branches_are_distinct(self):
        nodes=[part('incomplete'),part(),{**part(child='skip'),'status':'skipped'},
            {**part(child='each'),'iteration_index':0},{**part(child='each'),'iteration_index':1}]
        parts=workflow_parts({'workflow_trace':{'format':'general_workflow_v2','nodes':nodes}})
        self.assertEqual(len(parts),3);self.assertEqual(parts[0]['result_completion']['state'],'complete')

    def test_read_projection_checks_child_parent_link_and_acl_and_never_mutates_report(self):
        detail=dict(run_id='parent',status='success',workflow_trace={'format':'general_workflow_v2','nodes':[part()]},
            analysis_result={'output_object':{'sealed':'keep'}})
        child=dict(run_id='child',parent_run_id='parent',run_purpose='production_review',status='success')
        with patch('app.services.workflow_result_completion.fetch_all',return_value=[child]) as query, \
             patch('app.services.object_access_policy.check_object_read_access',return_value='access denied'):
            c=project_saved(None,detail,user_id='owner',role='member')
        self.assertEqual(c['state'],'coverage_unknown')
        self.assertIn('parent_run_id=%s AND run_id=ANY',query.call_args.args[1])
        self.assertEqual(detail['analysis_result']['output_object'],{'sealed':'keep'})

    def test_empty_findings_with_manual_completion_survive_adoption_and_composition(self):
        floor=dict(schema_version='evidence_floor/v1',findings=[],needs_manual=True,
            summary_notes=[dict(text='尚有合成范围未完成')])
        child=adopt_child_result(dict(status='success',output_object={},trace={'evidence_floor':floor}),run_id='child')
        self.assertTrue(child['evidence_floor_active'])
        result=inherit_floors({},[child['trace']['evidence_floor']])
        self.assertTrue(result['trace']['evidence_floor']['needs_manual']);self.assertTrue(result['evidence_floor_active'])
        self.assertEqual(result['trace']['evidence_floor']['summary_notes'],floor['summary_notes'])


if __name__=='__main__':unittest.main()
