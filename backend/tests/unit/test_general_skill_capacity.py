"""Offline r79 fragment replay; no model/provider calls."""
from tests.support import test_env  # noqa: F401
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import deep_agent_tool_runtime_service as runtime
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from app.services.material_blocks.run_budget import estimate_tokens
from app.services.tool_loop_budget import ToolLoopBudget, _lossless_general_text_results
from app.services.tool_runtime import read_skill_kb_section_tool as reader
from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger
from app.services.tool_runtime.general_skill_payload import (
    MODEL_RESULT_MAX_CHARS, fits_remaining_request, project_section_result,
)
from app.services.tool_runtime.general_skill_text import GeneralSkillTextDelivery, actually_sent_sources
from app.services.tool_runtime.registry import RuntimeToolSet

FIXTURE = json.loads((Path(__file__).parents[1] / 'fixtures/r79_read_units.json').read_text())


@dataclass
class Exact:
    doc_id: str = 'doc'
    active_parse_run_id: str = 'parse'
    active_projection_id: str = 'projection'


def fragments(payload):
    return [{**fragment, 'doc_title': payload['document']['doc_title'],
             'page_no': group['page_no'], 'section_path': group['section_path']}
            for group in payload['groups'] for fragment in group['fragments']]


class GeneralSkillCapacityTests(unittest.TestCase):
    @contextmanager
    def reading(self, units=None, *, ordinary=True, max_units=8, request_fits=None):
        units = units or FIXTURE['units']
        registry = HostReceiptRegistry(request_id='run', run_id='run', registry_token='fixture')
        dispatch = SimpleNamespace(version_meta={'skill_id': 'skill'}, kb_read_progress={},
            kb_search_audit=[], evidence_ledger=EvidenceTokenLedger(run_id='run'),
            ordinary_text_result_fits=request_fits)
        ordered, hits = [], {}
        for i, unit in enumerate(units):
            key = unit['source_chunk_id']
            ordered.append(dict(kb_chunk_id=key, source_unit_id=key, ir_order=i,
                page_no=unit['page_no'], section_path_json=unit['section_path'],
                source_ref_json={'table_id': 'table'}, chars=len(unit['content'])))
            hits[key] = dict(doc_id='doc', chunk_id=key, page_no=unit['page_no'],
                section_path_json=unit['section_path'], text=unit['content'],
                parse_run_id='parse', projection_id='projection')
        with ExitStack() as stack:
            stack.enter_context(patch('app.services.document_section_organize.bound_item', return_value=None))
            stack.enter_context(patch.object(reader, '_resolve_bound_doc_ids', return_value=['doc']))
            stack.enter_context(patch.object(reader, 'resolve_retrieval_scope',
                return_value=SimpleNamespace(canonical_scopes=[Exact()])))
            def fetch(_conn, sql, params):
                if 'FROM retrieval_chunks' in sql:
                    return dict(chunk_id=params[0], source_unit_id=params[0], source_ref_json={},
                        doc_id='doc', page_no=hits[params[0]]['page_no'])
                return {'doc_title': FIXTURE['doc_title']}
            stack.enter_context(patch.object(reader, 'fetch_one', side_effect=fetch))
            stack.enter_context(patch.object(reader, 'ordered_children', return_value=ordered))
            stack.enter_context(patch.object(reader, 'open_canonical_children',
                side_effect=lambda _conn, **kw: [hits[k] for k in kw['chunk_ids']]))
            builder = reader.build_read_skill_kb_section_tool(None,
                receipt_minter=runtime._build_generic_kb_receipt_minter(registry, preserve_delivery_window=True),
                ordinary_text=ordinary, max_units=max_units)
            execute = builder.build_executor(SimpleNamespace(run_id='run', user_id='u', is_admin=True, kb_scope=None), dispatch)
            yield lambda args: execute(args).payload, registry, dispatch

    def test_r79_208_fragments_preserve_text_order_windows_and_continue_at_caps(self):
        captured = FIXTURE['units']
        self.assertEqual(len(captured), 208)
        with self.reading() as (read, registry, dispatch):
            outputs, delivered = [], []
            args = dict(document_name=FIXTURE['doc_title'])
            while True:
                raw = read(args)
                self.assertTrue(raw['ok'], raw)
                snapshot = deepcopy(raw)
                visible = project_section_result(raw)
                self.assertEqual(raw, snapshot)
                self.assertEqual(fragments(visible), raw['results'])
                self.assertLessEqual(raw['delivered_chars'], 12000)
                self.assertLessEqual(raw['total'], 200)
                self.assertLessEqual(len(json.dumps(visible, ensure_ascii=False)), MODEL_RESULT_MAX_CHARS)
                outputs.append(raw)
                delivered.extend(raw['results'])
                if raw['complete']:
                    self.assertIsNone(raw['continuation'])
                    break
                self.assertTrue(raw['continuation'])
                args = dict(continuation=raw['continuation'])
            self.assertGreater(outputs[0]['total'], 8)
            self.assertLess(len(outputs), 26)
            # Windows may split a unit at a cap: concatenate only within its ID.
            rebuilt, order = {}, []
            for result in delivered:
                key = result['source_chunk_id']
                if key not in rebuilt:
                    order.append(key)
                    rebuilt[key] = ''
                self.assertEqual(result['delivered_start'], len(rebuilt[key]))
                rebuilt[key] += result['content']
                self.assertEqual(result['delivered_end'], len(rebuilt[key]))
                receipt = registry.get(result['source_ref'])
                self.assertEqual(receipt.excerpt, result['content'])
                self.assertEqual(receipt.delivery_window, (result['delivered_start'], result['delivered_end']))
            self.assertEqual(order, [u['source_chunk_id'] for u in captured])
            self.assertEqual([rebuilt[k] for k in order], [u['content'] for u in captured])
            self.assertTrue(dispatch.kb_read_progress['doc']['complete'])

    def test_projection_preserves_adjacent_boundaries_and_actual_delivery(self):
        raw = dict(ok=True, results=[{**r, 'doc_title': FIXTURE['doc_title']} for r in FIXTURE['units'][:6]])
        raw['results'][1]['section_path'] = ['药品', '剂量']
        snapshot = deepcopy(raw)
        projected = project_section_result(raw)
        self.assertEqual(fragments(projected), raw['results'])
        self.assertEqual(raw, snapshot)
        self.assertNotIn('source_ref', projected['groups'][0])
        self.assertIn('连续交付', projected['citation_notice'])
        self.assertIn('不得跨来源、跨页', projected['citation_notice'])
        with self.reading() as (read, registry, _):
            result = read(dict(document_name=FIXTURE['doc_title']))
            delivery = GeneralSkillTextDelivery(registry, None, [])
            delivery.returned(reader.NAME, result)
            self.assertFalse(actually_sent_sources(registry))
            delivery.input_sent([dict(role='tool', content=json.dumps(project_section_result(result), ensure_ascii=False))])
            self.assertEqual(len(actually_sent_sources(registry)), result['total'])

    def test_all_three_limits_and_remaining_request_return_continuations(self):
        base = dict(source_chunk_id='x', page_no=1, section_path=[], delivered_start=0)
        cases = [
            ([{**base, 'source_chunk_id': str(i), 'content': '字'} for i in range(208)], None),
            ([{**base, 'content': '字'*13000}], None),
            ([{**base, 'source_chunk_id': 'x'*100 + str(i), 'section_path': ['段落'*500 + str(i)], 'content': '字'} for i in range(150)], None),
        ]
        for units, expected in cases:
            with self.subTest(expected=expected), self.reading(units) as (read, registry, _):
                raw = read(dict(document_name=FIXTURE['doc_title']))
                self.assertFalse(raw['complete'])
                self.assertTrue(raw['continuation'])
                self.assertEqual(len(registry.receipts), raw['total'])
                self.assertLessEqual(raw['delivered_chars'], 12000)
                self.assertLessEqual(len(json.dumps(project_section_result(raw), ensure_ascii=False)), 32000)
                if expected:
                    self.assertEqual(raw['total'], expected)
        with self.reading(request_fits=lambda payload: sum(len(r['content']) for g in payload['groups'] for r in g['fragments']) <= 100) as (read, registry, _):
            raw = read(dict(document_name=FIXTURE['doc_title']))
            self.assertEqual(raw['delivered_chars'], 100)
            self.assertTrue(raw['continuation'])
            self.assertEqual(sum(len(r.excerpt) for r in registry.receipts), 100)
        with self.reading(request_fits=lambda _: False) as (read, registry, _):
            raw = read(dict(document_name=FIXTURE['doc_title']))
            self.assertEqual(raw['total'], 0)
            self.assertTrue(raw['continuation'])
            self.assertFalse(registry.receipts)

    def test_empty_units_also_count_toward_the_200_unit_limit(self):
        units = [dict(source_chunk_id=str(i), page_no=1, section_path=[], content='') for i in range(208)]
        with self.reading(units) as (read, registry, _):
            first = read(dict(document_name=FIXTURE['doc_title']))
            self.assertEqual(first['total'], 0)
            self.assertTrue(first['continuation'])
            second = read(dict(continuation=first['continuation']))
            self.assertTrue(second['complete'])
            self.assertFalse(registry.receipts)

    def test_packet_1_8_and_hit_container_200_keep_original_behavior(self):
        for cap in (1, 8):
            with self.subTest(cap=cap), self.reading(ordinary=False, max_units=cap) as (read, _, _):
                raw = read(dict(document_name=FIXTURE['doc_title']))
                self.assertEqual(raw['total'], cap)
                self.assertIn('results', raw)
                self.assertNotIn('groups', raw)
        units = [dict(source_chunk_id=str(i), page_no=1, section_path=[], content='字') for i in range(208)]
        for ordinary in (False, True):
            with self.subTest(ordinary=ordinary), self.reading(units, ordinary=ordinary) as (read, _, _):
                raw = read(dict(source_chunk_id='0'))
                self.assertEqual(raw['total'], 200)
                self.assertEqual(raw['reading_progress']['scope'], 'table')

    def test_projection_policy_is_opt_in_for_model_payload_only(self):
        raw = dict(ok=True, results=[{**FIXTURE['units'][0], 'doc_title': FIXTURE['doc_title']}])
        for enabled in (False, True):
            tools = RuntimeToolSet(schemas=[], executors={}, dispatch_context=SimpleNamespace(ordinary_text_policy=enabled))
            visible = runtime._model_tool_payload(tools, reader.NAME, raw)
            self.assertEqual('groups' in visible, enabled)
            self.assertIs(runtime._model_tool_payload(tools, 'search_skill_kb', raw), raw)
        for context, version in (({'encounter_id': 'record'}, {}), (None, {'skill_id': runtime.DEFAULT_AGENT_SKILL_ID,
                'runtime_adapter': runtime.DEFAULT_AGENT_RUNTIME_ADAPTER}), (None, {'output_schema_json': json.dumps({'result_contract': {'kind': 'json'}})})):
            self.assertFalse(runtime._ordinary_text_skill_policy(SimpleNamespace(encounter_context=context),
                SimpleNamespace(version_meta=version)))

    def test_request_budget_checks_full_serialized_payload_and_cumulative_input(self):
        budget = ToolLoopBudget(SimpleNamespace())
        messages = [dict(role='system', content='x'*3000)]
        budget.max_input = estimate_tokens(budget.payload(messages, [], {})) + 100
        self.assertFalse(fits_remaining_request(budget, messages, [], {}, 'read', {'ok': True}))
        budget.max_input = 60000
        budget.max_total_input = 100
        self.assertFalse(fits_remaining_request(budget, messages, [], {}, 'read', {'ok': True}))

    def test_lossless_reduction_keeps_originals_and_distinct_windows(self):
        text = '正文逐字不变。'*1000
        first = dict(ok=True, results=[dict(source_ref='src1-one', content=text,
            delivered_start=0, delivered_end=len(text), source_chunk_id='chunk')])
        different = deepcopy(first)
        different['results'][0].update(delivered_start=100, delivered_end=100 + len(text))
        messages = [dict(role='tool', tool_call_id=str(i), content=json.dumps(p, ensure_ascii=False, indent=2))
                    for i, p in enumerate((first, first, different))]
        original = deepcopy(messages)
        reduced = deepcopy(messages)
        _lossless_general_text_results(reduced, {'compressed_results': 0})
        self.assertIn('same_result_as_tool_call_id', json.loads(reduced[0]['content']))
        for message in reduced[1:]:
            self.assertEqual(json.loads(message['content'])['results'][0]['content'], text)
        self.assertEqual(json.loads(reduced[2]['content'])['results'][0]['delivered_start'], 100)
        budget = ToolLoopBudget(SimpleNamespace())
        budget.ordinary_text_policy = True
        budget.max_input = estimate_tokens(budget.payload(reduced, [], {})) + 500
        seen = []
        def model(sent, _tools, **_kwargs):
            seen.extend(deepcopy(sent))
            return dict(content='完成')
        result = budget.finalize(messages, call_model=model, kwargs={}, reason='input_cap')
        self.assertNotIn('failure', result['audit'])
        self.assertEqual(result['audit'].get('lossy_compressed_results', 0), 0)
        self.assertEqual(messages, original)
        sent = [json.loads(m['content']) for m in seen if m['role'] == 'tool']
        self.assertEqual([p['results'][0]['content'] for p in sent if 'results' in p], [text, text])


if __name__ == '__main__':
    unittest.main()
