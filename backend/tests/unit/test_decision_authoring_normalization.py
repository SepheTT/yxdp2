"""Real qwen3.8 output regression; no model or production configuration reads."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from itertools import product
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from pydantic import ValidationError

from app.schemas.decision import Decision, Missing
from app.schemas.decision_authoring import OutlineOutput, PartOutput, ChangeOutput
from app.schemas.decision_authoring_normalization import normalize_output, format_error


FIXTURE = Path(__file__).resolve().parents[1] / 'fixtures/decision_authoring/qwen38_outline_excerpt.json'


def sample():
    return json.loads(FIXTURE.read_text())


def strict_error(value):
    with patch('app.schemas.decision_authoring.normalize_output', side_effect=lambda v: v):
        try:
            OutlineOutput.model_validate(value)
        except ValidationError as exc:
            return exc
    raise AssertionError('expected invalid raw sample')


class OutputNormalizationTests(unittest.TestCase):
    def test_condition_option_values_normalize_only_when_unique_including_globals(self):
        from app.schemas.decision_choice import canonical_choices
        node=dict(id='purpose',label='评价用途',type='choice',options=[dict(id='in',label='引进',value='intro'),dict(id='out',label='调出',value='remove')])
        condition=dict(op='eq',left=dict(ref='purpose'),right=dict(literal='intro'))
        for raw,extras in [(dict(inputs=[node],checks=[dict(when=condition)]),[]),
                           (dict(node=dict(when=condition)),[node])]:
            result=canonical_choices(raw,extras)
            parsed=result.get('node') or result['checks'][0]
            self.assertEqual(parsed['when']['right']['literal'],'in')
        raw=dict(inputs=[node],checks=[dict(when=dict(op='in',left=dict(ref='purpose'),right=dict(literal=['intro','out'])))])
        self.assertEqual(canonical_choices(raw)['checks'][0]['when']['right']['literal'],['in','out'])
        node['options'][1]['value']='intro'
        self.assertEqual(canonical_choices(dict(inputs=[node],checks=[dict(when=condition)]))['checks'][0]['when']['right']['literal'],'intro')

    def test_compact_schema_and_expansion_across_all_three_entrypoints(self):
        from jsonschema import Draft202012Validator
        from app.services.decision_rules import validate, execute
        part = dict(item_names=['剂量'], inputs=[dict(id='p_dose', label='剂量', instruction='核对剂量',
            type='choice', options=[dict(label='固定', value=1), dict(label='调整', value=0.5)], basis='固定1，调整0.5')],
            calculations=[dict(id='p_score', label='得分', op='select', mode='disjoint', basis='固定1，调整0.5', rows=[
                dict(id='p_fixed', label='固定', when=['p_dose', 'eq', 1], value=1, basis='固定1'),
                dict(id='p_adjust', label='调整', when={'all': [['p_dose', 'eq', 0.5]]}, value=0.5, basis='调整0.5')])],
            subtotal=dict(id='p_subtotal', label='小计', op='sum', terms=['p_score', 0], basis='剂量'))
        outline = dict(title='标准', sections=[dict(prefix='p_', name='剂量', items=[dict(
            name='剂量', start_line=1, end_line=1, quote='剂量')])],
            total=dict(id='global_total', label='总分', op='sum', terms=['p_subtotal'], basis='剂量'),
            conclusion=dict(label='结论', mode='disjoint', options=[dict(label='通过', value='pass'), dict(label='未通过', value='fail')], rows=[
                dict(id='global_yes', label='通过', when=['global_total', 'gte', 1], result='pass', basis='固定1'),
                dict(id='global_no', label='未通过', when=['global_total', 'lt', 1], result='fail', basis='调整0.5')]))
        change = dict(node=deepcopy(part['inputs'][0]))
        for model, value in [(OutlineOutput, outline), (PartOutput, part), (ChangeOutput, change)]:
            with self.subTest(model=model.__name__):
                original = deepcopy(value)
                schema = model.model_json_schema()
                Draft202012Validator.check_schema(schema)
                Draft202012Validator(schema).validate(value)
                result = model.model_validate(value)
                self.assertEqual(value, original)
                self.assertEqual(model.model_validate(result.model_dump(mode='json', by_alias=True, exclude_none=True)), result)
        o = OutlineOutput.model_validate(outline).model_dump(mode='json', by_alias=True, exclude_none=True)
        p = PartOutput.model_validate(part).model_dump(mode='json', by_alias=True, exclude_none=True)
        choice = p['inputs'][0]
        self.assertEqual([v['id'] for v in choice['options']], ['p_dose_option_1', 'p_dose_option_2'])
        self.assertTrue(all('basis' not in v for v in choice['options']))
        self.assertEqual((choice['source'], choice['evidence'], choice['missing']['action']), ('material', 'required', 'unknown'))
        self.assertEqual(p['subtotal']['terms'], [dict(ref='p_score', weight=1), dict(literal=0, weight=1)])
        self.assertEqual(o['conclusion']['rows'][0]['result'], 'global_conclusion_option_1')
        raw = dict(schema_version='decision/v1', title=o['title'], inputs=p['inputs'],
                   calculations=p['calculations'] + [p['subtotal'], o['total']], conclusion=o['conclusion'])
        self.assertTrue(validate(raw)['valid'])
        for value, score, conclusion in [(1, 1, 'global_conclusion_option_1'), (0.5, 0.5, 'global_conclusion_option_2')]:
            result = execute(raw, dict(p_dose=dict(status='value', value=value, sources=['test'])))
            self.assertEqual(result['calculations']['global_total'], score)
            self.assertEqual(result['conclusion']['id'], conclusion)
        # The persisted/API schema still refuses every compact-only spelling.
        raw['inputs'] = part['inputs']
        with self.assertRaises(ValidationError): Decision.model_validate(raw)

    def test_compact_expansion_does_not_touch_values_and_requires_explicit_business_content(self):
        arbitrary = ['x', 'eq', {'basis': 'literal', 'terms': ['not_a_ref']}]
        node = dict(id='p_fact', label='资料', instruction='核对', type='choice', basis='依据',
                    options=[dict(label='一档', value=arbitrary)])
        parsed = ChangeOutput.model_validate(dict(node=node)).node
        self.assertEqual(parsed.options[0].value, arbitrary)
        for mutate in (lambda n: n['options'][0].pop('value'), lambda n: n.update(unexpected=True),
                       lambda n: n.update(type='boolean'), lambda n: n.update(missing=dict(action='use_value', value=0))):
            value = deepcopy(node); mutate(value)
            with self.assertRaises((ValidationError, ValueError)):
                ChangeOutput.model_validate(dict(node=value))
        # Long parent ids still produce stable valid ids, even when their leading text matches.
        for parent in ['p_' + 'a' * 62, 'p_' + 'a' * 61 + 'b']:
            node['id'] = parent
            option = ChangeOutput.model_validate(dict(node=node)).node.options[0]
            self.assertLessEqual(len(option.id), 64)
            self.assertTrue(option.id.startswith('p_'))
        ambiguous = deepcopy(sample()['conclusion'])
        ambiguous['options'] = [dict(label='甲', value='same'), dict(label='乙', value='same')]
        with self.assertRaisesRegex(ValueError, '唯一'):
            ChangeOutput.model_validate(dict(node=ambiguous))

    def test_compact_event_filter_nested_conditions_and_explicit_defaults(self):
        from jsonschema import Draft202012Validator
        event = dict(id='p_events', label='事件', instruction='逐次核对', type='events', basis='事件原文', items=[
            dict(id='p_amount', label='数量', instruction='核对数量', type='number', basis='数量原文',
                 missing=dict(action='use_value', statuses=['absent'], value=0, basis='缺少数量按0'))])
        out = dict(item_names=['事件'], inputs=[event], calculations=[dict(id='p_count', label='计数', op='count',
            of='p_events', where={'not': {'any': [['p_events.p_amount', 'lt', 1]]}}, basis='事件原文')],
            subtotal=dict(id='p_subtotal', label='小计', op='sum', terms=[dict(ref='p_count', weight=-1)], basis='事件原文'))
        Draft202012Validator(PartOutput.model_json_schema()).validate(out)
        parsed = PartOutput.model_validate(out)
        self.assertEqual(parsed.inputs[0].items[0].missing.basis.quote, '缺少数量按0')
        self.assertEqual(parsed.calculations[0].where.not_.any[0].left.ref, 'p_events.p_amount')
        self.assertEqual(parsed.subtotal.terms[0].weight, -1)

    def test_change_accepts_current_instruction_and_preserves_saved_author_quotes(self):
        from app.services import decision_authoring_service as service
        for basis in ('本院改为2分', dict(author_text='本院原定1分')):
            old = dict(id='p_score', label='分数', instruction='核对', type='number',
                       basis=dict(author_text='本院原定1分'))
            new = dict(old, basis=basis)
            fake = MagicMock(); fake.call_structured_exact.return_value = (dict(node=new), {})
            with patch.object(service.assistant.sessions, '_assert_route_stable', return_value=SimpleNamespace()):
                out, error = service._call(MagicMock(), ChangeOutput, dict(target=old, standard_text='标准原文',
                    author_text='作者要求评分', author_change_request='本院改为2分'), user_id='test', task='change', llm_client=fake)
            self.assertIsNone(error)
            self.assertEqual(out['node']['basis']['author_text'], basis if isinstance(basis, str) else basis['author_text'])
            fake.call_structured_exact.assert_called_once()

    def test_real_excerpt_546_errors_fixed_with_option_identity_normalization(self):
        raw = sample(); original = deepcopy(raw)
        self.assertEqual(strict_error(raw).error_count(), 546)
        expected = deepcopy(raw)
        comparisons = 0
        for row in expected['conclusion']['rows']:
            for condition in row['when']['all']:
                condition['left'] = condition.pop('ref')
                comparisons += 1
        self.assertEqual(comparisons, 24)
        for node in expected['inputs']:
            node['missing'].pop('statuses')
        option_ids={o['value']:o['id'] for n in expected['inputs'] if n['id']=='global_purpose' for o in n['options']}
        for row in expected['conclusion']['rows']:
            for c in row['when']['all']:
                if c['left']['ref']=='global_purpose': c['right']['literal']=option_ids[c['right']['literal']]
        # A score has no measuring unit: "分" on score calculations is dropped.
        for node in [expected.get('total') or {}] + list(expected.get('calculations') or []):
            if node.get('op') in ('sum', 'select', 'ratio') and node.get('unit') == '分':
                node.pop('unit')
        self.assertEqual(normalize_output(raw), expected)
        self.assertEqual(raw, original)
        self.assertEqual(normalize_output(expected), expected)
        # Parse the independently written canonical form with tolerance disabled.
        with patch('app.schemas.decision_authoring.normalize_output', side_effect=lambda v: v):
            canonical = OutlineOutput.model_validate(expected)
        self.assertEqual(OutlineOutput.model_validate(raw), canonical)
        # The real 70-point gap and pending question are preserved, never inferred.
        self.assertEqual(normalize_output(raw)['questions'], original['questions'])

    def test_real_condition_truth_values_are_preserved(self):
        # Independent oracle for the actual alias spelling versus canonical left.
        def matches(c, facts, key):
            op = c['op']; left = facts[c[key]['ref']]; right = c['right']['literal']
            if op == 'eq': return left == right
            if op == 'gt': return left > right
            if op == 'gte': return left >= right
            if op == 'lt': return left < right
            self.fail('unexpected fixture operation')
        raw = sample(); fixed = normalize_output(raw)
        for purpose, score, alt in product(['new_introduction', 'drug_removal'], [59, 60, 69, 70, 71], [True, False]):
            facts = dict(global_purpose=purpose, global_total=score, global_has_alternative=alt)
            for before, after in zip(raw['conclusion']['rows'], fixed['conclusion']['rows']):
                self.assertEqual(all(matches(c, facts, 'ref') for c in before['when']['all']),
                                 all(matches(c, dict(facts,global_purpose=next(o['id'] for n in raw['inputs'] if n['id']=='global_purpose' for o in n['options'] if o['value']==purpose)), 'left') for c in after['when']['all']))

    def test_outline_part_and_change_share_the_same_pre_validation(self):
        raw = sample(); row = raw['conclusion']['rows'][0]
        part = dict(item_names=['示例'], inputs=raw['inputs'], subtotal=raw['total'],
                    checks=[dict(id='check', label='检查', when=row['when'])])
        changed=normalize_output(dict(inputs=raw['inputs'],checks=[dict(id='check',when=row['when'])]))['checks'][0]['when']
        self.assertEqual(PartOutput.model_validate(part).checks[0].when.model_dump(mode='json',by_alias=True), changed)
        self.assertEqual(ChangeOutput.model_validate(dict(node=raw['inputs'][0])).node.missing.action, 'unknown')
        self.assertEqual(OutlineOutput.model_validate(raw).conclusion.rows[0].when,
                         PartOutput.model_validate(part).checks[0].when)
        # Saved rules and API inputs still reject the raw shape.
        decision = dict(schema_version='decision/v1', title=raw['title'], inputs=raw['inputs'],
                        calculations=[raw['total']], conclusion=raw['conclusion'])
        with self.assertRaises(ValidationError): Decision.model_validate(decision)

    def test_all_comparison_ops_and_nested_conditions_including_event_filter(self):
        from pydantic import TypeAdapter
        from app.schemas.decision import Condition
        for op, literal in [('eq', 1), ('ne', 1), ('lt', 1), ('lte', 1), ('gt', 1), ('gte', 1), ('in', [1, 2])]:
            condition = {'any': [{'not': {'all': [dict(ref=dict(ref='x'), op=op, right=dict(literal=literal))]}}]}
            out = normalize_output(dict(calculations=[dict(op='count', where=condition)]))
            parsed = TypeAdapter(Condition).validate_python(out['calculations'][0]['where'])
            self.assertEqual(parsed.any[0].not_.all[0].op, op)

    def test_unknown_drops_only_statuses_and_value_and_use_value_stays_intact(self):
        node = sample()['inputs'][0]
        node['missing']['value'] = 0
        fixed = ChangeOutput.model_validate(dict(node=node)).node
        self.assertEqual(fixed.missing, Missing())
        default = dict(action='use_value', statuses=['absent'], value=0, basis=dict(quote='缺资料按0分'))
        node['missing'] = default
        self.assertEqual(normalize_output(dict(node=node))['node']['missing'], default)
        self.assertEqual(ChangeOutput.model_validate(dict(node=node)).node.missing.value, 0)
        node['missing'] = dict(action='use_value', value=0)
        with self.assertRaises(ValidationError): ChangeOutput.model_validate(dict(node=node))
        node['missing'] = dict(action='unknown', basis=dict(quote='有默认值依据'))
        with self.assertRaises(ValidationError): ChangeOutput.model_validate(dict(node=node))

    def test_ambiguous_and_incomplete_conditions_stay_invalid(self):
        for mode in ('conflicting_left', 'string_ref', 'no_right', 'extra_key', 'bad_op'):
            node = deepcopy(sample()['conclusion']['rows'][0]); c = node['when']['all'][0]
            if mode == 'conflicting_left': c['left'] = dict(ref='other')
            if mode == 'string_ref': c['ref'] = 'global_purpose'
            if mode == 'no_right': c.pop('right')
            if mode == 'extra_key': c['unexpected'] = True
            if mode == 'bad_op': c['op'] = ['eq']
            with self.subTest(mode=mode), self.assertRaises(ValidationError):
                ChangeOutput.model_validate(dict(node=node))

    def test_arbitrary_json_values_and_metadata_are_not_rewritten(self):
        raw = sample()
        arbitrary = dict(when=dict(ref=dict(ref='x'), op='eq', right=dict(literal=1)),
                         missing=dict(action='unknown', statuses=['absent'], value=3))
        raw['inputs'][0]['options'][0]['value'] = arbitrary
        raw['conclusion']['rows'][0]['when']['all'][0]['right']['literal'] = arbitrary
        fixed = normalize_output(raw)
        self.assertEqual(fixed['inputs'][0]['options'][0]['value'], arbitrary)
        self.assertEqual(fixed['conclusion']['rows'][0]['when']['all'][0]['right']['literal'], arbitrary)

    def test_feedback_is_deduplicated_bounded_chinese_and_unwraps_client_error(self):
        error = strict_error(sample())
        feedback = format_error(error)
        self.assertLessEqual(len(feedback.splitlines()), 6)
        self.assertEqual(len(feedback.splitlines()), len(set(feedback.splitlines())))
        self.assertLess(len(feedback), 1200)
        self.assertIn('conclusion.rows.*.when.all.*.left: 缺少必填字段', feedback)
        self.assertIn('inputs.*.choice.missing: 未知处理不能同时声明默认值', feedback)
        self.assertNotIn('input_value', feedback)
        wrapped = ValueError('structured_output_invalid'); wrapped.__cause__ = error
        self.assertEqual(format_error(wrapped), feedback)

    def test_actual_retry_context_receives_only_compact_feedback(self):
        from app.services import decision_authoring_service as service
        raw = sample(); raw['conclusion']['rows'][0].pop('result')
        fake = MagicMock(); fake.call_structured_exact.return_value = (raw, {})
        with patch.object(service.assistant.sessions, '_assert_route_stable', return_value=SimpleNamespace()):
            out, error = service._call(MagicMock(), OutlineOutput, dict(standard_text='原文'),
                                      user_id='test', task='outline', llm_client=fake)
        self.assertIsNone(out); self.assertIsInstance(error, ValidationError)
        self.assertEqual(fake.call_structured_exact.call_count, 3)
        feedback = fake.call_structured_exact.call_args.kwargs['context']['previous_format_error']
        self.assertIn('result: 缺少必填字段', feedback)
        self.assertLessEqual(len(feedback.splitlines()), 6)

    def test_real_transport_validation_accepts_raw_sample_and_reports_wrapped_errors(self):
        import httpx
        from app.llm.client import LLMClient
        from tests.unit.test_llm_client_visual_exact import _resolved
        client = LLMClient()
        raw = sample()
        def remote(value):
            response = httpx.Response(200, request=httpx.Request('POST', 'http://127.0.0.1/test'), json=dict(
                choices=[dict(finish_reason='tool_calls', message=dict(tool_calls=[dict(type='function',
                    function=dict(name='submit_decision_outline_v1', arguments=json.dumps(value, ensure_ascii=False)))]))]))
            with patch('app.llm.client.guarded_post', return_value=response), patch.object(client, '_record_attempt_audit'):
                return client.call_structured_exact(task_name='general_capability_authoring_v1',
                    context={'instruction': '生成大纲'}, output_model=OutlineOutput,
                    resolved=_resolved(capability='chat', task_name='general_capability_authoring_v1'))
        result, _ = remote(raw)
        self.assertEqual(result['conclusion']['rows'][0]['when']['all'][0]['left'], dict(ref='global_purpose'))
        raw['conclusion']['rows'][0].pop('result')
        with self.assertRaises(ValueError) as caught: remote(raw)
        self.assertIn('result: 缺少必填字段', format_error(caught.exception))


class RatioNormalizationTests(unittest.TestCase):
    def test_compact_and_full_operands_in_change_and_part(self):
        from app.schemas.decision_authoring import PartOutput
        raw=dict(id='p_ratio',label='经济性得分',op='ratio',numerator='p_cost',denominator=100,scale=3,max=3,unit='分',basis='费用比×3')
        fixed=ChangeOutput.model_validate(dict(node=raw)).node
        self.assertEqual(fixed.numerator.ref,'p_cost')
        self.assertEqual(fixed.denominator.literal,100)
        self.assertEqual(fixed.basis.quote,'费用比×3')
        subtotal=dict(id='p_subtotal',label='小计',op='sum',terms=['p_ratio'],basis='小计')
        part=PartOutput.model_validate(dict(item_names=['经济性'],calculations=[raw],subtotal=subtotal))
        self.assertEqual(part.calculations[0],fixed)
        full=raw | dict(numerator=dict(ref='p_cost'),denominator=dict(literal=100))
        self.assertEqual(ChangeOutput.model_validate(dict(node=full)).node,fixed)
        self.assertEqual(raw['numerator'],'p_cost')

    def test_schema_advertises_both_compact_operands_and_strict_storage_does_not(self):
        from app.schemas.decision import Decision
        compact=ChangeOutput.model_json_schema()['$defs']['Ratio']['properties']
        strict=Decision.model_json_schema()['$defs']['Ratio']['properties']
        for name in ('numerator','denominator'):
            self.assertTrue(any(s.get('type')=='string' for s in compact[name]['anyOf']))
            self.assertTrue(any(s.get('type')=='number' for s in compact[name]['anyOf']))
            self.assertFalse(any(s.get('type')=='string' for s in strict[name]['anyOf']))
        for value in (True,False,[],{'literal':2,'ref':'x'}):
            with self.subTest(value=value),self.assertRaises(ValidationError):
                ChangeOutput.model_validate(dict(node=dict(id='p_score',label='得分',op='ratio',numerator=value,denominator=2)))


class ScoreUnitTests(unittest.TestCase):
    def test_score_label_unit_dropped_real_units_kept(self):
        out = normalize_output(dict(calculations=[
            dict(id='a_score', label='得分', op='select', unit='分', rows=[]),
            dict(id='a_cost', label='费用比', op='ratio', unit='元', numerator='x', denominator='y')]))
        self.assertNotIn('unit', out['calculations'][0])
        self.assertEqual(out['calculations'][1]['unit'], '元')


class SelectReferenceNormalizationTests(unittest.TestCase):
    def test_compact_select_values_only_expand_declared_nodes_and_value_paths(self):
        from app.schemas.decision import Decision
        from app.services.decision_rules import execute
        raw=json.loads((FIXTURE.parents[1] / 'decision_rules/select_branch_score.json').read_text())
        raw['calculations'][2]['rows'][0]['value']='iv_score'
        raw['calculations'][1]['rows'][1]['value']='evidence.value'
        expanded=normalize_output({'decision':raw})['decision']
        self.assertEqual(expanded['calculations'][2]['rows'][0]['value'],{'ref':'iv_score'})
        self.assertEqual(expanded['calculations'][1]['rows'][1]['value'],{'ref':'evidence.value'})
        self.assertEqual(raw['calculations'][2]['rows'][0]['value'],'iv_score')
        Decision.model_validate(expanded)
        r=execute(expanded,dict(category={'status':'value','value':'tcm'},route={'status':'value','value':'iv'},
            evidence={'status':'value','value':'full'},iv_score={'status':'value','value':4}))
        self.assertEqual(r['calculations']['total'],10)
        for value in ['undeclared','7','满分']:
            raw['calculations'][2]['rows'][0]['value']=value
            self.assertEqual(normalize_output({'decision':raw})['decision']['calculations'][2]['rows'][0]['value'],value)
            with self.assertRaises(ValidationError):
                Decision.model_validate(normalize_output({'decision':raw})['decision'])

    def test_compact_change_row_uses_only_host_declared_nodes(self):
        row=dict(id='p_row',label='静脉',when=['route','eq','iv'],value='iv_score')
        self.assertEqual(normalize_output(dict(node=row))['node']['value'],'iv_score')
        result=normalize_output(dict(node=row),known_nodes=[dict(inputs=[dict(id='iv_score',type='number')])])
        self.assertEqual(ChangeOutput.model_validate(result).node.value.ref,'iv_score')
        from jsonschema import Draft202012Validator
        Draft202012Validator(ChangeOutput.model_json_schema()).validate(dict(node=row))

    def test_all_prompts_teach_branch_selection_and_subtotal_exclusion(self):
        prompt_root=Path(__file__).resolve().parents[2] / 'app/llm/prompts/decision_authoring'
        for name in ['outline','part','change']:
            text=(prompt_root/(name+'.md')).read_text()
            for phrase in ['化药/生物制品','三结合证据','静脉','非静脉','小计只加','不再同时加','只有声明过的节点']:
                self.assertIn(phrase,text)

class DatetimeDefaultTests(unittest.TestCase):
    def test_time_input_gets_meaning_from_label_and_minute_precision(self):
        out = normalize_output(dict(inputs=[dict(id='p_first', label='首次病程记录完成时间', type='datetime'),
                                            dict(id='p_admit', label='入院时间', type='datetime', meaning='办理入院时间', precision='hour')]))
        self.assertEqual((out['inputs'][0]['meaning'], out['inputs'][0]['precision']), ('首次病程记录完成时间', 'minute'))
        self.assertEqual((out['inputs'][1]['meaning'], out['inputs'][1]['precision']), ('办理入院时间', 'hour'))
