"""Ordinary text only: numeric aliases and actual transport admission."""
from tests.support import test_env  # noqa: F401
from dataclasses import replace
import json
from pathlib import Path
import unittest

from app.services.knowledge_source_projection_service import HostReceiptRegistry, project_marker_citations
from app.services.tool_runtime.general_skill_text import (
    GeneralSkillTextDelivery, actually_sent_sources, normalize_short_source_markers,
)


class GeneralSkillTextRefsTests(unittest.TestCase):
    def test_window_receipts_project_to_the_frozen_display_schema_and_reseal(self):
        from app.services.chat_artifact_service import validate_knowledge_grounding
        from app.services.knowledge_source_projection_service import (
            project_receipt_refs_with_usage, verify_persisted_source_receipt_seal,
        )
        for title in ('用药原文', '收费原文', '检查检验原文'):
            with self.subTest(title=title):
                registry = HostReceiptRegistry(request_id='run', run_id='run')
                receipt = registry.mint(document_id='doc', document_name=title, chunk_id='chunk',
                    excerpt='实际交付原文', delivery_window=(0, 6), page_no=1,
                    parse_run_id='parse', projection_id='projection',
                    origin_run_id='run', usage='citation', runtime_owner='tool_runtime')
                self.send(registry)
                _, marker, _ = project_marker_citations(registry, f'[[source:{receipt.source_ref}]]')
                formal = project_receipt_refs_with_usage(registry, [receipt.source_ref], usage='formal_evidence')
                for grounding in (marker, formal):
                    self.assertIsNotNone(validate_knowledge_grounding(grounding))
                    self.assertNotIn('delivery_window', grounding['sources'][0])
                    self.assertTrue(verify_persisted_source_receipt_seal(grounding['sources'][0]))
                # Delivery/restore receipts must keep the exact window.
                self.assertEqual(receipt.to_public()['delivery_window'], [0, 6])

    def test_bare_receipt_markers_resolve_only_actual_current_run_sources(self):
        registry = self.registry()
        self.send(registry)
        ref = registry.receipts[0].source_ref
        raw = f'回答。[[{ref}]] [[src999-foreign]]'
        text, grounding, audit = project_marker_citations(registry, raw,
            allowed_source_refs={s['source_ref'] for s in actually_sent_sources(registry)})
        self.assertNotIn('[[', text)
        self.assertEqual([s['source_ref'] for s in grounding['sources']], [ref])
        self.assertEqual(audit['rejected_citations'][0]['source_ref'], 'src999-foreign')
        _, unserved, _ = project_marker_citations(registry, f'[[{ref}]]', allowed_source_refs=set())
        self.assertEqual(unserved['sources'], [])

    def registry(self, count=1):
        registry = HostReceiptRegistry(request_id='run', run_id='run', registry_token='1946b73195bc')
        for i in range(count):
            registry.mint(document_id='doc', document_name='合成资料', chunk_id=f'chunk-{i}',
                excerpt='这是本次交付的原文', page_no=1, origin_run_id='run', usage='citation', runtime_owner='tool_runtime')
        return registry

    def send(self, registry):
        delivery = GeneralSkillTextDelivery(registry, None, [])
        payload = {'ok': True, 'results': [dict(source_ref=r.source_ref, content=r.excerpt) for r in registry.receipts]}
        delivery.returned('search_skill_kb', payload)
        delivery.input_sent([dict(role='tool', content=json.dumps(payload, ensure_ascii=False))])
        return delivery

    def test_all_88_r79_short_refs_expand_to_captured_receipts(self):
        fixture = json.loads((Path(__file__).parents[1] / 'fixtures/r79_source_refs.json').read_text())
        registry = self.registry(len(fixture['source_refs']))
        self.assertEqual([r.source_ref for r in registry.receipts], fixture['source_refs'])
        self.send(registry)
        text = '\n'.join('[[source:' + ref + ']]' for ref in fixture['short_refs'])
        normalized, mapping = normalize_short_source_markers(text, actually_sent_sources(registry))
        self.assertEqual(len(fixture['short_refs']), 88)
        self.assertTrue(all(mapping[short] == short + '-1946b73195bc' for short in fixture['short_refs']))
        _, grounding, trace = project_marker_citations(registry, normalized,
            allowed_source_refs={s['source_ref'] for s in actually_sent_sources(registry)})
        self.assertFalse(trace['rejected_citations'])
        self.assertEqual(len(grounding['sources']), len(set(fixture['short_refs'])))

    def test_persisted_served_sources_keep_the_frozen_receipt_shape(self):
        from app.services.common_result_exit_service import submit_result
        registry = self.registry()
        self.send(registry)
        ref = registry.receipts[0].source_ref
        result = submit_result(dict(output=f'合成回答。[[source:{ref}]]'), registry=registry,
            sources=actually_sent_sources(registry), run_id='run', source_required=True, allow_source_markers=True)
        public = result['trace']['knowledge_grounding_audit']['served_sources'][0]
        self.assertNotIn('actually_sent', public)
        restored = HostReceiptRegistry(request_id='restored', run_id='run')
        self.assertEqual(restored.restore_public(public).excerpt, registry.get(ref).excerpt)

    def test_exact_numeric_head_and_invalid_suffixes(self):
        registry = self.registry(340)
        self.send(registry)
        raw = ' '.join('[[source:' + ref + ']]' for ref in ('src34', 'src340', 'src34-wrong', 'src999', 'src034', 'src0'))
        normalized, mapping = normalize_short_source_markers(raw, actually_sent_sources(registry))
        self.assertEqual(mapping, {'src34': 'src34-1946b73195bc', 'src340': 'src340-1946b73195bc'})
        _, _, trace = project_marker_citations(registry, normalized)
        self.assertEqual(len(trace['rejected_citations']), 4)
        self.assertIsNone(registry.get('src34'))

    def test_ambiguous_numeric_head_stays_unresolved(self):
        sources = [dict(source_ref='src34-one'), dict(source_ref='src34-two')]
        self.assertEqual(normalize_short_source_markers('[[source:src34]]', sources), ('[[source:src34]]', {}))

    def test_prepared_returned_partial_and_foreign_receipts_are_not_sent(self):
        registry = self.registry()
        ref = registry.receipts[0].source_ref
        delivery = GeneralSkillTextDelivery(registry, None, [])
        payload = dict(ok=True, results=[dict(source_ref=ref, content=registry.get(ref).excerpt)])
        delivery.returned('search_skill_kb', payload)
        self.assertEqual(actually_sent_sources(registry), [])
        self.assertEqual(normalize_short_source_markers('[[source:src1]]', actually_sent_sources(registry))[1], {})
        delivery.input_sent([dict(role='tool', content=json.dumps(dict(ok=True, results=[dict(source_ref=ref, content='这是')])) )])
        self.assertEqual(actually_sent_sources(registry), [])
        _, grounding, trace = project_marker_citations(registry, f'[[source:{ref}]]', allowed_source_refs=set())
        self.assertEqual(grounding['sources'], [])
        self.assertEqual(trace['rejected_citations'][0]['reason'], 'source_not_actually_sent')
        self.send(registry)
        self.assertEqual(len(actually_sent_sources(registry)), 1)
        registry._receipts[ref] = replace(registry.get(ref), origin_run_id='other')
        self.assertEqual(actually_sent_sources(registry), [])


if __name__ == '__main__':
    unittest.main()
