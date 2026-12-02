"""Offline first-judgment requests for three kinds of frozen table objects."""
from tests.support import test_env  # noqa: F401

from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import table_one_shot_service as one_shot
from app.services.check_items_contract import TABLE_MARKER, bind_table_input, declaration, item_prompt, table_declaration
from app.services.structured_table_result_service import TableRowAccumulator
from app.services.tool_loop_budget import ToolLoopBudget, ToolLoopBudgetExceeded
from app.services.tool_runtime import reference_data_tools as tools
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext
from app.services.tool_runtime.table_rows_tool import builder
from app.services.tool_runtime.tool_authority import normalize_tool_runtime_tools
from tests.unit.test_reference_data_tools import ddi_package, label_package
from tests.unit.test_table_check_items import obj, version


def check(check_id, label, instruction, **metadata):
    return dict(check_id=check_id, label=label, instruction=instruction, **metadata)


def fixture(rows, checks, *, enabled=(), bindings=None, gaps=()):
    source = dict(obj(), schema_version='frozen_table_items_v1', rows=[
        dict(row=i, fields=fields) for i, fields in enumerate(rows, start=2)],
        row_indices=list(range(2, len(rows) + 2)), gaps=list(gaps))
    config = dict(table_review_contract=TABLE_MARKER)
    if bindings is not None:
        config['reference_lookup_bindings'] = bindings
    version_meta = dict(skill_id='skill', skill_version_id='sv', skill_config=config,
        logic_notes='# 核对规则\n按已写明的条件核对。', output_schema=dict(result_contract=
            table_declaration(checks, description='逐项核对')), tool_runtime_tools_json=normalize_tool_runtime_tools(
            list(enabled), runtime_mode='deep_agent', execution_protocol='tool_runtime_v1'))
    return source, version_meta


class TableOneShotTests(unittest.TestCase):
    def prepare(self, source, version_meta, **kwargs):
        self.steps = []
        self.budget = ToolLoopBudget(SimpleNamespace())
        self.acc = TableRowAccumulator(run_id='run', item_contract=declaration(version_meta))
        self.dispatch = SandboxDispatchContext(session=None, warnings=[], trace_steps=self.steps,
            emit=lambda *a: None, strategy={}, version_meta=version_meta)
        ctx = SimpleNamespace(run_id='run', user_id='u', is_admin=False, kb_scope=None)
        return one_shot.prepare_table_one_shot(self.acc, source, run_ctx=ctx, dispatch=self.dispatch,
            budget=self.budget, steps=self.steps, **kwargs)

    def request(self, prepared, **kwargs):
        return prepared.first_request(self.budget,
            tools=[builder(item_contract=self.acc.item_contract).schema], **kwargs)

    def test_ppi_reads_real_synthetic_packages_via_shared_registry(self):
        with TemporaryDirectory() as path:
            root = Path(path)
            packages = {'LABEL_LIBRARY_PACKAGE': str(label_package(root)),
                        'CHECK_RUNNER_DDI_PACKAGE': str(ddi_package(root))}
            source, meta = fixture(
                [{'通用名称': '(集采)合成药片(10mg/合成名)'}, {'通用名称': '合成甲'},
                 {'通用名称': '合成乙'}, {'通用名称': '合成乙'}],
                [check('c1', '相互作用', '核对相互作用'),
                 check('c2', '用量', '核对用量', no_concern_requires_tools=[tools.DRUG_LABEL_TOOL])],
                enabled=sorted(tools.REFERENCE_DATA_TOOLS), bindings={
                    tools.DRUG_LABEL_TOOL: dict(field_bindings={'name': '通用名称'}, args={'sections': ['用法用量']}),
                    tools.DRUG_INTERACTION_TOOL: dict(field_bindings={'drugs': '通用名称'}),
                })
            with patch.dict(os.environ, packages):
                prepared = self.prepare(source, meta)
                self.assertEqual(self.acc.reference_tools_called, tools.REFERENCE_DATA_TOOLS)
                self.assertEqual(prepared.check_input_gaps, {})
                self.assertIs(self.dispatch.knowledge_receipt_registry, self.acc.registry)
                self.assertIs(self.acc.item_input.delivery.registry, self.acc.registry)
                self.assertFalse(self.acc.item_input.delivery.ranges)
                request = self.request(prepared)
                self.budget.input_sent(request['messages'])
                references = [w for w in self.acc.registry.delivery_windows.values()
                              if w['source']['source_role'] == 'reference']
                by_channel = {w['source']['channel']: w for w in references}
                self.assertEqual(set(by_channel), {*tools.REFERENCE_DATA_TOOLS, 'read_skill_rules'})
                self.assertEqual(by_channel[tools.DRUG_LABEL_TOOL]['text'], '合成用法原文')
                self.assertIn('合成说明', by_channel[tools.DRUG_INTERACTION_TOOL]['text'])
                for w in references:
                    self.assertTrue(w['actually_sent'])
                    self.assertEqual(w['sent_ranges'], [[0, len(w['text'])]])
                calls = [s for s in self.steps if s.get('step') == 'document_delivery_returned'
                         and s['tool'] == tools.DRUG_LABEL_TOOL]
                self.assertEqual(len(calls), 3)
                self.assertEqual(self.acc.item_input.frozen_object, source)
                self.assertEqual(tools._frozen_name('（非集采）合成药片(II)'), '合成药片(II)')
                self.assertEqual(tools._frozen_name('合成(盐)药片'), '合成(盐)药片')

    def test_unavailable_reference_package_only_marks_declared_check(self):
        source, meta = fixture(
            [{'通用名称': '合成甲'}, {'通用名称': '合成乙'}],
            [check('c1', '相互作用', '核对相互作用', no_concern_requires_tools=[tools.DRUG_INTERACTION_TOOL]),
             check('c2', '范围', '按表核对')],
            enabled=[tools.DRUG_INTERACTION_TOOL], bindings={
                tools.DRUG_INTERACTION_TOOL: dict(field_bindings={'drugs': '通用名称'}),
            })
        with patch.dict(os.environ, {'CHECK_RUNNER_DDI_PACKAGE': ''}):
            prepared = self.prepare(source, meta)
        self.assertEqual(prepared.check_input_gaps, {'c1': ['reference_tool_unverified']})
        self.assertEqual(self.acc.reference_tools_called, {tools.DRUG_INTERACTION_TOOL})
        self.assertTrue(self.acc.reference_tools_unverified[tools.DRUG_INTERACTION_TOOL])
        self.assertEqual(self.acc.item_input.input_gaps, [])
        self.assertFalse(any(w['source']['channel'] == tools.DRUG_INTERACTION_TOOL
            for w in self.acc.registry.delivery_windows.values() if 'channel' in w['source']))

    def test_charge_frozen_checks_work_without_bindings_and_keep_material_gap(self):
        # Three check names from frozen 68db46e8, with synthetic numeric table values.
        charge = [check('c1', '同日同项目重复收费', '核对同日重复'),
                  check('c2', '小时计费超24检查', '核对是否超过24小时'),
                  check('c3', '金额数量单价校验', '核对金额、数量、单价')]
        source, meta = fixture([{'项目': '合成项目', '小时': 25, '金额': ''}], charge,
            enabled=[tools.DRUG_LABEL_TOOL], gaps=['金额原值缺失'])
        with patch.object(tools, 'build_reference_tool') as lookup:
            prepared = self.prepare(source, meta)
        lookup.assert_not_called()
        request = self.request(prepared)
        compact = json.loads(request['messages'][1]['content'])
        self.assertEqual(compact['coverage_snapshot'], dict(object_ids=['one'], check_ids=['c1', 'c2', 'c3']))
        self.assertEqual(self.acc.item_snapshot['checks'], declaration(meta)['checks'])
        self.assertEqual(self.acc.item_input.input_gaps, ['金额原值缺失'])
        self.assertEqual(prepared.check_input_gaps, {})
        self.assertEqual(self.acc.reference_tools_called, set())
        self.assertIn('核对是否超过24小时', request['messages'][0]['content'])
        self.assertNotIn('核对是否超过24小时', request['messages'][1]['content'])
        self.budget.input_sent(request['messages'])
        self.assertTrue(all(w['actually_sent'] for w in self.acc.registry.delivery_windows.values()))

    def test_text_and_rows_without_fields_do_not_bind_observers(self):
        source, meta = fixture([{}], [check('c1', '范围', '按表核对')])
        with patch.object(one_shot, 'bind_table_input') as binder:
            self.assertIsNone(self.prepare(source, meta))
            self.assertIsNone(self.prepare(dict(source, source_type='entered_text'), meta))
        binder.assert_not_called()

    def test_laboratory_authorized_anchors_dedup_before_context(self):
        # Synthetic LABORATORY object, using the same three-domain concept as
        # test_packet_v2_reason_first, with a canonical table and appendix.
        search_tool = one_shot.SEARCH_TOOL
        source, meta = fixture(
            [{'项目': '合成检验项', '实测值': '7', '单位': 'mmol/L'}],
            [check('match', '数值范围', '核对数值范围'), check('overlap', '单位', '核对单位'),
             check('empty', '空命中', '核对未知项'), check('down', '不可用', '核对只读服务')],
            enabled=[search_tool, tools.DRUG_LABEL_TOOL],
            bindings={tools.DRUG_LABEL_TOOL: dict(field_bindings={'spec': '实测值'})})
        exact = one_shot.kb.CanonicalDocumentScope('doc', 'parse', 'projection')
        scope = SimpleNamespace(canonical_scopes=(exact,), denied_requested_ids=(),
                                authoritative_doc_title=lambda _: '合成参考文件')
        texts = {'p': '适用条件为合成检验单位。', 'a': '表头：项目｜单位｜上限\n合成检验项｜mmol/L｜5',
                 'b': '结果与参考单位必须一致。'}

        def search(conn, *, query, authorization_context, requested_scope, **kwargs):
            self.assertEqual(authorization_context.persisted_run_id, 'run')
            self.assertEqual(requested_scope.requested_doc_ids, ('doc',))
            self.assertIn('\n7', query)
            if '不可用' in query:
                raise one_shot.kb.DocumentRetrievalGatewayError('scope_unavailable')
            candidates = [] if '空命中' in query else [
                dict(doc_id='doc', chunk_id='a', exact_evidence_scope=asdict(exact)),
                dict(doc_id='doc', chunk_id='b', exact_evidence_scope=asdict(exact)),
                dict(doc_id='foreign', chunk_id='x', exact_evidence_scope=asdict(exact))]
            return SimpleNamespace(resolved_scope=scope, receipt={}, candidates=candidates)

        def open_children(conn, *, resolved_scope, exact_scope, chunk_ids):
            chunk_id, = chunk_ids
            self.assertIs(resolved_scope, scope)
            self.assertEqual(exact_scope, exact)
            text = texts[chunk_id]
            return [dict(doc_id='doc', chunk_id=chunk_id, text=text, page_no=2,
                         exact_evidence_scope=asdict(exact), evidence_text_hash=sha256(text.encode()).hexdigest())]

        ordered = [dict(kb_chunk_id=chunk_id, section_path_json=['规范'], source_unit_id=unit)
                   for chunk_id, unit in [('p', 'table'), ('a', 'table'), ('b', 'appendix')]]
        with patch.object(one_shot, 'resolve_run_doc_ids', return_value=['doc']), \
                patch.object(one_shot.kb, 'search', side_effect=search), \
                patch.object(one_shot.kb, 'open_canonical_children', side_effect=open_children) as opener, \
                patch.object(one_shot, 'ordered_children', return_value=ordered):
            prepared = self.prepare(source, meta)
            self.assertEqual([call.kwargs['chunk_ids'] for call in opener.call_args_list], [['a'], ['b'], ['p']])
            request = self.request(prepared)
            data = next(json.loads(m['content']) for category, m in prepared.parts if category == 'kb')
            self.assertEqual([entry['content'] for entry in data['results']], [texts[k] for k in ('a', 'b', 'p')])
            self.assertTrue(all(entry['check_ids'] == ['match', 'overlap'] for entry in data['results']))
            self.assertEqual(prepared.check_input_gaps, {'down': ['reference_search_unavailable']})
            self.assertEqual(self.acc.item_input.input_gaps, [])
            self.assertIn(dict(step='table_one_shot_search', check_id='empty', status='empty', anchors=0), self.steps)
            for entry in data['results']:
                self.assertFalse(self.acc.registry.delivery_windows[entry['source_ref']]['actually_sent'])
            self.budget.input_sent(request['messages'])
            for entry in data['results']:
                self.assertTrue(self.acc.registry.delivery_windows[entry['source_ref']]['actually_sent'])

            prepared = self.prepare(source, meta, max_chars=len(texts['a']))
            kb_payload = next(json.loads(m['content']) for category, m in prepared.parts if category == 'kb')
            self.assertEqual([entry['source_chunk_id'] for entry in kb_payload['results']], ['a'])
            self.assertEqual(prepared.check_input_gaps, {'down': ['reference_search_unavailable'],
                'match': ['reference_window_budget'], 'overlap': ['reference_window_budget']})
            self.assertEqual(self.acc.item_input.input_gaps, [])

    def test_whole_request_caps_and_group_reservation(self):
        budget = ToolLoopBudget(SimpleNamespace())
        prepared = one_shot.PreparedTable([('rows', dict(role='user', content='row'))], {}, 2)
        request = prepared.first_request(budget, tools=[])
        self.assertEqual(request['max_tokens'], 8192)
        self.assertEqual(sum(request['input_breakdown'].values()), request['input_tokens'])
        reduced = prepared.first_request(budget, tools=[], used_group_tokens=30_000 - request['input_tokens'] - 17)
        self.assertEqual(reduced['max_tokens'], 17)
        with self.assertRaisesRegex(ToolLoopBudgetExceeded, 'cumulative_input_cap'):
            prepared.first_request(budget, tools=[], used_group_tokens=30_000 - request['input_tokens'])
        with self.assertRaisesRegex(ToolLoopBudgetExceeded, '^input_cap$'):
            prepared.first_request(budget, tools=[dict(description='字' * 6000)])

    def test_legacy_first_messages_byte_identical_to_main(self):
        acc = TableRowAccumulator(run_id='run', item_contract=declaration(version()))
        bound = bind_table_input(acc, obj(), conn=None, user_id='u', budget=ToolLoopBudget(SimpleNamespace()),
                                 steps=[], version_id='sv')
        first = [dict(role='system', content=item_prompt(acc.item_contract, allow_cell_refs=acc.allow_cell_refs)),
                 bound]
        self.assertEqual(sha256(json.dumps(first, ensure_ascii=False).encode()).hexdigest(),
            'ae194e3482f0946136f7c6edb91f7d2c1a73d897d77b60283ad4fdec173a19c7')


if __name__ == '__main__':
    unittest.main()
