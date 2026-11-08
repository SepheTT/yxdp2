"""B1 deterministic skeleton, provenance and completion contracts; synthetic content only."""
from copy import deepcopy
from uuid import uuid4
import unittest
from pydantic import ValidationError

from app.schemas.authoring_questions import QuestionnaireState, RegisteredItem, DraftAnswer
from app.schemas.authoring_form import AuthoringFormInput, CreateAuthoringFormRequest, UpdateAuthoringFormRequest
from app.services import authoring_questions as q

DRAFT = '0d236c1d-823f-4b7d-9efa-54a88a7996aa'


def item(kind, label, **kwargs):
    return RegisteredItem(id=str(uuid4()), kind=kind, label=label, **kwargs).model_dump()


def synthetic_case(name='simple'):
    requirement = '帮我检查住院病历里的 PPI 使用是否合理' if name == 'ppi' else '示意：按每个独立测次核对合成报告，逐次保留，不代替专业判断'
    state = QuestionnaireState(original_requirement=requirement).model_dump()
    aspect = item('aspect', '示意范围与逐项判断')
    scenarios = [item('scenario', label, aspect_ids=[aspect['id']]) for label in
                 (['示意首次记录', '示意再次记录'] if name != 'simple' else ['示意情形'])]
    fields = [item('field', label, aspect_ids=[aspect['id']], scenario_ids=[s['id'] for s in scenarios])
              for label in (['示意对象标识', '示意发生时间', '示意原始表达', '示意量的单位', '示意状态', '示意前提']
                            if name == 'lab' else ['示意对象标识', '示意原始表达'] if name == 'ppi' else ['示意字段'])]
    source = item('source', '合成资料的实际条款', field_ids=[f['id'] for f in fields], aspect_ids=[aspect['id']])
    relationship = item('relationship', '示意同源、归属及版本关系', field_ids=[f['id'] for f in fields], aspect_ids=[aspect['id']])
    expressions = [item('expression', text, aspect_ids=[aspect['id']]) for text in
                   (['示意原文限定表达', '示意撤回状态', '示意替代关系'] if name == 'lab' else ['示意原文限定表达'])]
    condition = item('condition', '作者登记的示意条件', aspect_ids=[aspect['id']])
    calculation = item('calculation', '仅记录作者声明的示意转换，不执行', aspect_ids=[aspect['id']])
    representation = item('representation', '示意原值及其表示', related_ids=[calculation['id']], aspect_ids=[aspect['id']])
    parameter = item('parameter', '示意参数（没有业务值）', aspect_ids=[aspect['id']])
    state['items'] = [aspect, *scenarios, *fields, source, relationship, *expressions, condition, calculation, representation, parameter]
    return state


def author_answer(text='示意作者规定：仅核对登记内容；不推断未记载事实。', **kwargs):
    return DraftAnswer(text=text, scope='本题已登记的示意对象', premise='仅在作者明确登记的前提成立时',
        sources=[dict(kind='author_text', fragment=text, original_text=text)], **kwargs).model_dump()


def put_answer(state, question, answer):
    state['answers'][question['question_id']] = answer


def confirm(state, question_id, *, source_valid=None):
    projected = q.projection(DRAFT, state, source_valid)
    question = next(r for r in projected['questions'] if r['question_id'] == question_id)
    answer = question['answer']
    q.validate_answer(question, answer, projected['questions'])
    state['confirmations'].append(dict(question_id=question_id, confirmation_id=str(uuid4()),
        fingerprint=question['fingerprint'], answer_hash=question['answer_hash'], answer=deepcopy(answer),
        adopted_text=q.adopted_text(answer, answer['requested_disposition']) if question['destination']=='body_section' else '',
        status='confirmed_not_applicable' if answer['requested_disposition']=='not_applicable' else 'confirmed_author',
        dependencies=question['dependencies']))
    return state['confirmations'][-1]


class AuthoringQuestionsTests(unittest.TestCase):
    def test_69_templates_empty_bindings_never_shrink_denominator(self):
        state = QuestionnaireState(original_requirement='一句话').model_dump()
        result = q.projection(DRAFT, state)
        self.assertEqual(len(q.TEMPLATES), 69)
        self.assertEqual(result['total'], 69)
        self.assertEqual(result['unresolved_count'], 69)
        self.assertFalse(result['requirements_complete'])
        self.assertTrue(any(r['pending_reason']=='unexpanded' for r in result['questions']))
        # A partial assistant answer has no authority in host state or form DTO.
        with self.assertRaises(ValidationError):
            QuestionnaireState.model_validate({**state, 'required_manifest': [], 'completed': True})

    def test_two_synthetic_case_expansions_exceed_old_question_cap_without_truncation(self):
        for name in ('ppi', 'lab'):
            state = synthetic_case(name)
            result = q.projection(DRAFT, state)
            self.assertEqual({r['template_id'] for r in result['questions']}, set(q.TEMPLATES))
            self.assertEqual(result['unresolved_count'], result['total'])
            self.assertFalse(result['requirements_complete'])
            count = len([r for r in result['questions'] if r['template_id']=='G6.missing'])
            self.assertEqual(count, (2*2 if name=='ppi' else 6*2))
            if name=='lab':
                self.assertGreater(result['total'], 256)

    def test_stable_ids_ignore_order_and_rename_but_fingerprint_tracks_only_dependencies(self):
        state = synthetic_case('lab')
        before = q.manifest(DRAFT, state)
        state['items'].reverse()
        after = q.manifest(DRAFT, state)
        self.assertEqual({r['question_id'] for r in before}, {r['question_id'] for r in after})
        field = next(i for i in state['items'] if i['kind']=='field')
        field['label'] += '（改名）'
        renamed = {r['question_id']: r for r in q.manifest(DRAFT, state)}
        for r in before:
            self.assertEqual(r['question_id'], renamed[r['question_id']]['question_id'])
            if r['template_id']=='G3.cutoff':
                self.assertEqual(r['fingerprint'], renamed[r['question_id']]['fingerprint'])
        self.assertTrue(any(r['fingerprint']!=renamed[r['question_id']]['fingerprint'] for r in before))

    def test_g6_only_declared_field_scenario_associations(self):
        state = synthetic_case('ppi')
        scenarios = [i for i in state['items'] if i['kind']=='scenario']
        next(i for i in state['items'] if i['kind']=='field')['scenario_ids']=[scenarios[0]['id']]
        rows = [r for r in q.manifest(DRAFT,state) if r['template_id']=='G6.missing']
        self.assertEqual(len(rows),3)
        self.assertTrue(all('示意' in r['prompt'] and len(r['bindings'])==3 for r in rows))
        self.assertTrue(all('【必要字段】' not in r['prompt'] and '【此情形】' not in r['prompt'] for r in rows))

    def test_concrete_scope_time_summary_and_parameter_condition_bindings(self):
        state=synthetic_case('ppi')
        aspect=next(i for i in state['items'] if i['kind']=='aspect')
        condition=next(i for i in state['items'] if i['kind']=='condition')
        parameter=next(i for i in state['items'] if i['kind']=='parameter')
        parameter['related_ids']=[condition['id']]
        summary=next(i for i in state['items'] if i['kind']=='expression')
        summary.update(label='作者登记的概括性用途原话',roles=['summary'])
        field=next(i for i in state['items'] if i['kind']=='field')
        field.update(label='作者登记的实际执行时间',roles=['time'])
        rows=q.manifest(DRAFT,state)
        windows=[r for r in rows if r['template_id']=='G3.window']
        self.assertEqual(len(windows),2)
        self.assertTrue(all(field['id'] in r['bindings'] and field['label'] in r['prompt'] for r in windows))
        self.assertEqual(len([r for r in rows if r['template_id']=='G8.na']),2)
        self.assertEqual(len([r for r in rows if r['template_id']=='G4.segment']),2)
        purpose=next(r for r in rows if r['template_id']=='G2.purpose')
        self.assertIn(summary['label'],purpose['prompt'])
        premise=next(r for r in rows if r['template_id']=='G2.premise' and condition['id'] in r['bindings'])
        self.assertIn(parameter['label'],premise['prompt'])
        value=next(r for r in rows if r['template_id']=='G7.value')
        self.assertIn(condition['id'],[i['id'] for i in value['binding_snapshot']])
        state['original_requirement']='换一个完全不同的领域标题，也不能靠标题选问题。'
        self.assertEqual({r['question_id'] for r in rows},{r['question_id'] for r in q.manifest(DRAFT,state)})

    def test_draft_pending_and_unconfirmed_second_decision_never_enter_body(self):
        state = synthetic_case()
        state['original_requirement']='只在甲前提下核对，不按乙推断。第二个决定仍未核对。'
        rows=q.manifest(DRAFT,state)
        first=next(r for r in rows if r['template_id']=='G1.unit')
        other=next(r for r in rows if r['template_id']=='G1.include')
        text='只在甲前提下核对，不按乙推断。\r\n仅保留原文“可能”；例外由作者另行确认。'
        put_answer(state,first,author_answer(text))
        put_answer(state,other,DraftAnswer(requested_disposition='pending',pending_reason='待补资料',impact='第二决定',responsibility='作者补充').model_dump())
        self.assertNotIn(text,str(q.projection(DRAFT,state)['sections']))
        confirm(state,first['question_id'])
        result=q.projection(DRAFT,state)
        self.assertIn(text,result['sections']['checks'])
        self.assertNotIn('第二个决定仍未核对',str(result['sections']))
        self.assertIn('第二个决定仍未核对',state['original_requirement'])
        self.assertFalse(result['requirements_complete'])

    def test_na_reason_impact_and_unexpanded_are_explicit(self):
        state=QuestionnaireState(original_requirement='示意').model_dump()
        question=next(r for r in q.manifest(DRAFT,state) if r['template_id']=='G4.formula')
        put_answer(state,question,DraftAnswer(requested_disposition='not_applicable').model_dump())
        with self.assertRaisesRegex(q.QuestionError,'na_reason'):
            confirm(state,question['question_id'])
        state['answers'][question['question_id']].update(reason='作者明确本任务不做转换',impact='仅此计算模板')
        confirm(state,question['question_id'])
        projected=q.projection(DRAFT,state)
        self.assertEqual(projected['unresolved_count'],68)
        self.assertEqual(projected['sections'],{key:'' for key in q.BODY_KEYS})

    def test_public_dto_rejects_host_and_old_golden_has_no_new_field(self):
        old=AuthoringFormInput(purpose='旧原文').model_dump()
        self.assertNotIn('authoring_questions',old)
        common=dict(create_request_id=str(uuid4()),authoring_flow='questions_v1')
        for host in ('confirmations','items','shape_receipt','skeleton_version','required_manifest'):
            with self.assertRaises(ValidationError):
                CreateAuthoringFormRequest.model_validate({**common,'form':{'authoring_questions':{'original_requirement':'原文',host:[]}}})
        with self.assertRaises(ValidationError):
            UpdateAuthoringFormRequest.model_validate({'expected_revision':0,'form':{'authoring_questions':{'original_requirement':'原文','confirmations':[]}}})

    def test_source_candidate_cannot_be_relabelled_as_document_or_enter_prose(self):
        state=synthetic_case()
        question=next(r for r in q.manifest(DRAFT,state) if r['template_id']=='G1.unit')
        poisoned=author_answer('无依据候选')
        poisoned['sources'][0]['kind']='assistant_suggestion'
        put_answer(state,question,poisoned)
        with self.assertRaisesRegex(q.QuestionError,'candidate_not_adopted'):
            confirm(state,question['question_id'])
        self.assertNotIn('无依据候选',str(q.projection(DRAFT,state)['sections']))
        poisoned['sources'][0]['kind']='source_text'
        with self.assertRaisesRegex(q.QuestionError,'source_required|author_source_required'):
            confirm(state,question['question_id'])

    def test_explicit_shared_reference_invalidates_transitively(self):
        state=synthetic_case()
        rows=q.manifest(DRAFT,state)
        a,b,c=[next(r for r in rows if r['template_id']==tid) for tid in ('G1.unit','G1.include','G1.exclude')]
        put_answer(state,a,author_answer())
        confirm(state,a['question_id'])
        for receiver,source in ((b,a),(c,b)):
            answer=deepcopy(state['answers'][source['question_id']])
            answer.update(requested_disposition='reference',reference_question_id=source['question_id'])
            put_answer(state,receiver,answer)
            confirm(state,receiver['question_id'])
        self.assertTrue(all(q.effective(DRAFT,state)[1][r['question_id']] for r in (a,b,c)))
        state['answers'][a['question_id']]=author_answer('修改后的共用决定')
        self.assertFalse(any(q.effective(DRAFT,state)[1][r['question_id']] for r in (a,b,c)))
        self.assertTrue(state['confirmations'])

    def test_cycles_and_dangling_references_are_rejected(self):
        state=synthetic_case()
        rows=q.manifest(DRAFT,state)
        a,b=[next(r for r in rows if r['template_id']==tid) for tid in ('G1.unit','G1.include')]
        put_answer(state,a,author_answer(dependency_question_ids=[b['question_id']]))
        put_answer(state,b,author_answer(dependency_question_ids=[a['question_id']]))
        with self.assertRaises(q.QuestionError):
            confirm(state,a['question_id'])
        state['items'][1]['aspect_ids']=['missing']
        with self.assertRaisesRegex(q.QuestionError,'dangling'):
            q.validate_items(state)

    def test_full_gate_and_shape_are_independent(self):
        state=synthetic_case()
        for question in q.manifest(DRAFT,state):
            answer=author_answer(labels=['示意结论']) if question['template_id']=='G8.labels' else author_answer()
            if question['template_id']=='G8.labels':
                answer['text']='示意结论';answer['sources']=[dict(kind='author_text',fragment='示意结论',original_text='示意结论')]
                answer=DraftAnswer.model_validate(answer).model_dump()
            if question['unexpanded']:
                answer=DraftAnswer(requested_disposition='not_applicable',reason='示意任务明确无该类内容',impact='只关闭此模板占位').model_dump()
            put_answer(state,question,answer)
            confirm(state,question['question_id'])
        self.assertEqual(q.projection(DRAFT,state)['unresolved_count'],0)
        self.assertFalse(q.projection(DRAFT,state)['requirements_complete'])
        rows=q.manifest(DRAFT,state)
        last={c['question_id']:c for c in state['confirmations']}
        state['shape_receipt']=dict(output_decisions={r['question_id']:last[r['question_id']]['confirmation_id'] for r in rows if r['template_id'] in q.OUTPUT|{'G8.labels'}})
        self.assertTrue(q.projection(DRAFT,state)['requirements_complete'])
        one=next(r for r in rows if r['template_id']=='G8.quote')
        state['answers'][one['question_id']]['text']+='修改'
        self.assertFalse(q.projection(DRAFT,state)['requirements_complete'])

    def test_invalid_unicode_and_aggregate_history_are_rejected(self):
        for text in ('\0','\ud800'):
            with self.assertRaises(ValidationError):
                QuestionnaireState(original_requirement=text)
        with self.assertRaises(ValidationError):
            QuestionnaireState(original_requirement='示意',confirmations=[{'raw':'界'*3000000}])

    def test_derived_readback_capacity_fails_without_truncating_saved_answers(self):
        state=synthetic_case('lab')
        for question in q.manifest(DRAFT,state):
            if question['template_id'].startswith('G6.'):
                answer=author_answer('x'*2000)
                put_answer(state,question,answer)
                state['confirmations'].append(dict(question_id=question['question_id'],confirmation_id=str(uuid4()),
                    fingerprint=question['fingerprint'],answer_hash=q.answer_digest(answer),answer=deepcopy(answer),
                    adopted_text=q.adopted_text(answer,'author'),status='confirmed_author',dependencies={}))
        QuestionnaireState.model_validate(state)
        before=q.digest(state)
        with self.assertRaisesRegex(q.QuestionError,'capacity_exceeded'):
            q.projection(DRAFT,state)
        self.assertEqual(q.digest(state),before)
