"""Ordered storage proofs for dense, mixed-source packet membership."""
from copy import deepcopy
import unittest

from app.core.database import dumps_json, loads_json
from app.services import packet_layered_evidence as layered
from app.services import packet_material_selection as selection
from app.services import packet_required_storage as storage
from app.services import packet_v2_required_sources as required_sources
from app.services.packet_storage import wire_hash
from tests.support.packet_material_selection import fixture


class RequiredStorageTests(unittest.TestCase):
    def test_shared_membership_round_trips_order_scope_and_locations(self):
        ids = ['rs_'+f'{i:032x}' for i in range(300)]
        rows = {rid: [dict(unit_id=f'u{i}', char_start=0, char_end=i+1, locator=dict(
            kind='snapshot_detail', detail_id=f'd{i}', manifest_sha256='f'*64))] for i, rid in enumerate(ids)}
        rows[ids[7]].append(dict(page_no=2, unit_id='pdf', representation='table_text',
            char_start=12, char_end=24, source_hash='c'*64))
        rows[ids[17]] = []
        ordered = [*ids[200:], *ids[:200]]

        def binding(ordered, selected, *, missing=()):
            reasons = {rid: ['source_set:a', 'source_set:b'] for rid in ordered}
            reasons[selected].append('object_original')
            return dict(row_ids=sorted(reasons), reasons=reasons,
                read_source_rows=sorted(set(reasons) - set(missing)),
                missing_source_rows=sorted(missing), complete=not missing)

        first = binding(ordered[:-1], ids[0])
        later_order = [*ordered[1:210], ordered[-1], *ordered[210:-1]]
        sparse = binding(later_order, ordered[-1], missing=[ids[7]])
        reorder = binding(ordered[::-1], ids[10])
        pending = dict(reorder, read_source_rows=[], missing_source_rows=reorder['row_ids'], complete=False)
        no_preparation = dict(row_ids=reorder['row_ids'], reasons=reorder['reasons'])
        original = dict(rows=rows, schema_version=required_sources.VERSION,
            by_object=dict(first=first, sparse=sparse, reordered=reorder, pending=pending, read_only=no_preparation))

        packed = storage.pack_required_sources(original)
        self.assertEqual(packed['schema_version'], storage.SCHEMA)
        self.assertLess(len(dumps_json(packed)), len(dumps_json(original)) // 3)
        decoded = storage.restore_required_sources(loads_json(dumps_json(packed), None))
        self.assertEqual(dumps_json(decoded), dumps_json(original))
        self.assertEqual(wire_hash(decoded), wire_hash(original))
        self.assertEqual(required_sources.page_scope(decoded, ['sparse', 'reordered']),
            required_sources.page_scope(original, ['sparse', 'reordered']))

    def test_small_legacy_required_sources_keep_their_format(self):
        _, snapshot, sets = fixture(3)
        original = required_sources.select(snapshot, sets)
        self.assertIs(storage.pack_required_sources(original), original)
        self.assertIs(storage.restore_required_sources(original), original)

    def test_restored_preparation_produces_the_identical_signed_request(self):
        from app.services import packet_v2_input as inputs
        from tests.support.packet_v2 import frozen, preparation, row, snapshot

        background = [row(i) for i in range(1, 261)]
        saved = snapshot(background[:1])
        options = frozen(modern=True)
        prepared = preparation(background)
        original = required_sources.select(saved, {'shared': {'members': background}})
        packed = storage.pack_required_sources(original)
        self.assertEqual(packed['schema_version'], storage.SCHEMA)
        restored = storage.restore_required_sources(loads_json(dumps_json(packed), None))
        pairs = [('o1', 'c1')]
        before = inputs.request(options, saved, dict(prepared, required_sources=original), pairs)
        after = inputs.request(options, saved, dict(prepared, required_sources=restored), pairs)
        self.assertEqual(dumps_json(after), dumps_json(before))
        self.assertEqual(inputs.validate_manifest(after['manifest']), before['messages'])

    def test_background_report_validation_reads_both_shapes(self):
        frozen, snapshot, sets = fixture(265)
        chosen = selection.finalize(selection.plan(frozen, snapshot, sets), [])
        required = required_sources.select(snapshot, sets, selection=chosen)
        delivered = {snapshot['object_ids'][0]: ['o2']}
        coverage = dict(background_selection=chosen,
            background_delivery=selection.delivery_summary(chosen, snapshot, required, delivered),
            background_required_sources=required)
        legacy, _ = layered.report(snapshot, {}, {}, metadata=dict(preparation_coverage=coverage))
        packed = deepcopy(legacy)
        packed['preparation_coverage']['background_required_sources'] = storage.pack_required_sources(required)
        self.assertEqual(packed['preparation_coverage']['background_required_sources']['schema_version'], storage.SCHEMA)
        self.assertEqual(layered.validate_saved(packed)['items'], layered.validate_saved(legacy)['items'])
        self.assertEqual(layered.render(packed), layered.render(legacy))
        packed['preparation_coverage']['background_delivery']['referenced_count'] += 1
        with self.assertRaisesRegex(ValueError, 'background_saved_delivery_invalid'):
            layered.validate_saved(packed)
