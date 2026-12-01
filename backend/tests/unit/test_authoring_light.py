"""Light creation contracts: valid author actions, not clinical judgement tests."""
from copy import deepcopy
import json
from pathlib import Path
import runpy
import unittest
from uuid import uuid4
from pydantic import ValidationError
from app.schemas.authoring_questions import QuestionnaireState, QuestionnaireEdit
from app.services import authoring_questions as q, authoring_light as light

fixtures=runpy.run_path(str(Path(__file__).resolve().parents[3]/'tasks/b1-authoring/light-fixtures.py'))
DRAFT='b12a9fdc-c793-4f52-94c6-699709edc060'


def state():
    return QuestionnaireState(schema_version='authoring_questions/v3', original_requirement='作者自己的检查需求').model_dump()


def project(s,files=None):
    return q.projection(DRAFT,s,source_contexts={'_light_files':files or {}})


def confirm(s,key,files=None):
    p=project(s,files)
    r=next(r for r in p['core_questions'] if r['key']==key)
    payload=dict(request_id=str(uuid4()),expected_revision=0,disposition=r['answer']['requested_disposition'],
                 **{k:r[k] for k in ('answer_hash','readback_hash','source_hash','target_before_hash')})
    light.confirm(s,p,r['question_id'],payload,user_id='synthetic-member',now='2026-11-09T00:00:00Z',revision=0)


def full():
    s=state()
    for a in fixtures['answers']().values():
        light.save_core(s,a)
    for key in light.ORDER:
        confirm(s,key)
    return s


class AuthoringLightTests(unittest.TestCase):
    def test_d23_confirmations_keep_pre_d23_readback(self):
        path = Path(__file__).resolve().parents[3] / 'tasks/b1-authoring/d23-readback-fixture.json'
        example = json.loads(path.read_text())
        answers = fixtures['answers']()
        answers['C1']['aspects'] = example['aspects']
        answers['C3']['standards'].append({**answers['C3']['standards'][0], 'aspect_id': 'aspect-c'})
        for key, fields in example['answers'].items():
            answers[key].update(fields)
        s = state()
        for value in answers.values():
            light.save_core(s, value)
        for key in light.ORDER:
            confirm(s, key)
        draft = project(s)
        self.assertTrue(draft['requirements_complete'])
        rows = {row['key']: row for row in draft['core_questions']}
        for key, readback in example['baseline_readbacks'].items():
            with self.subTest(key=key):
                self.assertEqual(rows[key]['readback'], readback)
                self.assertEqual(rows[key]['confirmation']['adopted_text'], readback)
        self.assertEqual(rows['C1']['confirmation']['core_answer']['aspects'], example['aspects'])

    def test_d23_missing_method_quotes_aspect_without_its_trailing_stop(self):
        s = state()
        answers = fixtures['answers']()
        answers['C1']['aspects'][0]['label'] = '核对 U.S.。'
        answers['C3']['standards'][0]['method'] = ''
        for key in ('C1', 'C3'):
            light.save_core(s, answers[key])
        self.assertIn(dict(field='standards', message='请写清“核对 U.S.”具体怎样判断。'), light.errors(s, 'C3', {}))
        self.assertEqual(light.aspects(s)[0]['label'], '核对 U.S.。')

    def test_new_record_draft_completes_after_three_receipts(self):
        s = state()
        s['record_core_defaults'] = True
        answers = fixtures['answers']()
        for key in ('C1', 'C2', 'C3'):
            light.save_core(s, answers[key])
            confirm(s, key)
        p = project(s)
        self.assertTrue(p['requirements_complete'])
        self.assertEqual(p['core_confirmation_count'], 3)
        self.assertEqual(p['resolved_count'], 10)
        rows = {row['key']: row for row in p['core_questions']}
        self.assertEqual(rows['C7']['confirmation']['effective_answer']['mode'], 'yes')
        self.assertIn('标准', rows['C7']['default_readback'])
        self.assertEqual(rows['C9']['confirmation']['effective_answer']['aspect_ids'],
                         [a['id'] for a in answers['C1']['aspects']])
        self.assertEqual(project(s)['confirmation_hash'], p['confirmation_hash'])

        # An optional edit is preserved without blocking or silently taking effect.
        light.save_core(s, {**light.DEFAULTS['C5'], 'mode': 'other'})
        pending = project(s)
        self.assertTrue(pending['requirements_complete'])
        self.assertEqual(pending['readback_hash'], p['readback_hash'])
        with self.assertRaises(q.QuestionError):
            confirm(s, 'C5')
        light.save_core(s, {**light.DEFAULTS['C5'], 'mode': 'other', 'note': '逐条看原始记录'})
        confirm(s, 'C5')
        saved = project(s)
        self.assertTrue(saved['requirements_complete'])
        self.assertNotEqual(saved['readback_hash'], p['readback_hash'])
        self.assertIn('逐条看原始记录', saved['sections']['checks'])

    def test_empty_has_exactly_ten_no_defaults_no_confirmations(self):
        s=state();p=project(s)
        self.assertEqual(len(p['core_questions']),10)
        self.assertEqual(p['resolved_count'],0)
        self.assertFalse(p['requirements_complete'])
        self.assertTrue(all(not r['confirmation'] for r in p['core_questions']))
        self.assertEqual(light.answer(s,'C3')['standards'],[])
        self.assertEqual(light.answer(s,'C10')['labels'],[])
        self.assertEqual(len(p['template_responsibilities']),69)
        self.assertEqual(list(p['template_responsibilities'].values()).count('P'),6)
        self.assertEqual(list(p['template_responsibilities'].values()).count('M'),22)
        self.assertTrue(all(r['effective_mode'] in {'platform','general_policy'} for r in p['resolution_map']))

    def test_ten_confirmations_complete_without_any_advanced_or_shape(self):
        s=full();p=project(s)
        self.assertTrue(p['requirements_complete']);self.assertFalse(p['shape_valid'])
        self.assertEqual(p['core_confirmation_count'],10)
        self.assertGreater(p['advanced_unresolved_count'],0)
        self.assertEqual(len(s['confirmations']),0);self.assertEqual(len(s['group_confirmations']),0)
        self.assertEqual(sum(r['status']=='confirmed_not_applicable' for r in p['core_questions']),4)
        self.assertIn(light.GENERAL_NOTICE,p['sections']['notes'])
        self.assertNotIn('例外尚未核对',str(p['sections']))

    def test_same_value_core_saves_preserve_all_ten_receipts_and_completion(self):
        s=full();before=project(s)
        receipts={r['key']:r['confirmation']['confirmation_id'] for r in before['core_questions']}
        for key in light.ORDER:
            with self.subTest(key=key):
                # Go through the actual writable DTO, including defaults and raw text.
                edit=QuestionnaireEdit.model_validate(dict(action='core_answer',core_answer=light.answer(s,key)))
                light.save_core(s,edit.core_answer.model_dump())
                after=project(s)
                self.assertTrue(after['requirements_complete'])
                self.assertEqual({r['key']:r['confirmation']['confirmation_id'] for r in after['core_questions']},receipts)
                self.assertEqual(after['readback_hash'],before['readback_hash'])
        self.assertEqual(len(s['core_confirmations']),10)

    def test_candidates_and_na_choices_do_not_confirm(self):
        s=state()
        for a in fixtures['answers']().values():light.save_core(s,a)
        self.assertEqual(project(s)['resolved_count'],0)
        self.assertNotIn('作者要求',str(project(s)['sections']))
        with self.assertRaises(q.QuestionError):confirm(state(),'C1')

    def test_all_four_standard_modes_and_two_documents(self):
        for mode in ('reference','input','own','combined'):
            with self.subTest(mode=mode):
                s=full();a=light.answer(s,'C3')
                for entry in a['standards']:
                    entry.update(mode=mode,file_ids=['doc-a'] if mode in {'reference','combined'} else [],parts=['reference','own'] if mode=='combined' else [],method='' if mode=='reference' else '作者明确的主要判断方法。')
                light.save_core(s,a);files={'doc-a':dict(file_id='doc-a',name='作者资料甲',version='v-a',version_label='作者可辨认版本甲')}
                confirm(s,'C3',files);p=project(s,files)
                self.assertEqual(next(r for r in p['core_questions'] if r['key']=='C3')['status'],'confirmed_author')
                self.assertEqual(len(s['confirmations']),0)
                self.assertNotIn('source_text',str(s['core_confirmations']))
        a['standards'][0].update(mode='combined',parts=['reference'],file_ids=['doc-a','doc-b'])
        light.save_core(s,a);files['doc-b']={**files['doc-a'],'file_id':'doc-b','name':'资料乙','version':'v-b'}
        self.assertEqual(light.errors(s,'C3',files),[])

    def test_reference_standard_confirms_two_documents_without_a_method(self):
        s = state()
        answers = fixtures['answers']()
        file_ids = ['doc-a', 'doc-b']
        answers['C3']['standards'][0].update(mode='reference', file_ids=file_ids, method='')
        files = {fid: dict(file_id=fid, name=fid, version='v1', version_label='第一版') for fid in file_ids}
        for key in ('C1', 'C2'):
            light.save_core(s, answers[key])
            confirm(s, key)
        light.save_core(s, answers['C3'])

        confirm(s, 'C3', files)

        row = next(row for row in project(s, files)['core_questions'] if row['key'] == 'C3')
        self.assertEqual(row['status'], 'confirmed_author')
        self.assertEqual(light.used_files(row['confirmation']['core_answer']), file_ids)

    def test_bad_standards_cannot_be_confirmed(self):
        for change in (dict(mode=''),dict(mode='reference',file_ids=[]),dict(mode='input',method=''),
                       dict(mode='own',method='随便判断'),dict(mode='own',method='同上。'),dict(mode='combined',parts=['input','own'],method='仅供参考'),
                       dict(mode='combined',parts=['own'],method='有文字'),dict(mode='combined',parts=['reference'],file_ids=['doc-a','doc-a'])):
            s=full();a=light.answer(s,'C3');a['standards'][0].update(change);light.save_core(s,a)
            with self.subTest(change=change),self.assertRaises(q.QuestionError):confirm(s,'C3')

    def test_comparisons_negation_and_line_endings_are_not_rewritten(self):
        s=full();a=light.answer(s,'C3');text='  大于才采用；相等不采用。\r\n不把“未写”当作“不存在”；例外：作者另行说明。  '
        a['standards'][0]['method']=text;light.save_core(s,a);confirm(s,'C3')
        self.assertEqual(light.answer(s,'C3')['standards'][0]['method'],text)
        self.assertIn(text,project(s)['sections']['basis'])

    def test_gap_common_and_sparse_differences_preserve_independent_outcomes(self):
        s=full();a=light.answer(s,'C9');a['diffs']=[dict(id='d1',gap='作者描述的同一缺口',aspect_ids=['aspect-a'],handling=dict(mode='continue',label_id='',condition='方面甲所需事实已有其他记录支持。',ref='')),
            dict(id='d2',gap='作者描述的同一缺口',aspect_ids=['aspect-b'],handling=dict(mode='conditional',label_id='label-a',condition='作者明确的条件成立。',ref=''))]
        light.save_core(s,a);confirm(s,'C9');p=project(s)
        self.assertTrue(p['requirements_complete'])
        self.assertIn('不代表正常',p['sections']['checks'])
        self.assertEqual(light.answer(s,'C9')['diffs'][0]['handling']['label_id'],'')
        self.assertNotIn('正常',light.answer(s,'C10')['labels'][0]['word'])

    def test_conditional_missing_label_scope_or_reason_fails(self):
        variants=[dict(mode='continue',condition=''),dict(mode='conditional',label_id='label-a',condition=''),
                  dict(mode='uncertain',label_id='unknown'),dict(mode='excluded',ref='',condition='不能以缺信息排除')]
        for value in variants:
            s=full();a=light.answer(s,'C9');a['common'].update(value);light.save_core(s,a)
            with self.subTest(value=value),self.assertRaises(q.QuestionError):confirm(s,'C9')

    def test_duplicate_exact_gap_aspect_is_rejected_but_disjoint_is_allowed(self):
        s=full();a=light.answer(s,'C9');d=dict(id='one',gap='同一情况',aspect_ids=['aspect-a'],handling=deepcopy(a['common']))
        a['diffs']=[d,{**deepcopy(d),'id':'two'}];light.save_core(s,a)
        self.assertTrue(light.errors(s,'C9',{},dict(C10=True)))
        a['diffs'][1]['aspect_ids']=['aspect-b'];light.save_core(s,a)
        self.assertEqual(light.errors(s,'C9',{},dict(C10=True)),[])

    def test_only_actual_core_dependencies_invalidate(self):
        s=full();a=light.answer(s,'C10');a['labels'][0]['meaning']='修改作者词义';light.save_core(s,a);p=project(s)
        self.assertEqual({r['key'] for r in p['core_questions'] if r['status']=='stale'},{'C10','C9'})
        s=full();a=light.answer(s,'C7');a['mode']='yes';a.update(evidence='作者时间证据',enough='作者充分条件');light.save_core(s,a)
        self.assertEqual({r['key'] for r in project(s)['core_questions'] if r['status']=='stale'},{'C7'})

    def test_new_aspect_does_not_inherit_standard_or_common_confirmation(self):
        s=full();a=light.answer(s,'C1');a['aspects'].append(dict(id='new-aspect',label='新方面'));light.save_core(s,a);confirm(s,'C1');p=project(s)
        self.assertEqual({r['key'] for r in p['core_questions'] if r['status']=='stale'},{'C3','C9'})
        self.assertNotIn('new-aspect',[x['aspect_id'] for x in light.answer(s,'C3')['standards']])
        self.assertEqual(len(light.answer(s,'C9')['aspect_ids']),2)

    def test_F3_two_aspects_reduce_to_one_then_remaining_standard_can_confirm(self):
        s=full();original=deepcopy(light.answer(s,'C3'));history=deepcopy(s['core_confirmations'])
        a=light.answer(s,'C1');a['aspects']=a['aspects'][:1];light.save_core(s,a);confirm(s,'C1')
        self.assertEqual(next(r for r in project(s)['core_questions'] if r['key']=='C3')['status'],'stale')
        # The editor changes the only visible row; the retired row remains audit input.
        a=light.answer(s,'C3');a['standards'][0]['method']='作者重新核对的当前标准。';light.save_core(s,a)
        confirm(s,'C3');row=next(r for r in project(s)['core_questions'] if r['key']=='C3')
        self.assertEqual(row['status'],'confirmed_author')
        self.assertEqual(len(row['confirmation']['effective_answer']['standards']),1)
        self.assertNotIn(original['standards'][1]['method'],project(s)['sections']['basis'])
        self.assertEqual(light.answer(s,'C3')['standards'][1],original['standards'][1])
        self.assertEqual(s['core_confirmations'][:len(history)],history)

    def test_F3_retired_standard_reference_is_not_a_current_dependency(self):
        s=full();a=light.answer(s,'C3');a['standards'][1].update(mode='reference',file_ids=['retired-ref'],method='')
        light.save_core(s,a);files={'retired-ref':dict(file_id='retired-ref',name='旧方面资料',version='v1',version_label='版本一')}
        confirm(s,'C3',files)
        a=light.answer(s,'C1');a['aspects']=a['aspects'][:1];light.save_core(s,a);confirm(s,'C1')
        confirm(s,'C3',{})
        row=next(r for r in project(s,{})['core_questions'] if r['key']=='C3')
        self.assertEqual(row['status'],'confirmed_author')
        self.assertEqual(row['confirmation']['context_snapshot']['references'],{})
        self.assertEqual(len(row['confirmation']['effective_answer']['standards']),1)
        self.assertEqual(light.answer(s,'C3')['standards'][1]['file_ids'],['retired-ref'])
        self.assertNotIn('旧方面资料',project(s,{})['sections']['basis'])

    def test_reference_version_or_acl_changes_only_actual_core_users(self):
        s=full();a=light.answer(s,'C3');a['standards'][0].update(mode='reference',file_ids=['doc-a'],method='');light.save_core(s,a)
        files={'doc-a':dict(file_id='doc-a',name='真实资料身份示意',version='v1',version_label='版本一')};confirm(s,'C3',files)
        self.assertEqual(next(r for r in project(s,{})['core_questions'] if r['key']=='C3')['status'],'stale')
        files['doc-a']['version']='v2';self.assertEqual(next(r for r in project(s,files)['core_questions'] if r['key']=='C3')['status'],'stale')
        self.assertEqual(next(r for r in project(s,files)['core_questions'] if r['key']=='C7')['status'],'confirmed_not_applicable')

    def test_platform_inputs_and_advanced_scope_or_labels_cannot_override_core(self):
        s=full();rows=q.manifest(DRAFT,s)
        for tid in light.PURE_PLATFORM|{'G1.aspects'}:
            row=next(r for r in rows if r['template_id']==tid)
            with self.subTest(tid=tid),self.assertRaises(q.QuestionError):light.guard_advanced(s,row,{'labels':[]})
        row=next(r for r in rows if r['template_id']=='G8.labels')
        with self.assertRaises(q.QuestionError):light.guard_advanced(s,row,{'labels':['冒出来的新词']})
        for forged in (dict(action='core_answer',core_answer={'key':'C1','platform_policy_binding':{}}),
                       dict(action='core_answer',core_answer={'key':'C5','mode':'not_applicable'})):
            with self.assertRaises(ValidationError):QuestionnaireEdit.model_validate(forged)

    def test_na_preserves_inactive_inputs_and_single_record_remains_in_scope(self):
        s=full();a=light.answer(s,'C5');a.update(note='作者保留的补充原话',aspect_ids=['aspect-a']);light.save_core(s,a);confirm(s,'C5');p=project(s)
        self.assertIn('范围内记录均按已选方面照常检查',next(r for r in p['core_questions'] if r['key']=='C5')['readback'])
        self.assertNotIn('作者保留的补充原话',p['sections']['checks'])
        self.assertEqual(light.answer(s,'C5')['note'],'作者保留的补充原话')

    def test_title_names_do_not_change_question_catalog_or_initial_choices(self):
        first=project(state());s=state();s['original_requirement']='完全不同的作者名称';second=project(s)
        self.assertEqual([(r['key'],r['prompt'],r['core_answer']) for r in first['core_questions']],[(r['key'],r['prompt'],r['core_answer']) for r in second['core_questions']])

    def test_inactive_gap_label_is_preserved_as_input_but_is_not_an_effective_conclusion(self):
        s=full();a=light.answer(s,'C9');a['common'].update(mode='continue',label_id='label-a',ref='C2',condition='相关事实仍有记录支持。')
        light.save_core(s,a);confirm(s,'C9');record=s['core_confirmations'][-1]
        self.assertEqual(record['core_answer']['common']['label_id'],'label-a')
        self.assertEqual(record['effective_answer']['common']['label_id'],'')
        self.assertEqual(record['effective_answer']['common']['ref'],'')
        self.assertNotIn('作者用词甲',record['adopted_text'])

    def test_unselected_reference_row_is_a_savable_candidate_not_a_standard(self):
        value={'action':'core_answer','core_answer':{'key':'C3','standards':[dict(aspect_id='aspect-a',mode='combined',parts=['reference'],file_ids=[''])]}}
        edit=QuestionnaireEdit.model_validate(value).model_dump();s=full();light.save_core(s,edit['core_answer'])
        self.assertEqual(light.used_files(edit['core_answer']),[])
        self.assertFalse(project(s)['core_complete'])
        with self.assertRaises(q.QuestionError):confirm(s,'C3')

    def test_legacy_denominators_have_traceable_modes_without_fake_signatures(self):
        burden=runpy.run_path(str(Path(__file__).resolve().parents[3]/'tasks/b1-authoring/burden-fixtures.py'))
        for name,count in [('ppi',696),('lab',578)]:
            draft,s,_=burden['case'](name)
            old=q.manifest(draft,s);s={**QuestionnaireState.model_validate(s).model_dump(),'schema_version':'authoring_questions/v3'}
            p=q.projection(draft,s)
            self.assertEqual(len(p['resolution_map']),count)
            self.assertEqual({r['question_id'] for r in p['resolution_map']},{r['question_id'] for r in old})
            self.assertEqual(p['resolved_count'],0)
            self.assertTrue(all(r['effective_mode'] in {'platform','general_policy'} for r in p['resolution_map']))


if __name__=='__main__':unittest.main()
