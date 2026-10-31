"""Hand-calculated oracles. No model, database, network or runtime fixtures."""
import copy
from decimal import ROUND_DOWN, localcontext
import hashlib
import json
import sys
import unittest
from pathlib import Path

from pydantic import ValidationError

from app.schemas.decision import Decision
from app.services.decision_rules import execute, rules_hash, validate
from app.services.decision_rules.common import MAX_COMBINATIONS, MAX_INPUTS, MAX_ROWS

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures' / 'decision_rules'


def load(name):
    return json.loads((FIXTURES / (name + '.json')).read_text())


def fact(value=None, status='value'):
    return dict(status=status, value=value, sources=[{'source_id': 'synthetic-1', 'quote': '合成事实'}])


def event(**fields):
    return fact({k: v if isinstance(v, dict) and 'status' in v else fact(v) for k, v in fields.items()})


def cmp(ref, op, literal):
    return dict(op=op, left={'ref': ref}, right={'literal': literal})


def always():
    return dict(op='eq', left={'literal': True}, right={'literal': True})


def a_facts():
    return {**{k: fact('high') for k in ['efficacy', 'safety', 'economy', 'access', 'suitability', 'innovation']},
            'black_box': fact(False), 'alternative': fact(False), 'purpose': fact('introduce')}


def b_facts(copies=0, late_notes=0, first='2026-10-02T04:00'):
    return dict(admission=fact('2026-10-01T20:00'), first_note=fact(first), surgery=fact(False), consent=fact(True),
                copies=fact([event(duplicate=True) for _ in range(copies)]),
                notes=fact([event(due='2026-10-01T08:00', done='2026-10-02T08:01') for _ in range(late_notes)]))


def stress_facts(end='2026-10-03T08:00'):
    return {**{k: fact(False) for k in ['major_bleed','major_coagulation','minor_sepsis','minor_steroid','minor_icu']},
            'vent_start': fact('2026-10-01T08:00'), 'vent_end': fact(end)}


def af_facts(age=64):
    return dict(age=fact(age), stroke=fact(False), hypertension=fact(False), diabetes=fact(False), special=fact(False))


def numeric_rule():
    d = load('bad_overlap_70')
    d['conclusion']['rows'][1]['when']['all'][1]['op'] = 'lt'
    return d


def text_rule():
    return dict(schema_version='decision/v1', title='本次评价输入', inputs=[dict(
        id='indication', label='主要适应证', instruction='填写本次明确适应证',
        type='text', source='user_field', evidence='user_value')], calculations=[],
        checks=[dict(id='filled', label='已填写', when=dict(state_is='indication', status='value')),
                dict(id='blank', label='未填写', when=dict(state_is='indication', status='incomplete'))],
        manual=[], conclusion=dict(label='输入检查', mode='first_match',
            options=[dict(id='ready', label='可以评价')], rows=[dict(id='provided', label='已提供适应证',
                when=dict(state_is='indication', status='value'), result='ready')]))


class TextInputRulesTests(unittest.TestCase):
    def test_existing_choice_score_state_checks_still_read_the_original_fact_status(self):
        d = load('a_drug_selection')
        for score, option in enumerate(d['inputs'][0]['options']):
            option['value'] = score
        d['checks'].append(dict(id='score_provided', label='评分资料状态',
                               when=dict(state_is='efficacy.value', status='value')))
        self.assertTrue(validate(d)['valid'])
        self.assertTrue(execute(d, a_facts())['checks']['score_provided']['hit'])

    def test_text_state_checks_preserve_original_and_reject_invalid_values(self):
        d = text_rule()
        self.assertTrue(validate(d)['valid'], validate(d))
        self.assertEqual(Decision.model_validate(d).inputs[0].max_length, 500)
        for value in ['  原发性高胆固醇血症\n（高危）  ', '中' * 500]:
            result = execute(d, dict(indication=fact(value)))
            self.assertEqual(result['conclusion']['id'], 'ready')
            self.assertTrue(result['checks']['filled']['hit'])
            self.assertFalse(result['checks']['blank']['hit'])
            self.assertEqual(next(t for t in result['trace'] if t['step'] == 'input')['result'], value)
        for value in ['', ' \t\n\u3000']:
            result = execute(d, dict(indication=fact(value)))
            self.assertFalse(result['checks']['filled']['hit'])
            self.assertTrue(result['checks']['blank']['hit'])
        for value in [True, False, 0, 1, [], {}, '中' * 501]:
            result = execute(d, dict(indication=fact(value)))
            self.assertIsNone(result['checks']['filled']['hit'])
            self.assertEqual(result['conclusion']['id'], 'manual')

    def test_text_declarations_and_defaults_are_bounded(self):
        for change in [dict(source='material'), dict(max_length=0), dict(max_length=501),
                       dict(max_length=True), dict(max_length=1.5),
                       dict(missing=dict(action='use_value', statuses=['incomplete'],
                                         value='未填写', basis=dict(author_text='本院规定')))]:
            with self.subTest(change=change):
                d = text_rule(); d['inputs'][0].update(change)
                self.assertFalse(validate(d)['valid'])
        d = text_rule(); d['inputs'][0]['max_length'] = 20
        self.assertTrue(validate(d)['valid'])
        d['inputs'][0].update(type='boolean')
        self.assertFalse(validate(d)['valid'])

    def test_text_cannot_compare_or_enter_arithmetic(self):
        for op in ['eq', 'ne', 'lt', 'lte', 'gt', 'gte', 'in']:
            for right in [dict(literal=['甲']) if op == 'in' else dict(literal='甲'), dict(ref='indication')]:
                d = text_rule()
                d['checks'][0]['when'] = dict(op=op, left=dict(ref='indication'), right=right)
                self.assertFalse(validate(d)['valid'], (op, right))
        for calc in [dict(op='sum', terms=[dict(ref='indication')]),
                     dict(op='ratio', numerator=dict(ref='indication'), denominator=dict(literal=1)),
                     dict(op='ratio', numerator=dict(literal=1), denominator=dict(ref='indication')),
                     dict(op='count', refs=['indication']),
                     dict(op='elapsed', **{'from': dict(ref='indication')}, to=dict(ref='indication'), unit='days'),
                     dict(op='select', mode='first_match', rows=[dict(id='row', label='取分',
                          when=always(), value=dict(ref='indication'))])]:
            with self.subTest(calc=calc):
                d = text_rule(); d['calculations'] = [dict(id='score', label='得分', **calc)]
                self.assertFalse(validate(d)['valid'])
        for status in ['absent', 'unreadable', 'conflict']:
            d = text_rule(); d['checks'][0]['when']['status'] = status
            self.assertFalse(validate(d)['valid'])


class DecisionRulesTests(unittest.TestCase):
    def result(self, name, facts, conclusion, calculations=None):
        result = execute(load(name), facts)
        self.assertEqual(result['conclusion']['id'], conclusion, result['conclusion'])
        for key, value in (calculations or {}).items():
            self.assertEqual(result['calculations'][key], value, key)
        return result

    def test_six_valid_fixture_families(self):
        for name in ['a_drug_selection','b_record_quality','adverse_reaction','stress_ulcer','atrial_fibrillation','prescription_deductions']:
            with self.subTest(name=name):
                report = validate(load(name))
                self.assertTrue(report['valid'], report['errors'])
                self.assertTrue(any(h['code']=='author_meaning_unproved' for h in report['hints']))

    def test_a_six_scoring_items(self):
        self.result('a_drug_selection', a_facts(), 'strong', {'total':100, 'missing_count':0,
            'efficacy_score':30,'safety_score':25,'economy_score':15,'access_score':10,'suitability_score':10,'innovation_score':10})

    def test_a_weak_and_alternative_and_black_box(self):
        f = a_facts()
        for key, value in dict(efficacy='medium',safety='medium',economy='low',access='medium').items():
            f[key] = fact(value)
        self.result('a_drug_selection', f, 'weak', {'total':66})  # 20+18+2+6+10+10
        f['alternative'] = fact(True)
        self.result('a_drug_selection', f, 'no', {'total':66})
        f['alternative'], f['black_box'] = fact(False), fact(True)
        r = self.result('a_drug_selection', f, 'no', {'total':56})
        self.assertEqual(r['checks']['safety_warning']['hit_count'], 1)

    def test_a_conclusion_exact_endpoints(self):
        # Isolate the conclusion's continuous score axis from the discrete six-item rubric.
        d = load('a_drug_selection')
        d['inputs'].append(dict(id='probe',label='边界分值',instruction='合成边界测试',type='number',domain={'min':0,'max':100}))
        for score, alternative, expected in [(59.9,False,'no'),(60,False,'weak'),(69.9,False,'weak'),(70,False,'strong'),
                (60,True,'no'),(69.9,True,'no'),(70,True,'strong')]:
            with self.subTest(score=score, alternative=alternative):
                d['calculations'] = [dict(id='total',label='总分',op='sum',terms=[{'ref':'probe'}],unit='分')]
                d['manual'] = []
                f = a_facts(); f['alternative'] = fact(alternative); f['probe'] = fact(score)
                r = execute(d, f)
                self.assertEqual(r['calculations']['total'], score)
                self.assertEqual(r['conclusion']['id'], expected)

    def test_a_missing_default_only_declared_states(self):
        for status in ['absent','incomplete']:
            with self.subTest(status=status):
                f = a_facts(); f['economy'] = fact(status=status)
                r = self.result('a_drug_selection', f, 'strong', {'total':87, 'economy_score':2, 'missing_count':1})
                default = next(t for t in r['trace'] if t['step']=='default')
                self.assertEqual(default['status'], status)
                self.assertIn('basis', default)
                self.assertTrue(default['reason'])
        for status in ['unreadable','conflict']:
            with self.subTest(status=status):
                f = a_facts(); f['economy'] = fact(status=status)
                r = self.result('a_drug_selection', f, 'manual', {'total':None, 'economy_score':None})
                self.assertFalse(any(t['step']=='default' for t in r['trace']))
                expected_reason = '看不清' if status=='unreadable' else '相互矛盾'
                self.assertIn(expected_reason, ' '.join(r['conclusion']['reasons']))

    def test_a_three_missing_manual_preserves_score(self):
        f = a_facts()
        for key in ['efficacy','safety','economy']: f[key] = fact(status='absent')
        self.result('a_drug_selection', f, 'manual', {'total':52, 'missing_count':3})  # 10+10+2+10+10+10

    def test_a_purpose_can_make_unknown_score_irrelevant(self):
        f = a_facts(); f['purpose'], f['economy'] = fact('review'), fact(status='unreadable')
        self.result('a_drug_selection', f, 'review', {'total':None})

    def test_b_cross_midnight_exact_eight_hours(self):
        self.result('b_record_quality', b_facts(), 'a', {'first_hours':8,'score':100,'copy_penalty':0,'time_penalty':0,'note_hours':[]})
        self.result('b_record_quality', b_facts(first='2026-10-02T04:01'), 'a', {'first_hours':8+1/60,'score':95})

    def test_b_per_event_time_and_exact_24_hours(self):
        f = b_facts()
        f['notes'] = fact([event(due='2026-10-01T08:00',done='2026-10-02T08:00'),event(due='2026-10-01T08:00',done='2026-10-02T08:01')])
        r = self.result('b_record_quality', f, 'a', {'note_hours':[24,24+1/60], 'time_penalty':2,'score':98})
        self.assertEqual(r['checks']['note_late']['hit_count'], 1)
        self.assertEqual(r['checks']['note_late']['unknown_count'], 0)

    def test_b_caps_and_grades(self):
        for copies, notes, first, expected, score, cp, tp in [
                (5,0,'2026-10-02T04:00','a',90,10,0),
                (6,0,'2026-10-02T04:00','b',88,12,0),
                (8,5,'2026-10-02T04:00','b',75,15,10),
                (8,6,'2026-10-02T04:00','c',73,15,12),
                (20,20,'2026-10-02T05:00','c',65,15,20)]:
            with self.subTest(copies=copies,notes=notes):
                self.result('b_record_quality', b_facts(copies, notes, first), expected, {'score':score,'copy_penalty':cp,'time_penalty':tp})

    def test_b_single_veto_keeps_score(self):
        f = b_facts(); f['surgery'], f['consent'] = fact(True), fact(status='absent')
        r = self.result('b_record_quality', f, 'c', {'score':100})
        self.assertEqual(r['checks']['veto']['hit'], True)
        self.assertTrue(any(t.get('row_id')=='b_veto' for t in r['trace']))

    def test_b_veto_unknown_does_not_fall_through(self):
        f=b_facts(); f['surgery'],f['consent']=fact(True),fact(status='conflict')
        self.result('b_record_quality', f, 'manual', {'score':100})

    def test_event_known_and_unknown_count_is_not_zero(self):
        f=b_facts(); f['copies']=fact([event(duplicate=True),event(duplicate=fact(status='incomplete')),event(duplicate=False)])
        r=self.result('b_record_quality', f, 'manual', {'copy_penalty':None,'score':None})
        self.assertEqual({k:r['checks']['copy_check'][k] for k in ['hit','hit_count','unknown_count']}, dict(hit=True,hit_count=1,unknown_count=1))

    def test_unknown_whole_event_list(self):
        f=b_facts(); f['copies']=fact(status='incomplete')
        r=self.result('b_record_quality', f, 'manual', {'score':None})
        self.assertIsNone(r['checks']['copy_check']['unknown_count'])

    def test_unknown_and_malformed_event(self):
        for raw in [fact(status='unreadable'),fact(4),fact({'extra':fact(True)}),{'status':'broken'}]:
            with self.subTest(raw=raw):
                f=b_facts(); f['copies']=fact([raw])
                r=self.result('b_record_quality', f, 'manual', {'score':None})
                self.assertEqual(r['checks']['copy_check']['unknown_count'],1)

    def test_adr_ordered_matches(self):
        for temporal, dechallenge, rechallenge, expected in [(True,True,True,'certain'),(True,True,False,'probable'),(True,False,False,'possible'),(False,True,True,'unlikely')]:
            with self.subTest(expected=expected):
                self.result('adverse_reaction',dict(temporal=fact(temporal),dechallenge=fact(dechallenge),rechallenge=fact(rechallenge)),expected)

    def test_adr_first_unknown_cannot_skip(self):
        f=dict(temporal=fact(True),dechallenge=fact(True),rechallenge=fact(status='unreadable'))
        r=self.result('adverse_reaction', f, 'manual')
        self.assertIn('不能跳过',' '.join(r['conclusion']['reasons']))
        self.assertFalse(any(t.get('row_id')=='adr_probable' for t in r['trace']))

    def test_false_and_unknown_is_false(self):
        f=dict(temporal=fact(False),dechallenge=fact(status='incomplete'),rechallenge=fact(status='conflict'))
        self.result('adverse_reaction', f, 'unlikely')

    def test_stress_exact_48_hours_and_one_minute_after(self):
        self.result('stress_ulcer', stress_facts(), 'no', {'vent_hours':48,'minor_count':0})
        self.result('stress_ulcer', stress_facts('2026-10-03T08:01'), 'yes', {'vent_hours':48+1/60})

    def test_stress_major_any_and_two_minors(self):
        f=stress_facts(); f['major_bleed']=fact(True)
        self.result('stress_ulcer',f,'yes')
        f=stress_facts(); f['minor_sepsis']=fact(True)
        self.result('stress_ulcer',f,'no',{'minor_count':1})
        f['minor_steroid']=fact(True)
        self.result('stress_ulcer',f,'yes',{'minor_count':2})

    def test_true_or_unknown_is_true(self):
        f=stress_facts(); f['major_bleed'],f['vent_end']=fact(True),fact(status='unreadable')
        self.result('stress_ulcer',f,'yes',{'vent_hours':None})

    def test_time_precision_incomplete_date_and_timezone_mismatch(self):
        for value in ['2026-10-03','2026-10','08:00','2026-02-30T08:00','2026-10-03T08:00Z']:
            with self.subTest(value=value):
                f=stress_facts(value)
                self.result('stress_ulcer',f,'manual',{'vent_hours':None})
        d=load('stress_ulcer'); d['inputs'][-1]['precision']='day'
        r=execute(d,stress_facts())
        self.assertEqual(r['conclusion']['id'],'manual')

    def test_timezone_offsets_and_subminute_precision(self):
        f=stress_facts('2026-10-03T00:00:00Z'); f['vent_start']=fact('2026-10-01T08:00:00+08:00')
        self.result('stress_ulcer',f,'no',{'vent_hours':48})
        f['vent_end']=fact('2026-10-03T00:00:00.000001Z')
        self.result('stress_ulcer',f,'yes')

    def test_af_age_endpoints(self):
        for age, points, total, expected in [(64.9,0,0,'low'),(65,1,1,'low'),(74.9,1,1,'low'),(75,2,2,'high')]:
            with self.subTest(age=age): self.result('atrial_fibrillation',af_facts(age),expected,{'age_score':points,'af_total':total})

    def test_af_weighted_score_and_manual(self):
        f=af_facts(65); f['stroke'],f['hypertension'],f['diabetes']=fact(True),fact(True),fact(True)
        self.result('atrial_fibrillation',f,'high',{'af_total':5})
        f['special']=fact(True)
        self.result('atrial_fibrillation',f,'manual',{'af_total':5})

    def test_manual_condition_unknown_preserves_numeric_score(self):
        f=af_facts(75); f['special']=fact(status='incomplete')
        self.result('atrial_fibrillation',f,'manual',{'af_total':2})

    def test_renal_gap_reports_interval_and_blocks_execution(self):
        d=load('renal_gap'); report=validate(d)
        self.assertFalse(report['valid'])
        self.assertTrue(any(e['code']=='gap' and '15～30' in e['message'] for e in report['errors']))
        with self.assertRaises(ValueError): execute(d,{'crcl':fact(20)})

    def test_renal_repaired_table_all_endpoints(self):
        # Explicit synthetic repair for endpoint tests; the shipped gap stays broken.
        d=load('renal_gap'); d['conclusion']['rows'].insert(1,dict(id='renal_added',label='15至不足30半量',
            when={'all':[cmp('crcl','gte',15),cmp('crcl','lt',30)]},result='half'))
        self.assertTrue(validate(d)['valid'])
        for crcl, expected in [(0,'avoid'),(14.9,'avoid'),(15,'half'),(29.9,'half'),(30,'half'),(59.9,'half'),(60,'usual'),(150,'usual')]:
            with self.subTest(crcl=crcl): self.assertEqual(execute(d,{'crcl':fact(crcl)})['conclusion']['id'],expected)

    def test_rx_zero_and_many_events_caps(self):
        for count, score, dose, interaction, expected in [(0,100,0,0,'pass'),(1,95,2,3,'pass'),(2,92,4,4,'review'),(3,90,6,4,'review'),(7,90,6,4,'review')]:
            with self.subTest(count=count):
                f={'prescriptions':fact([event(dose_error=True,interaction=True) for _ in range(count)])}
                r=self.result('prescription_deductions',f,expected,{'rx_count':count,'error_count':count,'rx_score':score,'dose_penalty':dose,'interaction_penalty':interaction})
                self.assertEqual(r['checks']['dose_check']['hit_count'],count)

    def test_count_where_unknown_propagates(self):
        f={'prescriptions':fact([event(dose_error=fact(status='unreadable'),interaction=False)])}
        self.result('prescription_deductions',f,'manual',{'rx_count':1,'error_count':None,'rx_score':None})

    def test_all_broken_fixtures_have_named_error_and_location(self):
        for name, code in [('bad_overlap_70','overlap'),('bad_interval_gap','gap'),('bad_reference','reference'),('bad_cycle','cycle'),('bad_conclusion_option','conclusion_option'),('bad_shadowed','shadowed')]:
            with self.subTest(name=name):
                report=validate(load(name)); self.assertFalse(report['valid'])
                self.assertIn(code,[e['code'] for e in report['errors']])
                for e in report['errors']:
                    self.assertTrue(e['id']); self.assertTrue(e['path']); self.assertTrue(e['message'])
        self.assertIn('正好 70',validate(load('bad_overlap_70'))['errors'][0]['message'])

    def test_schema_extra_forbid_nested_and_version(self):
        for path in ['root','input','condition','operand','missing','basis','row']:
            with self.subTest(path=path):
                d=numeric_rule()
                targets={'root':d,'input':d['inputs'][0],'condition':d['conclusion']['rows'][0]['when'],
                    'operand':d['conclusion']['rows'][0]['when']['left'],'missing':d['inputs'][0]['missing'],
                    'basis':d['conclusion']['rows'][0]['basis'],'row':d['conclusion']['rows'][0]}
                targets[path]['surprise']=1
                self.assertFalse(validate(d)['valid'])
                with self.assertRaises(ValidationError): Decision.model_validate(d)
        d=numeric_rule(); d['schema_version']='decision/v2'
        self.assertFalse(validate(d)['valid'])

    def test_duplicate_ids_in_global_and_event_scopes(self):
        d=numeric_rule(); d['conclusion']['rows'][1]['id']='strong_row'
        self.assertIn('duplicate_id',[e['code'] for e in validate(d)['errors']])
        d=load('b_record_quality'); d['inputs'][-1]['items'].append(copy.deepcopy(d['inputs'][-1]['items'][0]))
        self.assertIn('duplicate_id',[e['code'] for e in validate(d)['errors']])

    def test_check_self_reference_is_cycle(self):
        d=numeric_rule(); d['checks']=[dict(id='self_check',label='循环',when=cmp('self_check.hit','eq',True))]
        self.assertIn('cycle',[e['code'] for e in validate(d)['errors']])

    def test_event_subfield_outside_scope_rejected(self):
        d=load('b_record_quality'); d['conclusion']['rows'][0]['when']=cmp('copies.duplicate','eq',True)
        self.assertIn('reference',[e['code'] for e in validate(d)['errors']])
        d=load('b_record_quality'); d['calculations'].append(dict(id='bad_sum',label='错误求和',op='sum',terms=[{'ref':'note_hours'}]))
        self.assertIn('reference',[e['code'] for e in validate(d)['errors']])

    def test_type_units_defaults_and_datetime_validation(self):
        d=numeric_rule(); d['conclusion']['rows'][0]['when']['right']['literal']='70'
        self.assertIn('type',[e['code'] for e in validate(d)['errors']])
        d=numeric_rule(); d['inputs'][0]['unit']='mg'; d['calculations']=[dict(id='wrong_unit',label='单位不符',op='sum',terms=[{'ref':'points'}],unit='mL')]
        self.assertIn('unit',[e['code'] for e in validate(d)['errors']])
        d=numeric_rule(); d['inputs'][0]['missing']=dict(action='use_value',statuses=['absent'],value=200,basis={'quote':'默认200'})
        self.assertIn('default_type',[e['code'] for e in validate(d)['errors']])
        d=numeric_rule(); d['inputs'][0]['missing']=dict(action='use_value',statuses=['unreadable'],value=0,basis={'quote':'错误默认'})
        self.assertFalse(validate(d)['valid'])

    def test_scale_limits(self):
        d=numeric_rule(); d['inputs']=[dict(d['inputs'][0],id=f'x{i}') for i in range(MAX_INPUTS+1)]
        self.assertIn('limit',[e['code'] for e in validate(d)['errors']])
        d=numeric_rule(); d['conclusion']['rows']=[dict(d['conclusion']['rows'][0],id=f'r{i}') for i in range(MAX_ROWS+1)]
        self.assertIn('limit',[e['code'] for e in validate(d)['errors']])

    def test_enum_combinations_gap_overlap_and_shadow(self):
        d=load('adverse_reaction'); d['conclusion']['mode']='disjoint'
        self.assertIn('overlap',[e['code'] for e in validate(d)['errors']])
        d=load('adverse_reaction'); d['conclusion']['rows'].pop()
        report=validate(d); self.assertIn('gap',[e['code'] for e in report['errors']])
        self.assertTrue(next(e for e in report['errors'] if e['code']=='gap')['witness'])

    def test_numeric_cartesian_product_finds_interior_gap(self):
        d=numeric_rule(); d['inputs'].append(dict(d['inputs'][0],id='second',label='第二分数'))
        d['conclusion']['rows']=[dict(id='r_one',label='第一档',when=cmp('points','lte',15),result='no'),
            dict(id='r_two',label='第二档',when=cmp('points','gte',30),result='strong'),
            dict(id='r_three',label='另一变量不补漏',when=cmp('second','lt',0),result='weak')]
        report=validate(d); self.assertIn('gap',[e['code'] for e in report['errors']])
        self.assertTrue(any('15～30' in e['message'] for e in report['errors']))

    def test_combination_limit_is_unproved_hint(self):
        d=numeric_rule(); d['inputs']=[]; clauses=[]
        for i in range(13):
            d['inputs'].append(dict(id=f'flag{i}',label=f'选项{i}',instruction='合成',type='boolean'))
            clauses.append(cmp(f'flag{i}','eq',True))
        d['conclusion']['rows']=[dict(id='large',label='组合',when={'any':clauses},result='strong'),dict(id='rest',label='其他',when={'not':{'any':clauses}},result='no')]
        r=validate(d); self.assertTrue(r['valid']); self.assertEqual(MAX_COMBINATIONS,4096)
        self.assertIn('coverage_unproved',[h['code'] for h in r['hints']])

    def test_cross_variable_and_state_tables_are_unproved(self):
        d=numeric_rule(); d['inputs'].append(dict(d['inputs'][0],id='second'))
        d['conclusion']['rows'][0]['when']['right']={'ref':'second'}
        r=validate(d); self.assertTrue(r['valid']); self.assertIn('coverage_unproved',[h['code'] for h in r['hints']])
        r=validate(load('a_drug_selection')); self.assertTrue(any(h['code']=='coverage_unproved' for h in r['hints']))

    def test_unmatched_valid_but_unproved_table_goes_manual(self):
        d=numeric_rule(); d['conclusion']['rows']=[dict(id='only',label='仅缺资料',when={'state_is':'points','status':'absent'},result='no')]
        self.assertTrue(validate(d)['valid'])
        self.assertEqual(execute(d,{'points':fact(80)})['conclusion']['id'],'manual')

    def test_not_in_and_ne_nodes(self):
        d=load('adverse_reaction'); d['conclusion']['rows']=[
            dict(id='in_row',label='属于',when=dict(op='in',left={'ref':'temporal'},right={'literal':[True]}),result='certain'),
            dict(id='ne_row',label='不等于',when={'not':cmp('temporal','ne',False)},result='unlikely')]
        self.assertTrue(validate(d)['valid'])
        self.assertEqual(execute(d,{'temporal':fact(True)})['conclusion']['id'],'certain')
        self.assertEqual(execute(d,{'temporal':fact(False)})['conclusion']['id'],'unlikely')

    def test_disjoint_unknown_row_cannot_be_ignored(self):
        d=load('stress_ulcer'); f=stress_facts(); f['major_bleed']=fact(status='incomplete')
        self.result('stress_ulcer',f,'manual')

    def test_missing_key_means_incomplete_and_default_scope_is_explicit(self):
        f=b_facts(); f['surgery']=fact(True); del f['consent']
        self.result('b_record_quality',f,'manual',{'score':100})  # consent default applies only to absent
        f=a_facts(); del f['economy']
        self.result('a_drug_selection',f,'strong',{'total':87})  # this rule explicitly allows incomplete

    def test_bad_fact_types_ranges_and_extra_fields(self):
        for value in [True, '70', -1, 101, float('nan'), float('inf')]:
            with self.subTest(value=value):
                self.assertEqual(execute(numeric_rule(),{'points':fact(value)})['conclusion']['id'],'manual')
        f={'points':dict(fact(80),extra=1)}
        self.assertEqual(execute(numeric_rule(),f)['conclusion']['id'],'manual')
        with self.assertRaises(ValueError): execute(numeric_rule(),{'typo':fact(80)})

    def test_decimal_arithmetic_no_binary_boundary_drift(self):
        d=numeric_rule(); d['calculations']=[dict(id='precise',label='精确加法',op='sum',terms=[{'literal':0.1},{'literal':0.2}],max=0.3)]
        d['conclusion']['rows']=[dict(id='exact',label='正好',when=cmp('precise','eq',0.3),result='strong')]
        self.assertEqual(execute(d,{'points':fact(0)})['calculations']['precise'],0.3)

    def test_rules_hash_and_executor_are_deterministic_and_pure(self):
        d=load('b_record_quality'); f=b_facts(2,1); before=copy.deepcopy((d,f))
        one,two=execute(d,f),execute(d,f)
        self.assertEqual(one,two); self.assertEqual((d,f),before)
        self.assertEqual(rules_hash(d),rules_hash(dict(reversed(list(d.items())))))
        self.assertEqual(rules_hash(d),rules_hash(Decision.model_validate(d)))
        self.assertEqual(len(one['rules_hash']),64)
        payload=Decision.model_validate(d).model_dump(mode='json',by_alias=True,exclude_none=True)
        expected=hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
        self.assertEqual(one['rules_hash'],expected)
        self.assertEqual(one['executor_version'],'decision-executor/1.3.0')
        d['inputs'][0]['label']='改名'; self.assertNotEqual(rules_hash(d),one['rules_hash'])
        json.dumps(one,ensure_ascii=False,allow_nan=False)

    def test_trace_has_operands_results_defaults_and_selected_rows(self):
        f=a_facts(); f['economy']=fact(status='absent')
        r=execute(load('a_drug_selection'),f)
        steps=r['trace']
        self.assertTrue(any(s['step']=='compare' and 'operands' in s and 'result' in s for s in steps))
        self.assertTrue(any(s['step']=='sum' and 'operands' in s for s in steps))
        self.assertTrue(any(s['step']=='default' and s.get('reason') for s in steps))
        self.assertTrue(any(s['step']=='selected' and s.get('row_id')=='a_strong' for s in steps))
        self.assertTrue(any(s['step']=='input' and s.get('sources') for s in steps))

    def test_decimal_context_does_not_change_result_or_leak(self):
        d=load('stress_ulcer'); f=stress_facts('2026-10-03T08:01')
        original=execute(d,f)
        with localcontext() as context:
            context.prec=3; context.rounding=ROUND_DOWN
            self.assertEqual(execute(d,f),original)
            self.assertEqual(context.prec,3)

    def test_trace_identifies_each_event_and_rule(self):
        r=execute(load('b_record_quality'),b_facts(2,2))
        times=[t for t in r['trace'] if t['step']=='elapsed' and t['id']=='note_hours']
        self.assertEqual([t['event_index'] for t in times],[0,1])
        self.assertTrue(all(t['node_id']=='note_hours' for t in times))
        conditions=[t for t in r['trace'] if t['step']=='compare' and t['node_id']=='copy_check']
        self.assertEqual([t['event_index'] for t in conditions],[0,1])

    def test_schema_error_is_chinese_and_located_at_input(self):
        d=numeric_rule(); d['inputs'][0]['surprise']=True
        report=validate(d)
        self.assertTrue(any(e['id']=='points' and '不支持' in e['message'] for e in report['errors']))
        self.assertFalse(any('Extra inputs' in e['message'] for e in report['errors']))

    def test_select_outputs_are_a_finite_set_not_a_filled_range(self):
        d=numeric_rule()
        d['calculations']=[dict(id='binary_score',label='两档得分',op='select',mode='disjoint',rows=[
            dict(id='score_zero',label='零分',when=cmp('points','lt',50),value=0),
            dict(id='score_hundred',label='百分',when=cmp('points','gte',50),value=100)])]
        d['conclusion']['rows']=[dict(id='only_zero',label='零分',when=cmp('binary_score','eq',0),result='no'),
            dict(id='only_hundred',label='百分',when=cmp('binary_score','eq',100),result='strong')]
        self.assertTrue(validate(d)['valid'])
        self.assertEqual(execute(d,{'points':fact(10)})['conclusion']['id'],'no')
        # Multiplication still produces just 0 or 200, not all intermediate values.
        d['calculations'].append(dict(id='double_score',label='两倍得分',op='sum',terms=[{'ref':'binary_score','weight':2}]))
        for row in d['conclusion']['rows']:
            row['when']['left']['ref']='double_score'
        d['conclusion']['rows'][1]['when']['right']['literal']=200
        self.assertTrue(validate(d)['valid'])
        self.assertEqual(execute(d,{'points':fact(90)})['calculations']['double_score'],200)

    def test_shared_derived_dependencies_are_unproved(self):
        d=numeric_rule(); d['calculations']=[dict(id='cancel',label='相减',op='sum',terms=[{'ref':'points'},{'ref':'points','weight':-1}])]
        d['conclusion']['rows']=[dict(id='zero_only',label='零',when=cmp('cancel','eq',0),result='no')]
        r=validate(d); self.assertTrue(r['valid'])
        self.assertIn('coverage_unproved',[h['code'] for h in r['hints']])
        self.assertEqual(execute(d,{'points':fact(70)})['conclusion']['id'],'no')

    def test_integer_domain_has_no_fractional_hole(self):
        d=numeric_rule(); d['inputs'][0]['domain']['integer']=True
        d['conclusion']['rows']=[dict(id='below',label='69及以下',when=cmp('points','lte',69),result='no'),
            dict(id='above',label='70及以上',when=cmp('points','gte',70),result='strong')]
        self.assertTrue(validate(d)['valid'])
        self.assertEqual(execute(d,{'points':fact(69.5)})['conclusion']['id'],'manual')
        d['inputs'][0]['domain']['integer']=False
        self.assertIn('gap',[e['code'] for e in validate(d)['errors']])

    def test_reversed_operand_intervals(self):
        d=numeric_rule()
        d['conclusion']['rows'][0]['when']=dict(op='lte',left={'literal':70},right={'ref':'points'})
        self.assertTrue(validate(d)['valid'])
        self.assertEqual(execute(d,{'points':fact(70)})['conclusion']['id'],'strong')

    def test_forward_dependencies_execute_topologically(self):
        d=load('b_record_quality'); d['calculations'].reverse(); d['checks'].reverse()
        self.assertTrue(validate(d)['valid'])
        self.assertEqual(execute(d,b_facts(3,1))['calculations']['score'],92)  # 100-6-2

    def test_choice_value_is_explicit_not_display_label(self):
        d=numeric_rule()
        d['inputs']=[dict(id='points',label='级别',instruction='查级别',type='choice',options=[
            dict(id='low',label='低档',value=10),dict(id='high',label='高档',value=20)])]
        d['conclusion']['rows']=[dict(id='low_level',label='低档',when=cmp('points','eq',10),result='no'),
            dict(id='high_level',label='高档',when=cmp('points','in',[20]),result='strong')]
        self.assertTrue(validate(d)['valid'])
        self.assertEqual(execute(d,{'points':fact(20)})['conclusion']['id'],'strong')
        self.assertEqual(execute(d,{'points':fact(20.0)})['conclusion']['id'],'strong')
        self.assertEqual(execute(d,{'points':fact('高档')})['conclusion']['id'],'manual')

    def test_schema_reserves_manual_conclusion_and_rejects_empty_default_basis(self):
        d=numeric_rule(); d['conclusion']['options'].append(dict(id='manual',label='自定义结论'))
        self.assertIn('conclusion_option',[e['code'] for e in validate(d)['errors']])
        d=numeric_rule(); d['inputs'][0]['missing']=dict(action='use_value',statuses=['absent'],value=0,basis={})
        self.assertFalse(validate(d)['valid'])
        d=numeric_rule(); d['inputs'][0]['missing']=dict(action='use_value',statuses=['absent'],value=0)
        self.assertFalse(validate(d)['valid'])

    def test_second_precision_requires_seconds_in_actual_value(self):
        d=load('stress_ulcer'); d['inputs'][-1]['precision']='second'
        r=execute(d,stress_facts('2026-10-03T08:00'))
        self.assertEqual(r['conclusion']['id'],'manual')
        r=execute(d,stress_facts('2026-10-03T08:00:00'))
        self.assertEqual(r['conclusion']['id'],'no')

    def test_event_default_empty_only_for_explicit_absence(self):
        d=load('prescription_deductions')
        d['inputs'][0]['missing']=dict(action='use_value',statuses=['absent'],value=[],basis={'quote':'确认无处方时按零次'})
        r=execute(d,{'prescriptions':fact(status='absent')})
        self.assertEqual(r['calculations']['rx_count'],0)
        self.assertEqual(r['conclusion']['id'],'pass')
        self.assertEqual(execute(d,{'prescriptions':fact(status='incomplete')})['conclusion']['id'],'manual')

    def test_check_unknown_count_reference_is_explicit(self):
        d=load('b_record_quality')
        d['manual']=[dict(id='unknown_copy',label='未核清复制项',when=cmp('copy_check.unknown_count','gt',0),reason='有复制项未核清')]
        f=b_facts(); f['copies']=fact([event(duplicate=fact(status='incomplete'))])
        r=execute(d,f)
        self.assertEqual(r['conclusion']['id'],'manual')
        self.assertIn('有复制项未核清',r['conclusion']['reasons'])

    def test_unsupported_time_direct_comparison_and_wrong_count_types(self):
        d=load('stress_ulcer'); d['checks']=[dict(id='direct_time',label='直接时间比较',when=dict(op='eq',left={'ref':'vent_start'},right={'ref':'vent_end'}))]
        self.assertIn('type',[e['code'] for e in validate(d)['errors']])
        d=numeric_rule(); d['calculations']=[dict(id='bad_count',label='错误计数',op='count',refs=['points'])]
        self.assertIn('type',[e['code'] for e in validate(d)['errors']])

    def test_depth_limit_and_model_mutation_are_revalidated(self):
        d=numeric_rule(); condition=cmp('points','eq',1)
        for _ in range(50): condition={'not':condition}
        d['conclusion']['rows'][0]['when']=condition
        self.assertIn('limit',[e['code'] for e in validate(d)['errors']])
        model=Decision.model_validate(numeric_rule()); model.schema_version='decision/v2'
        self.assertFalse(validate(model)['valid'])

    def test_decimal_literals_in_membership_and_numeric_choices(self):
        d=numeric_rule(); d['inputs'][0]['domain']={'min':0.1,'max':0.2}
        d['conclusion']['rows']=[dict(id='fraction_in',label='小数属于',when=cmp('points','in',[0.1]),result='no'),
            dict(id='fraction_not_in',label='其他',when={'not':cmp('points','in',[0.1])},result='strong')]
        self.assertEqual(execute(d,{'points':fact(0.1)})['conclusion']['id'],'no')
        d['inputs']=[dict(id='points',label='小数选项',instruction='合成',type='choice',options=[
            dict(id='one',label='第一档',value=0.1),dict(id='two',label='第二档',value=0.2)])]
        self.assertEqual(execute(d,{'points':fact(0.1)})['conclusion']['id'],'no')
        self.assertEqual(execute(d,{'points':fact(0.2)})['conclusion']['id'],'strong')

    def test_rule_modules_do_not_import_platform(self):
        import subprocess
        code=("import sys; import app.services.decision_rules, app.schemas.decision; "
              "bad=[m for m in ('app.core.config','app.core.database') if m in sys.modules]; print(','.join(bad))")
        backend=str(Path(__file__).resolve().parents[2])
        # A clean environment: the suite bootstrap exports settings that are not part of this check.
        out=subprocess.run([sys.executable,'-I','-c','import sys; sys.path.insert(0, %r); ' % backend + code],
                           capture_output=True,text=True,check=True,cwd=backend,env={})
        self.assertEqual(out.stdout.strip(),'')

if __name__ == '__main__':
    unittest.main()


class BooleanSumTests(unittest.TestCase):
    """“满足得 N 分”：是/否项按权重计分，否计 0，未知传播。"""

    def rules(self):
        flag = lambda i: dict(id=i, label=i, instruction='是否满足', type='boolean')
        return dict(schema_version='decision/v1', title='加权勾选', inputs=[flag('trial'), flag('experience'), flag('theory')],
            calculations=[dict(id='score', label='证据得分', op='sum',
                terms=[dict(ref='trial', weight=2), dict(ref='experience', weight=2), dict(ref='theory', weight=1)])],
            checks=[], manual=[],
            conclusion=dict(label='结论', options=[dict(id='ok', label='有分')], mode='first_match',
                rows=[dict(id='any', label='任意', when={'op': 'gte', 'left': {'ref': 'score'}, 'right': {'literal': 0}}, result='ok')]))

    def fact(self, value):
        return dict(status='value', value=value, sources=[])

    def test_validator_accepts_weighted_yes_no_terms(self):
        self.assertTrue(validate(self.rules())['valid'])

    def test_true_counts_weight_false_counts_zero_unknown_propagates(self):
        out = execute(self.rules(), dict(trial=self.fact(True), experience=self.fact(False), theory=self.fact(True)))
        self.assertEqual(float(out['calculations']['score']), 3.0)
        out = execute(self.rules(), dict(trial=self.fact(True), experience=dict(status='unreadable'), theory=self.fact(True)))
        self.assertIsNone(out['calculations']['score'])


class RatioTests(unittest.TestCase):
    def rule(self, **changes):
        d = load('economy_ratio')
        d['calculations'][0].update(changes)
        return d

    def run_ratio(self, numerator=100, denominator=200, **changes):
        return execute(self.rule(**changes), dict(lowest_cost=fact(numerator), drug_cost=fact(denominator)))

    def test_economy_hand_calculated_fixture(self):
        for a, b, score, conclusion in [(100,200,1.5,'low'), (100,100,3,'high'), (200,100,3,'high'), (0,100,0,'low')]:
            with self.subTest(a=a,b=b):
                r=self.run_ratio(a,b)
                self.assertEqual(r['calculations']['economy_score'],score)
                self.assertEqual(r['conclusion']['id'],conclusion)
        self.assertTrue(validate(self.rule())['valid'])

    def test_runtime_zero_and_unknown_or_nonnumeric_operands_are_manual(self):
        for a,b,reason in [(100,0,'分母为 0'),('bad',200,'最低治疗费用'),(100,True,'评价药品治疗费用')]:
            with self.subTest(a=a,b=b):
                r=self.run_ratio(a,b)
                self.assertIsNone(r['calculations']['economy_score'])
                self.assertEqual(r['conclusion']['id'],'manual')
                self.assertIn(reason,'；'.join(r['calculation_details']['economy_score']['reasons']))
        for key in ('lowest_cost','drug_cost'):
            for state in ('incomplete','absent','unreadable','conflict'):
                f=dict(lowest_cost=fact(100),drug_cost=fact(200));f[key]=fact(status=state)
                r=execute(self.rule(),f)
                self.assertIsNone(r['calculations']['economy_score'])
                self.assertEqual(r['conclusion']['id'],'manual')
                self.assertIn('资料不足','；'.join(r['calculation_details']['economy_score']['reasons']))

    def test_clamps_and_trace_save_operands_and_intermediate_results(self):
        r=self.run_ratio(200,100)
        t=next(t for t in r['trace'] if t['step']=='ratio')
        self.assertEqual([t[k] for k in ('numerator','denominator','scale','raw_result','clipped_result','result')],[200,100,3,6,3,3])
        self.assertEqual((t['min'],t['max']),(0,3))
        self.assertEqual(self.run_ratio(-100,100)['calculations']['economy_score'],0)
        self.assertEqual(self.run_ratio(100,200,min=2)['calculations']['economy_score'],2)

    def test_round_half_up_after_clamp_and_default_unrounded(self):
        self.assertEqual(self.run_ratio(1,8,scale=1)['calculations']['economy_score'],0.125)
        self.assertEqual(self.run_ratio(1,8,scale=1,round=2)['calculations']['economy_score'],0.13)
        self.assertEqual(self.run_ratio(1,2,scale=1,round=0)['calculations']['economy_score'],1)
        self.assertEqual(self.run_ratio(1,1,scale=3,max=1.25,round=1)['calculations']['economy_score'],1.3)
        self.assertEqual(self.run_ratio(1,8,scale=1,round=1000000)['calculations']['economy_score'],0.125)
        for digits in (-1,True,1.5):
            self.assertFalse(validate(self.rule(round=digits))['valid'])

    def test_decimal_precision_is_used_by_downstream_calculation_and_condition(self):
        d=self.rule(numerator=dict(literal=0.1),denominator=dict(literal=0.2),scale=0.6)
        d['calculations'].append(dict(id='remainder',label='余数',op='sum',unit='分',terms=[dict(ref='economy_score'),dict(literal=-0.3)]))
        with localcontext() as ctx:
            ctx.prec=3;ctx.rounding=ROUND_DOWN
            r=execute(d,{})
        self.assertEqual(r['calculations']['economy_score'],0.3)
        self.assertEqual(r['calculations']['remainder'],0)
        d=self.rule(numerator=dict(literal=1),denominator=dict(literal=3),scale=1)
        with localcontext() as ctx:
            ctx.prec=2;ctx.rounding=ROUND_DOWN
            one=execute(d,{})
        self.assertEqual(one,execute(d,{}))
        # Internal Decimal stays above the float-rounded JSON view for comparisons.
        d['conclusion']['rows'][0]['when']=cmp('economy_score','gt',0.3333333333333333)
        d['conclusion']['rows'][1]['when']=cmp('economy_score','lte',0.3333333333333333)
        self.assertEqual(execute(d,{})['conclusion']['id'],'high')

    def test_defaults_and_literals(self):
        d=self.rule(numerator=dict(literal=1),denominator=dict(literal=2));d['calculations'][0].pop('scale')
        self.assertEqual(execute(d,{})['calculations']['economy_score'],0.5)
        self.assertEqual(Decision.model_validate(d).calculations[0].scale,1)
        self.assertIsNone(Decision.model_validate(d).calculations[0].round)

    def test_validator_types_references_cycles_and_zero_literal(self):
        for key in ('numerator','denominator'):
            for literal in ('10',True,[1],dict(x=1)):
                self.assertIn('type',{e['code'] for e in validate(self.rule(**{key:dict(literal=literal)}))['errors']})
            self.assertIn('reference',{e['code'] for e in validate(self.rule(**{key:dict(ref='not_defined')}))['errors']})
            self.assertIn('cycle',{e['code'] for e in validate(self.rule(**{key:dict(ref='economy_score')}))['errors']})
        self.assertIn('zero_denominator',{e['code'] for e in validate(self.rule(denominator=dict(literal=0)))['errors']})
        for source in ('black_box','efficacy'):
            d=self.rule();node=next(n for n in load('a_drug_selection')['inputs'] if n['id']==source)
            node['id']='lowest_cost';d['inputs'][0]=node
            self.assertIn('type',{e['code'] for e in validate(d)['errors']})
        self.assertFalse(validate(self.rule(min=4,max=3))['valid'])

    def test_units_cancel_or_use_declared_result_unit_and_mismatch_rejected(self):
        self.assertTrue(validate(self.rule(unit='分'))['valid'])
        d=self.rule();d['calculations'][0].pop('unit')
        self.assertTrue(validate(d)['valid'])
        d['inputs'][0]['unit']='美元'
        self.assertIn('unit',{e['code'] for e in validate(d)['errors']})
        d['inputs'][0].pop('unit')
        self.assertIn('unit',{e['code'] for e in validate(d)['errors']})
        # Numeric constants use the reference's unit, as in numeric comparisons.
        self.assertTrue(validate(self.rule(denominator=dict(literal=100)))['valid'])

    def test_forward_reference_and_unknown_propagation(self):
        d=self.rule(numerator=dict(ref='base_cost'))
        d['calculations'].append(dict(id='base_cost',label='核对费用',op='sum',terms=[dict(ref='lowest_cost')],unit='元'))
        self.assertEqual(execute(d,dict(lowest_cost=fact(100),drug_cost=fact(200)))['calculations']['economy_score'],1.5)
        self.assertEqual(execute(d,dict(drug_cost=fact(200)))['conclusion']['id'],'manual')


class SelectReferenceTests(unittest.TestCase):
    def rules(self):
        return load('select_branch_score')

    def facts(self):
        return dict(category=fact('chem'), route=fact('iv'), process=fact(7), iv_score=fact(4),
                    non_iv_score=fact(2), evidence=fact('full'))

    def test_selects_calculation_number_and_choice_score_with_forward_dependencies(self):
        for category, route, total in [('chem','iv',11),('bio','other',9),('tcm','iv',10),('tcm','other',8)]:
            with self.subTest(category=category,route=route):
                f=self.facts();f.update(category=fact(category),route=fact(route))
                r=execute(self.rules(),f)
                self.assertEqual(r['calculations']['total'],total)
                selected=next(t for t in r['trace'] if t['step']=='selected' and t['id']=='category_score')
                self.assertEqual(selected['selected_ref'],'evidence.value' if category=='tcm' else 'process_score')
                self.assertEqual(selected['result'],6 if category=='tcm' else 7)
                self.assertEqual(selected['row_id'],'tcm_row' if category=='tcm' else 'chem_row')

    def test_unselected_unknown_branch_does_not_poison_selected_score(self):
        f=self.facts();f.update(non_iv_score=fact(status='incomplete'),evidence=fact(status='unreadable'))
        r=execute(self.rules(),f)
        self.assertEqual(r['calculations']['total'],11)
        self.assertEqual(r['conclusion']['id'],'pass')

    def test_selected_branch_unknown_propagates_with_trace(self):
        for status in ['absent','incomplete','unreadable','conflict']:
            with self.subTest(status=status):
                f=self.facts();f['iv_score']=fact(status=status)
                r=execute(self.rules(),f)
                self.assertIsNone(r['calculations']['total'])
                self.assertEqual(r['conclusion']['id'],'manual')
                t=next(t for t in r['trace'] if t['step']=='selected' and t['id']=='route_score')
                self.assertEqual(t['selected_ref'],'iv_score');self.assertIsNone(t['result']);self.assertTrue(t['reasons'])
        f=self.facts();f.update(category=fact('tcm'),evidence=fact(status='conflict'))
        r=execute(self.rules(),f)
        self.assertIsNone(r['calculations']['category_score']);self.assertIsNone(r['calculations']['total'])

    def test_unknown_selector_never_chooses_a_branch(self):
        for mode in ['disjoint','first_match']:
            d=self.rules();d['calculations'][2]['mode']=mode
            f=self.facts();f['route']=fact(status='incomplete')
            r=execute(d,f)
            self.assertIsNone(r['calculations']['route_score'])
            self.assertFalse(any(t['step']=='selected' and t.get('id')=='route_score' for t in r['trace']))

    def test_mixed_literal_and_reference_rows(self):
        d=self.rules();d['calculations'][2]['rows'][1]['value']=0
        f=self.facts();f['route']=fact('other')
        self.assertEqual(execute(d,f)['calculations']['total'],7)

    def test_references_reject_missing_non_numeric_choice_identity_and_events(self):
        for ref,code in [('missing','reference'),('category','type'),('category.value','reference'),('route','type')]:
            with self.subTest(ref=ref):
                d=self.rules();d['calculations'][2]['rows'][0]['value']={'ref':ref}
                self.assertIn(code,{e['code'] for e in validate(d)['errors']})
        d=self.rules();d['inputs'].append(dict(id='flag',label='是否',instruction='测试',type='boolean'))
        d['calculations'][2]['rows'][0]['value']={'ref':'flag'}
        self.assertIn('type',{e['code'] for e in validate(d)['errors']})
        d['inputs'].append(dict(id='events',label='事件',instruction='测试',type='events',items=[dict(id='flag',label='是否',instruction='测试',type='boolean')]))
        d['calculations'][2]['rows'][0]['value']={'ref':'events'}
        self.assertIn('type',{e['code'] for e in validate(d)['errors']})

    def test_reference_cycles_self_and_indirect_are_blocked(self):
        for ref in ['route_score','total']:
            d=self.rules();d['calculations'][2]['rows'][0]['value']={'ref':ref}
            self.assertIn('cycle',{e['code'] for e in validate(d)['errors']})

    def test_direct_branch_and_selector_in_same_sum_is_blocked(self):
        for ref in ['iv_score','non_iv_score','evidence.value','process_score']:
            d=self.rules();d['calculations'][0]['terms'].append({'ref':ref})
            report=validate(d)
            self.assertFalse(report['valid'])
            issue=next(e for e in report['errors'] if e['code']=='duplicate_score')
            self.assertEqual(issue['id'],'total');self.assertIn('可能重复计分',issue['message'])
        d['calculations'][0]['terms'][-1]['weight']=0
        self.assertNotIn('duplicate_score',{e['code'] for e in validate(d)['errors']})

    def test_reference_output_domains_work_for_finite_and_unbounded_scores(self):
        d=self.rules();d['calculations'][2]['rows'][0]['value']={'ref':'evidence.value'}
        self.assertTrue(validate(d)['valid'],validate(d))
        for n in d['inputs']:
            n.pop('domain',None)
        self.assertTrue(validate(d)['valid'],validate(d))
        self.assertEqual(execute(d,self.facts())['calculations']['total'],13)

    def test_saved_schema_does_not_accept_string_values_or_booleans(self):
        for v in ['iv_score','3',True,{'ref':'iv_score','extra':1}]:
            d=self.rules();d['calculations'][2]['rows'][0]['value']=v
            self.assertFalse(validate(d)['valid'])
