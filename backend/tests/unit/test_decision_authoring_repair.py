"""Deterministic option identity, facts and calculator regressions."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from app.schemas.decision import Decision, Fact
from app.services import decision_authoring_service as service
from app.services.decision_rules import execute, validate
from app.services.decision_rules.common import data
from app.services.decision_runtime_service import DecisionSession, fact_snapshot, recompute_example
from tests.unit.test_decision_runtime import version_at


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
