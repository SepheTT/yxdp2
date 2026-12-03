"""Offline first-judgment requests for three kinds of frozen table objects."""
from tests.support import test_env  # noqa: F401

from contextlib import nullcontext
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import app.services.table_one_shot_service as one_shot
from app.services.check_items_contract import (
    TABLE_MARKER, bind_table_input, declaration, item_prompt, table_declaration, table_host_input)
from app.services.structured_table_result_service import TableRowAccumulator
from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET, ToolLoopBudget, ToolLoopBudgetExceeded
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
                targets = {('one', 'c1'): ['result_not_submitted']}
                repair = one_shot._repair_material(self.acc, prepared, targets, run_ctx=None,
                                                  dispatch=self.dispatch, steps=self.steps)
                hints = json.loads(repair.parts[1][1]['content'])
                hint, = hints['repair']
                self.assertEqual(hint['delivered_refs'], {})
                shared = hints['shared_delivered_refs']['one']
                self.assertEqual(shared['说明书'],
                                 [by_channel[tools.DRUG_LABEL_TOOL]['source_ref']])
                self.assertEqual(shared['相互作用库'],
                                 [by_channel[tools.DRUG_INTERACTION_TOOL]['source_ref']])
                calls = [s for s in self.steps if s.get('step') == 'document_delivery_returned'
                         and s['tool'] == tools.DRUG_LABEL_TOOL]
                self.assertEqual(len(calls), 3)
                self.assertEqual(self.acc.item_input.frozen_object, source)
                self.assertEqual(tools._frozen_name('（非集采）合成药片(II)'), '合成药片(II)')
                self.assertEqual(tools._frozen_name('合成(盐)药片'), '合成(盐)药片')

    def test_repair_excludes_revoked_confirmed_label_from_hints_and_material(self):
        tool = tools.DRUG_LABEL_TOOL
        source, meta = fixture([{'通用名称': '合成药片'}], [check('c', '用量', '核对用量')],
            enabled=[tool], bindings={tool: dict(field_bindings={'name': '通用名称'})})
        scopes = [one_shot.kb.CanonicalDocumentScope(doc, 'parse', 'projection')
                  for doc in ('revoked', 'current')]
        revoked_text, current_text = '已撤权的说明书原文。', '仍可读取的说明书原文。'
        no_ref = dict(status='unresolved')

        def read_label(args, registry, *, conn, run_id, actor):
            hits = []
            for scope, content in zip(scopes, (revoked_text, current_text), strict=True):
                receipt = registry.mint(document_id=scope.doc_id, document_name='合成说明书',
                    usage='citation', runtime_owner='tool_runtime', chunk_id='label', excerpt=content,
                    evidence_text_hash=sha256(content.encode()).hexdigest(), exact_evidence_scope=scope,
                    origin_run_id=run_id, channel='confirmed_label', delivery_window=(0, len(content)))
                hits.append(dict(source='本院说明书', source_ref=receipt.source_ref, content=content))
            return dict(ok=True, results=[*hits, no_ref], reason_codes=[])

        with patch.object(tools, 'label_sections', side_effect=read_label):
            prepared = self.prepare(source, meta)
        self.budget.input_sent(self.request(prepared)['messages'])
        revoked, current, _ = next(json.loads(m['content'])['results']
                                   for category, m in prepared.parts if category == 'reference_data')
        revoked_ref = revoked['source_ref']
        self.assertTrue(self.acc.registry.delivery_windows[revoked_ref]['actually_sent'])
        pair = ('one', 'c')
        reason = 'check_items_reference_access_or_content_changed'
        self.acc.item_rows[pair] = dict(rejected_citations=[dict(code=reason,
            claim=dict(source_ref=revoked_ref, quote=revoked_text))])

        def live_scope(conn, ctx, requested):
            allowed = tuple(scope for scope in scopes[1:] if scope.doc_id in requested.requested_doc_ids)
            return SimpleNamespace(canonical_scopes=allowed, approved_derived_scopes=(), seed_scopes=())

        with patch.object(one_shot.kb, 'resolve_retrieval_scope', side_effect=live_scope) as authorize:
            repair = one_shot._repair_material(self.acc, prepared, {pair: ['citation_rejected']},
                run_ctx=None, dispatch=self.dispatch, steps=self.steps)
        repaired_hits = next(json.loads(m['content'])['results']
                             for category, m in repair.parts if category == 'reference_data')
        self.assertEqual(repaired_hits, [current, no_ref])
        hints = json.loads(repair.parts[1][1]['content'])
        hint, = hints['repair']
        self.assertEqual(hint['delivered_refs'], {})
        self.assertEqual(hints['shared_delivered_refs']['one']['说明书'], [current['source_ref']])
        self.assertEqual(hint['rejected_basis'], [dict(
            reason=one_shot.REPAIR_REASONS[reason], source_ref=revoked_ref)])
        self.assertNotIn(revoked_text, str(repair.parts))
        self.assertCountEqual([call.args[2].requested_doc_ids for call in authorize.call_args_list],
                              [('revoked',), ('current',)])

    def test_repair_checks_object_and_run_identity_for_shared_table_refs(self):
        source, meta = fixture([{'项目': '合成记录'}], [check('c', '核对', '按原表核对')])
        prepared = self.prepare(source, meta)
        self.budget.input_sent(self.request(prepared)['messages'])
        original, = [w for w in self.acc.registry.delivery_windows.values()
                     if w['source']['source_role'] == 'object']
        for field in ('object_id', 'general_run_id', 'origin_run_id'):
            with self.subTest(field=field), patch.dict(original['source'], {field: 'foreign'}):
                repair = one_shot._repair_material(self.acc, prepared, {('one', 'c'): ['result_not_submitted']},
                    run_ctx=None, dispatch=self.dispatch, steps=self.steps)
                hints = json.loads(repair.parts[1][1]['content'])
                self.assertNotIn('原表', hints['shared_delivered_refs']['one'])
                self.assertEqual(hints['repair'][0]['delivered_refs'], {})

    def test_repair_keeps_scoped_skill_rules_per_check_and_uses_skill_gap_text(self):
        from tests.unit.test_table_skill_rule_basis import version as rule_version

        meta = rule_version()
        source, _ = fixture([{'项目': '合成记录'}], [check('c0', '核对', '按原表核对')])
        prepared = self.prepare(source, meta)
        self.budget.input_sent(self.request(prepared)['messages'])
        repair = one_shot._repair_material(self.acc, prepared, {('one', 'c0'): ['normative_original_basis_missing']},
            run_ctx=None, dispatch=self.dispatch, steps=self.steps)
        hints = json.loads(repair.parts[1][1]['content'])
        rule, = [ref for ref, w in self.acc.registry.delivery_windows.items()
                 if w['source']['source_role'] == 'local_rule']
        self.assertNotIn('技能规则', hints['shared_delivered_refs']['one'])
        self.assertEqual(hints['repair'][0]['delivered_refs'], {'技能规则': [rule]})
        self.assertEqual(hints['repair'][0]['gaps'], ['缺少本项技能规则或规范资料原文依据'])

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
            targets = {('one', c): ['result_not_submitted'] for c in ('match', 'empty')}
            with patch.object(one_shot, '_current_source', return_value=None):
                repair = one_shot._repair_material(self.acc, prepared, targets, run_ctx=None,
                                                  dispatch=self.dispatch, steps=self.steps)
            match, empty = json.loads(repair.parts[1][1]['content'])['repair']
            self.assertNotIn('知识库', match['delivered_refs'])
            self.assertNotIn('知识库', empty['delivered_refs'])
            self.budget.input_sent(request['messages'])
            for entry in data['results']:
                self.assertTrue(self.acc.registry.delivery_windows[entry['source_ref']]['actually_sent'])
            with patch.object(one_shot, '_current_source', return_value=None):
                repair = one_shot._repair_material(self.acc, prepared, targets, run_ctx=None,
                                                  dispatch=self.dispatch, steps=self.steps)
            match, empty = json.loads(repair.parts[1][1]['content'])['repair']
            self.assertEqual(match['delivered_refs']['知识库'], [entry['source_ref'] for entry in data['results']])
            self.assertNotIn('知识库', empty['delivered_refs'])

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
        floor = 1024
        reduced = prepared.first_request(budget, tools=[], stage='repair',
                                         used_group_tokens=30_000 - request['input_tokens'] - floor)
        self.assertEqual(reduced['max_tokens'], floor)
        for spare_tokens in (0, floor - 1):
            with self.assertRaisesRegex(ToolLoopBudgetExceeded, '^cumulative_input_cap$'):
                prepared.first_request(budget, tools=[], stage='repair',
                    used_group_tokens=30_000 - request['input_tokens'] - spare_tokens)
        budget.max_input = request['input_tokens']
        with self.assertRaisesRegex(ToolLoopBudgetExceeded, '^input_cap$'):
            prepared.first_request(budget, tools=[dict(description='字')], stage='repair')

    def test_tokenized_first_request_uses_context_limit_and_full_output_allowance(self):
        budget = ToolLoopBudget(SimpleNamespace(skill_tool_loop_max_input_tokens=20_000))
        tokenizer = object()
        for rows, estimate in ((1, 14_000), (1, 15_001), (3, 19_400)):
            with self.subTest(rows=rows, estimate=estimate):
                prepared = one_shot.PreparedTable([], {}, rows)
                with patch.object(one_shot, 'input_upper', return_value=estimate):
                    request = prepared.first_request(budget, tools=[], tokenizer=tokenizer)
                    self.assertEqual(request['max_tokens'], 8192)
                    limited = prepared.first_request(budget, tools=[], tokenizer=tokenizer, output_cap=4096)
                    self.assertEqual(limited['max_tokens'], 4096)
        with patch.object(one_shot, 'input_upper', return_value=20_001):
            with self.assertRaisesRegex(ToolLoopBudgetExceeded, '^input_cap$'):
                prepared.first_request(budget, tools=[], tokenizer=tokenizer)

    def test_followup_above_old_input_cap_scales_with_physical_rows(self):
        budget = ToolLoopBudget(SimpleNamespace())
        for tokenizer, estimate in ((object(), 19_400), (None, 38_800)):
            with self.subTest(tokenizer=bool(tokenizer)):
                kwargs = dict(tools=[], tokenizer=tokenizer, used_group_tokens=20_000,
                              stage='repair', first_input_measurement=(10_000, 20_000))
                with patch.object(one_shot, 'input_upper', return_value=estimate):
                    request = one_shot.PreparedTable([], {}, 3).first_request(budget, **kwargs)
                    self.assertEqual(request['max_tokens'], 5_600)
                    with self.assertRaisesRegex(ToolLoopBudgetExceeded, '^cumulative_input_cap$'):
                        one_shot.PreparedTable([], {}, 2).first_request(budget, **kwargs)

    def test_first_request_without_tokenizer_accepts_sample_window_scale(self):
        # SAMPLE-DONE-r2: the projected rule and KB windows alone used 21,660 UTF-8 bytes.
        content = '原' * (21_660 // 3)
        prepared = one_shot.PreparedTable([('rules', dict(role='user', content=content))], {}, 1)
        budget = ToolLoopBudget(SimpleNamespace(skill_tool_loop_max_input_tokens=84_000))
        request = prepared.first_request(budget, tools=[])
        self.assertGreater(request['input_tokens'], one_shot.GROUP_TOKENS_PER_ROW)
        self.assertEqual(request['max_tokens'], one_shot.FIRST_OUTPUT_CAP)
        self.assertEqual(sum(request['input_breakdown'].values()), request['input_tokens'])
        budget.max_input = request['input_tokens'] - 1
        with self.assertRaisesRegex(ToolLoopBudgetExceeded, '^input_cap$'):
            prepared.first_request(budget, tools=[])

    def test_followup_calibration_keeps_context_cost_and_group_caps(self):
        prepared = one_shot.PreparedTable([('rows', dict(role='user', content='row'))], {}, 2)
        for estimate, context_cap, charged, tokenizer, reason in (
            (20_001, 20_000, 0, None, 'input_cap'),
            (20_001, 20_000, 0, object(), 'input_cap'),
            (20_001, 60_000, 19_999, None, 'cumulative_input_cap'),
        ):
            with self.subTest(estimate=estimate, context_cap=context_cap, charged=charged, tokenizer=bool(tokenizer)):
                budget = ToolLoopBudget(SimpleNamespace(skill_tool_loop_max_input_tokens=context_cap))
                with patch.object(one_shot, 'input_upper', return_value=estimate):
                    with self.assertRaisesRegex(ToolLoopBudgetExceeded, f'^{reason}$'):
                        prepared.first_request(budget, tools=[], tokenizer=tokenizer, stage='repair',
                            used_group_tokens=charged, first_input_measurement=(1, 2))

    def test_first_request_rejects_invalid_calibration_measurements(self):
        prepared = one_shot.PreparedTable([('rows', dict(role='user', content='row'))], {}, 1)
        budget = ToolLoopBudget(SimpleNamespace())
        for invalid in (0, -1, True, 1.0, '1', None):
            for measurement in ((invalid, 10), (10, invalid)):
                with self.subTest(measurement=measurement):
                    with self.assertRaisesRegex(ValueError, '^table_one_shot_input_calibration_invalid$'):
                        prepared.first_request(budget, tools=[], stage='repair', first_input_measurement=measurement)

    def test_legacy_first_messages_byte_identical_to_main(self):
        acc = TableRowAccumulator(run_id='run', item_contract=declaration(version()))
        bound = bind_table_input(acc, obj(), conn=None, user_id='u', budget=ToolLoopBudget(SimpleNamespace()),
                                 steps=[], version_id='sv')
        first = [dict(role='system', content=item_prompt(acc.item_contract, allow_cell_refs=acc.allow_cell_refs)),
                 bound]
        self.assertEqual(sha256(json.dumps(first, ensure_ascii=False).encode()).hexdigest(),
            'ae194e3482f0946136f7c6edb91f7d2c1a73d897d77b60283ad4fdec173a19c7')

    def test_one_shot_requires_marked_batch_with_frozen_columns(self):
        binding = dict(parent_run_id='parent', item_key='one')
        plain = table_host_input(None, 'run', '合成输入')
        meta = version()
        self.assertFalse(one_shot.enabled(meta, obj(), binding))
        meta['skill_config']['table_execution'] = one_shot.MODE
        self.assertTrue(one_shot.enabled(meta, obj(), binding))
        self.assertFalse(one_shot.enabled(meta, plain, binding))
        self.assertFalse(one_shot.enabled(meta, obj(), None))
        self.assertFalse(one_shot.enabled(meta, obj(), dict(binding, kind='workspace_trial')))

    def run_fixture(self, source, meta):
        journal = {}

        class Checkpoint:
            def __init__(self, *_):
                pass

            def read(self):
                return deepcopy(journal)

            def save(self, state):
                journal.update(json.loads(json.dumps(state)))

        self.enterContext(patch('app.services.workflow_v2_iteration_store.TableOneShotCheckpoint', Checkpoint))
        self.enterContext(patch('app.services.workflow_v2_iteration_store.executor_lock', return_value=nullcontext(True)))

        def invoke(model):
            steps = []
            acc = TableRowAccumulator(run_id='run', item_contract=declaration(meta))
            ctx = SimpleNamespace(run_id='run', user_id='actor', is_admin=False, kb_scope=None)
            dispatch = SandboxDispatchContext(session=None, host_conn=SimpleNamespace(commit=lambda: None),
                warnings=[], trace_steps=steps, emit=lambda *a: None, strategy={}, version_meta=meta)
            return one_shot.run(acc, source, binding=dict(parent_run_id='parent', item_key='one'),
                run_ctx=ctx, dispatch=dispatch, budget=ToolLoopBudget(SimpleNamespace()), steps=steps,
                revalidate=lambda: source, call_model=model, kwargs={}, cancelled=lambda: False,
                original_input=source, progress=lambda *a, **kw: None)

        return invoke, journal

    @staticmethod
    def send(messages, schemas, kwargs, *, target=None, **payload_fields):
        payload = dict(messages=messages, tools=schemas, max_tokens=kwargs['max_tokens'], **payload_fields)
        kwargs['prepare_payload'](target or SimpleNamespace(), payload)
        kwargs['before_dispatch']()
        ACTIVE_TOOL_LOOP_BUDGET.get().input_sent(messages)
        return [json.loads(message['content']) for message in messages if message['role'] == 'user']

    @staticmethod
    def row(check_id, data, reason='【未见可疑】已核对原表'):
        original = next(body['table_originals'][0] for body in data if 'table_originals' in body)
        return dict(cells=dict(check_id=check_id, conclusion_code='no_concern', conclusion='未发现问题',
            reason=reason, recommendation=''), basis=[dict(source_ref=original['source_ref'], quote=original['text'])])

    @staticmethod
    def jsonl_line(row):
        return json.dumps({**row['cells'], 'basis': row['basis']}, ensure_ascii=False)

    @classmethod
    def submitted(cls, rows, **outer):
        text = '\n'.join(cls.jsonl_line(row) for row in rows) if isinstance(rows, list) else rows
        return dict(usage=dict(prompt_tokens=1200, completion_tokens=160), tool_calls=[
            dict(function=dict(name='append_table_rows', arguments=json.dumps(dict(rows_jsonl=text, **outer))))])

    def test_repair_explains_missing_basis_and_previously_rejected_citations(self):
        source, meta = fixture([{'项目': '合成记录'}], [
            check('c1', '资料核对', '按资料核对',
                no_concern_basis_roles=['object_original', 'reference_original']),
            check('c2', '原表核对', '按原表核对')])
        invoke, _ = self.run_fixture(source, meta)
        rejected_quote = '错误摘录' * 15

        def model(messages, schemas, **kwargs):
            data = self.send(messages, schemas, kwargs)
            original, = next(body['table_originals'] for body in data if 'table_originals' in body)
            rule_refs = [hit['source_ref'] for body in data if body.get('tool') == 'read_skill_rules'
                         for hit in body['results']]
            hints = next((body for body in data if 'repair' in body), None)
            if hints is None:
                row = self.row('c1', data)
                row['cells']['conclusion'] = '合成首判结论'
                row['basis'].extend([dict(source_ref=rule_refs[0], quote=rejected_quote),
                                     dict(source_ref='src-unknown', quote='错误编号的摘录')])
                invalid = self.row('c2', data)
                invalid['cells']['conclusion'] = ''
                return self.submitted([row, invalid])
            c1, c2 = hints['repair']
            self.assertIn('缺少本项规范资料原文依据', c1['gaps'])
            self.assertEqual(c1['rejected_basis'], [
                dict(source_ref=rule_refs[0], reason=one_shot.CITATION_CORRECTION_REASONS[
                    'quote_not_actually_sent'], quote_preview=rejected_quote[:40]),
                dict(source_ref='src-unknown', reason=one_shot.CITATION_CORRECTION_REASONS[
                    'source_ref_unknown'], quote_preview='错误编号的摘录'),
            ])
            self.assertEqual(hints['shared_delivered_refs'],
                {'one': {'原表': [original['source_ref']], '技能规则': rule_refs}})
            self.assertEqual(c1['delivered_refs'], {})
            self.assertEqual(c2['delivered_refs'], {})
            self.assertIn('逐字摘录', hints['notice'])
            self.assertNotIn('合成首判结论', str(hints))
            self.assertNotIn(rejected_quote, str(hints))
            self.assertIn('该项提交格式不合格', c2['gaps'])
            return self.submitted([self.row('c1', data), self.row('c2', data)])

        invoke(model)

    def test_normalized_submission_still_qualifies_evidence(self):
        source, meta = fixture([{'状态': '合格'}],
            [check('c1', '有效出处', '核对'), check('c2', '未知出处', '核对'),
             check('c3', '缺少出处', '核对')])
        meta['skill_config']['table_execution'] = 'one_shot/v1'
        invoke, journal = self.run_fixture(source, meta)

        def model(messages, schemas, **kwargs):
            data = self.send(messages, schemas, kwargs)
            if any('repair' in body for body in data):
                return self.submitted([])
            first = self.row('c1', data)
            first['cells']['object_id'] = 'one'
            forged = self.row('c2', data)
            forged['basis'][0]['source_ref'] = 'never-delivered'
            missing = self.row('c3', data)
            missing['basis'] = []
            lines = [self.jsonl_line(first), self.jsonl_line(forged)[1:], self.jsonl_line(missing)]
            return self.submitted('\n'.join(lines), basis=first['basis'])

        result = invoke(model)
        first = journal['calls']['first']
        self.assertEqual(first['status'], 'received')
        self.assertEqual(first['repaired_lines'], 1)
        self.assertEqual(result['trace']['table_one_shot']['repaired_lines'], 1)
        self.assertEqual(first['response'][0]['cells']['object_id'], 'one')
        self.assertEqual(set(first['response'][0]), {'cells', 'basis'})
        self.assertEqual(len(first['response']), 3)
        items = {item['check_id']: item for item in result['output_object']['items']}
        self.assertEqual(items['c1']['conclusion_code'], 'no_concern')
        self.assertTrue(items['c1']['basis'])
        for check_id in ('c2', 'c3'):
            self.assertEqual(items[check_id]['conclusion_code'], 'manual_required')
            self.assertEqual(items[check_id]['basis'], [])

    def test_one_shot_basis_ignores_null_pages_without_weakening_source_checks(self):
        expected = {
            'reference_null_page': None,
            'reference_wrong_page': 'source_page_mismatch',
            'cell_null_page': None,
            'cell_same_source': None,
            'cell_same_object_other_row': None,
            'cell_wrong_page': 'invalid_basis_claim',
            'cell_other_source': 'invalid_basis_claim',
            'cell_other_object': 'invalid_basis_claim',
            'cell_unknown': 'invalid_basis_claim',
            'reference_unknown': 'source_ref_unknown',
            'reference_unsent': 'quote_not_actually_sent',
        }
        source, meta = fixture([{'状态': '合格'}, {'状态': '合格'}],
            [check(check_id, check_id, '核对') for check_id in expected])
        prepared = self.prepare(source, meta)
        messages = self.request(prepared)['messages']
        self.budget.input_sent(messages)
        data = [json.loads(message['content']) for message in messages if message['role'] == 'user']
        originals = next(body['table_originals'] for body in data if 'table_originals' in body)
        first, second = [original['source_ref'] for original in originals]
        rule = next(w for w in self.acc.registry.delivery_windows.values()
                    if w['source'].get('channel') == 'read_skill_rules')
        reference = dict(source_ref=rule['source_ref'], quote=rule['text'])
        unsent = self.acc.registry.mint(document_id='unsent', document_name='未送达的合成资料',
            locator_kind='chunk', chunk_id='unsent', usage='citation', runtime_owner='tool_runtime',
            channel='read_skill_rules', origin_run_id='run', excerpt='合成规范', delivery_window=(0, 4))
        self.acc.registry.return_window(unsent.source_ref)
        first_window = next(w for w in self.acc.registry.delivery_windows.values()
                            if w['source'].get('row') == 2 and w['source']['source_kind'] == 'table_object')
        other_object = dict(first_window['source'], source_ref='foreign', object_id='other',
                            table_ref=dict(first_window['source']['table_ref'], item_key='other'))
        self.acc.registry.prepare_window('foreign', start=0, end=first_window['end'],
            text=first_window['text'], source=other_object)
        self.acc.registry.return_window('foreign')
        self.acc.registry.send_window('foreign', 0, first_window['text'])
        claims = {
            'reference_null_page': [dict(cell_ref='c1'), dict(reference, page_no=None)],
            'reference_wrong_page': [dict(cell_ref='c1'), dict(reference, page_no=99)],
            'cell_null_page': [dict(cell_ref='c1', page_no=None)],
            'cell_same_source': [dict(cell_ref='c1', source_ref=first, page_no=None)],
            'cell_same_object_other_row': [dict(cell_ref='c1', source_ref=second, page_no=None)],
            'cell_wrong_page': [dict(cell_ref='c1', source_ref=first, page_no=99)],
            'cell_other_source': [dict(cell_ref='c1', source_ref=rule['source_ref'], page_no=None)],
            'cell_other_object': [dict(cell_ref='c1', source_ref='foreign', page_no=None)],
            'cell_unknown': [dict(cell_ref='c999', source_ref=first, page_no=None)],
            'reference_unknown': [dict(cell_ref='c1'), dict(reference, source_ref='unknown', page_no=None)],
            'reference_unsent': [dict(cell_ref='c1'), dict(source_ref=unsent.source_ref, quote='合成规范', page_no=None)],
        }
        rows = [dict(self.row(check_id, data), basis=basis) for check_id, basis in claims.items()]
        parsed, _ = one_shot._submission(self.submitted(rows))
        checkpoint_rows = deepcopy(parsed)
        pairs = {('one', check_id) for check_id in expected}
        one_shot._apply_call(dict(response=parsed), self.acc, pairs)
        self.assertEqual(parsed, checkpoint_rows)
        self.assertEqual(self.acc.item_rows.keys(), pairs)
        for check_id, expected_rejection in expected.items():
            with self.subTest(check_id=check_id):
                item = self.acc.item_rows['one', check_id]
                self.assertEqual(item['conclusion_code'], 'manual_required' if expected_rejection else 'no_concern')
                self.assertEqual([r['code'] for r in item['rejected_citations']],
                                 [expected_rejection] if expected_rejection else [])
                if expected_rejection is None:
                    self.assertEqual({b['role'] for b in item['basis']},
                        {'object_original', 'reference_original'} if check_id == 'reference_null_page'
                        else {'object_original'})
                    self.assertEqual({b['row'] for b in item['basis'] if b['role'] == 'object_original'}, {2})

    def test_one_shot_prompt_separates_cell_and_reference_basis(self):
        prompt = item_prompt(declaration(version()), one_shot=True)
        self.assertIn('单元格依据只写 {"cell_ref":"c编号"}', prompt)
        self.assertIn('页码不知道就省略page_no', prompt)

    def test_jsonl_respects_lf_and_rejects_non_strict_or_incomplete_lines(self):
        data = [dict(table_originals=[dict(source_ref='s1', text='原文')])]
        good = self.row('c1', data, '【未见可疑】第一行\n第二行\u2028续')
        bad = self.row('c2', data)
        line = self.jsonl_line(bad)
        incomplete = {**bad['cells']}
        for discarded in (
            line[:-1] + ', "check_id": "c1"}',
            line[1:-1] + ', "check_id": "c1"',
            line.replace('"source_ref":', '"source_ref": "duplicate", "source_ref":'),
            line.replace('"原文"', 'NaN'),
            line.replace('"原文"', '"\\ud800"'),
            line.replace('"check_id":', '"check_id:'),
            line.replace('"原文"', '"原文\n续"'),
            json.dumps(incomplete),
            json.dumps(dict(basis=bad['basis'])),
            json.dumps([line]),
        ):
            with self.subTest(discarded=discarded):
                response = self.submitted('\n'.join([discarded, self.jsonl_line(good)]), basis=bad['basis'])
                self.assertEqual(one_shot._submission(response), ([good], 0))
                self.assertEqual(one_shot._submission(dict(response, finish_reason='length')), (None, 0))

        bad['basis'][0]['page_no'] = 1
        conflicting_type = deepcopy(bad)
        conflicting_type['basis'][0]['page_no'] = True
        self.assertEqual(one_shot._submission(self.submitted([good, bad, conflicting_type, bad])), ([good], 0))

    def test_jsonl_repairs_only_missing_line_boundary_brackets(self):
        data = [dict(table_originals=[dict(source_ref='s1', text='原文')])]
        row = self.row('c1', data)
        line = self.jsonl_line(row)
        cases = {
            'missing_start': line[1:],
            'missing_end': line[:-1],
            'missing_both': line[1:-1],
            'missing_basis_end_before_brace': line[:-2] + '}',
            'missing_basis_and_object_end': line[:-2],
            'missing_empty_basis_and_object_end': self.jsonl_line(dict(row, basis=[]))[:-2],
        }
        for case, broken in cases.items():
            with self.subTest(case=case):
                expected = dict(row, basis=[]) if case.startswith('missing_empty') else row
                self.assertEqual(one_shot._submission(self.submitted(' \t' + broken + '\r')), ([expected], 1))

    def test_round_four_shape_with_nine_missing_open_braces(self):
        checks = [f'c{i}' for i in range(1, 10)]
        source, meta = fixture([{'状态': '合格'}], [check(c, c, '核对原表') for c in checks])
        invoke, journal = self.run_fixture(source, meta)

        def model(messages, schemas, **kwargs):
            data = self.send(messages, schemas, kwargs)
            lines = [self.jsonl_line(self.row(c, data))[1:] for c in checks]
            return self.submitted('\n'.join(lines))

        result = invoke(model)
        audit = result['trace']['table_one_shot']
        self.assertEqual(audit['repaired_lines'], 9)
        self.assertEqual(audit['attempts'][0]['repaired_lines'], 9)
        self.assertEqual(list(journal['calls']), ['first'])
        self.assertEqual(journal['calls']['first']['repaired_lines'], 9)
        self.assertEqual(result['output_object']['completion']['resolved_pairs'], 9)
        self.assertTrue(all(item['basis'] for item in result['output_object']['items']))

    def test_conflicts_and_wrong_object_leave_only_affected_checks_for_repair(self):
        checks = ['conflict', 'wrong-object', 'kept']
        source, meta = fixture([{'状态': '合格'}], [check(c, c, '核对') for c in checks])
        invoke, journal = self.run_fixture(source, meta)

        def respond(messages, schemas, **kwargs):
            data = self.send(messages, schemas, kwargs)
            if repair := next((body['repair'] for body in data if 'repair' in body), None):
                self.assertEqual([row['check_id'] for row in repair], checks[:2])
                return self.submitted([self.row(c, data) for c in checks[:2]])
            first, wrong, kept = [self.row(c, data) for c in checks]
            wrong['cells']['object_id'] = 'other'
            conflict = self.row('conflict', data, '【未见可疑】与上一行不同')
            return self.submitted([first, wrong, kept, conflict, first, kept])

        result = invoke(respond)['output_object']
        first = journal['calls']['first']['response']
        self.assertEqual([row['cells']['check_id'] for row in first], checks[1:])
        self.assertEqual(first[0]['cells']['object_id'], 'other')
        self.assertEqual(result['completion']['resolved_pairs'], 3)

    def test_unparseable_tool_arguments_saved_only_in_checkpoint(self):
        source, meta = fixture([{'状态': '合格'}], [check('c1', '范围', '核对')])
        meta['skill_config']['table_execution'] = 'one_shot/v1'
        invoke, journal = self.run_fixture(source, meta)
        raw = json.dumps(dict(rows_jsonl='not-a-row-' + 'x' * 9000))

        def model(messages, schemas, **kwargs):
            self.send(messages, schemas, kwargs)
            return dict(tool_calls=[dict(function=dict(name='append_table_rows', arguments=raw))])

        result = invoke(model)
        call = journal['calls']['first']
        self.assertEqual(call['status'], 'unparseable')
        self.assertIsNone(call['response'])
        saved, = call['raw_tool_calls']
        self.assertEqual(saved['name'], 'append_table_rows')
        self.assertEqual(saved['arguments'], raw[:8192])
        self.assertEqual(saved['arguments_length'], len(raw))
        self.assertNotIn('not-a-row-', json.dumps(result))

    def test_repair_reauthorizes_exact_source_restored_from_checkpoint(self):
        source, meta = fixture([{'合成列': '7'}], [
            check('c', '范围', '按原表核对', no_concern_basis_roles=['object_original', 'reference_original'])],
            enabled=[one_shot.SEARCH_TOOL])
        invoke, journal = self.run_fixture(source, meta)
        exact = one_shot.kb.CanonicalDocumentScope('doc', 'parse', 'projection')
        scope = SimpleNamespace(canonical_scopes=(exact,), approved_derived_scopes=(), seed_scopes=(),
                                denied_requested_ids=(), authoritative_doc_title=lambda _: '合成规范')
        excerpt = '合成参考的唯一原文。'
        hit = dict(doc_id='doc', chunk_id='a', exact_evidence_scope=asdict(exact))
        opened = dict(hit, page_no=1, text=excerpt, evidence_text_hash=sha256(excerpt.encode()).hexdigest())

        def first(messages, schemas, **kwargs):
            data = self.send(messages, schemas, kwargs)
            self.assertIn(excerpt, str(data))
            return self.submitted([self.row('unrequested', data)])

        with patch.object(one_shot, 'resolve_run_doc_ids', return_value=['doc']), \
                patch.object(one_shot.kb, 'search', return_value=SimpleNamespace(
                    resolved_scope=scope, receipt={}, candidates=[hit])), \
                patch.object(one_shot.kb, 'open_canonical_children', return_value=[opened]), \
                patch.object(one_shot, 'ordered_children', return_value=[]), \
                patch.object(one_shot, '_repair_material', side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                invoke(first)
        self.assertEqual(journal['calls']['first']['status'], 'received')
        self.assertNotIn('repair', journal['calls'])
        saved = deepcopy(journal)
        new_projection = one_shot.kb.CanonicalDocumentScope('doc', 'parse', 'new-projection')

        def repair(messages, schemas, **kwargs):
            data = self.send(messages, schemas, kwargs)
            self.assertNotIn(excerpt, str(data))
            hint, = next(body['repair'] for body in data if 'repair' in body)
            self.assertNotIn('知识库', hint['delivered_refs'])
            self.assertIn(dict(check_input_gaps={'c': ['reference_original_unavailable']}), data)
            return self.submitted([self.row('c', data)])

        for live_scopes in ((), (new_projection,)):
            with self.subTest(live_scopes=live_scopes):
                journal.clear()
                journal.update(deepcopy(saved))
                live = SimpleNamespace(canonical_scopes=live_scopes, approved_derived_scopes=(), seed_scopes=())
                with patch.object(one_shot.kb, 'resolve_retrieval_scope', return_value=live) as authorize:
                    result = invoke(repair)
                self.assertEqual({call.args[2].requested_doc_ids for call in authorize.call_args_list}, {('doc',)})
                item, = result['output_object']['items']
                self.assertEqual(item['conclusion_code'], 'manual_required')
                self.assertIn('reference_original_unavailable', item['gap_reasons'])
                served, = result['trace']['knowledge_grounding_audit']['served_sources']
                self.assertEqual(served['document_id'], 'doc')

    def test_unavailable_search_is_scoped_in_repair_and_final_item_notes(self):
        source, meta = fixture([{'合成列': '7'}], [
            check('dependent', '须对照原文', '按资料核对',
                no_concern_basis_roles=['object_original', 'reference_original']),
            check('independent', '原表可核', '按原表核对'),
            check('empty', '检索空命中', '按原表核对')], enabled=[one_shot.SEARCH_TOOL])
        invoke, _ = self.run_fixture(source, meta)
        missing = {'dependent': ['reference_search_unavailable'], 'independent': ['reference_search_unavailable']}

        def respond(messages, schemas, **kwargs):
            data = self.send(messages, schemas, kwargs)
            if not any('repair' in body for body in data):
                return self.submitted([self.row('independent', data), self.row('empty', data)])
            self.assertIn(dict(check_input_gaps={'dependent': missing['dependent']}), data)
            return self.submitted([self.row('dependent', data)])

        with patch.object(one_shot, '_prepare_kb', return_value=([], deepcopy(missing))):
            result = invoke(respond)
        dependent, independent, empty = result['output_object']['items']
        self.assertEqual(dependent['conclusion_code'], 'manual_required')
        self.assertIn('reference_search_unavailable', dependent['gap_reasons'])
        self.assertIn('资料检索暂不可用', dependent['reason'])
        self.assertEqual(independent['conclusion_code'], 'no_concern')
        self.assertFalse(independent['gap_reasons'])
        self.assertIn('资料检索暂不可用', independent['reason'])
        self.assertEqual(empty['reason'], '【未见可疑】已核对原表')

    def test_frozen_reference_access_gap_reaches_first_repair_and_ledger(self):
        from app.services.reference_readiness_service import gap

        code = 'reference_access_denied'
        for revoked in (True, False):
            with self.subTest(revoked=revoked):
                source, meta = fixture([{'合成列': '7'}], [
                    check('dependent', '须对照原文', '按资料核对',
                        no_concern_basis_roles=['object_original', 'reference_original']),
                    check('independent', '原表可核', '按原表核对'),
                ], enabled=[one_shot.SEARCH_TOOL])
                meta['_unavailable_references'] = [gap(dict(doc_id='doc'), code)] if revoked else []
                invoke, _ = self.run_fixture(source, meta)
                requests = []

                def respond(messages, schemas, **kwargs):
                    data = self.send(messages, schemas, kwargs)
                    requests.append(data)
                    repair = any('repair' in body for body in data)
                    return self.submitted([self.row('dependent' if repair else 'independent', data)])

                scope = SimpleNamespace(denied_requested_ids=(), canonical_scopes=())
                empty = SimpleNamespace(resolved_scope=scope, receipt={}, candidates=[])
                with patch.object(one_shot, 'resolve_run_doc_ids', return_value=[] if revoked else ['doc']), \
                     patch.object(one_shot.kb, 'search', return_value=empty) as search:
                    ledger = invoke(respond)['output_object']
                dependent, independent = ledger['items']
                self.assertEqual(dependent['conclusion_code'], 'manual_required')
                self.assertEqual(independent['conclusion_code'], 'no_concern')
                self.assertFalse(independent['gap_reasons'])
                self.assertEqual(ledger['completion']['resolved_pairs'], 1)
                first, repair = [[body['check_input_gaps'] for body in data if 'check_input_gaps' in body]
                                 for data in requests]
                if revoked:
                    self.assertIn(code, dependent['gap_reasons'])
                    self.assertIn(code, ledger['evidence_floor']['findings'][0]['gap_reasons'])
                    self.assertEqual(first, [{'dependent': [code], 'independent': [code]}])
                    self.assertEqual(repair, [{'dependent': [code]}])
                    self.assertIn('当前账号无权访问', dependent['reason'])
                    self.assertIn('当前账号无权访问', independent['reason'])
                    search.assert_not_called()
                else:
                    self.assertNotIn(code, dependent['gap_reasons'])
                    self.assertEqual(independent['reason'], '【未见可疑】已核对原表')
                    self.assertFalse(first or repair)
                    self.assertEqual(search.call_count, 2)

    def test_one_bad_eight_good_share_the_repair_and_optional_review_slot(self):
        checks = [f'c{i}' for i in range(1, 10)]
        source, meta = fixture([{'合成列': '7'}], [check(c, c, '核对原表') for c in checks])
        meta['skill_config']['table_one_shot_reviewer'] = True
        invoke, journal = self.run_fixture(source, meta)
        snapshots = []
        apply = one_shot._apply_call

        def capture(call, rows, targets):
            apply(call, rows, targets)
            snapshots.append(deepcopy(rows.item_rows))

        def respond(messages, schemas, **kwargs):
            params = schemas[0]['function']['parameters']
            self.assertEqual(params['required'], ['rows_jsonl'])
            self.assertEqual(set(params['properties']), {'rows_jsonl'})
            self.assertEqual(params['properties']['rows_jsonl']['type'], 'string')
            self.assertIn('rows_jsonl', messages[0]['content'])
            data = self.send(messages, schemas, kwargs)
            if not any('repair' in body for body in data):
                lines = [self.jsonl_line(self.row(c, data)) for c in checks]
                lines[4] = lines[4].split('"quote": "', 1)[0] + '"quote": "截断在字符串中'
                return self.submitted('\n'.join(lines))
            self.assertEqual([r['check_id'] for body in data for r in body.get('repair', [])], [checks[4]])
            fixed = self.jsonl_line(self.row(checks[4], data))[:-1]
            out_of_scope = self.jsonl_line(self.row(checks[0], data, '【未见可疑】补救越界改写'))
            return self.submitted('\n'.join([fixed, out_of_scope]))

        with patch.object(one_shot, '_apply_call', side_effect=capture):
            result = invoke(respond)
        audit = result['trace']['table_one_shot']
        self.assertEqual([(call['stage'], call['repaired_lines']) for call in audit['attempts']],
                         [('first', 0), ('repair', 1)])
        self.assertEqual(audit['repaired_lines'], 1)
        self.assertEqual(journal['calls']['repair']['repaired_lines'], 1)
        self.assertEqual(len(snapshots[0]), 8)
        self.assertEqual({pair: snapshots[1][pair] for pair in snapshots[0]}, snapshots[0])
        self.assertEqual(result['output_object']['completion']['resolved_pairs'], 9)

    def test_model_not_checked_joins_one_repair_without_retrying_input_gaps(self):
        checks = ['check_3', 'check_7', 'check_8', 'field_gap', 'reference_gap', 'done']
        source, meta = fixture([{'合成列': '7'}], [check(c, c, '核对原表') for c in checks],
            enabled=[one_shot.SEARCH_TOOL], gaps=[dict(field='缺值列', reason='合成输入缺值')])
        source['check_fields'] = {c: ['缺值列' if c == 'field_gap' else '合成列'] for c in checks}
        invoke, journal = self.run_fixture(source, meta)
        repair_hints = []
        first_items = {}
        select_targets = one_shot._pair_targets

        def capture_first_items(table_rows, pairs, prepared):
            first_items.update(deepcopy(table_rows.item_rows))
            return select_targets(table_rows, pairs, prepared)

        def unchecked(check_id, data, reason='首判未完成核对'):
            row = self.row(check_id, data)
            row['cells'].update(conclusion_code='not_checked', conclusion='未检查',
                reason='【未检查】' + reason, recommendation='继续核对本项')
            return row

        def respond(messages, schemas, **kwargs):
            data = self.send(messages, schemas, kwargs)
            hints = [hint for body in data for hint in body.get('repair', [])]
            if hints:
                repair_hints.extend(hints)
                return self.submitted([unchecked(c, data, '补救后仍未完成核对') if c == 'check_8'
                    else self.row(c, data) for c in [hint['check_id'] for hint in hints]])
            missing_basis = self.row('check_7', data)
            missing_basis['basis'] = []
            return self.submitted([missing_basis, self.row('done', data), *(
                unchecked(c, data) for c in ('check_3', 'check_8', 'field_gap', 'reference_gap'))])

        with patch.object(one_shot, '_prepare_kb', return_value=([], {
                    'reference_gap': ['reference_original_unavailable']})), \
             patch.object(one_shot, '_pair_targets', side_effect=capture_first_items):
            result = invoke(respond)

        self.assertEqual(journal['calls']['first']['status'], 'received')
        for check_id in ('check_3', 'check_8'):
            item = first_items['one', check_id]
            self.assertEqual((item['conclusion_code'], item['gap_reasons']), ('not_checked', ['not_checked']))
        self.assertIn('input_gap', first_items['one', 'field_gap']['gap_reasons'])
        self.assertEqual([hint['check_id'] for hint in repair_hints], ['check_3', 'check_7', 'check_8'])
        self.assertIn('首判未给出结论', repair_hints[0]['gaps'][0])
        self.assertEqual(list(journal['calls']), ['first', 'repair'])
        self.assertEqual(journal['calls']['repair']['pairs'], [
            ['one', 'check_3', ['not_checked']], ['one', 'check_7', ['object_original_basis_missing']],
            ['one', 'check_8', ['not_checked']],
        ])
        self.assertEqual(invoke(respond), result)
        ledger = result['output_object']
        items = {item['check_id']: item for item in ledger['items']}
        self.assertEqual(items['check_3']['conclusion_code'], 'no_concern')
        self.assertTrue(items['check_3']['basis'])
        self.assertEqual(items['check_7']['conclusion_code'], 'no_concern')
        self.assertEqual(items['check_8']['conclusion_code'], 'not_checked')
        self.assertEqual(items['check_8']['reason'], '【未检查】补救后仍未完成核对')
        self.assertEqual(items['field_gap']['conclusion_code'], 'not_checked')
        self.assertEqual(items['reference_gap']['conclusion_code'], 'not_checked')
        self.assertEqual(ledger['completion']['correction_counts']['not_checked'],
            dict(offered=2, attempts=2, successes=1))

    def _no_tokenizer_repair_fixture(self, *, first_usage, repair_model='fixture-a'):
        checks = [f'c{i}' for i in range(1, 10)]
        source, meta = fixture([{'合成列': '7'}, {'合成列': '8'}],
            [check(c, c, '核对原表') for c in checks])
        meta['skill_config']['table_one_shot_reviewer'] = True
        invoke, journal = self.run_fixture(source, meta)
        dispatched = []

        def respond(messages, schemas, **kwargs):
            model = repair_model if dispatched else 'fixture-a'
            # Pad the simulated transport to the frozen first-request byte estimate.
            data = self.send(messages, schemas, kwargs, model=model, metadata={'fixture': 'a' * 34_386})
            repair = [target for body in data for target in body.get('repair', [])]
            dispatched.append('repair' if repair else 'first')
            if repair:
                self.assertEqual([target['check_id'] for target in repair], [checks[-1]])
                return self.submitted([self.row(checks[-1], data)])
            bad = self.row(checks[-1], data)
            bad['basis'][0]['quote'] = '伪造的原文'
            response = self.submitted([self.row(c, data) for c in checks[:-1]] + [bad])
            response.pop('usage')
            if first_usage is not None:
                response['usage'] = first_usage
            return response

        return invoke, journal, respond, dispatched

    def _pause_before_repair(self, invoke, respond, journal):
        with patch.object(one_shot, '_repair_material', side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                invoke(respond)
        self.assertEqual(list(journal['calls']), ['first'])
        self.assertEqual(journal['calls']['first']['status'], 'received')

    def test_no_tokenizer_repair_uses_first_provider_input_measurement(self):
        invoke, _, respond, dispatched = self._no_tokenizer_repair_fixture(
            first_usage=dict(prompt_tokens=13_400, completion_tokens=500))
        result = invoke(respond)
        self.assertEqual(dispatched, ['first', 'repair'])
        audit = result['trace']['table_one_shot']
        first, repair = audit['attempts']
        self.assertEqual(audit['physical_rows'], 2)
        first_upper = first['input_estimate']
        self.assertGreater(first_upper, 40_000)
        remaining = 30_000 - first['charged_tokens']
        self.assertGreater(repair['input_estimate'], remaining)
        self.assertEqual(repair['input_calibration']['ratio'], 13_400 / first_upper)
        estimated = (13_400 * repair['input_estimate'] + first_upper - 1) // first_upper
        self.assertEqual(repair['input_calibration']['input_estimate'], estimated)
        self.assertEqual(repair['output_reserved'], remaining - estimated)
        self.assertEqual(result['output_object']['completion']['resolved_pairs'], 9)

    def test_no_tokenizer_repair_without_first_usage_is_still_blocked(self):
        invoke, _, respond, dispatched = self._no_tokenizer_repair_fixture(first_usage=None)
        result = invoke(respond)
        self.assertEqual(dispatched, ['first'])
        first, = result['trace']['table_one_shot']['attempts']
        self.assertIsNone(first['input_tokens'])
        self.assertNotIn('input_calibration', first)
        self.assertEqual(result['output_object']['completion']['resolved_pairs'], 8)

    def test_no_tokenizer_repair_with_zero_prompt_tokens_is_charged_conservatively_and_blocked(self):
        invoke, _, respond, dispatched = self._no_tokenizer_repair_fixture(
            first_usage=dict(prompt_tokens=0, completion_tokens=500))
        result = invoke(respond)
        self.assertEqual(dispatched, ['first'])
        first, = result['trace']['table_one_shot']['attempts']
        self.assertIsNone(first['input_tokens'])
        self.assertEqual(first['charged_tokens'], first['input_estimate'] + 500)
        self.assertEqual(result['output_object']['completion']['resolved_pairs'], 8)

    def test_resumed_repair_reuses_new_checkpoint_calibration_only_for_the_same_model(self):
        for repair_model in ('fixture-a', 'fixture-b'):
            with self.subTest(repair_model=repair_model):
                invoke, journal, respond, dispatched = self._no_tokenizer_repair_fixture(
                    first_usage=dict(prompt_tokens=13_400, completion_tokens=500), repair_model=repair_model)
                self._pause_before_repair(invoke, respond, journal)
                saved = deepcopy(journal['calls']['first'])
                result = invoke(respond)
                self.assertIs(saved['input_estimate_is_byte_upper'], True)
                self.assertEqual(saved['model'], 'fixture-a')
                self.assertEqual(journal['calls']['first'], saved)
                attempts = result['trace']['table_one_shot']['attempts']
                if repair_model == saved['model']:
                    self.assertEqual(dispatched, ['first', 'repair'])
                    self.assertEqual(attempts[1]['input_calibration']['ratio'], 13_400 / saved['input_estimate'])
                    self.assertEqual(result['output_object']['completion']['resolved_pairs'], 9)
                else:
                    self.assertEqual(dispatched, ['first'])
                    self.assertEqual(len(attempts), 1)
                    self.assertEqual(result['output_object']['completion']['resolved_pairs'], 8)

    def test_resumed_repair_conservatively_blocks_legacy_or_invalid_checkpoint_calibration(self):
        invoke, journal, respond, dispatched = self._no_tokenizer_repair_fixture(
            first_usage=dict(prompt_tokens=13_400, completion_tokens=500))
        self._pause_before_repair(invoke, respond, journal)
        saved = deepcopy(journal)
        for missing, invalid in (
            (('input_estimate_is_byte_upper', 'model'), {}),
            (('model',), {}),
            ((), dict(input_estimate_is_byte_upper=1, model='fixture-a')),
            ((), dict(input_tokens=True, model='fixture-a')),
            ((), dict(input_estimate=0, model='fixture-a')),
        ):
            with self.subTest(missing=missing, invalid=invalid):
                del dispatched[1:]
                journal.clear()
                journal.update(deepcopy(saved))
                first = journal['calls']['first']
                for key in missing:
                    first.pop(key, None)
                first.update(invalid)
                result = invoke(respond)
                self.assertEqual(dispatched, ['first'])
                self.assertEqual(len(result['trace']['table_one_shot']['attempts']), 1)
                self.assertEqual(result['output_object']['completion']['resolved_pairs'], 8)

    def test_only_single_row_repair_can_exceed_group_budget(self):
        tokenizer = object()
        target = SimpleNamespace(resolved=SimpleNamespace(model_capacity={
            'packet_v2': {'platform_tokenizer': 'fixture-tokenizer'}}))
        for physical_rows, first_charge, repair_input, stop_reason in (
            (1, 16_329, 6_000, None),
            (2, 30_001, 6_000, 'cumulative_input_cap'),
            (1, 16_329, 60_001, 'input_cap'),
        ):
            with self.subTest(physical_rows=physical_rows, stop_reason=stop_reason):
                source, meta = fixture([{'合成列': str(i)} for i in range(physical_rows)], [
                    check('valid', '已完成', '核对原表'), check('missing', '遗漏', '核对原表')])
                meta['skill_config']['table_one_shot_reviewer'] = True
                invoke, journal = self.run_fixture(source, meta)
                dispatched = []

                def respond(messages, schemas, **kwargs):
                    stage = 'repair' if dispatched else 'first'
                    estimate = repair_input if stage == 'repair' else 6_000
                    with patch.object(one_shot, 'input_upper', return_value=estimate):
                        data = self.send(messages, schemas, kwargs, target=target)
                    dispatched.append((stage, journal['calls'][stage]['output_reserved']))
                    if stage == 'repair':
                        self.assertEqual([item['check_id'] for body in data for item in body.get('repair', [])],
                                         ['missing'])
                        return self.submitted([self.row('missing', data)])
                    response = self.submitted([self.row('valid', data)])
                    response['usage'] = dict(prompt_tokens=first_charge - 1_650, completion_tokens=1_650)
                    return response

                with patch('app.services.packet_tokenizer_assets.resolve_tokenizer_asset', return_value=tokenizer):
                    result = invoke(respond)
                    self.assertEqual(invoke(respond), result)
                audit = result['trace']['table_one_shot']
                self.assertEqual(audit['attempts'][0]['charged_tokens'], first_charge)
                self.assertIs(audit['group_budget_exceeded'], True)
                if stop_reason:
                    self.assertEqual(dispatched, [('first', 8192)])
                    self.assertEqual(list(journal['calls']), ['first'])
                    self.assertNotIn('single_row_repair_exception', audit)
                    self.assertEqual(result['output_object']['completion']['resolved_pairs'], 1)
                    self.assertEqual(result['output_object']['completion']['stop_reason'], stop_reason)
                else:
                    self.assertEqual(dispatched, [('first', 8192), ('repair', 8192)])
                    self.assertEqual([attempt['stage'] for attempt in audit['attempts']], ['first', 'repair'])
                    self.assertIs(audit['single_row_repair_exception'], True)
                    self.assertEqual(result['output_object']['completion']['resolved_pairs'], 2)

    def test_single_row_review_still_obeys_group_budget(self):
        source, meta = fixture([{'合成列': '7'}], [check('issue', '问题', '核对原表')])
        meta['skill_config']['table_one_shot_reviewer'] = True
        invoke, _ = self.run_fixture(source, meta)
        finished = []

        def respond(messages, schemas, **kwargs):
            try:
                data = self.send(messages, schemas, kwargs)
            except ToolLoopBudgetExceeded as exc:
                finished.append(('review', exc.reason))
                raise
            self.assertTrue(schemas)
            finished.append(('first', 'dispatched'))
            row = self.row('issue', data, '【问题提示】已核对原表')
            row['cells'].update(conclusion_code='issue', conclusion='需要复核', recommendation='核对原值')
            reference = next(body['results'][0] for body in data if body.get('tool') == 'read_skill_rules')
            row['basis'].append(dict(source_ref=reference['source_ref'], quote='按已写明的条件核对。'))
            response = self.submitted([row])
            response['usage'] = dict(prompt_tokens=14_679, completion_tokens=1_650)
            return response

        audit = invoke(respond)['trace']['table_one_shot']
        self.assertEqual(finished, [('first', 'dispatched'), ('review', 'cumulative_input_cap')])
        self.assertEqual([attempt['stage'] for attempt in audit['attempts']], ['first'])
        self.assertNotIn('single_row_repair_exception', audit)

    def test_optional_review_only_sends_the_first_chunk_of_designated_items(self):
        checks = ['issue1', 'normal', 'issue2']
        source, meta = fixture([{'合成列': '7'}], [check(c, c, '核对原表') for c in checks])
        meta['skill_config']['table_one_shot_reviewer'] = True
        invoke, _ = self.run_fixture(source, meta)
        requests = []
        rule = '按已写明的条件核对。'

        def respond(messages, schemas, **kwargs):
            data = self.send(messages, schemas, kwargs)
            requests.append(data)
            if not schemas:
                self.assertEqual([item['label'] for item in data[0]['saved_items']], ['issue1'])
                return dict(content=json.dumps(dict(items=[
                    dict(key=key, rule_conclusion='未见可疑' if key != 'item1' else '问题提示',
                         deciding_rule=rule, why='按原值判断') for key in ('item0', 'item1', 'item2')])))
            reference = next(body['results'][0] for body in data if body.get('tool') == 'read_skill_rules')
            rows = [self.row(c, data) for c in checks]
            for row in (rows[0], rows[2]):
                row['cells'].update(conclusion_code='issue', conclusion='需要复核',
                                    reason='【问题提示】已核对原表', recommendation='核对原值')
                row['basis'].append(dict(source_ref=reference['source_ref'], quote=rule))
            return self.submitted(rows)

        with patch('app.services.consistency_review_service.CHUNK_ITEMS', 1):
            result = invoke(respond)
        self.assertEqual(len(requests), 2)
        self.assertEqual([call['stage'] for call in result['trace']['table_one_shot']['attempts']], ['first', 'review'])
        self.assertEqual([item['conclusion_code'] for item in result['output_object']['items']],
                         ['manual_required', 'no_concern', 'issue'])

    def test_three_table_domains_submit_and_read_back_one_call(self):
        from app.services import general_task_service as tasks

        for field, value in [('通用名称', '合成甲'), ('金额', 9), ('检验结果', '合成结果')]:
            with self.subTest(field=field):
                source, meta = fixture([{field: value}], [check('c', '核对', '核对原表')])
                meta['skill_config']['table_execution'] = one_shot.MODE
                journal = {}

                class Checkpoint:
                    def __init__(self, *_):
                        pass

                    def read(self):
                        return deepcopy(journal)

                    def save(self, state):
                        journal.update(json.loads(json.dumps(state)))

                def respond(messages, schemas, **kwargs):
                    self.assertEqual([s['function']['name'] for s in schemas], ['append_table_rows'])
                    self.assertTrue(kwargs['single_attempt'])
                    payload = dict(messages=messages, tools=schemas, max_tokens=kwargs['max_tokens'])
                    kwargs['prepare_payload'](SimpleNamespace(), payload)
                    kwargs['before_dispatch']()
                    ACTIVE_TOOL_LOOP_BUDGET.get().input_sent(messages)
                    original = json.loads(messages[1]['content'])
                    rows = [dict(cells=dict(check_id='c', conclusion_code='no_concern', conclusion='未发现问题',
                        reason='【未见可疑】已核对原表', recommendation=''),
                        basis=[dict(cell_ref=original['cell_refs'][0]['cell_ref'])])]
                    return self.submitted(rows)

                def invoke(model):
                    steps = []
                    acc = TableRowAccumulator(run_id='run', item_contract=declaration(meta))
                    ctx = SimpleNamespace(run_id='run', user_id='actor', is_admin=False, kb_scope=None)
                    dispatch = SandboxDispatchContext(session=None, host_conn=SimpleNamespace(commit=lambda: None),
                        warnings=[], trace_steps=steps, emit=lambda *a: None, strategy={}, version_meta=meta)
                    return one_shot.run(acc, source, binding=dict(parent_run_id='parent', item_key='one'),
                        run_ctx=ctx, dispatch=dispatch, budget=ToolLoopBudget(SimpleNamespace()), steps=steps,
                        revalidate=lambda: source, call_model=model, kwargs={}, cancelled=lambda: False,
                        original_input=source, progress=lambda *a, **kw: None)

                with patch('app.services.workflow_v2_iteration_store.TableOneShotCheckpoint', Checkpoint), \
                     patch('app.services.workflow_v2_iteration_store.executor_lock', return_value=nullcontext(True)), \
                     patch.object(tasks, '_call_llm_raw', side_effect=AssertionError('unexpected author call')), \
                     patch('app.services.report_blueprint_service.generate_prose',
                           side_effect=AssertionError('unexpected blueprint call')):
                    result = invoke(respond)
                    self.assertEqual(invoke(None), result)
                    item, = result['output_object']['items']
                    self.assertEqual((item['conclusion_code'], item['basis'][0]['column_name']), ('no_concern', field))
                    audit = result['trace']['table_one_shot']
                    self.assertEqual((audit['calls'], audit['input_tokens'], audit['output_tokens']), (1, 1200, 160))
                    self.assertIsNone(tasks._author_result_json(meta, result, run_id='run'))
                    self.assertIsNone(tasks._single_result_json(meta, result, run_id='run'))


if __name__ == '__main__':
    unittest.main()
