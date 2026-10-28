"""Option identity and author workload regressions; frozen real outputs, fake retries."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from app.schemas.authoring_form import AuthoringFormInput, DecisionQuestion
from app.schemas.decision import Decision, Fact
from app.schemas.decision_authoring import OutlineOutput, PartOutput
from app.services import decision_authoring_chunks as chunks
from app.services import decision_authoring_policy as policy
from app.services import decision_authoring_service as service
from app.services.decision_rules import execute, validate
from app.services.decision_rules.common import data
from app.services.decision_runtime_service import DecisionSession, fact_snapshot, recompute_example
from tests.unit.test_decision_runtime import version_at

FIXTURE = Path(__file__).resolve().parents[1] / 'fixtures/decision_authoring/qwen38_full_replay.json'
AUTHOR = '无公开循证证据的项目按最低档赋分并标注「证据不足」'


def same_score_rules():
    return dict(schema_version='decision/v1', title='同分条件', inputs=[dict(id='evidence',label='证据类型',
        instruction='核对具体证据类型',type='choice',options=[dict(id='trial',label='临床试验',value=2),
        dict(id='experience',label='人用经验',value=2),dict(id='theory',label='中医药理论',value=1)])],
        calculations=[dict(id='score',label='得分',op='sum',terms=[dict(ref='evidence.value')]),
         dict(id='mapped',label='选档得分',op='select',mode='disjoint',rows=[dict(id='row_'+key,
          label=label,when=dict(op='eq',left=dict(ref='evidence'),right=dict(literal=key)),value=v)
          for key,label,v in [('trial','临床试验',2),('experience','人用经验',2),('theory','中医药理论',1)]])],
        conclusion=dict(label='建议',mode='disjoint',options=[dict(id='yes',label='通过'),dict(id='no',label='未通过')],rows=[
          dict(id='high',label='达到2分',when=dict(op='gte',left=dict(ref='score'),right=dict(literal=2)),result='yes'),
          dict(id='low',label='不足2分',when=dict(op='lt',left=dict(ref='score'),right=dict(literal=2)),result='no')]))


class ChoiceIdentityTests(TestCase):
    def test_equal_values_validate_execute_and_keep_distinct_selected_conditions(self):
        rules=same_score_rules();self.assertTrue(validate(rules)['valid'],validate(rules))
        for key in ('trial','experience'):
            result=execute(rules,dict(evidence=dict(status='value',value=key)))
            self.assertEqual((result['calculations']['score'],result['calculations']['mapped']),(2,2))
            self.assertTrue(any(t['step']=='selected' and t.get('row_id')=='row_'+key for t in result['trace']))
        legacy=execute(rules,dict(evidence=dict(status='value',value=2)))
        self.assertEqual(legacy['conclusion']['id'],'manual')
        self.assertIn('唯一',' '.join(legacy['conclusion']['reasons']))
        self.assertEqual(execute(rules,dict(evidence=dict(status='value',value=1)))['calculations']['score'],1)
        raw=deepcopy(rules);raw['calculations'][0]['terms'][0]['ref']='evidence'
        self.assertFalse(validate(raw)['valid'])
        raw=deepcopy(rules);raw['inputs'][0]['type']='boolean';raw['inputs'][0].pop('options')
        self.assertFalse(validate(raw)['valid'])

    def test_runtime_schema_facts_trial_snapshot_and_example_recalculation(self):
        rules=same_score_rules()
        with TemporaryDirectory() as root:
            session=DecisionSession(version_at(root,rule=rules),run_id='run',original_text='人用经验')
            field=session.schema()['function']['parameters']['properties']['inputs']['properties']['evidence']
            self.assertEqual(field['properties']['value']['enum'],['trial','experience','theory'])
            self.assertIn('人用经验',field['description'])
            session.submit(dict(inputs=dict(evidence=dict(status='value',value='experience',sources=[dict(source_ref='run_input')]))))
            d=session.calculate();d['completed']=True
            self.assertEqual(d['accepted_facts']['evidence']['value'],'experience')
            snapshot=fact_snapshot(d);changed=deepcopy(rules)
            changed['inputs'][0]['options'][1]['value']=3
            changed['calculations'][1]['rows'][1]['value']=3
            result=recompute_example(snapshot,changed)
            self.assertEqual(result['status'],'recomputed');self.assertEqual(result['result']['calculations']['score'],3)
            self.assertEqual(snapshot['inputs']['evidence']['value'],'experience')
            session.submit(dict(inputs=dict(evidence=dict(status='value',value=2,sources=[dict(source_ref='run_input')]))))
            broken=session.calculate();self.assertEqual(broken['accepted_facts']['evidence']['status'],'unreadable')
            self.assertIn('唯一',broken['input_audit'][-1]['degradation_reason'])
            old=deepcopy(snapshot);old['input_signature'][0]['options']=deepcopy(rules['inputs'][0]['options']);old['inputs']['evidence']['value']=2
            self.assertEqual(recompute_example(old,rules)['status'],'needs_trial')
            old['inputs']['evidence']['value']=1
            changed['inputs'][0]['options'][2]['value']=0.5
            self.assertEqual(recompute_example(old,changed)['result']['calculations']['score'],0.5)

    def test_calculator_uses_id_and_displays_the_correct_condition(self):
        with patch.object(service,'current'):
            for key,label in [('trial','临床试验'),('experience','人用经验')]:
                result=service.calculate(None,form_draft_id='fake',expected_revision=0,user_id='test',
                    decision=Decision.model_validate(same_score_rules()),facts=dict(evidence=Fact(status='value',value=key)))
                self.assertEqual(result['scores'][0]['value'],2)
                self.assertEqual(service.describe_condition(same_score_rules()['calculations'][1]['rows'][key=='experience']['when'],data(same_score_rules())), '证据类型为'+label)


class WorkloadTests(TestCase):
    def test_explicit_global_policy_applies_minimum_with_provenance_and_exceptions(self):
        rules=Decision.model_validate(same_score_rules())
        form=AuthoringFormInput(name='合成评分',checks=AUTHOR)
        questions,checked=service.finish_questions(rules,[],form)
        self.assertEqual(questions,[]);self.assertTrue(checked['valid'])
        missing=rules.inputs[0].missing
        self.assertEqual((missing.value,missing.statuses),('theory',['absent','incomplete']))
        self.assertEqual(missing.basis.author_text,AUTHOR)
        for status in ('absent','incomplete'):
            result=execute(rules,dict(evidence=dict(status=status)))
            self.assertEqual(result['calculations']['score'],1)
            self.assertEqual(next(t for t in result['trace']if t['step']=='default')['notice'],'证据不足')
        for status in ('unreadable','conflict'):
            self.assertEqual(execute(rules,dict(evidence=dict(status=status)))['conclusion']['id'],'manual')
        raw=data(rules);raw['inputs'][0]['missing']=dict(action='use_value',value='trial',statuses=['absent'],basis=dict(author_text='本项单独按2分'))
        policy.apply_missing_policy(raw,policy.author_missing_policy(AUTHOR))
        self.assertEqual(raw['inputs'][0]['missing']['value'],'trial')
        for text in ['无资料时不按最低档赋分','无资料是否按最低档计分？','缺少资料不应按最低档计分']:
            self.assertIsNone(policy.author_missing_policy(text))
        self.assertEqual(policy.author_missing_policy('资料不足时待人工判断')['action'],'manual')

    def test_no_policy_asks_once_and_confirmed_policy_is_reused(self):
        rules=Decision.model_validate(same_score_rules());form=AuthoringFormInput(name='合成评分')
        pending=[dict(id='old_missing',rule_id='evidence',question='缺失资料时怎样处理？',quote='合成评分',options=['人工判断','最低分'],kind='missing')]
        questions,_=service.finish_questions(rules,pending,form)
        self.assertEqual([q.id for q in questions],[policy.GLOBAL_MISSING_ID])
        form.questions=[questions[0].model_copy(update=dict(status='answered',answer=policy.LOWEST))]
        questions,_=service.finish_questions(rules,[],form)
        self.assertEqual(len(questions),1);self.assertEqual(questions[0].status,'answered')
        self.assertEqual(rules.inputs[0].missing.value,'theory')

    def test_dedup_retains_every_target_and_never_truncates_unrelated_decisions(self):
        q=dict(id='q1',rule_id='a',topic='same_boundary',question='正好70分怎么办？',quote='标准',options=['高档','低档'],status='open')
        merged=policy.deduplicate_questions([q,dict(q,id='q2',rule_id='b'),dict(q,id='q3',rule_id='b')])
        self.assertEqual(len(merged),1);self.assertEqual(merged[0]['related_rule_ids'],['b'])
        distinct=[dict(q,id=f'q{i}',topic=f'topic{i}') for i in range(30)]
        self.assertEqual(len(policy.deduplicate_questions(distinct)),30)
        raw=same_score_rules();raw['calculations'][0]['terms'][0]['ref']='nonexistent'
        questions,checked=service.questions_for(Decision.model_validate(raw),[],'合成评分')
        self.assertEqual(questions,[]);self.assertFalse(checked['valid'])
        self.assertTrue(any(e['code']=='reference'for e in checked['errors']))


class FrozenReplayTests(TestCase):
    def test_all_eleven_real_parts_replay_through_host_checks_and_bounded_fake_retry(self):
        f=json.loads(FIXTURE.read_text());before=deepcopy(f)
        original,_=chunks.assemble(f['original']['outline'],f['parts'],f['original']['results'])
        digest=hashlib.sha256(json.dumps(original,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
        # Assembly now removes redundant chunk nodes and stamps original chapters.
        self.assertEqual(digest,'07ccc044fabdf34f8a1f4026f9cafd1c2ab58fa2d78987f5abe2b5e73bf61a42')
        self.assertNotEqual(digest,f['assembled_canonical_sha256'])
        class ReplayClient:
            def __init__(self,original,rewritten):self.values=[original,rewritten];self.contexts=[]
            def call_structured_exact(inner,**kwargs):
                inner.contexts.append(deepcopy(kwargs['context']))
                return deepcopy(inner.values[min(len(inner.contexts)-1,1)]),{}
        with patch.object(service.assistant.sessions,'_assert_route_stable',return_value=SimpleNamespace()):
            outline_client=ReplayClient(f['original']['outline'],f['rewritten']['outline'])
            outline,error=service._call(MagicMock(),OutlineOutput,dict(author_text=f['author_text'],standard_text=f['standard_text']),user_id='test',task='outline',llm_client=outline_client)
            self.assertIsNone(error);self.assertEqual(len(outline_client.contexts),2)
            self.assertLessEqual(len(outline_client.contexts[1]['previous_format_error'].splitlines()),6)
            results={};retried=0
            for part in f['parts']:
                client=ReplayClient(f['original']['results'][part['prefix']],f['rewritten']['results'][part['prefix']])
                out,error=service._call(MagicMock(),PartOutput,dict(author_text=f['author_text'],standard_text=part['standard_text'],part=part,outline=outline),user_id='test',task='part',llm_client=client)
                self.assertIsNone(error,(part['prefix'],str(error)))
                # Some old responses pass structural checks; use the reviewed retry fixture for all
                # in the assembly comparison. This is NOT an assertion that a live model repaired it.
                results[part['prefix']]=PartOutput.model_validate(f['rewritten']['results'][part['prefix']]).model_dump(mode='json',by_alias=True,exclude_none=True)
                chunks.check_part(results[part['prefix']],part,outline['inputs'],f['author_text'])
                self.assertEqual(chunks.local_validation(results[part['prefix']],outline['inputs']),[])
                if len(client.contexts)>1:
                    retried+=1;self.assertLessEqual(len(client.contexts[1]['previous_format_error'].splitlines()),6)
            raw,pending=chunks.assemble(outline,f['parts'],results)
            decision=Decision.model_validate(raw)
            questions,checked=service.finish_questions(decision,pending,AuthoringFormInput(name='离线合成验收',checks=f['author_text']))
            self.assertTrue(all(e['code']in ('gap','overlap')for e in checked['errors']),checked)
            self.assertLessEqual(len(questions),20)
            self.assertFalse(any(q.id.startswith(('missing_','validator_'))for q in questions))
            # One original part only failed on weighted yes/no terms, which are now valid sums.
            self.assertGreaterEqual(retried,7)
            self.assertEqual(len(f['parts']),11);self.assertEqual(f,before)
            print('OFFLINE_REPLAY',json.dumps(dict(before=f['baseline'],after=dict(inputs=len(raw['inputs']),calculations=len(raw['calculations']),checks=len(raw['checks']),validator_errors=len(checked['errors']),technical_errors=sum(e['code']not in ('gap','overlap')for e in checked['errors']),questions=len(questions)),retried_parts=retried),ensure_ascii=False))

    def test_repeated_local_error_stops_after_two_retries_and_never_reaches_author(self):
        f=json.loads(FIXTURE.read_text());part=f['parts'][0]
        fake=MagicMock();fake.call_structured_exact.return_value=(f['original']['results'][part['prefix']],{})
        with patch.object(service.assistant.sessions,'_assert_route_stable',return_value=SimpleNamespace()):
            out,error=service._call(MagicMock(),PartOutput,dict(author_text=f['author_text'],standard_text=part['standard_text'],part=part,outline=f['rewritten']['outline']),user_id='test',task='part',llm_client=fake)
        self.assertIsNone(out);self.assertEqual(fake.call_structured_exact.call_count,3)
        self.assertIsNotNone(error)
        self.assertLessEqual(len(fake.call_structured_exact.call_args.kwargs['context']['previous_format_error'].splitlines()),6)

class WalkthroughTests(TestCase):
    def test_author_quotes_are_located_sentences_or_empty(self):
        author='评分共100分。正好70分按强推荐；不足70分另议。'
        self.assertEqual(service.author_sentence('70分按强推荐',author),'正好70分按强推荐；')
        self.assertEqual(service.author_sentence('没有提供的话',author),'')
        rules=Decision.model_validate(same_score_rules())
        q=dict(id='quote',rule_id='evidence',question='采用哪种口径？',quote='不在作者描述中',options=['现行口径','另行说明'])
        questions,_=service.finish_questions(rules,[q],AuthoringFormInput(name='合成评分',checks=author))
        self.assertEqual(next(q for q in questions if q.id=='quote').quote,'')

    def test_offered_threshold_confirmation_requires_same_existing_thresholds(self):
        from app.schemas.authoring_form import DecisionQuestion
        rules=same_score_rules()
        rules['conclusion']['rows'][0]['when']=dict(op='gte',left=dict(ref='score'),right=dict(literal=70))
        rules['conclusion']['rows'][1]['when']=dict(op='gte',left=dict(ref='score'),right=dict(literal=60))
        q=DecisionQuestion(id='threshold',rule_id='conclusion',topic='score_thresholds',question='统一吗？',
            options=['统一使用60/70分界','不同用途不同分界'])
        self.assertTrue(service.unchanged_answer(q,'统一使用60/70分界',rules))
        rules['conclusion']['rows'][1]['when']['right']['literal']=65
        self.assertFalse(service.unchanged_answer(q,'统一使用60/70分界',rules))
        self.assertFalse(service.unchanged_answer(q,'维持原样',rules))
        rules['inputs'].append(dict(id='purpose',type='choice',options=[dict(id='intro',label='引进'),dict(id='remove',label='调出')]))
        for row, value, purpose in zip(rules['conclusion']['rows'], [60,70], ['intro','remove']):
            row['when']=dict(all=[dict(op='eq',left=dict(ref='purpose'),right=dict(literal=purpose)),
                dict(op='gte',left=dict(ref='score'),right=dict(literal=value))])
        self.assertFalse(service.unchanged_answer(q,'统一使用60/70分界',rules)) # each purpose currently differs


    def test_prompt_ratio_examples_are_executable_and_do_not_request_manual_division(self):
        import re
        for name in ('outline','part'):
            prompt=(service.PROMPTS/(name+'.md')).read_text()
            examples=[json.loads(line[line.index('{'):line.rindex('}')+1]) for line in prompt.splitlines()
                if '最小例：最低治疗费用' in line]
            self.assertEqual(len(examples),1)
            example=examples[0]
            self.assertEqual(example['op'],'ratio')
            self.assertEqual((example['scale'],example['max']),(3,3))
            # A minimal current rule exercises the prompt's actual operands/limits.
            d=same_score_rules();d['inputs']=[dict(id=k,label=k,instruction='核对费用',type='number',unit='元') for k in (example['numerator'],example['denominator'])]
            d['calculations']=[dict(example,basis=dict(quote=example['basis']),numerator=dict(ref=example['numerator']),denominator=dict(ref=example['denominator']))]
            d['conclusion']['rows']=[dict(id='always',label='建议',when=dict(op='eq',left=dict(literal=True),right=dict(literal=True)),result='yes')]
            result=execute(d,{example['numerator']:dict(status='value',value=100),example['denominator']:dict(status='value',value=200)})
            self.assertEqual(result['calculations'][example['id']],1.5)
            self.assertIn('不得产生“当前规则格式不支持自动除法”',prompt)

    def test_validator_author_notice_uses_plain_language(self):
        rules=same_score_rules()
        rules['inputs'].append(dict(id='company',label='生产企业状况',type='boolean'))
        self.assertEqual(service.describe_condition(dict(op='eq',left=dict(ref='company'),right=dict(literal=False)),data(Decision.model_validate(dict(rules,inputs=[dict(n,instruction='核对') for n in rules['inputs']])))), '不是生产企业状况')
        report=validate(same_score_rules())
        self.assertEqual(next(h['message'] for h in report['hints'] if h['code']=='author_meaning_unproved'),
            '请对照原文核对每条规则；平台只能检查规则本身有没有重叠或遗漏。')
