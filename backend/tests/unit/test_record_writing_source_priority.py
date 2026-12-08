"""Source-priority scheduling through the frozen writing runtime, with synthetic originals."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from backend.tests.unit.test_record_writing import engine, original, version
from app.services import patient_record_snapshots as snapshots
from app.services.check_result_completion import derive, for_saved_run
from app.services.material_blocks import full_read, record_writing as writing


HIS_TYPES = (
    ('LONGTERM_ORDER', 'V_MEDICATION', 'structured_row'),
    ('LONGTERM_ORDER', 'UNMAPPED_TYPE', None),
    ('LONGTERM_ORDER', 'MEDICATION', 'structured_row'),
    ('LABORATORY_REPORT', 'LAB_ITEM', 'structured_row'),
    ('TEMPORARY_ORDER', 'TREATMENT', 'structured_row'),
    ('ADMISSION_RECORD', 'BASIC_INFO', 'free_text'),
    ('COURSE_RECORD', 'COURSE_INFO', 'free_text'),
    ('CASE_COVER', 'BASIC_INFO', 'free_text'),
    ('DISCHARGE_RECORD', 'DISCHARGE_INFO', 'free_text'),
    ('SUMMARY', 'SUMMARY', 'structured_record_with_text'),
    ('LONGTERM_ORDER', 'V_TREATMENT', 'structured_row'),
)


def fixture(priorities=None, *, his=True, described=True, large=True):
    materials = [original(('合成原文。' * (620 if large else 1)), f'u{i}', f'r{i}')
        for i in range(len(HIS_TYPES))]
    e = engine(materials)
    if priorities is not None:
        e.version['skill_config']['writing_section_source_priorities'] = priorities
    e.generation_mode, e.section_requirements = 'sections', e.requirements()
    e.semantic_review = e.optional_missing_check = False
    if his:
        e.context['source_kind'] = e.manifest['identity']['source_kind'] = 'mda_medcase'
        if described:
            e.manifest['source_proof'] = dict(source_description_version='verified-description',
                source_description_sha256='verified-description-hash')
        for unit, item, (source, typ, representation) in zip(e.manifest['units'], materials, HIS_TYPES):
            locator = dict(unit_id=unit['unit_id'])
            unit.update(data_source=source, data_type=typ, representation=representation,
                navigation_only=source == 'SUMMARY', locator=locator, document_ids=[], page_no=None)
            item['source'].update(locator=locator, page_no=None)
        e.reader.read.side_effect = [dict(items=[item], complete=True) for item in materials]
    else:
        pages = [materials[start:start+4] for start in range(0, len(materials), 4)]
        for index, (unit, item) in enumerate(zip(e.manifest['units'], materials)):
            unit['page_no'] = item['source']['page_no'] = index // 4 + 1
        e.reader.read.side_effect = [dict(items=page, complete=True) for page in pages]
    e.coverage = full_read.Coverage(e.manifest)
    e.originals = []
    e.original_aliases.clear()
    e.original_index.clear()
    e.source_claims.clear()
    e.budget.max_input = 4500
    return e, materials


def queued_refs(e):
    return [ref for batch in e.draft_batches for ref in batch['mapping']]


def validate_report(conn, run_id, draft, registry, **kwargs):
    return dict(output_object=deepcopy(draft), output='', audit=dict(rejections=[]), warnings=[])


class WritingSourcePriorityTests(unittest.TestCase):
    def test_his_chapter_order_keeps_aliases_physical_tail_and_readback_ranges(self):
        e, materials = fixture({'handoff': ['LABORATORY_REPORT', 'DISCHARGE_RECORD'],
            'ticketing': ['LONGTERM_ORDER_BASE', 'TEMPORARY_ORDER_BASE', 'COURSE_RECORD', 'CASE_COVER'],
            'context': ['CASE_COVER', 'ADMISSION_RECORD']})
        e.prepare()
        full = e.batches[0]
        # The host summary unit is accounted as navigation, never sent or aliased.
        self.assertEqual(list(full['mapping']), [f'S{i}' for i in range(1, 11)])
        self.assertEqual(list(full['mapping'].values()), materials[:9] + materials[10:])
        self.assertEqual(e.navigation_originals, [materials[9]])
        self.assertEqual(queued_refs(e), ['S8', 'S6', 'S3', 'S5', 'S7', 'S4', 'S9', 'S1', 'S2', 'S10'])
        self.assertEqual(e.coverage.compact_summary()['delivered_chars'], len(materials[9]['text']))

        def send(messages, tools, **kwargs):
            e.budget.input_sent(messages)
            return dict(content='{"sections":{}}', finish_reason='stop')

        e.call_model = send
        first = e.draft_batches[0]
        e.generate_draft(first, None)
        width = len(materials[0]['text'])
        physical_positions = sorted(materials.index(original) for original in first['mapping'].values())
        self.assertEqual(e.draft_windows[0]['ranges'], full_read.union((i * width, (i + 1) * width)
            for i in physical_positions))
        self.assertEqual(e.coverage.compact_summary()['processed_chars'], width * (len(physical_positions) + 1))
        for batch in e.draft_batches[1:]:
            e.generate_draft(batch, None)
        with patch('app.services.material_blocks.transaction.validate_report', side_effect=validate_report):
            report = json.loads(writing.encoded(e.validate()['output_object']))
        completion = derive(report, version=e.version)
        reading = completion['record_writing']['reading']
        self.assertTrue(reading['completed'])
        self.assertEqual(reading['processed_chars'], sum(len(item['text']) for item in materials))
        self.assertEqual(reading['pending_read'], [])
        self.assertIsNone(completion['scope_note'])

    def test_generic_strata_follow_authored_priority_with_whole_orders_or_labs_first(self):
        for description, sources, first in (
            ('收费复核', ['LONGTERM_ORDER', 'CASE_COVER', 'LABORATORY_REPORT'], ['S1', 'S3', 'S10', 'S8', 'S4']),
            ('检验趋势', ['LABORATORY_REPORT', 'LONGTERM_ORDER', 'CASE_COVER'], ['S4', 'S1', 'S3', 'S10', 'S8']),
        ):
            with self.subTest(description=description):
                e, _ = fixture({'context': sources})
                e.prepare()
                self.assertEqual(queued_refs(e)[:len(first)], first)

    def test_virtual_original_requires_same_rank_for_each_physical_part(self):
        e, materials = fixture({'context': ['LABORATORY_REPORT', 'LONGTERM_ORDER_BASE']})
        combined = original('合成原文。\n合成原文。', 'v', 'rv')
        combined['source']['physical_spans'] = [dict(unit_id=uid, start=0, end=5,
            chunk_start=offset, chunk_end=offset + 5) for uid, offset in [('u2', 0), ('u3', 6)]]
        mapped = {'S1': combined, 'S2': materials[3], 'S3': materials[2], 'S4': materials[0]}
        self.assertEqual(e.draft_refs({'mapping': mapped}), ['S2', 'S3', 'S1', 'S4'])
        self.assertTrue(all(part[1:3] == (0, 5) for part in full_read.physical_parts(combined)))

    def test_direct_messages_are_identical_for_his_and_pdf_with_priorities(self):
        for his in (True, False):
            with self.subTest(his=his):
                baseline, _ = fixture(his=his, large=False)
                configured, _ = fixture({'context': ['CASE_COVER']}, his=his, large=False)
                for e in baseline, configured:
                    e.prepare()
                    self.assertFalse(e.draft_batches)
                self.assertEqual([baseline.generation_messages(s.key) for s in baseline.shape.sections],
                    [configured.generation_messages(s.key) for s in configured.shape.sections])
                with patch('app.services.material_blocks.transaction.validate_report', side_effect=validate_report):
                    self.assertEqual(baseline.validate(), configured.validate())

    def test_pdf_and_unverified_his_read_in_physical_order_with_plain_saved_note(self):
        for his, optional_check in ((False, False), (False, True), (True, False)):
            with self.subTest(his=his, optional_check=optional_check):
                baseline, _ = fixture(his=his, described=False)
                configured, _ = fixture({'context': ['CASE_COVER']}, his=his, described=False)
                for e in baseline, configured:
                    e.optional_missing_check = optional_check
                    e.prepare()
                self.assertEqual(queued_refs(baseline), queued_refs(configured))
                with patch('app.services.material_blocks.transaction.validate_report', side_effect=validate_report):
                    baseline_report = json.loads(writing.encoded(baseline.validate()['output_object']))
                    configured_report = json.loads(writing.encoded(configured.validate()['output_object']))
                # Readback has the saved checkpoint and shape without the authoring form.
                saved = dict(run_id='run', status='failed', skill_version_snapshot={
                    'output_schema': configured.version['output_schema']})
                baseline_result = for_saved_run(dict(saved, output_object=baseline_report))
                result = for_saved_run(dict(saved, output_object=configured_report))
                self.assertEqual(result['scope_note'], '原文类别无法可靠识别，本次按原文顺序读取。' if his else
                    '原文类别无法可靠识别，本次按原页序读取。')
                for key in ('state', 'pending', 'manual'):
                    self.assertEqual(result[key], baseline_result[key])
                if not optional_check:
                    baseline_report['record_writing']['reading']['source_priority_fallback'] = True
                    self.assertIsNone(for_saved_run(dict(saved, output_object=baseline_report))['scope_note'])

    def test_frozen_priorities_validate_known_ids_and_confirmed_sections(self):
        for priorities in ({'context': ['UNSUPPORTED']}, {'unknown': ['LABORATORY_REPORT']},
                {'context': ['LABORATORY_REPORT', 'LABORATORY_REPORT']}):
            with self.subTest(priorities=priorities):
                v = version()
                v['skill_config']['material_plan']['ledger_mode'] = 'not_applicable'
                v['skill_config']['writing_section_source_priorities'] = priorities
                with self.assertRaisesRegex(ValueError, 'writing_section_source_priorities_invalid'):
                    writing.declaration(v, complete=True)
        self.assertTrue(writing.has_declaration(dict(skill_config=dict(
            writing_section_source_priorities={'context': ['LABORATORY_REPORT']}))))
        options = {option['id'] for option in snapshots.writing_source_options()}
        self.assertIn('LONGTERM_ORDER_BASE', options)
        self.assertIn('TEMPORARY_ORDER_BASE', options)
        self.assertTrue({'SUMMARY', 'CASE_INFO', 'V_MEDICATION', 'V_TREATMENT'}.isdisjoint(options))
