"""Pure guards for the operational re-extraction script; no database fixture."""
import copy
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location('reextract_document_identity', ROOT / 'scripts/ops/reextract_document_identity.py')
ops = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ops)


class ReextractGuardTests(unittest.TestCase):
    def setUp(self):
        self.old = dict(product=dict(specifications=['old'], manufacturer='same'),
            source_snapshot=dict(source_file_id=None, file_sha256='hash', parse_run_id='parse',
                                 projection_id='projection', projection_hash='projection-hash'),
            provenance={'product.specifications': [dict(chunk_id='old')]},
            extractor_version='old', extraction_key='old', issues=['old'])
        self.new = copy.deepcopy(self.old)
        self.new['product']['specifications'] = ['new']
        self.new['provenance']['product.specifications'] = [dict(chunk_id='new')]
        self.new.update(extractor_version='new', extraction_key='new', issues=[])

    def test_allowed_product_provenance_and_extraction_record(self):
        self.assertEqual(ops.forbidden_diffs(self.old, self.new, ['product.specifications'], 'file'), [])

    def test_unlisted_field_is_rejected_even_with_allowed_sibling(self):
        self.new['product']['manufacturer'] = 'changed'
        bad = ops.forbidden_diffs(self.old, self.new, ['product.specifications'], 'file')
        self.assertEqual([d['field'] for d in bad], ['product.manufacturer'])

    def test_unlisted_provenance_is_rejected(self):
        self.new['provenance']['product.manufacturer'] = []
        self.assertIn('provenance.product.manufacturer',
            [d['field'] for d in ops.forbidden_diffs(self.old, self.new, ['product.specifications'], 'file')])

    def test_absent_and_null_are_distinct(self):
        self.assertEqual(len(ops.field_diffs({}, {'x': None})), 1)
        self.assertNotEqual(ops.draft_hash({}), ops.draft_hash({'x': None}))

    def test_manual_basis_at_any_depth_even_empty(self):
        self.assertTrue(ops.has_manual_basis({'nested': [None, {'deep': {'manual_basis': ''}}]}))
        self.assertFalse(ops.has_manual_basis({'reason': 'manual_basis', 'nested': [1, None, {}]}))

    def test_source_file_backfill_matches_document_and_entire_snapshot(self):
        self.new['source_snapshot']['source_file_id'] = 'file'
        self.assertTrue(ops.source_file_backfill_allowed(self.old, self.new, 'file'))
        self.assertEqual(ops.forbidden_diffs(self.old, self.new, ['product.specifications'], 'file'), [])
        self.new['source_snapshot']['projection_hash'] = 'changed'
        self.assertFalse(ops.source_file_backfill_allowed(self.old, self.new, 'file'))
        self.assertIn('source_snapshot.source_file_id',
            [d['field'] for d in ops.forbidden_diffs(self.old, self.new, ['product.specifications'], 'file')])

    def test_source_file_wrong_value_or_existing_id_is_rejected(self):
        self.new['source_snapshot']['source_file_id'] = 'wrong'
        self.assertFalse(ops.source_file_backfill_allowed(self.old, self.new, 'file'))
        self.old['source_snapshot']['source_file_id'] = 'previous'
        self.new['source_snapshot']['source_file_id'] = 'file'
        self.assertFalse(ops.source_file_backfill_allowed(self.old, self.new, 'file'))

    def test_source_snapshot_cannot_be_allowlisted(self):
        with self.assertRaises(ops.GuardError):
            ops.config_checked(dict(doc_type='other', actor='test', reason='test',
                                    allowed_fields=['source_snapshot']))

    def test_no_unverified_volatile_field_is_ignored(self):
        self.new['generated_at'] = 'future'
        self.assertIn('generated_at', [d['field'] for d in ops.forbidden_diffs(
            self.old, self.new, ['product.specifications'], 'file')])
        self.assertNotEqual(ops.draft_hash({'generated_at': 'a'}), ops.draft_hash({'generated_at': 'b'}))

    def test_exclusion_values_are_bounded(self):
        delta = ops.summarized([dict(field='product.specifications', old=['x' * 200000], new=['中文' * 100])])
        self.assertLessEqual(len(delta[0]['old']), 40)
        self.assertLessEqual(len(delta[0]['new']), 40)

    def test_output_cannot_overwrite_backup_readback(self):
        with self.assertRaisesRegex(ops.GuardError, 'OUTPUT_OVERLAPS_INPUT'):
            ops.check_output_path('/tmp/b.json.readback.json', ['/tmp/p.json'], '/tmp/b.json')

    def test_json_boolean_integer_and_float_are_distinct(self):
        self.assertEqual([d['field'] for d in ops.field_diffs({'schema_version': True}, {'schema_version': 1})],
                         ['schema_version'])
        self.assertTrue(ops.field_diffs({'x': [1]}, {'x': [1.0]}))
        self.old['schema_version'] = True
        self.new['schema_version'] = 1
        self.assertIn('schema_version', [d['field'] for d in ops.forbidden_diffs(
            self.old, self.new, ['product.specifications'], 'file')])

    def test_json_null_formal_card_is_excluded_even_when_driver_returns_none(self):
        class Connection:
            def execute(self, *_args):
                return self

            def fetchone(self):
                return dict(no_formal_card=False, has_edit=False)

        row = dict(doc_id='sample', doc_type='drug_label', identity_card_json=None,
            identity_card_draft_json={}, identity_card_state='pending', source_version_state='current')
        reasons = ops.guard_failures(Connection(), row,
            dict(doc_type='drug_label', allowed_fields=[], actor='test', reason='test'))
        self.assertIn('formal_card_present', [r['reason'] for r in reasons])


if __name__ == '__main__':
    unittest.main()
