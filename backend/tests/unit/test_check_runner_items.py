"""Literal item extraction with invented parts; no external services."""
import unittest
from unittest.mock import Mock, patch

from app.services.check_runner import contract
from app.services.check_runner.model import ToolSpec

FAKE = {'parts': ToolSpec('parts', '零件资料', '查找资料',
                         (('name', '名称', True), ('spec', '规格', False)), {})}


class ItemBindingTests(unittest.TestCase):
    def test_both_binding_forms_and_one_column_limit(self):
        with patch.dict(contract.REGISTRY, FAKE, clear=True):
            value = {'parts': {'name': {'extract_from': '清单'}, 'spec': '规格列'}}
            self.assertEqual(contract.validate_tool_bindings(value), value)
            for invalid in ({'parts': {'name': {'extract_from': '清单'}, 'spec': {'extract_from': '另一列'}}},
                            {'parts': {'unknown': '列'}}, {'parts': {'name': {'extract_from': ''}}}):
                with self.assertRaises(ValueError):
                    contract.validate_tool_bindings(invalid)

from copy import deepcopy
from pathlib import Path
import tempfile

from app.services.check_runner import items, run_table_object, _tool_inputs, report, llm
from app.services.check_runner.model import Group, Unit
from app.services.table_prescription_material import prepare_table_prescriptions, TableMaterialError
from backend.tests.unit.test_check_runner_report import object_input, version
from backend.tests.unit.test_check_runner_table_object import deps


def source_unit(text='甲件 S1；乙件 S2', row=2, uid='u1'):
    return Unit(uid, 'g1', f'清单：{text}；备注：整组说明', {'清单': text, '规格列': '原规格'},
                dict(file_id='file1', file_hash='hash1', sheet='表1', row=row))


def entry(quote='甲件 S1', name='甲件', spec='S1', **extra):
    return dict(quote=quote, fields=dict(name=name, spec=spec), **extra)


class ItemExtractionTests(unittest.TestCase):
    def setUp(self):
        self.registry = patch.dict(contract.REGISTRY, FAKE, clear=True)
        self.registry.start(); self.addCleanup(self.registry.stop)
        self.unit = source_unit()
        self.group = Group('g1', '组1', ('u1',))
        self.bindings = {'parts': {'name': {'extract_from': '清单'}, 'spec': {'extract_from': '清单'}}}

    def prepare(self, rows=None, call=None, units=None, bindings=None):
        self.warnings = []
        self.call = call or Mock(return_value={'items': rows if rows is not None else [entry()]})
        return items.prepare(self.group, units or [self.unit], bindings or self.bindings,
                             call=self.call, warnings=self.warnings)

    def test_literal_quote_fields_dedup_and_invalid_rows(self):
        group, units, bindings, stats = self.prepare([entry(), entry(), entry('凭空出现'),
            entry(name='不存在'), entry(spec='无此规格'), None, {'quote': '甲件', 'fields': {}},
            {'quote': '甲件', 'fields': {'unknown': '甲'}}, entry('乙件 S2', '乙件', 'S2')])
        self.assertEqual(stats, dict(column='清单', accepted=2, discarded=7, reason=None))
        self.assertEqual([u.text for u in units], ['甲件 S1', '乙件 S2'])
        self.assertEqual([_tool_inputs(u, 'parts', bindings) for u in units],
                         [dict(name='甲件', spec='S1'), dict(name='乙件', spec='S2')])
        self.assertEqual(units[0].fields['name'], '甲件')
        self.assertEqual(units[1].source['item_index'], 2)
        self.assertEqual(units[1].source['quote'], units[1].text)
        self.assertIn('整组说明', group.context)
        self.call.assert_called_once()
        self.assertIn('名称', str(self.call.call_args.args[0]))
        self.assertEqual(set(self.call.call_args.args[1]['function']['parameters']['properties']['items']['items']['properties']['fields']['properties']), {'name', 'spec'})

    def test_limit_counts_rejected_tail(self):
        rows = [entry(f'件{i} S{i}', f'件{i}', f'S{i}') for i in range(35)]
        _, units, _, stats = self.prepare(rows, units=[source_unit('；'.join(r['quote'] for r in rows))])
        self.assertEqual((len(units), stats['accepted'], stats['discarded']), (30, 30, 5))

    def test_empty_invalid_and_failure_preserve_original_units(self):
        for call, reason, discarded in [(Mock(return_value={'items': []}), 'item_split_empty', 0),
                (Mock(return_value={'items': [entry('不存在')]}), 'item_split_empty', 1),
                (Mock(return_value=None), 'item_split_failed', 0),
                (Mock(side_effect=RuntimeError('private provider message')), 'item_split_failed', 0)]:
            with self.subTest(reason=reason):
                group, units, bindings, stats = self.prepare(call=call)
                self.assertEqual(units, [self.unit]); self.assertEqual(group, self.group)
                self.assertEqual(_tool_inputs(units[0], 'parts', bindings), {'name': '甲件 S1；乙件 S2', 'spec': '甲件 S1；乙件 S2'})
                self.assertEqual(stats, dict(column='清单', accepted=0, discarded=discarded, reason=reason))
                self.assertEqual(self.warnings, [reason])

    def test_control_cancellation_is_not_swallowed(self):
        from app.llm.client import LLMCallCancelled
        from app.llm.provider_quota import ProviderQuotaExhausted
        for error in (LLMCallCancelled('CANCELLED'), ProviderQuotaExhausted(), ValueError('CANCELLED')):
            with self.subTest(error=type(error)), self.assertRaises(type(error)):
                self.prepare(call=Mock(side_effect=error))

    def test_direct_and_extracted_inputs_do_not_overwrite_each_other(self):
        original = source_unit(); original.fields.update(name='原名称', __item_split_parts_name='原保留列')
        bindings = {'parts': {'name': {'extract_from': '清单'}, 'spec': 'name'}}
        _, units, resolved, _ = self.prepare([{'quote': '甲件 S1', 'fields': {'name': '甲件'}}], units=[original], bindings=bindings)
        self.assertEqual(_tool_inputs(units[0], 'parts', resolved), {'name': '甲件', 'spec': '原名称'})
        self.assertEqual(original.fields['name'], '原名称')

    def test_no_extraction_keeps_identity_and_makes_no_call(self):
        bindings = {'parts': {'name': '清单'}}
        group, units, resolved, stats = self.prepare(bindings=bindings)
        self.call.assert_not_called()
        self.assertIs(group, self.group); self.assertIs(units[0], self.unit)
        self.assertIs(resolved, bindings); self.assertIsNone(stats)

    def test_multirow_one_call_and_locators_are_checked(self):
        units = [self.unit, source_unit('丙件 S3', 3, 'u2')]
        group, split, _, stats = self.prepare([entry(row=2), entry('丙件 S3', '丙件', 'S3', row=3),
            entry('丙件 S3', '丙件', 'S3', row=2), entry(row=99)], units=units)
        self.call.assert_called_once()
        self.assertEqual([u.source['row'] for u in split], [2, 3])
        self.assertEqual((stats['accepted'], stats['discarded']), (2, 2))
        self.assertIn('丙件 S3', group.context)

    def test_partial_response_only_passes_verified_items_and_keeps_whole_context(self):
        group, units, _, stats = self.prepare([entry(row=2)], units=[self.unit, source_unit('丙件 S3', 3, 'u2')])
        self.assertEqual(len(units), 1)
        self.assertIn('丙件 S3', group.context)
        self.assertEqual(stats['accepted'], 1)

    def test_multirow_quote_can_be_located_without_model_row_number(self):
        _, units, _, stats = self.prepare([entry('丙件 S3', '丙件', 'S3')],
            units=[self.unit, source_unit('丙件 S3', 3, 'u2')])
        self.assertEqual(units[0].source['row'], 3)
        self.assertEqual(stats['accepted'], 1)

    def test_same_quote_with_different_names_is_not_a_duplicate(self):
        _, units, _, stats = self.prepare([entry('甲件 S1', '甲'), entry('甲件 S1', '甲件')])
        self.assertEqual(stats['accepted'], 2)
        self.assertEqual(len(units), 2)

    def test_invalid_binding_shapes_and_shared_column(self):
        for value in (None, '', '  ', {}, {'extract_from': []}, {'extract_from': '清单', 'extra': '列'}, 42):
            with self.subTest(value=value), self.assertRaises(ValueError):
                contract.validate_tool_bindings({'parts': {'name': value}})
        self.assertEqual(contract.validate_tool_bindings(self.bindings), self.bindings)


class MappingExtractionTests(unittest.TestCase):
    def test_mapping_validates_both_forms_and_same_column(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'parts.csv'; path.write_text('清单,规格列\n甲件 S1,原规格\n')
            definitions = [dict(tool='parts', inputs=[dict(key='name', required=True), dict(key='spec', required=False)])]
            kwargs = dict(file_id='file1', sheet='CSV', header_rows=[1], data_start_row=2, generic=True,
                column_mapping={'清单': 'A', '规格列': 'B'}, tool_definitions=definitions)
            for bindings in ({'parts': {'name': '清单'}}, {'parts': {'name': {'extract_from': '清单'}, 'spec': '规格列'}}):
                self.assertEqual(prepare_table_prescriptions(path, **kwargs, tool_inputs=bindings)['tool_inputs'], bindings)
            for invalid in ({'parts': {'name': {'extract_from': '清单'}, 'spec': {'extract_from': '规格列'}}},
                    {'parts': {'name': {'extract_from': '缺失列'}}}, {'parts': {'unknown': '清单'}},
                    {'parts': {'name': {'extract_from': '清单', 'extra': '列'}}}):
                with self.assertRaises(TableMaterialError):
                    prepare_table_prescriptions(path, **kwargs, tool_inputs=invalid)

    def test_defaults_keep_extraction_form_from_skill_or_recent_trial(self):
        from app.services import table_review_tool_inputs as defaults
        selected = {'parts': {'name': {'extract_from': '清单'}, 'spec': '规格列'}}
        definition = [dict(tool='parts', inputs=[dict(key='name'), dict(key='spec')])]
        for config in ({'tool_bindings': selected}, {}):
            with patch.object(defaults, '_pinned', return_value=({'skill_id': 's', 'skill_version_id': 'v'},
                    {'skill_config_json': config}, definition)), patch.object(defaults, 'fetch_one',
                    return_value={'options_json': {'check_runner_trial': {'mapping': {'tool_inputs': selected}}}}):
                value = defaults.inspect_tool_inputs(None, {}, {'fields': {'清单': '清单', '规格列': '规格列'}})
                self.assertEqual(value['tool_bindings_default'], selected)


class SplitObjectTests(unittest.TestCase):
    def run_object(self, response=None, fail=False):
        fake = {'drug_label': FAKE['parts'], 'drug_interaction_db': ToolSpec('pairs', '组合核对', '核对组合', (('name', '名称', True),), {})}
        self.v = version(); self.v['output_schema_json']['result_contract']['checks'][0]['tools'] = list(fake)
        binding = {m: {'name': {'extract_from': '清单'}} for m in fake}
        binding['drug_label']['spec'] = {'extract_from': '清单'}
        self.v['skill_config_json']['tool_bindings'] = binding
        self.obj = object_input(); self.obj['rows'][0]['fields'] = {'清单': '甲件 S1；乙件 S2；丙件 S3', '备注': '只检查外观'}
        self.provider = Mock(return_value={'results': [], 'reason_codes': []})
        self.package = Mock(version='fake-v1', source_label='虚构组合库')
        self.package.ingredients.side_effect = lambda name: [name]
        self.package._pair.return_value = ('Minor', '虚构组合记录')
        self.scope = Mock(side_effect=lambda messages, tool: {'decisions': [dict(unit_id=l.split(' | ')[0],
            scope_ids=['s1'], reason_label='纳入', reason='所有条目') for l in messages[-1]['content'].split('条目（编号 | 内容）：\n')[1].splitlines()]})
        self.cells = Mock(return_value={'cells': []})
        self.extract = Mock(side_effect=RuntimeError('failed')) if fail else Mock(return_value=response or {'items': [entry(), entry('乙件 S2', '乙件', 'S2'), entry('丙件 S3', '丙件', 'S3')]})
        with patch.dict(contract.REGISTRY, fake, clear=True):
            self.result = run_table_object(None, run_id='run1', version_meta=self.v, obj=self.obj, user_id='author', emit=Mock(),
                deps=deps(items_call=self.extract, scope_call=self.scope, cells_call=self.cells,
                    providers={'drug_label': self.provider}, ddi_package=self.package))
        return self.result['output_object']

    def test_real_runner_routes_derived_fields_and_pairs_and_context(self):
        value = self.run_object()
        self.extract.assert_called_once()
        self.assertEqual([c.args[0] for c in self.provider.call_args_list], [dict(name='甲件', spec='S1'), dict(name='乙件', spec='S2'), dict(name='丙件', spec='S3')])
        self.assertEqual(len(value['pairs']), 3)
        self.assertEqual(value['completion']['item_split']['accepted'], 3)
        self.assertEqual([u['source']['item_index'] for u in value['units']], [1, 2, 3])
        for call in (self.scope, self.cells):
            self.assertIn('对象原文', call.call_args.args[0][-1]['content'])
            self.assertIn('只检查外观', call.call_args.args[0][-1]['content'])
        report.validate_report(value, binding=value['binding'])
        changed = deepcopy(value); changed['units'][0]['source']['quote'] = '另一段'
        with self.assertRaises(ValueError): report.validate_report(changed, binding=changed['binding'])
        changed = deepcopy(value); changed['completion']['item_split']['accepted'] = 4
        with self.assertRaises(ValueError): report.validate_report(changed, binding=changed['binding'])

    def test_failure_and_empty_warn_and_report_with_original_unit(self):
        for fail in (True, False):
            value = self.run_object(response={'items': []}, fail=fail)
            reason = 'item_split_failed' if fail else 'item_split_empty'
            self.assertEqual(len(value['units']), 1)
            self.assertIn(reason, self.result['warnings'])
            self.assertEqual(value['completion']['item_split']['reason'], reason)
            self.assertNotIn('对象原文', self.scope.call_args.args[0][-1]['content'])
            report.validate_report(value, binding=value['binding'])


class SplitTrialTests(unittest.TestCase):
    def test_list_snapshot_is_reused_by_fill_without_a_second_extraction(self):
        from backend.tests.unit.test_check_runner_trial import TrialTests
        from app.services import check_runner as runner
        case = TrialTests(methodName='runTest'); case.setUp(); self.addCleanup(case.doCleanups)
        case.path.write_text('分组号,名称,备注\n组1,甲件 S1；乙件 S2,只检查外观\n')
        case.v['output_schema_json']['result_contract']['checks'][0]['tools'] = ['parts']
        case.options['mapping']['tool_inputs'] = {'parts': {'name': {'extract_from': '名称'}, 'spec': {'extract_from': '名称'}}}
        extract = Mock(return_value={'items': [entry(), entry('乙件 S2', '乙件', 'S2')]})
        with patch.dict(contract.REGISTRY, FAKE, clear=True):
            case.row['skill_version_snapshot_json'] = {'_check_runner_contract': runner.contract.declaration(case.v)}
            listed = case.run_trial(items_call=extract)
            self.assertEqual(len(listed['output_object']['units']), 2)
            self.assertEqual(listed['output_object']['item_split']['g1']['accepted'], 2)
            case.saved = deepcopy(case.row)
            case.saved.update(output_object_json=listed['output_object'], output=listed['output'], trace_json={'agent_trace': listed['trace']})
            case.row = deepcopy(case.row); case.row['run_id'] = 'fill1'
            case.options = {**case.options, 'stage': 'fill', 'list_run_id': 'list1'}
            case.row['options_json'] = {'check_runner_trial': case.options}
            filled = case.run_trial(items_call=Mock(side_effect=AssertionError('must reuse')))
        extract.assert_called_once()
        self.assertEqual(filled['status'], 'success')
        self.assertEqual(len(filled['output_object']['objects'][0]['units']), 2)
        self.assertEqual(filled['output_object']['objects'][0]['completion']['item_split']['accepted'], 2)


class ItemModelCallTests(unittest.TestCase):
    def test_exact_task_and_cancellation_probe_are_forwarded(self):
        context = dict(run_id='fake-run', source_kind='general_run')
        probe = Mock(return_value=True)
        call = items.model_call(None, source_context=context, should_continue=probe)
        with patch.object(llm, 'call_tool', return_value=llm.CallResult({'items': []}, {}, None)) as invoke:
            self.assertEqual(call([], {}), {'items': []})
            self.assertEqual(invoke.call_args.args[1], 'check_runner_items_v1')
            self.assertIs(invoke.call_args.kwargs['source_context'], context)
            self.assertIs(invoke.call_args.kwargs['should_continue'], probe)
        with patch.object(llm, 'call_tool', return_value=None):
            self.assertIsNone(call([], {}))
