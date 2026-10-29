"""Bounded authoring: real isolated PG checkpoints, fake responses, real request construction."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from unittest.mock import patch
from types import SimpleNamespace
import json
import unittest

from tests.unit import test_authoring_form_compile_pg as harness
from app.schemas.decision_authoring import IdentifyOutput, DraftOutput, ChangeOutput, OutlineOutput, PartOutput
from app.services import decision_authoring_service as service
from app.services import decision_authoring_chunks as chunks
from app.services import authoring_form_service as forms

STANDARD = '甲维度\n甲条：是得1分，否得0分\n乙维度\n乙条：是得1分，否得0分'


def outline(overlap=False):
    basis = dict(quote='甲维度')
    return dict(title='标准', sections=[dict(prefix=p, name=n, max_score=1,
        items=[dict(name=n[0]+'条',start_line=line,end_line=line,quote=STANDARD.splitlines()[line-1])])
        for p,n,line in [('a_','甲维度',2),('b_','乙维度',4)]], inputs=[],
        total=dict(id='global_total',label='总分',op='sum',terms=[dict(literal=0)],max=2,basis=basis),
        manual=[], questions=([dict(id='global_boundary',rule_id='global_total',question='正好1分按哪一档？',quote='用户能力',options=['高档','低档'])] if overlap else []), conclusion=dict(label='结论',mode='disjoint',unmatched='manual',
        options=[dict(id='global_yes',label='通过',basis=basis),dict(id='global_no',label='未通过',basis=basis)],
        rows=[dict(id='global_high',label='达到1分',when=dict(op='gte',left=dict(ref='global_total'),right=dict(literal=1)),result='global_yes',basis=basis),
              dict(id='global_low',label='不足1分',when=dict(op='lte' if overlap else 'lt',left=dict(ref='global_total'),right=dict(literal=1)),result='global_no',basis=basis)]))


def part_output(context):
    part, quote = context['part'], context['standard_text']
    p = part['prefix']; basis = dict(quote=quote)
    return dict(item_names=[i['name'] for i in part['items']],
        inputs=[dict(id=p+'fact',label=part['items'][0]['name'],instruction='核对是否符合',type='boolean',basis=basis)],
        calculations=[dict(id=p+'score',label='得分',op='select',mode='disjoint',basis=basis,rows=[
            dict(id=p+'yes',label='符合',when=dict(op='eq',left=dict(ref=p+'fact'),right=dict(literal=True)),value=1,basis=basis),
            dict(id=p+'no',label='不符合',when=dict(op='eq',left=dict(ref=p+'fact'),right=dict(literal=False)),value=0,basis=basis)])],
        checks=[], subtotal=dict(id=p+'subtotal',label='小计',op='sum',terms=[dict(ref=p+'score')],basis=basis),
        questions=[dict(id=p+'question',rule_id=p+'fact',question='资料不足如何处理？',quote='用户能力',
                        options=['待人工判断','补充本院标准'],status='open')])


class ChunkClient:
    def __init__(self, *, fail=None, mutate=None, overlap=False):
        self.contexts=[]; self.fail=fail; self.mutate=mutate; self.overlap=overlap

    def call_structured_exact(self, **kwargs):
        c=kwargs['context']; self.contexts.append(deepcopy(c))
        if c['object_type']=='outline':
            return outline(self.overlap), {}
        if self.fail==c['part']['prefix']:
            raise TimeoutError('synthetic timeout')
        result=part_output(c)
        if self.mutate:
            self.mutate(result)
        return result, {}


class ChunkDraftTests(unittest.TestCase):
    setUpClass = classmethod(harness.FormCompilePGTests.setUpClass.__func__)
    tearDownClass = classmethod(harness.FormCompilePGTests.tearDownClass.__func__)
    connection = harness.FormCompilePGTests.connection
    setUp = harness.FormCompilePGTests.setUp
    create = harness.FormCompilePGTests.create

    def begin(self, created, fake, retry=False):
        with self.connection() as conn, patch.object(service,'_submit_draft') as submit:
            result=service.draft(conn,form_draft_id=created['form_draft_id'],expected_revision=created['revision'],
                source='text',file_ids=[],text=STANDARD,user_id=self.user,is_admin=True,llm_client=fake,retry_failed=retry)
            self.assertEqual(result['status'],'running')
            args, progress, _=submit.call_args.args
            return args, progress

    def run_job(self, args, progress, fake):
        with self.connection() as conn:
            return service.run_draft(conn,args,progress,llm_client=fake)

    def test_background_multi_part_assembly_validation_questions_and_scoped_context(self):
        created=self.create(); fake=ChunkClient(overlap=True)
        args,progress=self.begin(created,fake)
        self.assertEqual(fake.contexts,[]) # HTTP path did no model work.
        states=[]; original=service._persist_progress
        def observe(conn,args,progress):
            states.append(deepcopy(progress)); return original(conn,args,progress)
        with patch.object(service,'_persist_progress',side_effect=observe):
            result=self.run_job(args,progress,fake)
        self.assertEqual(result['status'],'done')
        saved=result['draft']; d=saved['form']['decision']
        self.assertEqual(len(d['inputs']),2)
        total=d['calculations'][-1]
        self.assertEqual([t['ref'] for t in total['terms']],['a_subtotal','b_subtotal'])
        self.assertFalse(saved['decision_validation']['valid'])
        self.assertTrue(any(q['id']=='global_boundary' for q in saved['form']['questions']))
        self.assertEqual(len([q for q in saved['form']['questions'] if q['id']=='missing_global_policy']),1)
        self.assertEqual(saved['assist']['decision_draft']['done'],2)
        self.assertEqual(saved['assist']['decision_draft']['status'],'done')
        self.assertIn(1,[s['done'] for s in states]); self.assertIn(2,[s['done'] for s in states])
        self.assertNotIn('standard_text',fake.contexts[0])
        first,second=fake.contexts[1:]
        self.assertIn('甲条',first['standard_text']); self.assertNotIn('乙条',json.dumps(first,ensure_ascii=False))
        self.assertNotIn('甲条',json.dumps(second,ensure_ascii=False)); self.assertNotIn('standard_text',first['part'])

    def test_existing_executor_returns_while_worker_uses_independent_connection(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from app.services import general_task_service
        entered, release = Event(), Event()
        class SlowClient(ChunkClient):
            def call_structured_exact(inner, **kwargs):
                if kwargs['context']['object_type'] == 'outline':
                    entered.set()
                    if not release.wait(5): raise TimeoutError('test did not release worker')
                return super().call_structured_exact(**kwargs)
        created=self.create()
        with ThreadPoolExecutor(max_workers=1) as executor, \
             patch.object(general_task_service,'_EXECUTOR',executor), \
             patch.object(service,'get_conn',side_effect=self.connection) as connection:
            try:
                with self.connection() as conn:
                    result=service.draft(conn,form_draft_id=created['form_draft_id'],expected_revision=0,
                        source='text',file_ids=[],text=STANDARD,user_id=self.user,is_admin=True,llm_client=SlowClient())
                    self.assertEqual(result['status'],'running')
                self.assertTrue(entered.wait(2))
                connection.assert_called_once()
                with self.connection() as conn:
                    saved=forms.get_form(conn,form_draft_id=created['form_draft_id'],user_id=self.user)
                    self.assertEqual(saved['assist']['decision_draft']['status'],'running')
                    self.assertNotIn('decision',saved['form'])
            finally:
                release.set()
                executor.shutdown(wait=True)
        with self.connection() as conn:
            saved=forms.get_form(conn,form_draft_id=created['form_draft_id'],user_id=self.user)
            self.assertEqual(saved['assist']['decision_draft']['status'],'done')

    def test_outline_failure_keeps_details_and_retry_reuses_source_snapshot(self):
        created=self.create()
        class BadOutline(ChunkClient):
            def call_structured_exact(self, **kwargs):
                self.contexts.append(deepcopy(kwargs['context']))
                raise ValueError('synthetic outline mismatch')
        bad=BadOutline();args,progress=self.begin(created,bad)
        failed=self.run_job(args,progress,bad)
        self.assertEqual(failed['status'],'failed')
        self.assertEqual(progress['stage'],'outline')
        self.assertIn('synthetic outline mismatch',progress['outline_detail'])
        self.assertNotIn('outline',progress)
        self.assertEqual(len(bad.contexts),3)
        retry=ChunkClient();args,restarted=self.begin(created,retry,True)
        self.assertEqual(restarted['standard_text'],progress['standard_text'])
        self.assertEqual(retry.contexts,[])
        result=self.run_job(args,restarted,retry)
        self.assertEqual(result['status'],'done')
        self.assertEqual([c['object_type'] for c in retry.contexts],['outline','part','part'])
        self.assertNotIn('outline_detail',result['draft']['assist']['decision_draft'])

    def test_failed_redraft_preserves_last_success_time_and_saved_rules(self):
        created=self.create();args,progress=self.begin(created,ChunkClient())
        first=self.run_job(args,progress,ChunkClient())['draft']
        saved_at=first['assist']['decision_draft']['saved_at']
        self.assertTrue(saved_at)
        class FailedOutline(ChunkClient):
            def call_structured_exact(self, **kwargs):
                raise TimeoutError('synthetic redraft timeout')
        bad=FailedOutline();args,progress=self.begin(first,bad)
        self.assertEqual(progress['saved_at'],saved_at)
        self.assertEqual(self.run_job(args,progress,bad)['status'],'failed')
        with self.connection() as conn:
            failed=forms.get_form(conn,form_draft_id=first['form_draft_id'],user_id=self.user)
        self.assertEqual(failed['form']['decision'],first['form']['decision'])
        self.assertEqual(failed['assist']['decision_draft']['saved_at'],saved_at)
        args,retry=self.begin(failed,ChunkClient(),True)
        self.assertEqual(retry['saved_at'],saved_at)
        result=self.run_job(args,retry,ChunkClient())
        self.assertEqual(result['status'],'done')
        self.assertGreaterEqual(result['draft']['assist']['decision_draft']['saved_at'],saved_at)

    def test_redraft_does_not_reuse_old_question_answers(self):
        from app.schemas.authoring_form import DecisionQuestion
        from app.schemas.decision import Decision
        from app.services import decision_authoring_policy as policy
        created=self.create();args,progress=self.begin(created,ChunkClient())
        first=self.run_job(args,progress,ChunkClient())['draft']
        form=first['form'];old=[DecisionQuestion.model_validate(q) for q in form['questions']]
        for q in old:
            q.status='answered';q.answer=policy.LOWEST if q.id==policy.GLOBAL_MISSING_ID else q.options[0]
        with self.connection() as conn:
            saved=forms.save_decision(conn,form_draft_id=first['form_draft_id'],expected_revision=first['revision'],
                user_id=self.user,decision=Decision.model_validate(form['decision']),questions=old)
        original=deepcopy(saved['form']['decision'])
        fake=ChunkClient();args,progress=self.begin(saved,fake)
        with self.connection() as conn:
            in_flight=forms.get_form(conn,form_draft_id=saved['form_draft_id'],user_id=self.user)
        self.assertEqual(in_flight['form']['decision'],original)
        self.assertNotIn('outline',progress)  # full redraft, never the frozen old standard
        result=self.run_job(args,progress,fake)
        self.assertEqual(result['status'],'done')
        self.assertTrue(result['draft']['form']['questions'])
        self.assertTrue(all(q['status']=='open' and not q.get('answer') for q in result['draft']['form']['questions']))
        self.assertFalse(result['draft']['decision_confirmed'])

    def test_only_failed_part_retried_and_completed_output_preserved(self):
        created=self.create(); fake=ChunkClient(fail='b_b1_')
        args,progress=self.begin(created,fake)
        result=self.run_job(args,progress,fake)
        self.assertEqual(result['status'],'failed'); self.assertEqual(progress['done'],1)
        self.assertEqual([p['prefix'] for p in progress['failed_parts']],['b_b1_'])
        original=deepcopy(progress['results']['a_b1_'])
        retry=ChunkClient(); args,progress=self.begin(created,retry,True)
        result=self.run_job(args,progress,retry)
        self.assertEqual(result['status'],'done')
        self.assertEqual(len(retry.contexts),1); self.assertEqual(retry.contexts[0]['part']['prefix'],'b_b1_')
        self.assertEqual(progress['results']['a_b1_'],original)
        self.assertTrue(result['draft']['decision_validation']['valid'])

    def test_failed_two_item_part_splits_and_assembles_under_one_section_subtotal(self):
        whole = outline()
        whole['sections'][0]['items'] += whole['sections'][1]['items']
        whole['sections'] = whole['sections'][:1]
        whole['sections'][0]['max_score'] = 2
        class SplitClient(ChunkClient):
            def call_structured_exact(inner, **kwargs):
                c = kwargs['context']; inner.contexts.append(deepcopy(c))
                if c['object_type'] == 'outline':
                    return deepcopy(whole), {}
                if len(c['part']['items']) == 2:
                    raise TimeoutError('two items exceeded output budget')
                return part_output(c), {}
        fake = SplitClient()
        args, progress = self.begin(self.create(), fake)
        result = self.run_job(args, progress, fake)
        self.assertEqual(result['status'], 'done')
        self.assertEqual([len(c['part']['items']) for c in fake.contexts[1:]], [2, 2, 2, 1, 1])
        self.assertEqual([p['prefix'] for p in progress['parts']], ['a_b1_s1_', 'a_b1_s2_'])
        self.assertEqual((progress['done'], progress['total'], progress['failed_parts']), (2, 2, []))
        self.assertNotIn('a_b1_', progress['results'])
        saved = result['draft']; d = saved['form']['decision']
        self.assertTrue(saved['decision_validation']['valid'])
        self.assertEqual([n['label'] for n in d['inputs']], ['甲条', '乙条'])
        section = next(n for n in d['calculations'] if n['id'] == 'a_subtotal')
        self.assertEqual([t['ref'] for t in section['terms']], ['a_b1_s1_score', 'a_b1_s2_score'])
        self.assertEqual([t['ref'] for t in d['calculations'][-1]['terms']], ['a_subtotal'])
        answer = service.execute(d, {n['id']: dict(status='value', value=True, sources=['test']) for n in d['inputs']})
        self.assertEqual(answer['calculations']['a_subtotal'], 2)
        self.assertEqual(answer['calculations']['global_total'], 2)

    def test_id_boundary_foreign_reference_and_quote_rejected_without_partial_save(self):
        for mutate in (lambda r:r['inputs'][0].update(id='b_foreign'),
                       lambda r:r['calculations'][0]['rows'][0]['when']['left'].update(ref='b_foreign'),
                       lambda r:r['calculations'][0]['rows'][0]['basis'].update(quote='未提供的原文'),
                       lambda r:r['questions'][0].update(related_rule_ids=['foreign_rule'])):
            fake=ChunkClient(mutate=mutate); created=self.create()
            args,progress=self.begin(created,fake); result=self.run_job(args,progress,fake)
            self.assertEqual(result['status'],'failed'); self.assertEqual(progress['results'],{})

    def test_duplicate_claim_revision_conflict_and_failed_source_change(self):
        created=self.create(); args,progress=self.begin(created,ChunkClient())
        with self.connection() as conn, patch.object(service,'_submit_draft') as submit:
            result=service.draft(conn,**args,source='text',text=STANDARD,file_ids=[])
            self.assertEqual(result['status'],'running'); submit.assert_not_called()
            with self.assertRaises(forms.AuthoringFormError):
                service.draft(conn,**args,source='text',text='其他标准',file_ids=[],retry_failed=True)
        # Another user edit during work: stale result cannot overwrite it.
        with self.connection() as conn:
            row=forms.get_form(conn,form_draft_id=created['form_draft_id'],user_id=self.user)
            from app.schemas.authoring_form import AuthoringFormInput
            forms.update_form(conn,form_draft_id=created['form_draft_id'],expected_revision=0,
                form=AuthoringFormInput.model_validate(row['form']),user_id=self.user,is_admin=True)
        result=self.run_job(args,progress,ChunkClient())
        self.assertEqual(result['status'],'failed')
        with self.connection() as conn:
            saved=forms.get_form(conn,form_draft_id=created['form_draft_id'],user_id=self.user)
            self.assertEqual(saved['revision'],1); self.assertNotIn('decision',saved['form'])

    def test_change_context_is_only_the_current_part_and_only_target_is_applied(self):
        fake=ChunkClient(); args,progress=self.begin(self.create(),fake)
        saved=self.run_job(args,progress,fake)['draft']
        class LocalClient:
            def call_structured_exact(inner, **kwargs):
                c=kwargs['context']; inner.context=c
                local=deepcopy(c['target']); local['instruction']='核对完整原文'
                return dict(node=local),{}
        local=LocalClient()
        with self.connection() as conn:
            result=service.proposal(conn,form_draft_id=saved['form_draft_id'],expected_revision=1,
                user_id=self.user,target_id='a_b1_fact',instruction='核对完整原文',llm_client=local)
        self.assertNotIn('乙条',json.dumps(local.context,ensure_ascii=False))
        self.assertEqual(result['decision']['inputs'][1],saved['form']['decision']['inputs'][1])
        self.assertEqual(result['decision']['inputs'][0]['instruction'],'核对完整原文')

    def test_local_sum_type_error_is_rewritten_before_saving_part(self):
        class RepairClient(ChunkClient):
            def call_structured_exact(inner, **kwargs):
                result, meta = super().call_structured_exact(**kwargs)
                c = kwargs['context']
                if c['object_type'] == 'part' and c['part']['prefix']=='a_b1_' and not c.get('previous_format_error'):
                    sum_of_time(result)
                return result, meta
        fake=RepairClient();args,progress=self.begin(self.create(),fake)
        result=self.run_job(args,progress,fake)
        self.assertEqual(result['status'],'done')
        attempts=[c for c in fake.contexts if c['object_type']=='part' and c['part']['prefix']=='a_b1_']
        self.assertEqual(len(attempts),2)
        self.assertIn('求和只能',attempts[1]['previous_format_error'])
        self.assertLessEqual(len(attempts[1]['previous_format_error'].splitlines()),6)
        self.assertTrue(result['draft']['decision_validation']['valid'])
        self.assertFalse(any(q['id'].startswith('validator_') for q in result['draft']['form']['questions']))

    def test_repeated_local_sum_error_is_a_retryable_failed_part(self):
        fake=ChunkClient(mutate=sum_of_time);args,progress=self.begin(self.create(),fake)
        result=self.run_job(args,progress,fake)
        self.assertEqual(result['status'],'failed');self.assertEqual(progress['results'],{})
        self.assertEqual(len(progress['failed_parts']),2)
        self.assertEqual(len([c for c in fake.contexts if c['object_type']=='part']),6)
        with self.connection() as conn:
            saved=forms.get_form(conn,form_draft_id=args['form_draft_id'],user_id=self.user)
        self.assertNotIn('decision',saved['form'])
        self.assertNotIn('questions',saved['form'])

    def test_boolean_and_choice_availability_conditions_are_rewritten_inside_outline_retry(self):
        from tests.unit.test_authoring_assist_service import FakeClient
        for kind,location in (('boolean','manual'),('choice','conclusion')):
            with self.subTest(kind=kind,location=location):
                bad=outline()
                field=dict(id='global_black_box',label='黑框警告',instruction='核对是否有黑框警告',type=kind,basis=dict(quote='甲维度'))
                literal=True
                if kind=='choice':
                    field['options']=[dict(id='global_box_yes',label='是',value=1),dict(id='global_box_no',label='否',value=0)]
                    literal='global_box_yes'
                bad['inputs']=[field]
                condition=dict(all=[dict(state_is='global_black_box',status='value')])
                row=dict(id='global_manual_black_box',label='黑框警告转人工',when=condition,basis=dict(quote='甲维度'))
                if location=='manual':
                    row['reason']='有警告需人工确认';bad['manual']=[row]
                else:
                    row['result']='global_no';bad['conclusion']['rows'].insert(0,row);bad['conclusion']['mode']='first_match'
                good=deepcopy(bad)
                target=good['manual'][0] if location=='manual' else good['conclusion']['rows'][0]
                target['when']=dict(op='eq',left=dict(ref='global_black_box'),right=dict(literal=literal))
                client=FakeClient(deepcopy(bad),deepcopy(bad),good)
                with self.connection() as conn:
                    result,error=service._call(conn,OutlineOutput,dict(author_text='用户能力',standard_text=STANDARD),
                        user_id=self.user,task='outline',llm_client=client)
                self.assertIsNone(error);self.assertIsNotNone(result);self.assertEqual(len(client.contexts),3)
                for context in client.contexts[1:]:
                    self.assertIn('‘黑框警告’有资料就转人工，回答‘否’也会触发；判断是否发生请写 等于 是',context['previous_format_error'])
                self.assertEqual(chunks.value_condition_errors(result),[])
                repeated=FakeClient(deepcopy(bad),deepcopy(bad),deepcopy(bad))
                with self.connection() as conn:
                    result,error=service._call(conn,OutlineOutput,dict(author_text='用户能力',standard_text=STANDARD),
                        user_id=self.user,task='outline',llm_client=repeated)
                self.assertIsNone(result);self.assertEqual(len(repeated.contexts),3)
                self.assertIsInstance(error,chunks.LocalRuleError)


def sum_of_time(r):
    """A sum over a time value is still invalid (yes/no terms now count their weight)."""
    first=r['inputs'][0]
    when=dict(id=first['id']+'_time',label='记录时间',instruction='填写记录时间',type='datetime',
              meaning='记录完成时间',precision='minute',basis=first['basis'])
    r['inputs'].append(when);r['subtotal']['terms']=[dict(ref=when['id'])]



class ChunkContractTests(unittest.TestCase):
    def test_compact_section_basis_and_missing_scores_are_recovered_inside_outline_call(self):
        from unittest.mock import MagicMock
        value=outline();value['total'].pop('max')
        standard=STANDARD.replace('甲维度','甲维度(27)').replace('乙维度','乙维度（73）')
        for section,name in zip(value['sections'],['甲维度(27)','乙维度（73）']):
            section.update(name=name,basis=name)
            section.pop('max_score')
        value['sections'][0]['name']='甲维度'  # max appears only in its source basis
        fake=MagicMock();fake.call_structured_exact.return_value=(value,{})
        with patch.object(service.assistant.sessions,'_assert_route_stable',return_value=SimpleNamespace()):
            parsed,error=service._call(MagicMock(),OutlineOutput,dict(author_text='用户能力',standard_text=standard),
                user_id='test',task='outline',llm_client=fake)
        self.assertIsNone(error)
        self.assertEqual(fake.call_structured_exact.call_count,1)
        self.assertEqual([s['max_score'] for s in parsed['sections']],[27,73])
        self.assertEqual(parsed['total']['max'],100)
        self.assertEqual(parsed['sections'][0]['basis'],dict(quote='甲维度(27)'))

    def test_heading_max_scores_reach_subtotals_total_and_traceable_basis(self):
        from app.services.decision_rules import execute, validate
        o=outline();o['total'].pop('max')
        standard='安全性(27)\n甲条：是得27分，否得0分\n经济性（10）\n乙条：是得10分，否得0分\n有效性(63)\n丙条：是得63分，否得0分'
        o['sections']=[dict(prefix=p,name=name,items=[dict(name=item,start_line=line,end_line=line,
            quote=standard.splitlines()[line-1])]) for p,name,item,line in [
            ('a_','安全性(27)','甲条',2),('b_','经济性（10）','乙条',4),('c_','有效性(63)','丙条',6)]]
        parts=chunks.plan_parts(o,standard)
        self.assertEqual([s['max_score'] for s in o['sections']],[27,10,63])
        self.assertEqual(o['total']['max'],100)
        results={}
        for p in parts:
            result=part_output(dict(part=p,standard_text=p['standard_text']))
            section=next(s for s in o['sections'] if s['prefix']==p['section_prefix'])
            result['calculations'][0]['rows'][0]['value']=section['max_score']
            results[p['prefix']]=result
        raw,_=chunks.assemble(o,parts,results)
        self.assertTrue(validate(raw)['valid'],validate(raw))
        for calc,section in zip(raw['calculations'][-4:-1],o['sections']):
            self.assertEqual(calc['max'],section['max_score'])
            self.assertEqual(calc['basis']['quote'],section['name'])
            self.assertIn(calc['basis']['quote'],standard)
        computed=execute(raw,{p['prefix']+'fact':dict(status='value',value=True) for p in parts})
        self.assertEqual(computed['calculations']['global_total'],100)

    def test_max_score_inference_is_unique_section_specific_and_never_overwrites(self):
        for name,quote,expected in [
            ('安全性','安全性(27)：甲条得1分',27),
            ('安全性','安全性（2.5）：甲条得1分',2.5),
            ('安全性','安全性(27)；安全性(25)：甲条得1分',None),
            ('安全性','安全性：甲条(27)得1分',None),
            ('安全性','不安全性(27)：甲条得1分',None),
        ]:
            with self.subTest(quote=quote):
                o=outline();o['sections']=o['sections'][:1]
                section=o['sections'][0];section.update(name=name,items=[dict(name='甲条',start_line=2,end_line=2,quote=quote)])
                section.pop('max_score');o['total'].pop('max')
                chunks.plan_parts(o,name+'\n'+quote)
                self.assertEqual(section.get('max_score'),expected)
                self.assertNotIn('max',o['total'])
        o=outline();o['sections'][0]['max_score']=0
        chunks.plan_parts(o,STANDARD)
        self.assertEqual(o['sections'][0]['max_score'],0)
        self.assertEqual(o['total']['max'],2)
        o=outline();o['sections'][0]['basis']=dict(quote='杜撰的满分100')
        with self.assertRaisesRegex(ValueError,'章节满分依据'):
            chunks.plan_parts(o,STANDARD)

    def test_assembly_groups_by_outline_flattens_transport_sums_and_recomputes_examples(self):
        from app.schemas.decision import Decision
        from app.services.decision_rules import execute
        from app.services.decision_rules.common import data
        from app.services.decision_runtime_service import recompute_example
        o=outline();o['total']['max']=10
        for section in o['sections']: section['max_score']=5
        o['conclusion']['rows']=o['conclusion']['rows'][:1];o['conclusion']['rows'][0]['when']=dict(op='eq',left=dict(literal=True),right=dict(literal=True))
        parts=chunks.plan_parts(o,STANDARD);results={}
        for part in parts:
            out=part_output(dict(part=part,standard_text=part['standard_text']))
            out['subtotal'].update(init=2,terms=[dict(ref=part['prefix']+'score',weight=-1),dict(literal=1)])
            out['questions']=[dict(id=part['prefix']+'q',rule_id=out['subtotal']['id'],
                related_rule_ids=[out['subtotal']['id']],question='核对小计',quote='',options=['保持','修改'])]
            out['inputs'][0]['group']='碎片分组'
            out['checks']=[dict(id=part['prefix']+'check',label='检查',group='碎片分组',when=dict(op='eq',left=dict(ref=out['inputs'][0]['id']),right=dict(literal=True)))]
            results[part['prefix']]=out
        before=deepcopy(results)
        raw,pending=chunks.assemble(o,parts,results);d=data(Decision.model_validate(raw))
        self.assertEqual(results,before)
        for part in parts:
            section=next(s for s in o['sections'] if s['prefix']==part['section_prefix'])
            self.assertEqual(next(n for n in d['inputs'] if n['id']==part['prefix']+'fact')['group'],section['name'])
            self.assertEqual(next(n for n in d['calculations'] if n['id']==part['prefix']+'score')['group'],section['name'])
            self.assertEqual(next(n for n in d['checks'] if n['id']==part['prefix']+'check')['group'],section['name'])
            self.assertNotIn(part['prefix']+'subtotal',[n['id'] for n in d['calculations']])
        self.assertEqual(pending[0]['rule_id'],'a_subtotal')
        self.assertEqual(pending[0]['related_rule_ids'],['a_subtotal'])
        facts={n['id']:dict(status='value',value=True,sources=[]) for n in d['inputs']}
        result=execute(d,facts)
        self.assertEqual(result['calculations']['a_subtotal'],2) # 2 - 1 + 1
        self.assertEqual(result['calculations']['global_total'],4)
        capped=deepcopy(d)
        next(n for n in capped['calculations'] if n['id']=='a_subtotal')['max']=1
        self.assertEqual(execute(capped,facts)['calculations']['a_subtotal'],1)
        snapshot=dict(schema_version='decision_facts/v1',inputs=facts,input_signature=d['inputs'])
        # Build the canonical signature with the same host owner as PR3.
        from app.services.decision_runtime_service import input_signature
        old_inputs=[deepcopy(n) for part in parts for n in results[part['prefix']]['inputs']]
        snapshot['input_signature']=input_signature(dict(d,inputs=old_inputs))
        recalc=recompute_example(snapshot,d)
        self.assertEqual(recalc['status'],'recomputed')
        self.assertEqual(recalc['result']['calculations'],result['calculations'])

    def test_chunk_initial_amounts_keep_decimal_precision_when_flattened(self):
        from app.services.decision_rules import execute
        o=outline();o['sections'][0]['items']+=o['sections'][1]['items'];o['sections']=o['sections'][:1]
        o['sections'][0]['max_score']=5;o['total']['max']=5
        parts=chunks.split_part(chunks.plan_parts(o,STANDARD)[0],STANDARD)
        results={}
        for part,initial in zip(parts,[0.1,0.2]):
            out=part_output(dict(part=part,standard_text=part['standard_text']))
            out['subtotal']['init']=initial;out['questions']=[];results[part['prefix']]=out
        d,_=chunks.assemble(o,parts,results)
        facts={n['id']:dict(status='value',value=True) for n in d['inputs']}
        self.assertEqual(execute(d,facts)['calculations']['a_subtotal'],2.3)
        self.assertEqual([t['literal'] for t in next(n for n in d['calculations'] if n['id']=='a_subtotal')['terms'] if 'literal' in t],[0.1,0.2])

    def test_chunk_names_and_internal_dependencies_never_enter_author_rules(self):
        o=outline();o['sections'][0]['items']*=4
        parts=chunks.plan_parts(o,STANDARD)
        self.assertTrue(all('（' not in p['name'] for p in parts))
        part=parts[-1];out=part_output(dict(part=part,standard_text=part['standard_text']))
        out['calculations'][0]['rows'][0]['when']['left']['ref']=out['subtotal']['id']
        with self.assertRaisesRegex(ValueError,'不能依赖分块小计'):
            chunks.check_part(out,part)

    def test_transport_clamps_removed_only_when_proven_redundant(self):
        part=chunks.plan_parts(outline(),STANDARD)[0]
        out=part_output(dict(part=part,standard_text=part['standard_text']))
        out['subtotal'].update(min=0,max=1)
        self.assertNotIn('max',chunks.plain_subtotal(out))
        out['subtotal']['max']=0
        with self.assertRaisesRegex(ValueError,'有效上下限'):
            chunks.plain_subtotal(out)

    def test_attribute_quotes_standard_author_and_fabricated(self):
        for quote, expected in [('标准原话', dict(quote='标准原话')),
                                ('本院按2分', dict(author_text='本院按2分'))]:
            with self.subTest(quote=quote):
                node = dict(id='a_fact', basis=dict(quote=quote))
                chunks.attribute_quotes(node, '这是标准原话', '本院按2分执行', '无真实依据')
                self.assertEqual(node['basis'], expected)
        for basis in (dict(quote='未提供的话'), dict(author_text='未提供的话'), None):
            with self.subTest(basis=basis), self.assertRaisesRegex(ValueError, '无真实依据'):
                chunks.attribute_quotes(dict(id='a_fact', basis=basis), '标准原话', '本院按2分', '无真实依据')
        # A choice is supported by the owning node; option metadata is optional.
        chunks.attribute_quotes(dict(id='a_fact', basis=dict(quote='标准原话'),
            options=[dict(id='a_fact_option_1', label='一档', value=1)]), '标准原话', '', '无真实依据')

    def test_split_threshold_and_source_location_prefix_checks(self):
        o=outline(); o['sections']=o['sections'][:1]
        o['sections'][0]['items']*=7
        parts=chunks.plan_parts(o,STANDARD)
        self.assertEqual([len(p['items']) for p in parts],[3,3,1])
        o=outline(); o['sections'][1]['prefix']='a_b_'
        with self.assertRaisesRegex(ValueError,'前缀'):
            chunks.plan_parts(o,STANDARD)
        # Line numbers are a hint: a quote found once in the standard corrects them ...
        o=outline(); o['sections'][0]['items'][0]['end_line']=999
        chunks.plan_parts(o,STANDARD)
        self.assertLessEqual(o['sections'][0]['items'][0]['end_line'],len(STANDARD.splitlines()))
        # ... but a quote that is nowhere in the standard is still rejected.
        o=outline(); o['sections'][0]['items'][0]['quote']='原文中不存在的一句话'
        with self.assertRaisesRegex(ValueError,'定位'):
            chunks.plan_parts(o,STANDARD)
        part=chunks.plan_parts(outline(),STANDARD)[0]
        result=part_output(dict(part=part,standard_text=part['standard_text']))
        result['calculations'][0]['rows'][0]['when']['left']['ref']='global_kind'
        with self.assertRaisesRegex(ValueError,'引用'):
            chunks.check_part(result,part)
        chunks.check_part(result,part,[dict(id='global_kind')])

    def test_real_outbound_construction_uses_decision_budget_timeout_and_no_transport_retry(self):
        import httpx
        from app.llm.client import LLMClient
        from tests.unit.test_llm_client_visual_exact import _resolved
        from dataclasses import replace
        client=LLMClient(); client.settings=replace(client.settings,llm_retry_attempts=3,llm_timeout_seconds=240)
        for name,budget in [('outline',8000),('part',6000),('change',6000)]:
            captured=[]
            def transport(*args,**kwargs):
                captured.append(kwargs)
                raise httpx.ReadTimeout('synthetic timeout before transport')
            with patch('app.llm.client.guarded_post',side_effect=transport), \
                 patch.object(client,'_record_attempt_audit'):
                with self.assertRaises(httpx.ReadTimeout):
                    client._remote_response(task_name='general_capability_authoring_v1',context={},
                        response_json_schema={'type':'object'},system_prompt='',task_prompt='',template_prompt='',allowed_tools=[],
                        resolved=_resolved(capability='chat',task_name='general_capability_authoring_v1'),
                        structured_tool_name_override='submit_decision_'+name+'_v1')
            self.assertEqual(len(captured),1)
            self.assertEqual(captured[0]['json']['max_tokens'],budget)
            self.assertEqual(captured[0]['timeout'].read,180)

    def test_real_client_constructs_all_registered_prompt_bundles_with_bounded_schemas(self):
        # No fake model: stop after the real LLMClient builds its prompt bundle,
        # before transport. An unregistered output model fails before this boundary.
        from app.llm.client import LLMClient
        class RequestBuilt(Exception): pass
        client=LLMClient(); sizes={}
        def capture(**kwargs):
            sizes[kwargs['output_model'].__name__]=len(json.dumps(kwargs['response_json_schema'],ensure_ascii=False))
            self.assertTrue(kwargs['structured_tool_name_override'].startswith('submit_decision_'))
            raise RequestBuilt()
        with patch('app.llm.client.assert_exact_resolved_provider',side_effect=lambda task,resolved:resolved), \
             patch.object(client,'_remote_response',side_effect=capture):
            for model in (IdentifyOutput,DraftOutput,ChangeOutput,OutlineOutput,PartOutput):
                with self.assertRaises(RequestBuilt):
                    client.call_structured_exact(task_name='general_capability_authoring_v1',context={'instruction':'构造请求'},
                        output_model=model,resolved=SimpleNamespace())
        self.assertEqual(len(sizes),5)
        for size in sizes.values(): self.assertLess(size,30000)


    def test_value_condition_guard_only_checks_boolean_choice_manual_and_conclusion(self):
        out=outline()
        out['inputs']=[dict(id='global_flag',label='警告',type='boolean'),dict(id='global_number',label='总分',type='number')]
        out['manual']=[dict(id='global_missing',when=dict(state_is='global_flag',status='absent')),
                       dict(id='global_present_number',when=dict(state_is='global_number',status='value')),
                       dict(id='global_positive',when=dict(op='eq',left=dict(ref='global_flag'),right=dict(literal=True)))]
        self.assertEqual(chunks.value_condition_errors(out),[])
        out['conclusion']['rows'][0]['when']={'not':dict(state_is='global_flag',status='value')}
        errors=chunks.value_condition_errors(out)
        self.assertEqual([e['id'] for e in errors],['global_high'])
