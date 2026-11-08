"""B1 burden-fix adversarial contracts. All answers are authored synthetic fixtures."""
from copy import deepcopy
from pathlib import Path
import json
import runpy
import unittest
from uuid import uuid4

from pydantic import ValidationError
from app.schemas.authoring_questions import QuestionnaireState, ConfirmQuestionGroupRequest, QuestionnaireEdit, DraftAnswer
from app.services import authoring_questions as q, authoring_question_groups as g
from backend.tests.unit.test_authoring_questions import author_answer, confirm, DRAFT

fixture=runpy.run_path(str(Path(__file__).resolve().parents[3]/'tasks/b1-authoring/burden-fixtures.py'))


def staged(name='ppi',family='G6.availability'):
    draft,state,items=fixture['case'](name)
    plan=next(p for p in fixture['package'](name,draft,state,items) if p['group']['group_id']==family)
    g.save_group(draft,state,fixture['edit_for'](state,plan))
    return draft,state,items,plan


def approve(draft,state,gid,sources=None):
    projected=q.projection(draft,state,sources)
    payload=fixture['payload'](projected,gid,request_id=str(uuid4()))
    group=next(v for v in projected['groups'] if v['group_id']==gid)
    g.validate_group(state,projected,group,payload,sources or {})
    record=g.confirm_state(state,projected,group,payload,confirmation_id=str(uuid4()),user_id='synthetic-author',now='2026-11-08T00:00:00Z',revision=1)
    return record


class AuthoringQuestionGroupsTests(unittest.TestCase):
    def test_t01_catalog_partitions_all_69_templates_and_original_leaf_ids(self):
        self.assertEqual(len(g.FAMILIES),32)
        tids=[t for f in g.FAMILIES for t in f['template_ids']]
        self.assertEqual(len(tids),69);self.assertEqual(set(tids),set(q.TEMPLATES))
        for name,n in [('ppi',696),('lab',578)]:
            draft,state,_=fixture['case'](name)
            legacy={r['question_id'] for r in q.manifest(draft,{**state,'schema_version':'authoring_questions/v1'})}
            projected=q.projection(draft,state)
            leaves=[pair['question_id'] for group in projected['groups'] for row in group['coverage_rows'] for cell in row['cells'] for pair in cell['pairs']]
            self.assertEqual(len(leaves),n);self.assertEqual(len(set(leaves)),n);self.assertEqual(set(leaves),legacy)
            baseline=json.loads((Path(__file__).resolve().parents[3]/'tasks/b1-authoring/synthetic-expansions.json').read_text())
            frozen=next(record for record in baseline if record['kind']==name)
            self.assertEqual(set(leaves),{r['question_id'] for r in frozen['questions']})

    def test_t02_one_action_adopts_42_missing_and_does_not_close_other_templates(self):
        draft,state,_,_=staged()
        group=state['group_drafts']['G6.availability']
        group['members']=[m for m in group['members'] if state['shared_decisions'][m['decision_id']]['template_id']=='G6.missing']
        receipt=approve(draft,state,'G6.availability')
        self.assertEqual(len(receipt['members']),42)
        projected=q.projection(draft,state)
        self.assertEqual(projected['resolved_count'],42)
        self.assertEqual(projected['confirmation_count'],1)
        self.assertEqual(projected['independent_answer_count'],1)
        self.assertTrue(all(r['status']=='open' for r in projected['questions'] if r['template_id']=='G6.unread'))

    def test_t03_candidate_is_not_approval_or_body(self):
        draft,state,_,_=staged()
        projected=q.projection(draft,state)
        self.assertEqual(projected['resolved_count'],0)
        self.assertFalse(any(projected['sections'].values()))
        self.assertFalse(projected['requirements_complete'])

    def test_t04_t07_member_versions_invalidate_only_actual_subscribers(self):
        draft,state,_,plan=staged();approve(draft,state,'G6.availability')
        edit=fixture['edit_for'](state,plan)
        decision=next(d for d in edit['decisions'] if d['template_id']=='G6.unread')
        decision['answer']=author_answer('新的未读完说明，不能自动当成缺记载。')
        g.save_group(draft,state,edit)
        projected=q.projection(draft,state)
        self.assertTrue(all(r['status']=='stale' for r in projected['questions'] if r['template_id']=='G6.unread'))
        self.assertTrue(all(r['status']=='confirmed_author' for r in projected['questions'] if r['template_id'] in {'G6.missing','G6.unreadable'}))
        self.assertNotIn('新的未读完说明',str(projected['sections']))

    def test_t05_t06_independent_exception_shadows_parent_without_fallback(self):
        draft,state,_,plan=staged();approve(draft,state,'G6.availability')
        question=next(r for r in q.manifest(draft,state) if r['template_id']=='G6.missing')
        qid=question['question_id']
        state['answers'][qid]=author_answer('独立例外原话，不引用父答案。')
        state['resolution_bindings'][qid]=dict(resolution_kind='direct',confirmation_id=None)
        state['direct_dependencies'][qid]=dict(complete=True,decision_ids=[],bindings={})
        # Use the existing direct-confirm fixture, with this draft's stable IDs.
        projected=q.projection(draft,state);row=next(r for r in projected['questions'] if r['question_id']==qid)
        cid=str(uuid4());state['confirmations'].append(dict(question_id=qid,confirmation_id=cid,fingerprint=row['fingerprint'],
            member_scope_hash=q.digest(g.member_scope(state,row)),
            answer_hash=row['answer_hash'],answer=deepcopy(state['answers'][qid]),adopted_text=q.adopted_text(state['answers'][qid],'author'),status='confirmed_author',dependencies={}))
        state['resolution_bindings'][qid]=dict(resolution_kind='direct',confirmation_id=cid)
        edit=fixture['edit_for'](state,plan)
        edit['group']['members']=[m for m in edit['group']['members'] if m['question_id']!=qid]
        decision=next(d for d in edit['decisions'] if d['template_id']=='G6.missing')
        decision['answer']=author_answer('共用缺记载处理修改。')
        g.save_group(draft,state,edit)
        projected=q.projection(draft,state)
        self.assertEqual(next(r['status'] for r in projected['questions'] if r['question_id']==qid),'confirmed_author')
        self.assertIn('独立例外原话',projected['sections']['checks'])
        for answer in [DraftAnswer().model_dump(),DraftAnswer(requested_disposition='pending',pending_reason='稍后补充').model_dump()]:
            state['answers'][qid]=answer
            row=next(r for r in q.projection(draft,state)['questions'] if r['question_id']==qid)
            self.assertNotIn(row['status'],q.RESOLVED)
            self.assertIsNone(row['decision_ref'])

    def test_t08_new_field_does_not_inherit_closed_members(self):
        draft,state,items,_=staged();approve(draft,state,'G6.availability')
        old=q.projection(draft,state)
        value=deepcopy(items['quantity']);value['id']=str(uuid4());value['label']='新登记字段';state['items'].append(value)
        g.set_scope(state,value,dict(state='selected',reason='',impact=''))
        projected=q.projection(draft,state)
        new=[r for r in projected['questions'] if value['id'] in r['bindings']]
        self.assertTrue(new);self.assertTrue(all(r['status']=='open' for r in new))
        self.assertEqual(projected['resolved_count'],old['resolved_count'])

    def test_t08_t13_empty_inventory_premise_cannot_close_registered_calculation(self):
        draft,state,_,plan=staged('lab','G4.calculations')
        plan['decisions'][0]['empty_inventory_kinds']=['calculation']
        plan['decisions'][0]['answer']=DraftAnswer(requested_disposition='not_applicable',reason='无计算',impact='本格').model_dump()
        g.save_group(draft,state,fixture['edit_for'](state,plan))
        with self.assertRaisesRegex(q.QuestionError,'empty_inventory_contradiction'):approve(draft,state,'G4.calculations')
        draft,state,items,_=staged('ppi','G4.calculations');approve(draft,state,'G4.calculations')
        new=deepcopy(items['parameter']);new.update(id=str(uuid4()),kind='calculation',label='新计算');state['items'].append(new)
        # Its old placeholder is removed by the frozen manifest, and new leaves remain open.
        self.assertTrue(all(r['status']=='open' for r in q.projection(draft,state)['questions'] if r['template_id'] in q.CALCULATION))

    def test_t09_compression_keeps_exact_pairs_and_separates_pending(self):
        draft,state,items,_=staged()
        projected=q.projection(draft,state);group=next(g for g in projected['groups'] if g['group_id']=='G6.availability')
        self.assertEqual(len(group['coverage_rows']),7)
        original={r['question_id']:r['bindings'] for r in projected['questions'] if r['family_id']=='G6.availability'}
        restored={p['question_id']:p['bindings'] for row in group['coverage_rows'] for cell in row['cells'] for p in cell['pairs']}
        self.assertEqual(restored,original)
        # A--alpha and B--beta are explicit tuples, never two cross products.
        fake=[dict(question_id='x',template_id='G6.missing',bindings=['a','alpha'],binding_snapshot=[dict(id='a',kind='aspect',label='A'),dict(id='alpha',kind='scenario',label='甲')],status='open'),
              dict(question_id='y',template_id='G6.missing',bindings=['b','beta'],binding_snapshot=[dict(id='b',kind='aspect',label='B'),dict(id='beta',kind='scenario',label='乙')],status='pending')]
        rows=g.coverage_rows(fake,[],state)
        self.assertEqual([p['labels'] for row in rows for cell in row['cells'] for p in cell['pairs']],[['A','甲'],['B','乙']])

    def test_t12_cross_family_or_duplicate_member_rejected(self):
        draft,state,_,plan=staged()
        for wrong in ['G1.task','G6.integrity','all']:
            bad=fixture['edit_for'](state,plan);bad['group']['family_id']=wrong
            with self.assertRaisesRegex(q.QuestionError,'family_invalid'):g.save_group(draft,state,bad)
        bad=fixture['edit_for'](state,plan);bad['group']['members'].append(bad['group']['members'][0])
        with self.assertRaisesRegex(q.QuestionError,'member_invalid'):g.save_group(draft,state,bad)

    def test_t13_t14_empty_answer_and_forbidden_na_cannot_be_approved(self):
        draft,state,_,plan=staged('ppi','G1.task')
        plan['decisions'][0]['answer']=DraftAnswer(requested_disposition='not_applicable',reason='示意理由',impact='示意影响').model_dump()
        g.save_group(draft,state,fixture['edit_for'](state,plan))
        with self.assertRaisesRegex(q.QuestionError,'inventory_confirmation_required'):approve(draft,state,'G1.task')
        draft,state,_,plan=staged()
        plan['decisions'][1]['answer']=DraftAnswer().model_dump()
        g.save_group(draft,state,fixture['edit_for'](state,plan))
        with self.assertRaisesRegex(q.QuestionError,'answer_scope_required'):approve(draft,state,'G6.availability')

    def test_t15_t23_same_text_is_not_identity_and_shared_prose_is_not_multiplied(self):
        draft,state,_,plan=staged()
        for decision in plan['decisions']:decision['answer']=author_answer('同字原话，但模板与含义独立。')
        g.save_group(draft,state,fixture['edit_for'](state,plan));approve(draft,state,'G6.availability')
        projected=q.projection(draft,state)
        self.assertEqual(projected['independent_answer_count'],3)
        self.assertEqual(projected['sections']['checks'].count('同字原话，但模板与含义独立。'),3)
        self.assertEqual(projected['resolved_count'],126)
        self.assertTrue(all(not r['answer']['text'] for r in projected['questions'] if r['decision_ref']))

    def test_t20_returning_to_old_text_keeps_new_version_and_old_preview_rejected(self):
        draft,state,_,plan=staged();old=q.projection(draft,state);approve(draft,state,'G6.availability')
        changed=fixture['edit_for'](state,plan);changed['decisions'][0]['answer']=author_answer('新文字')
        g.save_group(draft,state,changed)
        g.save_group(draft,state,fixture['edit_for'](state,plan))
        projected=q.projection(draft,state)
        self.assertTrue(any(r['status']=='stale' for r in projected['questions']))
        group=next(v for v in projected['groups'] if v['group_id']=='G6.availability')
        with self.assertRaisesRegex(q.QuestionError,'readback_changed'):g.validate_group(state,projected,group,fixture['payload'](old,'G6.availability'),{})

    def test_t21_exception_requires_explicit_replacement_and_forged_pointer_fails_closed(self):
        draft,state,_,plan=staged();qid=plan['group']['members'][0]['question_id']
        state['answers'][qid]=DraftAnswer(requested_disposition='pending',pending_reason='独立待定').model_dump()
        with self.assertRaisesRegex(q.QuestionError,'exception_protected'):g.save_group(draft,state,fixture['edit_for'](state,plan))
        edit=fixture['edit_for'](state,plan);edit['group']['members'][0]['replace_independent']=True
        g.save_group(draft,state,edit);approve(draft,state,'G6.availability')
        state['resolution_bindings'][qid]['member_hash']='0'*64
        row=next(r for r in q.projection(draft,state)['questions'] if r['question_id']==qid)
        self.assertNotIn(row['status'],q.RESOLVED)

    def test_t25_host_claims_and_partial_request_are_not_public_writes(self):
        draft,state,_,_=staged();p=q.projection(draft,state)
        payload=fixture['payload'](p,'G6.availability')
        for key in ['group_members_hash','displayed_coverage_hash']:
            bad={**payload,key:'0'*64}
            with self.assertRaisesRegex(q.QuestionError,'readback_changed'):g.validate_group(state,p,p['groups'][20],bad,{})
        with self.assertRaises(ValidationError):ConfirmQuestionGroupRequest.model_validate({**payload,'group_completed':True})
        with self.assertRaises(ValidationError):QuestionnaireEdit.model_validate(dict(action='save_group',resolution_bindings={}))

    def test_t30_title_has_no_effect_on_catalog_or_leaf_bindings(self):
        draft,state,_=fixture['case']('ppi');before=q.projection(draft,state)
        for requirement in ['PPI','检验','无关标题']:
            changed={**state,'original_requirement':requirement};after=q.projection(draft,changed)
            self.assertEqual([r['question_id'] for r in before['questions']],[r['question_id'] for r in after['questions']])
            self.assertEqual([v['family_id'] for v in before['groups']],[v['family_id'] for v in after['groups']])

    def test_impact_is_six_explicit_cases_or_an_author_declared_common_statement(self):
        draft,state,_,plan=staged('ppi','G6.impact_table')
        decision=plan['decisions'][0]
        decision['impact_cases']=[]
        g.save_group(draft,state,fixture['edit_for'](state,plan))
        with self.assertRaisesRegex(q.QuestionError,'impact_cases_required'):approve(draft,state,'G6.impact_table')
        cases=[dict(gap_types=[kind],fragment=f'合成独立影响：{kind}；') for kind in g.GAP_TYPES]
        text=''.join(c['fragment'] for c in cases)
        decision['answer']=author_answer(text);decision['impact_cases']=cases
        g.save_group(draft,state,fixture['edit_for'](state,plan));approve(draft,state,'G6.impact_table')
        projected=q.projection(draft,state)
        self.assertEqual(projected['independent_answer_count'],6)
        for name in g.GAP_NAMES.values():self.assertIn(name,projected['sections']['checks'])
        decision['impact_cases'][-1]['gap_types']=['missing']
        g.save_group(draft,state,fixture['edit_for'](state,plan))
        with self.assertRaisesRegex(q.QuestionError,'impact_cases_required'):approve(draft,state,'G6.impact_table')

    def test_long_shared_answer_is_written_once_and_coverage_keeps_every_member(self):
        draft,state,_,plan=staged()
        plan['group']['members']=[m for m in plan['group']['members'] if next(d for d in plan['decisions'] if d['decision_id']==m['decision_id'])['template_id']=='G6.missing']
        decision=next(d for d in plan['decisions'] if d['template_id']=='G6.missing')
        text='长原话，保留否定与限定。\r\n'*1500
        decision['answer']=author_answer(text)
        g.save_group(draft,state,fixture['edit_for'](state,plan));approve(draft,state,'G6.availability')
        p=q.projection(draft,state)
        self.assertEqual(p['sections']['checks'].count(text),1)
        self.assertEqual(p['resolved_count'],42)
        locations=[r['body_location'] for r in p['resolution_map'] if r['body_location']]
        self.assertEqual(len(locations),42);self.assertEqual(len({r['anchor'] for r in locations}),1)
        self.assertEqual(len({r['text_hash'] for r in locations}),1)

    def test_group_acknowledgement_is_strict_and_explicit(self):
        draft,state,_,_=staged();p=q.projection(draft,state);payload=fixture['payload'](p,'G6.availability')
        for value in [False,1,'true',None]:
            with self.assertRaises(ValidationError):ConfirmQuestionGroupRequest.model_validate({**payload,'acknowledges_displayed_scope':value})

    def test_shared_cycles_and_dangling_receipts_never_supply_a_resolution(self):
        draft,state,_,plan=staged()
        first,second=plan['decisions'][:2]
        first['dependency_decision_ids']=[second['decision_id']]
        second['dependency_decision_ids']=[first['decision_id']]
        g.save_group(draft,state,fixture['edit_for'](state,plan))
        with self.assertRaisesRegex(q.QuestionError,'reference_stale'):approve(draft,state,'G6.availability')
        self.assertEqual(state['group_confirmations'],[])
        self.assertEqual(q.projection(draft,state)['resolved_count'],0)
        draft,state,_,plan=staged();approve(draft,state,'G6.availability')
        qid=plan['group']['members'][0]['question_id']
        state['resolution_bindings'][qid]['group_confirmation_id']='unknown-receipt'
        projected=q.projection(draft,state)
        self.assertNotIn(next(r['status'] for r in projected['questions'] if r['question_id']==qid),q.RESOLVED)
        self.assertEqual(projected['resolved_count'],125)

    def test_registered_parameter_edges_cannot_be_removed_by_complete_empty_dependencies(self):
        draft,state,items=fixture['case']('ppi');plans=fixture['package']('ppi',draft,state,items)
        condition=next(p for p in plans if p['group']['group_id']=='G2.conditions')
        g.save_group(draft,state,fixture['edit_for'](state,condition))
        p=q.projection(draft,state);group=next(v for v in p['groups'] if v['group_id']=='G2.conditions')
        self.assertEqual(len(group['unconfirmed_dependency_question_ids']),3)
        with self.assertRaisesRegex(q.QuestionError,'reference_stale'):approve(draft,state,'G2.conditions')
        parameter=next(p for p in plans if p['group']['group_id']=='G7.parameters')
        g.save_group(draft,state,fixture['edit_for'](state,parameter));approve(draft,state,'G7.parameters')
        for candidate in (p for p in plans if p['group']['group_id']=='G2.conditions'):
            g.save_group(draft,state,fixture['edit_for'](state,candidate));approve(draft,state,'G2.conditions')
        before=q.projection(draft,state)
        changed=fixture['edit_for'](state,parameter)
        next(d for d in changed['decisions'] if d['template_id']=='G7.value')['answer']=author_answer('参数口径改版，仅为合成声明，不提供默认值。')
        g.save_group(draft,state,changed)
        after=q.projection(draft,state)
        linked=[r for r in after['questions'] if r['family_id']=='G2.conditions' and items['threshold']['id'] in r['bindings']]
        other=[r for r in after['questions'] if r['family_id']=='G2.conditions' and items['single']['id'] in r['bindings']]
        self.assertTrue(linked);self.assertTrue(all(r['status']=='stale' for r in linked))
        self.assertTrue(all(r['status']=='confirmed_author' for r in other))
        self.assertGreater(before['resolved_count'],after['resolved_count'])
