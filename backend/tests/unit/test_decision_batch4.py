"""Deterministic scoring mechanics of decision/v1 rule packages, without model drafting."""
from tests.support import test_env  # noqa: F401
from pathlib import Path
from unittest import TestCase
import json
from app.services.decision_rules import validate


def rules():
    return json.loads((Path(__file__).resolve().parents[1] / 'fixtures/decision_rules/b_record_quality.json').read_text())


class Batch4MechanicalTests(TestCase):
    def test_negative_deduction_cap_rejected_but_real_floor_and_positive_scores_work(self):
        # Includes event count * negative weight and select rows [-5, 0].
        raw = rules()
        raw['calculations'][2]['terms'][0]['weight']=-2
        report=validate(raw)
        self.assertTrue(any(e['code']=='deduction_cap' and e['id']=='copy_penalty' for e in report['errors']),report)
        # Standalone known domains make each sign case independent of labels.
        for term, inputs in [({'ref': 'n', 'weight': -2}, [dict(id='n',label='次数',type='number',instruction='查次数',domain=dict(min=0))]),
                             ({'ref': 'n'}, [dict(id='n',label='负分',type='number',instruction='查分',domain=dict(max=0))]),
                             ({'ref': 'n.value'}, [dict(id='n',label='档位',type='choice',instruction='查档位',options=[dict(id='bad',label='扣分',value=-5),dict(id='ok',label='正常',value=0)])])]:
            probe=dict(schema_version='decision/v1', title='封顶',inputs=inputs,
                calculations=[dict(id='subtotal',label='小计',op='sum',terms=[term],max=15)], checks=[],manual=[],
                conclusion=dict(label='等级',mode='first_match',options=[dict(id='ok',label='通过')],rows=[dict(id='row',label='其他',when=dict(op='eq',left=dict(literal=True),right=dict(literal=True)),result='ok')]))
            report=validate(probe)
            self.assertEqual([e['code'] for e in report['errors']],['deduction_cap'],report)
            self.assertIn('最低 -15 分',report['errors'][0]['message'])
            probe['calculations'][0].update(min=-15);probe['calculations'][0].pop('max')
            self.assertTrue(validate(probe)['valid'],validate(probe))
        probe['inputs']=[dict(id='n',label='得分',type='number',instruction='查得分',domain=dict(min=0,max=10))]
        probe['calculations'][0].update(terms=[dict(ref='n')],max=15);probe['calculations'][0].pop('min')
        self.assertTrue(validate(probe)['valid'])
        probe['inputs'][0].pop('domain')
        self.assertTrue(validate(probe)['valid'])  # unknown sign must not be guessed
