from copy import deepcopy
from datetime import date
import unittest

from app.services import fixed_calculation as calc
from app.services.packet_fact_preparation import FactPreparation
from app.services.per_check_packet_contract import digest
from app.services.packet_v2_contract import digest_text, validate
from tests.support.packet_v2 import version as packet_version


RULE = '按已确认的字段和日期计算'


def slot(name, kind='text', **kwargs):
    return dict(source_field=name, type=kind, **kwargs)


def condition(field, op, value):
    return dict(field=field, op=op, value=value)


def source_slot(sid, **fields):
    return dict(id=sid, source_scope_ref=sid, fields=fields)


def plan(*steps, sources=None, projections=None):
    sources = sources if sources is not None else [source_slot('rows',
        kind=slot('kind'), category=slot('category'), name=slot('name'), route=slot('route'),
        code=slot('code'), start=slot('start', 'date', role='start', calendar_day=True),
        end=slot('end', 'date', role='end', calendar_day=True),
        execution=slot('execution', 'date', role='execution'),
        backup=slot('backup', 'date', role='fallback'), quantity=slot('quantity', 'decimal'),
        unit=slot('unit', 'unit'), frequency=slot('frequency', 'coefficient'))]
    projections = projections if projections is not None else {
        'select': 'rows', 'expand_interval': 'days', 'group_segments': 'segments', 'sum_compare': 'summary'}
    return dict(schema_version=calc.VERSION, confirmed=True, sources=sources,
                author_rules={'rule': dict(quote=RULE, source_locator=dict(path='logic_notes',
                    start=0, end=len(RULE), text_hash=digest_text(RULE)))},
                steps=list(steps), deliveries=[dict(step_id=spec['id'], projection=projections[spec['op']],
                check_ids=['time'] if spec['op'] != 'sum_compare' else ['amount'],
                object_source=spec['op'] == 'group_segments') for spec in steps])


def step(name, op, inputs, **params):
    return dict(id=name, op=op, input_refs=inputs, params=params, author_rule_refs=['rule'])


def select(*rules, source='rows', name='selected', unmatched='exclude', **params):
    return step(name, 'select', [source], rules=list(rules), unmatched=unmatched, **params)


def rule(name, *terms, decision='include', **values):
    return dict(id=name, all_of=list(terms), decision=decision, values=values)


def expand(source='rows', **params):
    inputs = [source, *params.pop('additional_inputs', [])]
    return step('expanded', 'expand_interval', inputs,
                **dict(dict(start='start', end='end', start_offset_days=0, include_end=True), **params))


def segment(**params):
    return step('segments', 'group_segments', ['expanded'],
                **dict(dict(group_by=['category'], same_day='count_each'), **params))


def summary(*items, groups=None, compare=None):
    return step('summed', 'sum_compare', list(dict.fromkeys(item['input_ref'] for item in items)),
                group_by=groups or [], items=list(items), compare=compare or [])


def row(rid, **fields):
    rid = str(rid)
    return dict(row_id=rid, fields={name: dict(value=value,
        locations=[dict(unit_id=f'unit-{rid}', field=name, start=0, end=len(str(value)))])
        for name, value in fields.items()})


def source(*rows, complete=True, **identity):
    return dict(version='synthetic-v1', scope='authorized-scope', complete=complete, rows=list(rows)) | identity


def run(rows, *steps):
    return calc.execute(plan(*steps), {'rows': source(*rows)})


def item(name, input_ref='rows', op='sum', **params):
    bindings = dict(value_field='quantity', unit_field='unit', unit='项') if op != 'count_dates' else {}
    return dict(id=name, input_ref=input_ref, op=op, **(bindings | params))


class FixedCalculationTests(unittest.TestCase):
    def test_legacy_serialization_and_admission(self):
        self.assertNotIn('calculation_plan', FactPreparation(schema_version='fact_preparation/v1').model_dump())
        content = packet_version()
        contract = content['output_schema']['result_contract']
        baseline = validate(content, contract)
        self.assertNotIn('calculation_plan', baseline['fact_preparation'])
        self.assertEqual(digest(baseline), digest(validate(deepcopy(content), deepcopy(contract))))
        for value in (None, {}, plan(expand()), {'unexpected': True}):
            changed = deepcopy(content)
            changed['skill_config']['material_plan']['fact_preparation']['calculation_plan'] = value
            with self.assertRaisesRegex(ValueError, 'packet_fixed_calculation_object_unit_mismatch'):
                validate(changed, contract)

    def test_literal_rules_are_typed_and_field_specific(self):
        selection = select(
            rule('by_route', condition('name', 'contains', '试剂'), condition('route', 'eq', 'A'), form='口服'),
            rule('by_code', condition('code', 'in', [1, 2]), form='静脉'),
            unmatched='pending', equivalences={'name': {'試劑': '试剂'}},
            variant_hints={'name': {'試液': '试剂'}})
        rows = [row(1, name='试剂新规格', route='A', code=True),
                row(2, name='試劑', route='A', code=2),
                row(3, name='試液', route='A', code=False),
                row(4, name='字符串', route='试剂', code=True),
                row(5, name='试剂别名', code=False)]
        result = run(rows, selection)
        selected = result.outputs['selected']
        self.assertEqual([entry['status'] for entry in selected], ['include', 'pending', 'pending', 'pending', 'pending'])
        self.assertEqual(selected[0]['values']['form'], '口服')
        self.assertEqual([issue['code'] for issue in result.issues],
                         ['conflicting_selection_rules', 'unconfirmed_equivalence', 'unconfirmed_scope',
                          'selection_field_missing'])
        self.assertEqual(result.receipt['steps']['selected']['decisions'][0]['matched_rules'], ['by_route'])
        self.assertIn('试剂新规格', {ref['literal'] for ref in selected[0]['evidence']})
        self.assertEqual(result, run(reversed(rows), selection))

    def test_closed_exclusion_and_duplicate_identity(self):
        rules = select(rule('known', condition('name', 'eq', 'A')))
        one, two = row(1, name='A'), row(2, name='B')
        result = run([one, two, one], rules)
        self.assertEqual([entry['row_id'] for entry in result.outputs['selected']], ['1'])
        self.assertEqual(result.receipt['steps']['selected']['decisions'][1]['decision'], 'exclude')
        with self.assertRaisesRegex(ValueError, 'source_identity_conflict'):
            run([one, row(1, name='B')], rules)

    def test_date_whitelist_and_boundaries(self):
        eligible = calc.FieldSlot(source_field='d', type='date', role='execution', calendar_day=True)
        ordinary = calc.FieldSlot(source_field='d', type='date', role='execution')
        for literal, expected in {
            '2024-02-29': date(2024, 2, 29),
            '2024.02.29': date(2024, 2, 29),
            '2024/02/29': date(2024, 2, 29),
            '2024-02-29 23:59:59': date(2024, 2, 29),
            '2024-03-01T00:00': date(2024, 3, 1),
            '2025-02-29': None, '2024-04-31': None, '2024-1-01': None,
            '2024/02-29': None, '２０２４-02-29': None, '2024-02-29T24:00': None,
            '2024-02-29 23:60': None, '2024-02-29 23:59:60': None,
            '2024-02-29T00:00Z': None, '2024-02-29 00:00+08:00': None, '2024-02-29 00:00 extra': None,
        }.items():
            with self.subTest(literal=literal):
                self.assertEqual(calc._calendar(literal, eligible), expected)
        self.assertIsNone(calc._calendar('2024-02-29 23:59', ordinary))
        result = run([row(1, start='2024-02-29', end='2024-02-28')], expand())
        self.assertEqual(result.outputs['expanded'][0]['dates'], None)
        self.assertEqual(result.issues[0]['code'], 'reversed_interval')

    def test_date_capacity_and_cancel(self):
        result = run([row(1, start='2000-01-01', end='2024-02-29'), row(2, start='2024-01-01', end='2024-01-01')],
                     expand())
        self.assertEqual([entry['dates'] for entry in result.outputs['expanded']], [None, ['2024-01-01']])
        self.assertEqual(result.issues[0]['code'], 'calendar_capacity_exceeded')

        def call():
            raise InterruptedError('cancelled')
        with self.assertRaises(InterruptedError):
            calc.execute(plan(expand()), {'rows': source()}, checkpoint=call)

    def test_cross_source_fallback_is_local_and_verifiable(self):
        steps = [
            expand(additional_inputs=['case'], missing_end=dict(field='departure', source_ref='case',
                when=condition('kind', 'eq', 'long'))),
            segment(),
        ]
        spec = plan(*steps)
        spec['sources'].append(source_slot('case', departure=slot('departure', 'date', role='fallback')))
        rows = source(row(1, category='A', start='2024-02-28', kind='long'),
            row(2, category='B', start='2024-02-28', end='2024-02-28', kind='short'),
            row(3, category='C', start='2024-02-28', end='2024-02-30', kind='long'), material_id='A')
        result = calc.execute(spec, {'rows': rows, 'case': source(row('a', departure='2024-03-01'), material_id='A')})
        first, second, third = result.outputs['expanded']
        self.assertEqual(first['dates'], ['2024-02-28', '2024-02-29', '2024-03-01'])
        self.assertEqual(first['row_ids'], ['1', 'a'])
        self.assertIn('departure', {ref['field'] for ref in first['evidence']})
        self.assertEqual(second['dates'], ['2024-02-28'])
        self.assertIsNone(third['dates'])
        self.assertEqual(third['row_ids'], ['3'])
        missing = calc.execute(spec, {'rows': rows, 'case': source(
            row('a', departure='2024-03-01'), row('b', departure='2024-03-02'), material_id='A')})
        self.assertEqual([entry['dates'] for entry in missing.outputs['expanded']], [None, ['2024-02-28'], None])
        self.assertIn('fallback_source_not_unique', {issue['code'] for issue in missing.issues})

    def test_daily_values_members_and_gap_are_distinct(self):
        dates = [row(1, category='A', start='2024-02-28', end='2024-02-29', quantity='0.1', unit='项', frequency='bid'),
                 row(2, category='A', start='2024-02-29', end='2024-02-29', quantity='0.3', unit='项', frequency='once'),
                 row(3, category='A', start='2024-03-02', end='2024-03-02', quantity='5', frequency='once')]
        total = summary(item('daily', 'segments', 'sum_daily', coefficient_field='frequency',
                             coefficients={'bid': '2', 'once': '1'}),
                        item('days', 'segments', 'count_dates'), groups=['category'])
        result = run(dates, expand(), segment(same_day='one_per_date'), total)
        first, second = result.outputs['segments']
        self.assertEqual(first['daily_members'], {'2024-02-28': ['1'], '2024-02-29': ['1', '2']})
        self.assertEqual(first['discontinuities'], [
            dict(reason='segment_break', start='2024-03-01', end='2024-03-01', days=1)])
        self.assertEqual(second['member_ids'], ['3'])
        a, b = result.outputs['summed']
        self.assertEqual(a['items']['daily']['by_day'], {'2024-02-28': '0.2', '2024-02-29': '0.5'})
        self.assertEqual(a['items']['daily']['value'], '0.7')
        self.assertEqual(a['items']['days']['value'], '2')
        self.assertNotIn('value', b['items']['daily'])
        self.assertEqual(b['items']['days']['value'], '1')
        self.assertEqual({check for issue in result.issues for check in issue['check_ids']}, {'amount'})

    def test_exact_sum_comparison_and_empty_scope(self):
        entered = select(rule('entered', condition('kind', 'eq', 'entered')), name='entered')
        expected = select(rule('expected', condition('kind', 'eq', 'expected')), name='expected')
        compare = summary(item('left', 'entered'), item('right', 'expected'),
                          compare=[dict(id='delta', left='left', right='right')])
        spec = plan(entered, expected, compare)
        result = calc.execute(spec, {'rows': source(
            row(1, kind='entered', quantity='1234567890.00000000000000000000000000000001', unit='项'),
            row(2, kind='expected', quantity='1234567890', unit='项'))})
        delta = result.outputs['summed'][0]['comparisons']['delta']
        self.assertEqual(delta['difference'], '0.00000000000000000000000000000001')
        self.assertEqual(delta['row_ids'], ['1', '2'])
        self.assertEqual(delta['relation'], 'gt')
        empty = plan(summary(item('quantity', count_zero=True)))
        yes = calc.execute(empty, {'rows': source()}).outputs['summed'][0]['items']['quantity']
        no = calc.execute(empty, {'rows': source(complete=False)}).outputs['summed'][0]['items']['quantity']
        self.assertEqual(yes['value'], '0')
        self.assertNotIn('value', no)

    def test_rejects_illegal_graph_and_arbitrary_expressions(self):
        for spec in (plan(expand('next_step'), segment()), plan(summary(item('days', 'rows', 'count_dates'))),
            plan(select(rule('regex', condition('name', 'regex', '^A')))),
            plan(summary(item('total', unit_price_field='price'))), plan(summary(item('total', value_pattern='.*'))),
            plan(summary(item('a', unit='元'), item('b', unit='天'),
                         compare=[dict(id='delta', left='a', right='b')]))):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                calc.CalculationPlan.model_validate(spec)

    def test_comparisons_require_a_shared_summary_grain(self):
        delta = [dict(id='delta', left='left', right='right')]
        mixed = summary(item('left', 'expanded', 'count_dates', count_zero=True),
                        item('right', 'segments', 'count_dates', count_zero=True),
                        groups=['category'], compare=delta)
        other_segments = dict(segment(allowed_gap_days=1), id='other_segments')
        different_segments = summary(item('left', 'segments', 'count_dates', count_zero=True),
                                     item('right', 'other_segments', 'count_dates', count_zero=True),
                                     groups=['category'], compare=delta)
        for steps in [(segment(), mixed), (segment(), other_segments, different_segments)]:
            spec = plan(expand(), *steps)
            if len(steps) == 3:
                spec['deliveries'][2]['object_source'] = False
            with self.subTest(summary=steps[-1]), self.assertRaisesRegex(ValueError, 'comparison_grain_invalid'):
                calc.execute(spec, {'rows': source(row(1, category='A', start='2026-01-01', end='2026-01-01'))})

        single = summary(item('left', 'segments', 'count_dates'), item('right', 'segments', 'count_dates'),
                         item('all_dates', 'expanded', 'count_dates'), groups=['category'], compare=delta)
        result = run([row(1, category='A', start='2026-01-01', end='2026-01-01')], expand(), segment(), single)
        entry, group_total = result.outputs['summed']
        self.assertEqual(entry['segment_output_id'], result.outputs['segments'][0]['output_id'])
        self.assertEqual(set(entry['items']), {'left', 'right'})
        self.assertEqual(entry['comparisons']['delta']['difference'], '0')
        self.assertEqual(set(group_total['items']), {'all_dates'})
        self.assertEqual(group_total['comparisons'], {})
        self.assertEqual(result.issues, [])

    def test_present_but_unlocated_end_cannot_use_fallback(self):
        rows = [row(rid, start='2026-01-01', backup='2026-01-04', **end) for rid, end in
                [('unverified', {'end': '2026-01-02'}), ('missing', {}), ('verified', {'end': '2026-01-02'})]]
        rows[0]['fields']['end']['locations'] = []
        result = run(rows, expand(missing_end=dict(field='backup')))
        missing, unverified, verified = result.outputs['expanded']
        self.assertEqual(missing['dates'], ['2026-01-01', '2026-01-02', '2026-01-03', '2026-01-04'])
        self.assertIsNone(unverified['dates'])
        self.assertEqual(unverified['gaps'], [dict(code='end_date_invalid', row_ids=['unverified'], field='end')])
        self.assertEqual({ref['field'] for ref in unverified['evidence']}, {'start'})
        self.assertEqual(verified['dates'], ['2026-01-01', '2026-01-02'])

    def test_cross_source_fallback_requires_the_same_material_version(self):
        expansion = expand(additional_inputs=['case'], missing_end=dict(field='departure', source_ref='case'))
        spec = plan(expansion)
        spec['sources'].append(source_slot('case', departure=slot('departure', 'date', role='fallback')))
        without_identity = calc.execute(spec, {'rows': source(row(1, start='2026-01-01')),
            'case': source(row('backup', departure='2026-01-04'), version='other-version')})
        self.assertIsNone(without_identity.outputs['expanded'][0]['dates'])
        rows = source(row(1, start='2026-01-01'), row(2, start='2026-01-01', end='2026-01-02'),
                      material_id='A', version='v1', scope='orders')
        case = source(row('backup', departure='2026-01-04'), material_id='A', version='v1', scope='case')
        allowed = calc.execute(spec, {'rows': rows, 'case': case})
        self.assertEqual(allowed.outputs['expanded'][0]['dates'][-1], '2026-01-04')
        for identity in [dict(material_id='B', version='v2'), dict(material_id='B', version='v1'),
                         dict(material_id='A', version='v2'), dict(material_id=None, version='v1')]:
            with self.subTest(identity=identity):
                result = calc.execute(spec, {'rows': rows, 'case': case | identity})
                missing, explicit = result.outputs['expanded']
                self.assertIsNone(missing['dates'])
                self.assertNotIn('backup', missing['row_ids'])
                self.assertEqual(explicit['dates'], ['2026-01-01', '2026-01-02'])
                self.assertIn('fallback_source_identity_mismatch', {issue['code'] for issue in result.issues})

    def test_date_count_keeps_its_unit_and_cannot_compare_with_amounts(self):
        delta = [dict(id='delta', left='days', right='amount')]
        for params, code in [
                (summary(item('days', 'expanded', 'count_dates', unit='元'), item('amount', unit='元'),
                         compare=delta), 'aggregate_invalid'),
                (summary(item('days', 'expanded', 'count_dates', unit='天'), item('amount', unit='天'),
                         compare=delta), 'comparison_unit_invalid')]:
            with self.subTest(summary=params), self.assertRaisesRegex(ValueError, code):
                calc.CalculationPlan.model_validate(plan(expand(), params))
        supported = summary(item('days', 'expanded', 'count_dates'), item('shown', 'expanded', 'count_dates', unit='天'),
                            compare=[dict(id='delta', left='days', right='shown')])
        result = run([row(1, start='2026-01-01', end='2026-01-01')], expand(), supported)
        entry, = result.outputs['summed']
        self.assertEqual([(value['value'], value['unit']) for value in entry['items'].values()], [('1', '天'), ('1', '天')])
        self.assertEqual(entry['comparisons']['delta']['difference'], '0')

    def test_count_zero_checks_actual_dates_and_unknown_groups_deliver_a_gap(self):
        empty = row(1, category='A', start='2026-01-01', end='2026-01-01')
        for ref, steps in [('expanded', ()), ('segments', (segment(),))]:
            for allow in (False, True):
                with self.subTest(ref=ref, count_zero=allow):
                    count = summary(item('days', ref, 'count_dates', count_zero=allow), groups=['category'])
                    result = run([empty], expand(start_offset_days=1), *steps, count)
                    entry, = result.outputs['summed']
                    days = entry['items']['days']
                    self.assertEqual(days.get('value'), '0' if allow else None)
                    self.assertEqual([issue['code'] for issue in result.issues],
                                     [] if allow else ['aggregate_scope_incomplete'])
        count = summary(item('days', 'segments', 'count_dates', count_zero=True), groups=['category'])
        spec = plan(expand(), segment(), count)
        self.assertEqual(calc.execute(spec, {'rows': source()}).outputs['summed'], [])
        result = calc.execute(spec, {'rows': source(complete=False)})
        entry, = result.outputs['summed']
        self.assertEqual(entry['group'], {})
        self.assertNotIn('value', entry['items']['days'])
        self.assertEqual(result.issues, [dict(code='aggregate_scope_incomplete', item_id='days', row_ids=[],
                                              step_id='summed', check_ids=['amount'])])

    def test_daily_sum_checks_actual_dates_and_unknown_groups_deliver_a_gap(self):
        day = '2026-01-01'
        fields = dict(category='A', start=day, end=day, quantity='3', unit='项')
        initial = row(1, **fields, frequency='1')
        zero = row(1, **fields, frequency='0')
        for ref, steps in [('expanded', ()), ('segments', (segment(),))]:
            for allow in (False, True):
                total = summary(item('daily', ref, 'sum_daily', coefficient_field='frequency', count_zero=allow),
                                groups=['category'])
                spec = plan(expand(start_offset_days=1), *steps, total)
                with self.subTest(ref=ref, count_zero=allow, scope='empty_dates'):
                    result = calc.execute(spec, {'rows': source(initial)})
                    entry, = result.outputs['summed']
                    self.assertEqual(entry['group'], {'category': 'A'})
                    daily = entry['items']['daily']
                    if allow:
                        self.assertEqual((daily['value'], daily['by_day']), ('0', {}))
                        self.assertEqual(result.issues, [])
                    else:
                        self.assertNotIn('value', daily)
                        self.assertEqual(result.issues, [dict(code='aggregate_scope_incomplete', item_id='daily',
                            row_ids=['1'], step_id='summed', check_ids=['amount'])])
                with self.subTest(ref=ref, count_zero=allow, scope='unknown'):
                    result = calc.execute(spec, {'rows': source(complete=False)})
                    entry, = result.outputs['summed']
                    self.assertEqual(entry['group'], {})
                    self.assertNotIn('value', entry['items']['daily'])
                    self.assertEqual(result.issues, [dict(code='aggregate_scope_incomplete', item_id='daily',
                        row_ids=[], step_id='summed', check_ids=['amount'])])
                with self.subTest(ref=ref, count_zero=allow, scope='dated_zero'):
                    result = run([zero], expand(), *steps, total)
                    entry, = result.outputs['summed']
                    daily = entry['items']['daily']
                    self.assertEqual((daily['value'], daily['by_day']), ('0', {day: '0'}))
                    self.assertEqual(result.issues, [])

    def test_group_witnesses_reach_aggregates_and_comparisons(self):
        initial = row(1, category='A', start='2026-01-01', end='2026-01-01', quantity='3', unit='项')
        total = summary(item('total'), groups=['category'])
        entry, = run([initial], total).outputs['summed']
        self.assertEqual({ref['field'] for ref in entry['items']['total']['evidence']}, {'category', 'quantity', 'unit'})
        for ref, steps in [('expanded', ()), ('segments', (segment(),))]:
            with self.subTest(ref=ref):
                days = summary(item('left', ref, 'count_dates'), item('right', ref, 'count_dates'), groups=['category'],
                               compare=[dict(id='delta', left='left', right='right')])
                result = run([initial], expand(), *steps, days)
                entry, = result.outputs['summed']
                for value in [entry['items']['left'], entry['comparisons']['delta']]:
                    self.assertEqual({ref['field'] for ref in value['evidence']}, {'category', 'start', 'end'})
                    original, = [ref['location'] for ref in value['evidence'] if ref['field'] == 'category']
                    self.assertEqual(original, initial['fields']['category']['locations'][0])

    def test_multi_check_summary_requires_unambiguous_delivery(self):
        dose = item('dose', 'segments', 'sum_daily', coefficient_field='frequency')
        days = item('days', 'segments', 'count_dates')
        spec = plan(expand(), segment(), summary(dose, days, groups=['category']))
        spec['deliveries'][-1]['check_ids'] = ['dose_check', 'time_check']
        rows = source(row(1, category='A', start='2026-01-01', end='2026-01-01', quantity='3', frequency='1'))
        with self.assertRaisesRegex(ValueError, 'delivery_binding_invalid'):
            calc.execute(spec, {'rows': rows})

        dosing = summary(dose, groups=['category'])
        calendar = dict(summary(days, groups=['category']), id='calendar')
        spec = plan(expand(), segment(), dosing, calendar)
        spec['deliveries'][-2]['check_ids'] = ['dose_check']
        spec['deliveries'][-1]['check_ids'] = ['time_check']
        result = calc.execute(spec, {'rows': rows})
        self.assertEqual(result.outputs['calendar'][0]['items']['days']['value'], '1')
        self.assertEqual(result.issues, [dict(code='unit_missing_or_mismatched', row_ids=['1'], item_id='dose',
                                              field='unit', step_id='summed', check_ids=['dose_check'])])

    def test_variant_candidate_keeps_confirmed_equivalence_on_other_fields(self):
        selection = select(rule('both', condition('name', 'eq', 'N'), condition('route', 'eq', 'A')),
                           equivalences={'name': {'Ｎ': 'N'}}, variant_hints={'route': {'Ａ': 'A'}})
        result = run([row(1, name='Ｎ', route='Ａ'), row(2, name='Ｎ', route='A'),
                      row(3, name='Ｘ', route='Ａ')], selection)
        self.assertEqual([entry['decision'] for entry in result.receipt['steps']['selected']['decisions']],
                         ['pending', 'include', 'exclude'])
        self.assertEqual([issue['code'] for issue in result.issues], ['unconfirmed_equivalence'])
        candidate = result.outputs['selected'][0]
        self.assertEqual({ref['literal'] for ref in candidate['evidence']}, {'Ｎ', 'Ａ'})


if __name__ == '__main__':
    unittest.main()
