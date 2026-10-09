"""Target ownership recovery with unchanged schema, quote and authority checks."""
import json
import unittest

from tests.unit import test_authoring_analysis as fixtures


def annotation(**changes):
    return dict(section='checks', field_key='checks', quote='年龄', kind='must_fix',
                category='platform_limit', problem='问题', advice='核对', cannot_do_id='invented', **changes)


def foreign(**changes):
    values = annotation()
    values.update(section='output', field_key='output', quote='输出结果', **changes)
    return values


class OutOfTargetTests(unittest.TestCase):
    setUp = fixtures.AnalysisTests.setUp
    tearDown = fixtures.AnalysisTests.tearDown
    begin = fixtures.AnalysisTests.begin
    run_target = fixtures.AnalysisTests.run_target

    def analyze(self, annotations, required_information=()):
        self.model.chat_tools_exact.return_value = fixtures.response(dict(
            annotations=annotations, required_information=list(required_information)))
        return self.run_target(self.begin(targets=['t0']))

    def count(self, state):
        return json.loads(state.targets[0].attempts_json)['a1']['out_of_target_dropped']

    def test_mixed_annotations_drop_foreign_and_count_before_dedup(self):
        state = self.analyze([annotation(), foreign(), foreign()])
        target = state.targets[0]
        self.assertEqual(target.status, 'completed')
        self.assertTrue(target.model_analyzed)
        self.assertEqual(self.count(state), 2)
        self.assertEqual(len(target.envelope.projection.annotations), 1)
        kept = target.envelope.projection.annotations[0]
        self.assertEqual((kept.section, kept.kind, kept.cannot_do_id), ('checks', 'suggestion', None))
        self.assertEqual(self.model.chat_tools_exact.call_count, 1)

    def test_all_foreign_complete_without_annotations_and_show_existing_message(self):
        state = self.analyze([foreign()])
        self.assertEqual(state.status, 'completed')
        self.assertEqual(state.targets[0].envelope.projection.annotations, ())
        self.assertTrue(state.targets[0].model_analyzed)
        self.assertEqual(state.message, '仅分析所选栏目，没发现明显问题')
        self.assertEqual(self.count(state), 1)
        record = json.loads(state.targets[0].attempts_json)['a1']
        self.assertEqual(set(record), {'status', 'started_at', 'audit_source_id', 'finished_at', 'reason_code', 'usage', 'out_of_target_dropped'})

    def test_related_quote_mismatch_fails_on_kept_annotation_only(self):
        bad_related = [dict(section='output', field_key='output', quote='不存在')]
        self.model.chat_tools_exact.return_value = fixtures.response(dict(annotations=[annotation(related_locations=bad_related)]))
        state = self.run_target(self.begin(request_id='kept', targets=['t0']))
        self.assertEqual(state.targets[0].status, 'failed')
        self.assertEqual(state.targets[0].reason_code, 'analysis_envelope_quote_mismatch')
        self.assertIsNone(state.message)
        # A foreign annotation is discarded whole, so its references cannot fail the target.
        self.model.chat_tools_exact.return_value = fixtures.response(dict(annotations=[annotation(), foreign(related_locations=bad_related)]))
        state = self.run_target(self.begin(request_id='foreign', targets=['t0']))
        self.assertEqual(state.targets[0].status, 'completed')
        self.assertEqual(self.count(state), 1)
        self.assertEqual(len(state.targets[0].envelope.projection.annotations), 1)

    def test_required_information_mismatch_or_foreign_location_still_fails(self):
        for index, info in enumerate((dict(section='checks', field_key='checks', quote='不存在', label='信息'),
                                      dict(section='output', field_key='output', quote='输出结果', label='信息'))):
            self.model.chat_tools_exact.return_value = fixtures.response(dict(annotations=[foreign()], required_information=[info]))
            state = self.run_target(self.begin(request_id=str(index), targets=['t0']))
            self.assertEqual(state.targets[0].reason_code, 'analysis_envelope_quote_mismatch')
            self.assertFalse(state.targets[0].model_analyzed)

    def test_existing_acceptance_related_quotes_and_required_information_unchanged(self):
        state = self.analyze([annotation(related_locations=[dict(section='output', field_key='output', quote='输出结果')])],
                             [dict(section='checks', field_key='checks', quote='年龄', label='年龄')])
        self.assertEqual(state.status, 'completed')
        self.assertEqual(self.count(state), 0)
        kept = state.targets[0].envelope.projection.annotations[0]
        self.assertEqual((kept.kind, kept.anchor.status), ('suggestion', 'unique'))
        self.assertEqual(kept.related_locations[0].quote, '输出结果')
        self.assertEqual(len(state.targets[0].envelope.projection.required_information), 1)

    def test_foreign_annotation_still_must_pass_strict_schema(self):
        bad = foreign()
        bad['replacement'] = 'PRIVATE-PAYLOAD'
        state = self.analyze([bad])
        self.assertEqual(state.targets[0].reason_code, 'analysis_schema_error')
        self.assertNotIn('PRIVATE-PAYLOAD', state.model_dump_json())

    def test_workflow_other_card_is_dropped_despite_same_section_and_field(self):
        self.snap, self.deps = fixtures.snapshot(self.form_id, mode='workflow')
        # The primary identity includes step_id; section/field alone is insufficient.
        self.model.chat_tools_exact.return_value = fixtures.response(dict(annotations=[dict(
            section='checks', step_id='other-card', field_key='description', quote='年龄',
            kind='suggestion', category='other', problem='问题', advice='核对')]))
        state = self.run_target(self.begin(targets=['t0']))
        self.assertEqual(state.targets[0].status, 'completed')
        self.assertEqual(state.targets[0].envelope.projection.annotations, ())
        self.assertEqual(self.count(state), 1)
