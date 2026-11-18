"""Source inspection is not object support; synthetic records, no model or DB."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from app.services import patient_record_snapshots as sources
from app.services.packet_fact_preparation import selected_fields


class SourceDescriptionStep0(unittest.TestCase):
    version = dict(source_metadata_json=dict(directory_types_version='mda-source-types/v3'))

    def validate(self, data_type, data_source, fields, text='合成正文'):
        detail = dict(data_type=data_type, data_source=data_source,
                      data_json=fields, data_content=text)
        sources.validate_bridge_source_scope(dict(payload=SimpleNamespace(data=[detail])), self.version)

    def test_inspected_text_types_accept_only_their_literal_body_and_source(self):
        for typ, origin in [('DIAGNOSIS_INFO', 'ADMISSION_RECORD'),
                            ('ULTRASOUND_REPORT', 'ULTRASOUND_REPORT')]:
            with self.subTest(typ=typ):
                self.validate(typ, origin, dict(content='合成正文'))
                for invalid in [dict(content='不同正文'), dict(summary='合成正文'), None, []]:
                    with self.assertRaisesRegex(ValueError, 'range_unverified'):
                        self.validate(typ, origin, invalid)
                with self.assertRaisesRegex(ValueError, 'range_unverified'):
                    self.validate(typ, 'NEW_SOURCE', dict(content='合成正文'))

    def test_case_info_source_variant_remains_structured_and_background_only(self):
        for origin in ('SUMMARY', 'CASE_INFO'):
            self.validate('CASE_INFO', origin, dict(clinical_diagnosis='合成诊断'))
        # A structured summary in an admission directory is still unapproved.
        with self.assertRaisesRegex(ValueError, 'range_unverified'):
            self.validate('CASE_INFO', 'ADMISSION_RECORD', dict(diagnosis='合成诊断'))
        caps = sources.authoring_bridge_sources(None, user_id=None, is_admin=False)
        projected = {s['id']: s for s in caps['sources']}
        self.assertFalse(projected['CASE_INFO']['target_supported'])
        self.assertEqual(len(projected), 10)
        self.assertEqual(projected['raw_surgery_entries']['data_types'], ['BASIC_INFO'])
        self.assertEqual(projected['pdf_diagnosis_entries']['data_types'], ['PDF_TEXT_ENTRY'])
        self.assertEqual(projected['pdf_diagnosis_entries']['source_kind'], 'pdf')
        raw_entries = projected.pop('raw_explicit_entries')
        self.assertTrue(raw_entries['target_supported'])
        self.assertFalse(raw_entries['background_supported'])
        self.assertEqual(raw_entries['name_field'], 'entry_text')
        self.assertEqual(len(projected), 9)
        self.assertEqual(projected['pdf_order_rows']['source_kind'], 'pdf')
        self.assertEqual(projected['pdf_order_rows']['data_types'], ['PDF_TABLE_ROW'])
        self.assertEqual(projected['pdf_order_rows']['name_field'], 'order_text')
        self.assertNotIn('DIAGNOSIS_INFO', projected)
        self.assertNotIn('ULTRASOUND_REPORT', projected)
        self.assertEqual(projected['TREATMENT']['data_types'], ['TREATMENT'])
        self.assertTrue(projected['TREATMENT']['target_supported'])
        self.assertFalse(projected['treatment_name']['target_supported'])
        self.assertEqual(projected['treatment_name']['data_types'], ['TREATMENT', 'V_TREATMENT'])

    def test_unknown_type_and_uninspected_directory_still_fail_closed(self):
        with self.assertRaisesRegex(ValueError, 'range_unverified'):
            self.validate('NEW_TYPE', 'ADMISSION_RECORD', dict(content='合成正文'))
        old = dict(source_metadata_json=dict(directory_types_version='mda-source-types/v2'))
        with self.assertRaisesRegex(ValueError, 'mapping_unverified'):
            sources.validate_bridge_source_scope(dict(payload=SimpleNamespace(data=[])), old)

    def test_candidate_descriptor_hash_binds_canonical_description(self):
        asset = json.loads((Path(sources.__file__).resolve().parents[1] /
                            'assets/record_source_description.json').read_text())
        actual = asset.pop('description_sha256')
        expected = hashlib.sha256(json.dumps(asset, ensure_ascii=False, sort_keys=True,
            separators=(',', ':')).encode()).hexdigest()
        self.assertEqual(actual, expected)

    def test_finite_field_selection_preserves_missing_and_new_values_across_domains(self):
        # The selector receives declarations, not hard-coded medical categories.
        for field in ('drug_category', 'charge_category', 'test_category'):
            values = dict(values=['selected'], known_values=['selected', 'other'],
                          aliases={}, confirmed=True, source_locator={})
            spec = dict(field_value_sets={field: values})
            for raw, expected in [({}, 'unknown'), ({field: ''}, 'unknown'),
                                  ({field: 'new'}, 'unknown'),
                                  ({field: 'selected'}, 'included'),
                                  ({field: 'other'}, 'excluded')]:
                with self.subTest(field=field, raw=raw):
                    self.assertEqual(selected_fields(raw, deepcopy(spec))[0], expected)


if __name__ == '__main__':
    unittest.main()
