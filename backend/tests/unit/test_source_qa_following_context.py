"""Bounded reading across paragraph-parent boundaries, with real reader validation."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from app.services import document_source_reading_service as reading
from backend.tests.unit.test_document_source_reading_service import _context, _scope, _resolver, _row, _query_meta


class FollowingContextTests(unittest.TestCase):
    def read(self, rows, *, limit=24000, enabled=True, denied=False, seed=None, extra=()):
        anchor = _row(text='Rules overview', chunk_order=10)
        exact = _scope().canonical_scopes[0]
        candidate = seed or reading._candidate_from_row(context=_context(), exact=exact,
                                                        row=anchor, unit_ref='anchor')
        candidates = [candidate, *extra]
        budget = reading.ReadingBudget(max_total_bytes=limit)
        with patch('app.services.document_retrieval_gateway.browse_canonical_children', return_value=rows) as browse:
            result = reading.prepare_query_read(conn=None, question='equipment conditions',
                candidates=candidates, retrieval_meta=_query_meta('equipment conditions', candidates),
                context=_context(), authorization_context=SimpleNamespace(session_id='session-1'),
                budget=budget, resolve_fn=(lambda *a: _scope(denied=('doc-1',))) if denied else _resolver,
                fetch_fn=lambda *a: [anchor], include_following_context=enabled)
            if not enabled:
                browse.assert_not_called()
        return result, budget

    def rows(self, n=8):
        return [{**_row(chunk_id=f'next-{i}', text=f'Condition {i}', chunk_order=11+i),
                 'semantic_parent_id': 'different-parent'} for i in range(n)]

    def test_forward_window_crosses_parent_without_claiming_whole_section(self):
        result, budget = self.read(self.rows())
        self.assertEqual(len(result['citeable_units']), 8)
        self.assertEqual(result['citeable_units'][0]['text'], 'Rules overview')
        self.assertEqual(result['citeable_units'][-1]['text'], 'Condition 6')
        self.assertEqual(budget.action_count, 1)
        self.assertEqual(budget.consumed_bytes, sum(len(u['text'].encode()) for u in result['citeable_units']))
        self.assertFalse(result['following_context']['complete_section'])
        self.assertFalse(result['following_context']['absence_inference_allowed'])

    def test_old_reader_does_not_expand(self):
        result, _ = self.read(self.rows(), enabled=False)
        self.assertEqual(len(result['citeable_units']), 1)
        self.assertNotIn('following_context', result)

    def test_selected_anchors_keep_priority_and_are_not_duplicated(self):
        rows = self.rows()
        second = reading._candidate_from_row(context=_context(), exact=_scope().canonical_scopes[0],
                                             row=rows[3], unit_ref='second-anchor')
        result, _ = self.read(rows, extra=[second])
        units = result['citeable_units']
        self.assertEqual([u['text'] for u in units[:2]], ['Rules overview', 'Condition 3'])
        self.assertEqual(len({u['chunk_id'] for u in units}), len(units))
        self.assertLessEqual(len(units), 8)

    def test_complete_units_respect_byte_limit(self):
        result, budget = self.read(self.rows(), limit=20)
        self.assertEqual(len(result['citeable_units']), 1)
        self.assertEqual(result['following_context']['stop_reason'], 'byte_limit')
        self.assertLessEqual(budget.consumed_bytes, 20)

    def test_scope_hash_content_and_order_errors_fail_closed(self):
        with self.assertRaises(ValueError):
            self.read(self.rows(), denied=True)
        rows = self.rows();rows[0]['evidence_text_hash'] = 'bad'
        with self.assertRaisesRegex(ValueError, 'open_source_unit_invalid'):
            self.read(rows)
        rows = self.rows();rows[1]['chunk_order'] = 10
        with self.assertRaisesRegex(ValueError, 'browse_projection_order_invalid'):
            self.read(rows)
        with self.assertRaisesRegex(ValueError, 'browse_projection_order_invalid'):
            self.read(self.rows(9))

    def test_changed_anchor_is_not_reused_for_a_window(self):
        anchor = _row(text='different persisted text', chunk_order=10)
        candidate = reading._candidate_from_row(context=_context(), exact=_scope().canonical_scopes[0],
                                                row=anchor, unit_ref='anchor')
        with self.assertRaisesRegex(ValueError, 'query_candidate_changed'):
            self.read(self.rows(), seed=candidate)

if __name__ == '__main__':
    unittest.main()
