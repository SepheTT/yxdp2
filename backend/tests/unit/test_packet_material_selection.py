from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from tests.support.packet_material_selection import fixture, response, selection_frozen
from app.services import packet_material_selection as m
from app.services.packet_v2_contract import selection_profile, bound_content
from tests.support.packet_v2 import frozen
from app.services import packet_v2_required_sources as required, packet_v2_input as inputs
from tests.support.packet_v2 import preparation, row, snapshot


class SelectionTests(unittest.TestCase):
    def test_pages_cover_full_directory_once_with_final_token_receipts(self):
        f,s,sets=fixture(120)
        p=m.plan(f,s,sets)
        self.assertGreater(len(p['segments']),1)
        ids=[r['id'] for seg in p['segments'] for r in seg['candidates']]
        self.assertEqual(set(ids),{r['id'] for r in p['candidates']})
        self.assertEqual(len(ids),len(set(ids)))
        for seg in p['segments']:
            self.assertLessEqual(len(seg['candidates']),48)
            self.assertLessEqual(seg['request']['capacity_receipt']['input_upper_tokens'],24576)
            body=json.loads(seg['request']['messages'][1]['content'])
            self.assertEqual(len(body['objects']),len(s['objects']))
            self.assertIn('raw_fields',body['objects'][0]['members'][0])

    def test_three_states_and_conservative_unknowns(self):
        f,s,sets=fixture(5);p=m.plan(f,s,sets);seg=p['segments'][0]
        ids=[r['id'] for r in seg['candidates']]
        raw=response(seg,[dict(id=ids[0],decision='keep'),dict(id=ids[1],decision='exclude',reason='合成无关'),
            dict(id=ids[2],decision='need_original'),dict(id=ids[3],decision='exclude',reason='')])
        result=m.finalize(p,[m.process(seg,raw)])
        self.assertEqual(result['kept_unresolved'],3)
        self.assertEqual(len(result['excluded_row_ids']),1)
        self.assertEqual(set(result['kept_row_ids'])|set(result['excluded_row_ids']),{r['row_id'] for r in p['candidates']})
        m.validate_result(result)

    def test_illegal_duplicate_truncated_tool_and_invalid_page_retain(self):
        f,s,sets=fixture();p=m.plan(f,s,sets);seg=p['segments'][0]
        ids=[r['id'] for r in seg['candidates']]
        for raw in (response(seg,[dict(id='outside',decision='exclude',reason='合成')]),
                dict(response(seg),finish_reason='length'),dict(response(seg),tool_calls=[{}]),
                dict(content='{"decisions":[],"decisions":[]}',finish_reason='stop'),
                dict(content='{"decisions":[NaN]}',finish_reason='stop'),
                dict(content='[]',finish_reason='stop')):
            result=m.finalize(p,[m.process(seg,raw)])
            self.assertEqual(result['excluded_row_ids'],[])
            self.assertEqual(result['kept_unresolved'],len(ids))
        for decisions in ([dict(id=ids[0],decision='exclude',reason='合成')]*2,
                [dict(id=ids[0],decision='exclude',reason='合成'),dict(id=ids[0],decision='keep')],
                [dict(id=ids[0],decision='exclude',reason='甲'*41)],
                [dict(id=ids[0],decision='other')]):
            result=m.finalize(p,[m.process(seg,response(seg,decisions))])
            self.assertEqual(result['excluded_row_ids'],[])

    def test_metadata_incomplete_and_page_limit_retain(self):
        f,s,sets=fixture(120)
        sets['peers']['members'][1]['verified']=False
        with patch.object(m,'MAX_PAGES',1):p=m.plan(f,s,sets)
        self.assertEqual(len(p['segments']),1)
        self.assertTrue(p['unreviewed'])
        r=m.finalize(p,[m.process(seg,response(seg)) for seg in p['segments']])
        self.assertFalse(r['complete'])
        self.assertIn('o2',r['kept_row_ids'])
        self.assertGreaterEqual(r['kept_unresolved'],len(p['unreviewed']))

    def test_single_huge_row_is_not_clipped_and_fixed_context_is_not_split(self):
        f,s,sets=fixture(2)
        sets['peers']['members'][1]['raw_fields']['text']='合成'*30000
        p=m.plan(f,s,sets)
        self.assertEqual(len(p['unreviewed']),1)
        self.assertEqual(p['unreviewed'][0]['code'],'background_directory_capacity_blocked')
        f['shared_instructions']='合成'*30000
        p=m.plan(f,s,sets)
        self.assertFalse(p['segments']);self.assertEqual(len(p['unreviewed']),2)

    def test_hard_dependencies_full_calculation_set_and_association_closure(self):
        f,s,sets=fixture(4)
        sets['peers']['members'][1]['association']=['甲']
        deps=m.hard_dependencies(s,sets,f['fact_preparation'])
        self.assertIn('o1',deps['o1']);self.assertIn('o2',deps['o1'])
        self.assertNotIn('o3',deps['o1'])
        f['fact_preparation']['calculations']=[dict(source_set_ref='peers')]
        deps=m.hard_dependencies(s,sets,f['fact_preparation'])
        self.assertEqual(set(deps['o1']),{'o1','o2','o3','o4'})

    def test_unused_unknown_association_does_not_invent_a_whole_set_dependency(self):
        f,s,sets=fixture(4)
        for member in sets['peers']['members']:member['association']=[None]
        self.assertEqual(set(m.hard_dependencies(s,sets,f['fact_preparation'])['o1']),{'o1','o2','o3','o4'})
        f['fact_preparation'].pop('scope_annotation')
        self.assertEqual(set(m.hard_dependencies(s,sets,f['fact_preparation'])['o1']),{'o1'})

    def test_key_separates_context_profile_domain_and_kind(self):
        f,s,sets=fixture();p=m.plan(f,s,sets)
        key=lambda f,p,d:m.preparation_key(f,p,isolation_domain=d,record_ref={'version':'synthetic'})
        a=key(f,p,{'user_id':'a'})
        self.assertNotEqual(a,key(f,p,{'user_id':'b'}))
        s['objects'][0]['members'][0]['raw_fields']['date']='2026-02-02'
        self.assertNotEqual(a,key(f,m.plan(f,s,sets),{'user_id':'a'}))
        f['background_selection']['author_requirement']['limit']='新的合成要求'
        self.assertNotEqual(a,key(f,m.plan(f,s,sets),{'user_id':'a'}))

    def test_new_stage_requires_approval_and_old_frozen_content_is_unchanged(self):
        self.assertNotIn('background_selection',frozen()['runtime_config'])
        self.assertNotIn('background_selection',bound_content(frozen()))
        f=selection_frozen()
        self.assertEqual(f['selection_profile']['runtime_config']['max_tokens'],8192)
        self.assertEqual(f['runtime_config']['max_tokens'],16384)
        f['capacity_contract']['approved_policy']['authoring_defaults'].pop('background_selection')
        with self.assertRaisesRegex(ValueError,'background_selection_approval_required'):selection_profile(f)

    def test_projection_hard_retention_manifest_and_followup_share_the_set(self):
        f,s,sets=fixture(5);p=m.plan(f,s,sets)
        result=m.finalize(p,[m.process(seg,response(seg)) for seg in p['segments']])
        r=required.select(s,sets,selection=result)
        self.assertEqual(r['by_object']['o1']['row_ids'],['o1'])
        self.assertIn('object_original',r['by_object']['o1']['reasons']['o1'])
        # The very same frozen selection is consumed by primary and followup.
        prepared=preparation([row(i) for i in range(1,6)])
        prepared['required_sources']=r
        prepared['coverage']['background_selection']=result
        a=inputs.request(f,s,prepared,[('o1','c1')])
        b=inputs.request(f,s,prepared,[('o1','c1')],round_index=1,repairs=[])
        for req in (a,b):
            mapping=req['manifest']['host_map']
            self.assertEqual([v['object_ids'] for v in mapping.values() if v['kind']=='source_row'],[['o1']])
            self.assertEqual(inputs.validate_manifest(req['manifest']),req['messages'])
            self.assertNotIn('合成无关',req['messages'][1]['content'])
        self.assertEqual(a['manifest']['required_sources'],b['manifest']['required_sources'])
        prepared['materials']=[v for v in prepared['materials'] if v['kind']!='source_row']
        with self.assertRaisesRegex(ValueError,'not_delivered'):inputs.request(f,s,prepared,[('o1','c1')])

    def test_calculation_inputs_unchanged_and_dependencies_override_exclusion(self):
        from app.services.packet_fact_preparation import calculate
        f,s,sets=fixture(5)
        f['fact_preparation']['calculations']=[dict(id='count',operation='count',source_set_ref='peers',
            operands=[],check_ids=['c1'],time_role='source_date',source_locator=f['local_rules'][0]['source_locator'])]
        before=calculate(f['fact_preparation'],sets,s['objects'][0],version_ref={})
        p=m.plan(f,s,sets);result=m.finalize(p,[m.process(seg,response(seg)) for seg in p['segments']])
        r=required.select(s,sets,selection=result)
        self.assertEqual(set(r['by_object']['o1']['row_ids']),{f'o{i}' for i in range(1,6)})
        self.assertEqual(calculate(f['fact_preparation'],sets,s['objects'][0],version_ref={}),before)

    def test_delivery_is_separate_from_selection_and_directory_read(self):
        f,s,sets=fixture(3);p=m.plan(f,s,sets)
        result=m.finalize(p,[]);r=required.select(s,sets,selection=result)
        empty=m.delivery_summary(result,s,r,{})
        self.assertEqual(empty['referenced_count'],0)
        self.assertEqual(empty['unread_count'],2)
        full=m.delivery_summary(result,s,r,{'o1':['o1','o2','o3']})
        self.assertEqual(full['referenced_count'],2)
        self.assertEqual(full['unread_count'],0)
        self.assertTrue(full['all_retained_fallback'])


if __name__=='__main__':unittest.main()
