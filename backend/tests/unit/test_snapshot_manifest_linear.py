"""build_manifest groups units by detail once; output equals the per-detail scan."""
import time
import unittest
from types import SimpleNamespace

from app.services import patient_record_snapshots as snapshots


def _units(detail_texts):
    units, order = [], 0
    for detail_id, parts in detail_texts:
        for part in parts:
            units.append({'unit_id': f'u{order}', 'order_index': order, 'full_text': part,
                          'source': {'locator': {'detail_id': detail_id}}})
            order += 1
    return units


def _payload(detail_texts):
    data = [{'id': detail_id, 'source_order': i, 'data_content': ''.join(parts), 'decode_status': 'decoded_text'}
            for i, (detail_id, parts) in enumerate(detail_texts)]
    return SimpleNamespace(data=data, source=SimpleNamespace(completeness='complete'))


VERSION = {'version_id': 'v1', 'parse_run_id': 'p1', 'file_sha256': 'x'}


class BuildManifestLinearTests(unittest.TestCase):
    def test_grouping_keeps_unit_order_and_empty_details(self):
        texts = [('d1', ['甲', '乙']), ('d2', []), ('d3', ['丙'])]
        manifest = snapshots.build_manifest(_payload(texts), VERSION, _units(texts))
        self.assertEqual([d['unit_ids'] for d in manifest['details']], [['u0', 'u1'], [], ['u2']])
        self.assertEqual([d['status'] for d in manifest['details']], ['transcribed', 'empty', 'transcribed'])
        self.assertEqual(manifest['empty_count'], 1)

    def test_text_mismatch_still_rejected(self):
        texts = [('d1', ['甲', '乙'])]
        payload = _payload(texts); payload.data[0]['data_content'] = '甲'
        with self.assertRaisesRegex(ValueError, 'SNAPSHOT_COVERAGE_INVALID'):
            snapshots.build_manifest(payload, VERSION, _units(texts))

    def test_large_record_is_linear(self):
        texts = [(f'd{i}', [f'{i}']) for i in range(40000)]
        started = time.monotonic()
        manifest = snapshots.build_manifest(_payload(texts), VERSION, _units(texts))
        self.assertEqual(manifest['detail_count'], 40000)
        self.assertLess(time.monotonic() - started, 20.0)


if __name__ == '__main__':
    unittest.main()
