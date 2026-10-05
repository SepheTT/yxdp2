"""Real export spellings only; no prescription or patient data."""
from tests.support import test_env  # noqa: F401
from dataclasses import replace
import unittest
from app.services.terminology_vocabulary import load_seed, match_term, _plain, _freeze

V2 = 'whole-cell-pair/v2'

class PairMatcherTests(unittest.TestCase):
    def setUp(self): self.snapshot = load_seed()
    def match(self, raw, dimension='route', snapshot=None):
        return match_term(raw, dimension, snapshot or self.snapshot, matcher_version=V2)

    def test_real_route_inventory_and_width_variants(self):
        for raw, cid in [('口服(口服)', 'oral'), ('口服（口服）', 'oral'),
                         ('静脉滴注(静脉滴注)', 'iv_drip'), ('吸入(吸入)', 'inhalation'),
                         (' 口服（ PO ） ', 'oral')]:
            with self.subTest(raw=raw):
                result = self.match(raw)
                self.assertEqual((result['status'], result['concept_id']), ('matched', cid))
                self.assertEqual(result['raw_text'], raw)
                self.assertEqual(result['span'], [0, len(raw)])
                self.assertEqual(result['matcher_version'], V2)
                self.assertEqual(result['terminology_ref'], self.snapshot.ref)
                self.assertEqual(match_term(raw, 'route', self.snapshot)['status'], 'unknown')
        for raw in ['嚼服(嚼服)', '口含(口含)']:
            self.assertEqual(self.match(raw)['status'], 'unknown')

    def test_frequency_same_concept_and_conflicts(self):
        for raw, cid in [('qd(每日一次)', 'qd'), ('qn（qn）', 'qn'), ('q12h(每12小时)', 'q12h')]:
            self.assertEqual(self.match(raw, 'frequency')['concept_id'], cid)
        for raw, dimension in [('口服(静脉滴注)', 'route'), ('qd(bid)', 'frequency'), ('qd(q24h)', 'frequency'), ('5/day(6/day)', 'frequency'), ('术前(术前30min)', 'frequency')]:
            result = self.match(raw, dimension)
            self.assertEqual(result['status'], 'ambiguous')
            self.assertFalse(result['recognized'])
            self.assertIsNone(result['concept_id'])

    def test_any_unrecognized_side_unknown_and_no_substring_or_nested_match(self):
        for raw in ['口服(未知)', '未知(口服)', 'iv(静滴)', '外用(外用)', '口服()',
                    '(口服)', '口服(口服)额外', '口服(口服(口服))', '口服（口服)',
                    '口服(口服）', '口服（口服）（口服）', '口服(口服)/静滴']:
            self.assertEqual(self.match(raw)['status'], 'unknown', raw)

    def test_whole_cell_alias_always_precedes_pair(self):
        payload = _plain(self.snapshot.payload)
        payload['aliases'].append(dict(text='口服(静滴)', dimension='route', concept_id='oral',
                                       status='matched', source_refs=['synthetic-whole-alias']))
        snapshot = replace(self.snapshot, payload=_freeze(payload))
        self.assertEqual(self.match('口服(静滴)', snapshot=snapshot)['concept_id'], 'oral')
        payload['aliases'][-1].update(concept_id=None, status='ambiguous')
        self.assertEqual(self.match('口服(静滴)', snapshot=replace(snapshot, payload=_freeze(payload)))['status'], 'ambiguous')

    def test_exact_v1_results_unchanged_and_unsupported_version_fails(self):
        for raw, dim in [('口服', 'route'), ('iv', 'route'), ('st', 'frequency'), ('q48h', 'frequency')]:
            old = match_term(raw, dim, self.snapshot)
            self.assertEqual(old, match_term(raw, dim, self.snapshot, matcher_version='whole-cell/v1'))
            new = self.match(raw, dim)
            new.pop('matcher_version')
            self.assertEqual(new, old)
        with self.assertRaisesRegex(ValueError, 'matcher_version_unsupported'):
            match_term('口服', 'route', self.snapshot, matcher_version='unknown/v3')
