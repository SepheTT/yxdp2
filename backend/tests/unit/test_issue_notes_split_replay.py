"""Sanitized persisted-output replay: scope, note projection, merge and export.

These snapshots do not validate original receipt provenance. New-contract variants
explicitly relocate the two known explanations, never infer their category.
"""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from openpyxl import load_workbook
from app.services import patient_record_result_contract as gate
from app.services.batch_check_service import project_item
from app.services.batch_check_export_service import workbook_bytes
from app.services.material_blocks.assembly import DeliverySet
from app.services.material_blocks.medication_batches import merge
from app.services.material_blocks.run_budget import RunBudget
from app.services.material_blocks.scope import summarize

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures' / 'issue_notes_split'


class PersistedOutputReplay(unittest.TestCase):
    def fixture(self, number):
        return json.loads((FIXTURES / f'output_{number}.json').read_text())['report']

    def delivery(self, report):
        delivery = DeliverySet({})
        screens = {r['entry_id']: r['scope_screen'] for r in report['scope_screening']}
        delivery.expected = {r['entry_id']: {**r, 'scope_screen': screens[r['entry_id']]} for r in report['ledger']}
        delivery.expected_complete = report['material_coverage']['expected_complete']
        return delivery

    def project(self, report):
        item = dict(item_index=0, **report['encounter_ref'], child_run_id='offline', status='success')
        return project_item(item, dict(run_id='offline', status='success'), report)

    def test_both_old_outputs_replay_without_text_reclassification(self):
        for number, count in ((1, 21), (2, 60)):
            with self.subTest(fixture=number):
                report = self.fixture(number)
                original = deepcopy(report['issues'])
                summarize(report, self.delivery(report))
                self.assertEqual(report['issues'], original)
                self.assertEqual(self.project(report)['issue_count'], 2)
                self.assertEqual(self.project(report)['not_applicable_count'], count)
                self.assertIn(original[0]['problem'], gate.render_report(report))
                self.assertEqual(report.get('summary_notes', []), [])

    def test_explicit_note_variants_replay_without_drug_binding_and_export_zero_issues(self):
        for number, count in ((1, 21), (2, 60)):
            with self.subTest(fixture=number):
                report = self.fixture(number)
                # This is a declared new-format variant, not a historical model output.
                notes = [dict(text=i['problem'], fact_ids=i['fact_ids']) for i in report['issues']]
                report.update(issues=[], summary_notes=[])
                gate._validate_notes(dict(notes=notes), report, dict(warnings=[]))
                summarize(report, self.delivery(report))
                self.assertEqual([n['text'] for n in report['summary_notes']], [n['text'] for n in notes])
                projected = self.project(report)
                self.assertEqual((projected['issue_count'], projected['not_applicable_count']), (0, count))
                self.assertEqual(projected['status'], 'not_applicable')
                text = gate.render_report(report)
                self.assertTrue(all(n['text'] in text for n in notes))
                book = load_workbook(BytesIO(workbook_bytes(dict(items=[projected], counts=dict(issue_count=0), status='success', unfinished=False))))
                self.assertEqual(book['逐份汇总']['H2'].value, 0)
                self.assertTrue(all(n['text'] in book['逐份汇总']['X2'].value for n in notes))

    def test_notes_merge_remaps_colliding_facts_and_preserves_legacy_note_shape(self):
        reports = []
        for n in (1, 2):
            report = self.fixture(n)
            # Colliding fact IDs with distinct contents need a batch prefix.
            report['facts'][0]['assertion'] = f'合成分批差异{n}'
            report['issues'] = []
            report['summary_notes'] = [dict(text=f'分批说明{n}', fact_ids=['fact_1'], unverified_fact_ids=[])]
            report['ledger'] = []
            reports.append(dict(output_object=report, audit={}, warnings=[]))
        reports[1]['output_object']['summary_notes'].append(dict(issue=dict(problem='历史说明',
            trigger='{fact:fact_1}', reasoning='', recommendation='', fact_ids=['fact_1'])))
        # Isolate merge from unrelated runtime coverage annotation.
        with patch('app.services.material_blocks.runtime.annotate_report', side_effect=lambda result, *a, **kw: result):
            saved = merge(reports, DeliverySet({}), [], RunBudget({}))['output_object']
        self.assertEqual(saved['issues'], [])
        self.assertEqual(saved['summary_notes'][0]['fact_ids'], ['fact_1'])
        self.assertEqual(saved['summary_notes'][1]['fact_ids'], ['b2_fact_1'])
        self.assertEqual(saved['summary_notes'][2]['issue']['trigger'], '{fact:b2_fact_1}')
        self.assertEqual(len(saved['summary_notes']), 3)
