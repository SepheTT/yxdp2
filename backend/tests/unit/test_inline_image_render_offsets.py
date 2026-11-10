"""render_text: single-pass marker insertion on original offsets (verify-machine d9536196 regression)."""
import random
import unittest
from unittest.mock import patch

from app.services import patient_record_inline_images as images
from app.services import patient_record_fact_maintenance as maintenance


def legacy_render(text, markers):
    """The pre-fix in-place loop, kept only to prove identical output where it worked."""
    for marker in sorted(markers, key=lambda m: m['char_offset'], reverse=True):
        offset = marker['char_offset']
        if type(offset) is not int or not 0 <= offset <= len(text):
            raise ValueError('INLINE_IMAGE_OFFSET_INVALID')
        text = text[:offset].rstrip() + images.MARKERS[marker['kind']] + text[offset:].lstrip()
    return text


KINDS = sorted(images.MARKERS)


def marker(offset, kind=None):
    return dict(char_offset=offset, kind=kind or KINDS[0])


class RenderTextTests(unittest.TestCase):
    def test_matches_legacy_output_whenever_legacy_rendered_cleanly(self):
        rng = random.Random(20261110)
        compared = 0
        for _ in range(4000):
            text = ''.join(rng.choice('甲乙丙 \n') for _ in range(rng.randint(0, 24)))
            markers = [marker(rng.randint(0, len(text)), rng.choice(KINDS)) for _ in range(rng.randint(0, 4))]
            try:
                old = legacy_render(text, markers)
            except ValueError:
                continue
            new = images.render_text(text, markers)
            # Legacy is trusted only when every marker survives intact (no split marker).
            if all(old.count(images.MARKERS[k]) == sum(m['kind'] == k for m in markers) for k in KINDS) and \
                    old.replace(' ', '').replace('\n', '') == new.replace(' ', '').replace('\n', ''):
                self.assertEqual(new, old, (text, markers))
                compared += 1
        self.assertGreater(compared, 1000)

    def test_markers_sharing_a_trailing_whitespace_run_no_longer_fail(self):
        # Short marker + long trailing whitespace: legacy offset ran past the shortened text.
        text = '医嘱' + ' ' * 8
        markers = [marker(len(text), 'signature'), marker(len(text), 'signature')]
        with self.assertRaises(ValueError):
            legacy_render(text, markers)
        self.assertEqual(images.render_text(text, markers), '医嘱' + images.MARKERS['signature'] * 2)

    def test_long_markers_in_one_whitespace_run_are_no_longer_split(self):
        # Legacy did not raise here but silently cut one marker inside another.
        text = '第43页医嘱   '
        markers = [marker(len(text), 'handwriting_inline'), marker(len(text), 'handwriting_inline'),
                   marker(len(text) - 1, 'handwriting_inline')]
        whole = images.MARKERS['handwriting_inline']
        self.assertNotEqual(legacy_render(text, markers), '第43页医嘱' + whole * 3)
        self.assertEqual(images.render_text(text, markers), '第43页医嘱' + whole * 3)

    def test_markers_inside_one_whitespace_gap_are_not_split(self):
        text = '甲   乙'
        markers = [marker(1, KINDS[0]), marker(3, KINDS[-1])]
        rendered = images.render_text(text, markers)
        self.assertEqual(rendered, '甲' + images.MARKERS[KINDS[0]] + images.MARKERS[KINDS[-1]] + '乙')

    def test_out_of_range_offsets_still_rejected(self):
        for bad in (-1, 6, '1', None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                images.render_text('abcde', [dict(char_offset=bad, kind=KINDS[0])])

    def test_no_markers_returns_text_unchanged(self):
        self.assertEqual(images.render_text('  原文  ', []), '  原文  ')


class MaintenanceFollowsGlobalSwitchTests(unittest.TestCase):
    def test_structure_publication_does_not_request_rebuild_while_facts_paused(self):
        rows = {'target': {'structure_id': 's2', 'version_id': 'v', 'parse_run_id': 'p', 'status': 'complete', 'state_json': '{}'},
                'version': {'version_id': 'v', 'parse_run_id': 'p', 'status': 'active', 'current_fact_generation_id': 'g1'}}
        def fetch(conn, sql, params=()):
            return rows['target'] if 'patient_record_structures' in sql else rows['version']
        with patch.object(maintenance, 'fetch_one', side_effect=fetch), \
             patch('app.services.patient_record_facts_storage.facts_enabled', return_value=False), \
             patch.object(maintenance, 'save') as save:
            self.assertIsNone(maintenance.register(None, 'v', 'p', 's2'))
        save.assert_not_called()

    def test_operator_batch_is_still_allowed_while_facts_paused(self):
        calls = []
        def fetch(conn, sql, params=()):
            calls.append(sql)
            return None  # stop right after the switch check; reaching the DB proves no early return
        with patch.object(maintenance, 'fetch_one', side_effect=fetch), \
             patch('app.services.patient_record_facts_storage.facts_enabled', return_value=False):
            maintenance.register(None, 'v', 'p', 's2', origin=maintenance.OPS)
        self.assertTrue(calls)


if __name__ == '__main__':
    unittest.main()
