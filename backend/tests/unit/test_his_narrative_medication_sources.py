"""Full HIS medication projection from validated synthetic narrative facts."""
import copy
import unittest

from tests.support.his_facts import CATALOG, detail, snapshot
from tests.unit.test_patient_record_facts import META, no_fact
from app.services import patient_record_facts as facts
from app.services.patient_record_medication_service import compute_medication_list
from app.services.patient_record_medication_contract import validate_medication_list


def narrative(did='n', name='乙药'):
    row = detail(did, typ='TEXT', source='COURSE_RECORD')
    row.update(data_content=f'计划使用{name} 2 mg 口服 每日一次。', data_json={})
    return row


def model(task, context, *args):
    if task != 'patient_record_fact_observations_v1':
        return no_fact(context)
    unit = context['units'][0]
    name = '未知药' if '未知药' in unit['text'] else '乙药'
    return dict(facts=[dict(ref=unit['ref'], dimension='medication_order', fields=dict(
        name=name, order_type='其他', dose='2', unit='mg', route='口服', frequency='每日一次'))],
        no_fact=[], needs_review=[], failed=[]), META


def full_snapshot():
    frozen = snapshot(detail('a'), narrative(), narrative('gap', '未知药'), mode='full')
    for work in facts.build_work(frozen):
        result = facts.advance(work, {}, 'v', {}, model)
        for occurrence, fact in facts.revalidate_result(work, result):
            frozen['facts'].append(dict(occurrence_id=occurrence, payload=fact, sources=fact['sources']))
    return frozen


class NarrativeMedicationSources(unittest.TestCase):
    def test_full_mixed_list_classification_and_literal_fields_replay(self):
        frozen = full_snapshot()
        result = compute_medication_list(frozen, CATALOG)
        self.assertEqual(result['total'], 3)
        self.assertEqual(len(result['partitions']['order']), 1)
        self.assertEqual(len(result['partitions']['narrative_mention']), 2)
        self.assertEqual(result['catalog_gap'], 1)
        for item in result['items'] + result['unresolved_items']:
            if item['source_role'] != 'narrative_mention':
                continue
            self.assertTrue(item['reference_only'])
            self.assertEqual(item['quality'], 'needs_review')
            self.assertEqual(item['order_type'], '其他')
            self.assertEqual(item['assertion'], '计划使用')
            for field in ('name', 'dose', 'unit', 'route', 'frequency', 'assertion', 'order_type'):
                refs = item['field_sources'][field]
                self.assertTrue(refs, field)
                for source in refs:
                    loc = source['locator']
                    unit = next(u for u in frozen['units'] if u['unit_id'] == loc['unit_id'])
                    row = next(d for d in frozen['details'] if d['id'] == loc['detail_id'])
                    self.assertEqual(unit['full_text'][loc['start']:loc['end']],
                                     row['data_content'][loc['detail_start']:loc['detail_end']])
                    self.assertFalse(source['citation_eligible'])
                    if field == 'order_type':
                        self.assertEqual(source['rule'], 'fact_context_classification')
                        self.assertNotIn(field, source['field_spans'])
                    else:
                        self.assertIn(item[field], source['field_spans'][field])

    def test_missing_literal_binding_is_never_replaced_by_context(self):
        frozen = full_snapshot()
        for fact in frozen['facts']:
            if not fact['payload'].get('his_mapping'):
                for source in fact['sources']:
                    source['field_spans'].pop('dose')
        with self.assertRaisesRegex(ValueError, 'medication_field_source_missing'):
            compute_medication_list(frozen, CATALOG)

    def test_missing_classification_or_literal_sources_and_forged_locator_rejected(self):
        original = compute_medication_list(full_snapshot(), CATALOG)
        for field in ('order_type', 'dose', 'name'):
            changed = copy.deepcopy(original)
            item = next(i for i in changed['items'] if i['source_role'] == 'narrative_mention')
            item['field_sources'][field] = []
            with self.assertRaisesRegex(ValueError, 'medication_field_source_missing'):
                validate_medication_list(changed)
        for key in ('version_id', 'manifest_sha256', 'snapshot_sha256', 'unit_id', 'detail_id'):
            changed = copy.deepcopy(original)
            item = next(i for i in changed['items'] if i['source_role'] == 'narrative_mention')
            item['field_sources']['order_type'][0]['locator'][key] = 'f' * 64
            with self.assertRaises(ValueError):
                validate_medication_list(changed)
