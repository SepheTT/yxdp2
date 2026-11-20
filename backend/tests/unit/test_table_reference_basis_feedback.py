"""Table basis feedback uses delivered refs without accepting prose citations."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import deep_agent_tool_runtime_service as runtime
from app.services.check_items_contract import authorize_source, bind_table_input, declaration, table_host_input
from app.services.structured_table_result_service import TableRowAccumulator
from app.services.table_submission_codec import source_refs
from app.services.tool_loop_budget import ToolLoopBudget
from tests.unit import test_table_check_items as fixture


class TableReferenceBasisFeedback(unittest.TestCase):
    def table(self, fields, reference_text, *, text=False):
        version = fixture.version(1)
        if text:
            obj = table_host_input(None, 'run', '；'.join(f'{k}：{v}' for k, v in fields.items()))
        else:
            obj = fixture.obj()
            obj['rows'] = [dict(row=2, fields=fields)]
            obj['row_indices'] = [2]
        budget = ToolLoopBudget(SimpleNamespace())
        acc = TableRowAccumulator(run_id='run', item_contract=declaration(version))
        message = bind_table_input(acc, obj, conn=None, user_id='actor', budget=budget,
            steps=[], version_id='sv', revalidate=lambda: obj)
        budget.input_sent([message])
        acc.bind_budget(budget, [])
        ref = 'src37-test'
        acc.registry.prepare_window(ref, start=0, end=len(reference_text), text=reference_text,
            source=dict(source_ref=ref, source_kind='reference', source_role='reference',
                origin_run_id='run', runtime_owner='tool_runtime', document_id='doc', page_no=1))
        acc.registry.return_window(ref)
        acc.registry.send_window(ref, 0, reference_text)
        alias = source_refs(dict(source_ref=ref), acc.registry, compact=True)['source_ref']
        self.enterContext(patch('app.services.check_items_contract.authorize_source',
            side_effect=lambda source, *a, **kw: None if source.get('source_role') == 'reference'
                        else authorize_source(source, *a, **kw)))
        return acc, ref, alias

    @staticmethod
    def row(marker):
        return dict(cells=dict(check_id='c0', conclusion_code='issue', conclusion='需调整',
            reason='【问题提示】与已读资料要求不符。[[source:'+marker+']]', recommendation='按资料复核'),
            basis=[dict(cell_ref='c1')])

    def test_three_object_types_require_quotes_then_accept_the_existing_basis_path(self):
        examples = [({'药品': '合成药甲', '用法': '每日一次'}, '合成药甲应每日两次。'),
            ({'收费项目': '合成项目乙', '数量': '两次'}, '合成项目乙同日只计一次。'),
            ({'检验项目': '合成检验丙', '标本': '血清'}, '合成检验丙应使用全血标本。')]
        for fields, text in examples:
            for use_alias in (False, True):
                with self.subTest(fields=fields, alias=use_alias):
                    acc, ref, alias = self.table(fields, text)
                    marker = alias if use_alias else ref
                    row = self.row(marker)
                    receipt = acc.append(dict(start_row=0, rows=[row]))
                    item = acc.item_rows['one', 'c0']
                    self.assertEqual(item['conclusion_code'], 'manual_required')
                    self.assertEqual(item['basis_status']['reference_original'], 'not_found')
                    gap = next(g for g in receipt['correction_rows'][0]['gaps']
                        if g['code'] == 'reference_original_basis_missing')
                    for expected in ('reason', '标记不算依据', 'rows[].basis', 'source_ref', 'quote',
                                     '第37条资料', marker):
                        self.assertIn(expected, gap['fix'])
                    retry = deepcopy(row)
                    retry['basis'].append(dict(source_ref=marker, quote=text))
                    corrected = acc.append(dict(start_row=1, rows=[retry]))
                    self.assertEqual(acc.item_rows['one', 'c0']['conclusion_code'], 'issue')
                    self.assertEqual(acc.item_rows['one', 'c0']['basis_status']['reference_original'], 'verified')
                    self.assertEqual(corrected['correction_rows'], [])

    def test_text_reference_basis_example_uses_object_quote(self):
        acc, _, alias = self.table({'对象': '合成对象'}, '合成对象应复核。', text=True)
        source = next(w for w in acc.registry.delivery_windows.values() if w['source']['source_role'] == 'object')
        row = self.row(alias)
        row['basis'] = [dict(source_ref=source['source_ref'], quote=source['text'])]
        receipt = acc.append(dict(start_row=0, rows=[row]))
        fix = next(g['fix'] for g in receipt['correction_rows'][0]['gaps']
                   if g['code'] == 'reference_original_basis_missing')
        self.assertEqual(fix.count('"source_ref"'), 2)
        self.assertEqual(fix.count('"quote"'), 2)
        self.assertNotIn('cell_ref', fix)

    def test_unknown_foreign_and_unsent_markers_do_not_identify_delivered_material(self):
        for invalid in ('unknown', 'foreign', 'unsent'):
            with self.subTest(invalid=invalid):
                acc, ref, alias = self.table({'对象': '合成对象'}, '合成对象应复核。')
                if invalid == 'foreign':
                    acc.registry.delivery_windows[ref]['source']['origin_run_id'] = 'another-run'
                elif invalid == 'unsent':
                    acc.registry.delivery_windows[ref].update(actually_sent=False, sent_ranges=[])
                marker = 'r_unknown' if invalid == 'unknown' else alias
                receipt = acc.append(dict(start_row=0, rows=[self.row(marker)]))
                gap = next(g for g in receipt['correction_rows'][0]['gaps']
                    if g['code'] == 'reference_original_basis_missing')
                self.assertIn('rows[].basis', gap['fix'])
                self.assertNotIn('第37条资料', gap['fix'])
                self.assertEqual(acc.item_rows['one', 'c0']['conclusion_code'], 'manual_required')

    def test_check_items_prompts_do_not_teach_prose_markers(self):
        tools = [dict(type='function', function=dict(name='search_skill_kb'))]
        for serialized in (False, True):
            with self.subTest(serialized=serialized):
                version = fixture.version()
                if serialized:
                    version['output_schema_json'] = json.dumps(version.pop('output_schema'))
                prompt = runtime._build_tool_runtime_prompt(base_prompt='合成检查', bound_files=[], runtime_files=[],
                    version_meta=version, agent_policy={}, tool_schemas=tools)
                prompt = runtime._append_generic_kb_marker_prompt(prompt, version_meta=version,
                    dispatch_ctx=SimpleNamespace(knowledge_receipt_registry=object()), tool_schemas=tools)
                self.assertNotIn('[[source:', prompt)

    def test_ordinary_text_retains_its_marker_contract(self):
        tools = [dict(type='function', function=dict(name='search_skill_kb'))]
        prompt = runtime._build_tool_runtime_prompt(base_prompt='合成问答', bound_files=[], runtime_files=[],
            version_meta={}, agent_policy={}, tool_schemas=tools)
        prompt = runtime._append_generic_kb_marker_prompt(prompt, version_meta={},
            dispatch_ctx=SimpleNamespace(knowledge_receipt_registry=object()), tool_schemas=tools)
        self.assertIn('[[source:<source_ref>]]', prompt)


if __name__ == '__main__':
    unittest.main()
