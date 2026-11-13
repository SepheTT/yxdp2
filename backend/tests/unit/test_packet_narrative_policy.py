"""Proposal loss is a quality notice; missing segments are execution gaps."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest

from tests.support.packet_v2 import frozen, preparation, row, snapshot
from tests.unit.test_packet_narrative import column, proposal, response, source
from app.services import packet_narrative_preparation as n, packet_v2_input as inputs
from app.services import packet_layered_evidence as layered


class NarrativePolicyTests(unittest.TestCase):
    def project(self, values, *, columns=None, text='甲。乙。丙。'):
        columns = columns or [column()]
        plan = n.plan(frozen(modern=True), [source(text, columns=[c['id'] for c in columns])], columns)
        segment = plan['segments'][0]
        result = n.process(segment, response(segment, values))
        final, bound, pages = self.inject(plan, [result])
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['validation_gap_columns'], [])
        self.assertTrue(final['complete'])
        self.assertEqual(final['counts']['proposed'], final['counts']['accepted_before_dedup'] + final['counts']['rejected'])
        self.assertEqual(pages['blocked_pairs'], [])
        self.assertEqual(sum(len(p['target_pairs']) for p in pages['pages']), 6)
        for col in final['columns']:
            self.assertEqual(col['preparation_status'], 'completed')
            self.assertIsNone(col['gap'])
            counts = col['counts']
            self.assertEqual(counts.get('proposed', 0), counts.get('accepted_before_dedup', 0) + counts.get('rejected', 0))
        return result, final, bound, pages

    def inject(self, plan, results):
        final = n.finalize(plan, results)
        rows = [row(1), row(2)]
        prepared = preparation(rows)
        prepared['pair_input_gaps'] = []
        prepared['coverage']['columns'] = []
        bound = n.inject(prepared, final, snapshot(rows), lambda f: dict(source_ref='synthetic', start=f['start'], end=f['end']))
        pages = inputs.pages(frozen(modern=True), snapshot(rows), bound, input_cap=180000)
        return final, bound, pages

    def test_single_rejection_warns_column_and_pairs_without_blocking(self):
        result, final, bound, pages = self.project([proposal('甲。'), proposal('不在原文')])
        col = final['columns'][0]
        self.assertEqual(col['observation_state'], 'present')
        self.assertEqual(col['quality_warnings'][0]['discarded_count'], 1)
        self.assertIn('已丢弃', col['quality_warnings'][0]['notice'])
        self.assertEqual({(p['object_id'], p['check_id']) for p in bound['pair_quality_warnings']}, {('o1', 'c1'), ('o2', 'c1')})
        body = json.loads(pages['pages'][0]['request']['messages'][1]['content'])
        self.assertEqual(body['preparation_coverage']['columns'][0]['quality_warnings'], col['quality_warnings'])
        self.assertEqual([m['text'] for m in body['materials'] if m['kind'] == 'narrative'], ['甲。'])

    def test_all_proposals_rejected_is_undetermined_not_unmentioned(self):
        for bad in (proposal('不在原文'), dict(quote='甲'), 7):
            with self.subTest(bad=bad):
                result, final, bound, _ = self.project([bad])
                self.assertEqual(final['facts'], [])
                col = final['columns'][0]
                self.assertEqual(col['observation_state'], 'undetermined')
                self.assertNotIn('未提及', col['observation_notice'])
                self.assertIn('不能据此认定', col['observation_notice'])
                self.assertEqual(col['quality_warnings'][0]['discarded_count'], 1)

    def test_unattributable_proposal_warns_unit_columns_and_missing_unit_warns_segment(self):
        cols = [column(), column('b', ['c2'])]
        for bad in (dict(proposal('乙。'), column_ids=['typo']),
                    {k:v for k,v in proposal('乙。').items() if k != 'column_ids'},
                    dict(proposal('乙。'), column_ids=['a','typo']),
                    dict(proposal('乙。'), unit_ref='UNSENT')):
            with self.subTest(bad=bad):
                _, final, bound, _ = self.project([proposal('甲。'), bad], columns=cols)
                self.assertEqual([c['quality_warnings'][0]['discarded_count'] for c in final['columns']], [1, 1])
                self.assertEqual(final['columns'][1]['observation_state'], 'undetermined')
                self.assertEqual(len(bound['pair_quality_warnings']), 4)

    def test_relation_missing_end_warns_transitive_dependencies_and_keeps_valid_text(self):
        cols = [column(), column('b', ['c2']), column('c', ['c3'])]
        values = [proposal('甲。', relation=dict(kind='conflicts', target_indexes=[1])),
                  proposal('乙。', columns=['b'], relation=dict(kind='corrects', target_indexes=[2])),
                  proposal('不在原文', columns=['c'])]
        result, final, bound, pages = self.project(values, columns=cols)
        self.assertEqual(result['rejected'][0]['affected_column_ids'], ['a', 'b', 'c'])
        self.assertTrue(all(c['quality_warnings'][0]['discarded_count'] == 1 for c in final['columns']))
        self.assertEqual(final['columns'][2]['observation_state'], 'undetermined')
        self.assertEqual(len(bound['pair_quality_warnings']), 6)
        self.assertTrue(all(p['warnings'][0]['discarded'][0]['relation_gap']['missing_proposal_indexes']==[2]
                            for p in bound['pair_quality_warnings']))
        body = json.loads(pages['pages'][0]['request']['messages'][1]['content'])
        annotations = [a for m in body['materials'] for a in m.get('annotations', [])]
        self.assertTrue(all(a['relation_gap']['missing_proposal_indexes'] == [2] for a in annotations))
        self.assertEqual(len(final['facts']), 2)

    def test_broken_column_binding_uses_trusted_unit_applicability(self):
        cols=[column(),column('b',['c2'])]
        plan=n.plan(frozen(modern=True),[source('甲。',uid='u1'),source('乙。',uid='u2',columns=['b'],checks=['c2'])],cols)
        segment=plan['segments'][0]
        bad=dict(proposal('甲。'),column_ids=['typo'])
        final,_,pages=self.inject(plan,[n.process(segment,response(segment,[bad]))])
        self.assertEqual(final['columns'][0]['observation_state'],'undetermined')
        self.assertTrue(final['columns'][0]['quality_warnings'])
        self.assertFalse(final['columns'][1]['quality_warnings'])
        self.assertEqual(final['columns'][1]['observation_state'],'unmentioned')
        self.assertFalse(pages['blocked_pairs'])

    def test_same_discard_across_columns_counts_once_per_object_check(self):
        _,final,bound,_=self.project([dict(proposal('不在原文'),column_ids=['a','b'])],
                                    columns=[column(),column('b',['c1'])])
        self.assertEqual([c['quality_warnings'][0]['discarded_count'] for c in final['columns']],[1,1])
        self.assertEqual(len(bound['pair_quality_warnings']),2)
        for pair in bound['pair_quality_warnings']:
            self.assertEqual(len(pair['warnings']),1)
            self.assertEqual(pair['warnings'][0]['discarded_count'],1)
            self.assertEqual(pair['warnings'][0]['column_ids'],['a','b'])

    def test_entire_segment_failure_blocks_bound_pairs_and_preserves_denominator(self):
        plan = n.plan(frozen(modern=True), [source('甲。')], [column()])
        segment = plan['segments'][0]
        for raw in (None, dict(content='{', finish_reason='stop'), dict(response(segment), finish_reason='length')):
            with self.subTest(raw=raw):
                final, bound, pages = self.inject(plan, [n.process(segment, raw)])
                self.assertFalse(final['complete'])
                self.assertIsNone(final['columns'][0]['observation_state'])
                self.assertEqual(len(pages['blocked_pairs']), 2)
                self.assertEqual(sum(len(p['target_pairs']) for p in pages['pages']), 4)
        for code in ('narrative_attempt_outcome_unknown', 'narrative_not_started'):
            final, _, pages = self.inject(plan, [n.failed(segment, code)])
            self.assertIsNone(final['columns'][0]['observation_state'])
            self.assertEqual(len(pages['blocked_pairs']), 2)

    def test_rejection_in_one_segment_and_valid_fact_in_another_keeps_notice(self):
        f = frozen(modern=True)
        f['runtime_config']['narrative_preparation']['material_serialized_char_cap'] = 180
        from app.services.packet_v2_contract import extract_profile
        f['extract_profile'] = extract_profile(f)
        plan = n.plan(f, [source('甲乙丙。'*60)], [column()])
        self.assertGreater(len(plan['segments']), 1)
        results = [n.process(s, response(s, [proposal('不在原文')])) for s in plan['segments']]
        # A unique delivered range in another segment supplies a valid point.
        s = plan['segments'][-1]
        results[-1] = n.process(s, response(s, [proposal(s['units'][0]['text'])]))
        final, _, pages = self.inject(plan, results)
        self.assertTrue(final['complete'])
        self.assertEqual(final['columns'][0]['observation_state'], 'present')
        self.assertEqual(final['columns'][0]['quality_warnings'][0]['discarded_count'], len(results)-1)
        self.assertFalse(pages['blocked_pairs'])

    def test_report_notices_survive_rebuild_without_changing_conclusions(self):
        from tests.unit.test_packet_v2 import EvidenceTests
        fixture = EvidenceTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.submit(dict(object_id='o1', check_id='c1', label='issue', scope='applicable',
                            scenario='合成场景', reason='合成说明', recommendation='', basis=[]))
        before, _ = layered.report(fixture.s, fixture.acc.item_rows, fixture.acc.item_findings)
        _, final, bound, _ = self.project([proposal('甲。'), proposal('不在原文')])
        report, _ = layered.report(fixture.s, fixture.acc.item_rows, fixture.acc.item_findings,
                                  metadata=dict(preparation_coverage=bound['coverage']))
        self.assertEqual(report['completion']['automatic_pairs'], before['completion']['automatic_pairs'])
        self.assertEqual(report['completion']['uncompleted_pairs'], before['completion']['uncompleted_pairs'])
        self.assertTrue(report['items'][0]['preparation_warnings'])
        self.assertEqual(layered.validate_saved(json.loads(json.dumps(report))), report)
        altered = deepcopy(report)
        altered['items'][0]['preparation_warnings'] = []
        with self.assertRaises(ValueError):
            layered.validate_saved(altered)
