"""Source organization and host contracts, not clinical answer-quality labels."""
import copy
import json
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

from app.services import document_source_reading_service as reading
from app.services import document_source_continuation_service as continuation
from app.services.document_distillation_scope import canonical_hash
from app.services.document_reading_group_service import text_hash, joined_model_units
from app.services.document_structure_annotation_service import build_document_structure_annotation
from app.services.document_retrieval_projection_service import build_document_retrieval_projection_v3
from backend.tests.unit.test_document_reading_groups import source_fixture
from backend.tests.unit.test_document_source_reading_service import _scope, _resolver, _query_meta


def fixture():
    ir, _, _ = source_fixture()
    texts = ['1 适用条件 如果评估异常，还',
             '应进一步检查，并保留原文条件。完成复查以后，需要重新评估。不得自行补全资料中没有的信息。']
    for i, block in enumerate(ir['blocks']):
        block.update(text=texts[i], text_hash=text_hash(texts[i]))
        block['source_boundary_receipt']['parser_text_hash'] = text_hash(texts[i])
        if i == 0:
            block.update(block_kind='section_heading', role_hint='heading')
            block['source_boundary_receipt'].update(source_heading_label='1 适用条件', source_heading_label_kind='numbered')
    ir['ir_hash'] = canonical_hash({k: v for k, v in ir.items() if k != 'ir_hash'})
    annotation = build_document_structure_annotation(ir, source_document_id='doc-1', parse_run_id='parse-1', annotation_id='annotation-1')
    projection = build_document_retrieval_projection_v3(ir, annotation, source_document_id='doc-1', parse_run_id='parse-1',
        projection_id='projection-1', embedding_identity={'model': 'test', 'revision': 'v1', 'dimension': 8},
        child_max_tokens=32, token_overlap=0)
    # This constructed intervening item is never used as evidence. Real table
    # artifacts and their hashes are separately checked by the native DB replay.
    for c in projection['chunks'][1:]:
        c['chunk_order'] += 1
    projection['chunks'].insert(1, {'chunk_id': 'intervening-table', 'chunk_order': 1, 'chunk_kind': 'table_footnote'})
    return ir, projection


class ContinuationBuilderTests(unittest.TestCase):
    def test_heading_multiple_windows_and_intervening_table_are_exact_members(self):
        ir, projection = fixture()
        groups = continuation.build_source_continuations(projection, ir)
        self.assertEqual(1, len(groups))
        g = groups[0]
        self.assertEqual([0, 2, 3], [m['chunk_order'] for m in g['members']])
        self.assertEqual(['heading', 'paragraph', 'paragraph'], [m['source_type'] for m in g['members']])
        self.assertEqual(text_hash(''.join(b['text'] for b in ir['blocks'])), g['text_hash'])
        self.assertFalse(g['citable'])
        self.assertEqual('immutable_document_ir_and_projection_windows', g['membership_authority'])
        self.assertNotIn('intervening-table', str(g))

    def test_incomplete_changed_or_ambiguous_membership_is_not_repaired(self):
        for attack in ('missing', 'duplicate', 'overlap', 'gap', 'text', 'hash', 'foreign_doc', 'foreign_version',
                       'window_count', 'receipt', 'partial', 'heading_after_first', 'other_prose_in_gap', 'wrong_ref'):
            with self.subTest(attack=attack):
                ir, p = fixture(); c = p['chunks'][-1]
                if attack == 'missing': p['chunks'].pop()
                elif attack == 'duplicate': p['chunks'].append(copy.deepcopy(c))
                elif attack == 'overlap': c['source_ref']['char_start'] -= 1
                elif attack == 'gap': c['source_ref']['char_start'] += 1
                elif attack == 'text': c['evidence_text'] += '补'
                elif attack == 'hash': c['evidence_text_hash'] = text_hash('other')
                elif attack == 'foreign_doc': c['doc_id'] = 'other'
                elif attack == 'foreign_version': c['projection_id'] = 'other'
                elif attack == 'window_count': c['window_count'] = 3
                elif attack == 'receipt': c['source_ref']['source_boundary_receipt']['source_file_sha256'] = 'other'
                elif attack == 'partial': ir['blocks'][-1]['source_boundary_receipt']['source_fragment_coverage_status'] = 'partial'
                elif attack == 'heading_after_first': ir['blocks'][-1]['source_boundary_receipt']['source_heading_label'] = '新节'
                elif attack == 'other_prose_in_gap': p['chunks'][1]['chunk_kind'] = 'body'
                elif attack == 'wrong_ref': c['source_ref']['source_item_id'] = 'other'
                self.assertEqual([], continuation.build_source_continuations(p, ir))

    def test_exact_document_ir_identity_required(self):
        for field in ('ir_hash', 'source_id', 'parse_run_id'):
            ir, p = fixture(); ir[field] = 'other'
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'identity_invalid'):
                continuation.build_source_continuations(p, ir)

    def test_same_item_different_parse_text_identity_does_not_join(self):
        ir,p=fixture()
        ir['blocks'][-1]['source_boundary_receipt']['source_item_parser_text_hash']=text_hash('distinct-source-object')
        self.assertEqual([],continuation.build_source_continuations(p,ir))

    def test_missing_or_duplicate_fragment_number_does_not_join(self):
        for index in (1,3):
            ir,p=fixture();ir['blocks'][-1]['source_boundary_receipt']['fragment_index']=index
            self.assertEqual([],continuation.build_source_continuations(p,ir))


class ContinuationReaderTests(unittest.TestCase):
    def setUp(self):
        self.ir, self.projection = fixture()
        self.context = {'source_document_id': 'doc-1', 'document_title': '同名指南.pdf', 'parse_run_id': 'parse-1', 'retrieval_projection_id': 'projection-1',
            'source_file_sha256': self.ir['source_file_sha256'], 'document_ir_hash': self.ir['ir_hash'],
            'source_continuation_policy': continuation.VERSION}
        self.rows = [{**c, 'kb_chunk_id': c['chunk_id'], 'source_unit_type': 'heading' if c['chunk_kind'] == 'heading' else 'paragraph'}
                     for c in self.projection['chunks'] if c.get('source_ref')]
        self.auth = SimpleNamespace(session_id='session-1')
        stack = ExitStack(); self.addCleanup(stack.close)
        stack.enter_context(patch('app.core.database.fetch_one', return_value={'source_document_id': 'doc-1', 'parse_run_id': 'parse-1'}))
        stack.enter_context(patch('app.services.document_ir_repository_service.load_document_ir_view', return_value={'document_ir': self.ir}))
        stack.enter_context(patch('app.services.document_retrieval_projection_repository_service.load_retrieval_projection', return_value=self.projection))

    def fetch(self, _conn, _resolved, _exact, ids):
        return copy.deepcopy([r for r in self.rows if r['kb_chunk_id'] in ids])

    def query(self, indexes=(1,), budget=None, max_units=5):
        seeds = [reading._candidate_from_row(context=self.context, exact=_scope().canonical_scopes[0],
                    row=self.rows[i], unit_ref=f'seed-{i}') for i in indexes]
        return reading.prepare_query_read(conn=object(), authorization_context=self.auth, context=self.context,
            question='资料所述条件是什么', candidates=seeds, retrieval_meta=_query_meta('资料所述条件是什么', seeds),
            budget=budget or reading.ReadingBudget(), resolve_fn=_resolver, fetch_fn=self.fetch,
            supported_source_types={'heading', 'paragraph'}, max_units=max_units)

    def test_each_seed_and_multiple_hits_expand_once_with_original_refs_and_exact_bytes(self):
        for indexes in ((0,), (1,), (2,), (0, 1, 2)):
            result = self.query(indexes)
            self.assertEqual(3, len(result['citeable_units']))
            self.assertEqual([r['evidence_text'] for r in self.rows], [u['text'] for u in result['citeable_units']])
            self.assertEqual(sum(len(r['evidence_text'].encode()) for r in self.rows), result['consumed_bytes'])
            self.assertFalse(result['group_not_fully_read'])

    def test_default_or_old_frozen_policy_keeps_independent_units(self):
        self.context.pop('source_continuation_policy')
        result = self.query()
        self.assertEqual(1, len(result['citeable_units']))
        self.assertNotIn('reading_group', result['citeable_units'][0])

    def test_member_limit_and_byte_limit_never_publish_a_partial_group(self):
        self.assertEqual([], self.query(max_units=2)['citeable_units'])
        total = sum(len(r['evidence_text'].encode()) for r in self.rows)
        self.assertEqual([], self.query(budget=reading.ReadingBudget(max_total_bytes=total - 1))['citeable_units'])
        self.assertEqual(3, len(self.query(budget=reading.ReadingBudget(max_total_bytes=total))['citeable_units']))

    def test_missing_or_changed_persisted_peer_rejected(self):
        original = copy.deepcopy(self.rows)
        for change in ('missing', 'bytes', 'source_ref', 'order', 'type'):
            self.rows = copy.deepcopy(original)
            if change == 'missing': self.rows.pop(0)
            elif change == 'bytes': self.rows[0]['evidence_text'] += '更改'
            elif change == 'source_ref': self.rows[0]['source_ref']['char_end'] += 1
            elif change == 'order': self.rows[0]['chunk_order'] += 1
            elif change == 'type': self.rows[0]['source_unit_type'] = 'paragraph'
            with self.subTest(change=change), self.assertRaises(reading.DocumentSourceReadingError):
                self.query((len(self.rows) - 1,))

    def test_current_acl_and_version_are_rechecked(self):
        for error in ('reading_permission_denied', 'reading_version_changed'):
            with patch.object(reading, '_resolve_bound_canonical_scope', side_effect=reading.DocumentSourceReadingError(error)):
                with self.assertRaisesRegex(ValueError, error): self.query()

    def test_expansion_respects_callers_source_types(self):
        unit = reading._candidate_from_row(context=self.context, exact=_scope().canonical_scopes[0], row=self.rows[1], unit_ref='seed')
        reader = reading._ReadingGroups(object(), self.context, self.auth, resolve_fn=_resolver, fetch_fn=self.fetch,
                                        supported_source_types={'paragraph'})
        units = reader.expand(unit)
        self.assertEqual(['paragraph'], [u['source_type'] for u in units])
        self.assertEqual('group_not_fully_read', units[0]['reading_status'])
        self.assertEqual([], continuation.complete_continuation_pages(units))

    def test_delivered_relation_revalidated_and_view_roundtrips(self):
        units = self.query()['citeable_units']
        for i, u in enumerate(units): u['candidate_id'] = f'unit-{i}'
        reread = reading.revalidate_selected_query_units(object(), context=self.context, authorization_context=self.auth,
            selected_candidates=units, resolve_fn=_resolver, fetch_fn=self.fetch)
        self.assertEqual(units, reread)
        visible = [{'unit_ref': u['candidate_id'], 'text': u['text'], 'page_no': u['page_no'], 'locator': u['paragraph_id'],
            'reading_group': u['reading_group'], 'reading_group_chunk_id': u['chunk_id']} for u in units]
        view = joined_model_units(visible)
        text = view[0]['reading_unit']['text']
        for old, new in zip(visible, view):
            span = new['text_location']
            self.assertEqual(old['text'], text[span['char_start']:span['char_end']])
        units[0]['reading_group']['members'][0]['char_end'] += 1
        with self.assertRaisesRegex(ValueError, 'reading_group_changed_after_delivery'):
            reading.revalidate_selected_query_units(object(), context=self.context, authorization_context=self.auth,
                selected_candidates=units, resolve_fn=_resolver, fetch_fn=self.fetch)

    def test_continuation_completion_requires_all_current_members(self):
        units = self.query()['citeable_units']
        self.assertEqual([{1, 2}], continuation.complete_continuation_pages(units))
        self.assertEqual([], continuation.complete_continuation_pages(units[1:]))
        self.assertEqual([], continuation.complete_continuation_pages([*units, units[0]]))
        for field, value in (('text', 'wrong'), ('doc_id', 'other'), ('projection_id', 'other'), ('page_no', 9)):
            changed = copy.deepcopy(units); changed[0][field] = value
            self.assertEqual([], continuation.complete_continuation_pages(changed))



if __name__ == "__main__": unittest.main()
