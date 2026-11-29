"""Packet v2 member discovery, registered evidence, and pending-state regression tests."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from tests.unit import test_runtime_capability_catalog_acceptance as fixtures
from app.services import runtime_capability_catalog_service as catalog
from app.services.runtime_capability_catalog_sources import PACKET_V2_CAPABILITIES

ROOT = Path(__file__).resolve().parents[3]
FIXED = 'material.record.fixed_calculation'


class PacketV2CatalogTests(unittest.TestCase):
    setUp = fixtures.CatalogAcceptanceTests.setUp
    proofs = fixtures.CatalogAcceptanceTests.proofs
    build = fixtures.CatalogAcceptanceTests.build

    def candidate(self, domain='medication', *, fixed=False):
        from tests.support.authoring_bridge import candidate
        result = candidate(domain)
        if fixed:
            from tests.unit.test_fixed_calculation import expand, plan, segment
            result['skill_spec']['material_plan']['fact_preparation']['calculation_plan'] = plan(expand(), segment())
        return result

    def unapproved_v2_records(self):
        return [r for r in self.index.records if r.entry_ref.variant != 'per_check_packet_v2']

    def test_global_registration_without_local_context(self):
        identities = {item[1] + ':per_check_packet/v2' for item in PACKET_V2_CAPABILITIES}
        old = 'material.record.original_pages:material_plan'

        def bindings(result):
            return {b['id']: b for entry in result['entries'] for b in entry['bindings']}

        with patch.object(catalog, '_local_approval_context', return_value=None):
            member_catalog = catalog.build_runtime_capability_catalog(
                role='member', access_profile='standard', include_resources=False)
            member = bindings(member_catalog)
            admin = bindings(catalog.build_runtime_capability_catalog(role='admin', include_resources=False))
            prior_admin = bindings(self.build(self.unapproved_v2_records(), role='admin'))
        for binding_id in sorted(identities):
            with self.subTest(binding=binding_id):
                if binding_id == FIXED + ':per_check_packet/v2':
                    self.assertIn(binding_id, admin)
                    self.assertIn(binding_id, prior_admin)
                    continue
                binding = member[binding_id]
                self.assertTrue(binding['availability']['available'])
                self.assertTrue(binding['selectable_as'])
                self.assertEqual(len(binding['acceptance_refs']), 1)
                proof = binding['acceptance_refs'][0]
                self.assertIn(proof['status'], ('passed', 'stale'))
                self.assertIsNone(proof.get('approval_scope'))
                self.assertEqual(proof['metrics']['member_final_acceptance'], 'pending')
                self.assertEqual(admin[binding_id]['availability']['available'],
                                 prior_admin[binding_id]['availability']['available'])
                self.assertEqual(admin[binding_id]['selectable_as'], prior_admin[binding_id]['selectable_as'])
        self.assertFalse(member[old]['availability']['available'])
        self.assertFalse(any(block['id'] == 'record.original_pages' for block in member_catalog['material_blocks']))
        self.assertEqual([proof['status'] for proof in member[old]['acceptance_refs']], ['pending'])
        self.assertEqual(admin[old]['availability']['available'], prior_admin[old]['availability']['available'])
        self.assertEqual(admin[old]['selectable_as'], prior_admin[old]['selectable_as'])

    def test_pending_is_hidden_and_member_rejected_for_both_real_compiler_outputs(self):
        member = self.build(self.unapproved_v2_records(), role='member')
        identities = {x[1] for x in PACKET_V2_CAPABILITIES}
        self.assertFalse(identities & {e['id'] for e in member['entries']})
        for domain in ('medication', 'laboratory'):
            with self.subTest(domain=domain):
                details = []
                errors = catalog.validate_catalog_selection(self.candidate(domain), member, issue_details=details)
                self.assertTrue(all(('material_block_unavailable:record.original_pages' if i == 'material.record.original_pages'
                    else 'packet_v2_capability_unavailable:' + i) in errors for i in identities - {FIXED}))
                self.assertNotIn('packet_v2_capability_unavailable:' + FIXED, errors)
                self.assertIn('packet_v2_capability_unavailable:' + FIXED,
                    catalog.validate_catalog_selection(self.candidate(domain, fixed=True), member))
                self.assertNotIn('material_template_required:check_one_record', errors)
                self.assertEqual(catalog.validate_catalog_selection(self.candidate(domain), self.original), [])
                self.assertTrue(all(d['location'] for d in details))

    def test_complete_exact_proofs_open_visibility_selection_and_shared_guard(self):
        index = catalog._load_catalog_metadata()[1].model_copy(update={'records': self.proofs()})
        with patch.object(catalog, '_load_catalog_metadata', return_value=(self.policy, index)):
            member = catalog.build_runtime_capability_catalog(role='member', include_resources=False)
            for item, identity, version, _, slot, *_ in PACKET_V2_CAPABILITIES:
                entry = next(e for e in member['entries'] if e['id'] == identity)
                binding = next(b for b in entry['bindings'] if b['id'] == identity + ':per_check_packet/v2')
                ref = catalog.binding_entry_ref(entry, binding)
                self.assertEqual((ref.version, ref.variant), (version, 'per_check_packet_v2'))
                self.assertEqual(entry['status'], 'accepted')
                self.assertTrue(entry['selectable'])
                self.assertEqual(binding['selectable_as'], [slot])
            for domain in ('medication', 'laboratory'):
                candidate = self.candidate(domain)
                self.assertEqual(catalog.validate_catalog_selection(candidate, member), [])
                self.assertTrue(catalog.assert_packet_v2_catalog_selection(candidate['skill_spec']))

    def test_every_used_binding_is_independent_and_offline_or_legacy_proof_cannot_open(self):
        records = self.proofs()
        for item, identity, *_ in PACKET_V2_CAPABILITIES:
            proof = next(r for r in records if r.entry_ref.id == identity and r.entry_ref.variant == 'per_check_packet_v2')
            changes = [None, {'kind': 'offline_contract'}, {'status': 'pending'},
                       {'approved_by': None}, {'dependencies': {}},
                       {'entry_ref': proof.entry_ref.model_copy(update={'variant': 'general_record_check'})},
                       {'entry_ref': proof.entry_ref.model_copy(update={'version': 'old'})},
                       {'binding_ref': proof.binding_ref + ':old'}]
            for change in changes:
                with self.subTest(identity=identity, change=change):
                    changed = [r for r in records if r.record_id != proof.record_id]
                    if change is not None:
                        changed.append(proof.model_copy(update=change))
                    member = self.build(changed, role='member')
                    errors = catalog.validate_catalog_selection(self.candidate(fixed=identity == FIXED), member)
                    self.assertIn('material_block_unavailable:record.original_pages' if identity == 'material.record.original_pages'
                        else 'packet_v2_capability_unavailable:' + identity, errors)

    def test_original_pages_merge_preserves_independent_legacy_gate_and_view(self):
        identity = 'material.record.original_pages'
        entries = [e for e in self.original['entries'] if e['id'] == identity]
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        old_id, new_id = identity + ':material_plan', identity + ':per_check_packet/v2'
        self.assertEqual({b['id'] for b in entry['bindings']}, {old_id, new_id})
        self.assertNotEqual(*[b['implementation_hash'] for b in entry['bindings']])
        binding = next(b for b in entry['bindings'] if b['id'] == new_id)
        self.assertEqual(binding['parameters']['owner'], 'app.services.per_check_packet_record_context.RecordContext.prepare')
        for dependency in ('per_check_packet_record_context.py', 'packet_v2_input.py',
                           'tool_runtime/bound_record_reader.py', 'patient_record_runtime_source.py'):
            self.assertIn(dependency, self.dependencies)
        legacy = deepcopy(self.candidate()['skill_spec'])
        legacy.pop('packet_execution')
        legacy['template'] = {'id':'check_one_record', 'version':1, 'variant':'general_record_check'}
        for approved_id, denied_id, candidate in ((new_id, old_id, legacy), (old_id, new_id, self.candidate())):
            records = [r for r in self.proofs() if r.binding_ref != denied_id]
            member = self.build(records, role='member')
            shared = next(e for e in member['entries'] if e['id'] == identity)
            states = {b['id']: b['availability']['available'] for b in shared['bindings']}
            self.assertEqual(states, {approved_id: True, denied_id: False})
            self.assertIn('material_block_unavailable:record.original_pages', catalog.validate_catalog_selection(candidate, member))
            legacy_visible = any(v['id'] == 'record.original_pages' for v in member['material_blocks'])
            self.assertEqual(legacy_visible, approved_id == old_id)
        # The v2 proof alone suffices for v2; old proof remains pending.
        member = self.build([r for r in self.proofs() if r.binding_ref != old_id], role='member')
        self.assertEqual(catalog.validate_catalog_selection(self.candidate(), member), [])
        self.assertEqual(catalog.validate_catalog_selection(legacy, self.original), [])
        records = [r.model_copy(update={'dependencies':{'wrong':'hash'}}) if r.binding_ref==old_id else r
                   for r in self.proofs()]
        admin = self.build(records, role='admin')
        self.assertEqual(next(v for v in admin['material_blocks'] if v['id']=='record.original_pages')['catalog_status'], 'trial')

    def test_original_pages_owner_dependency_drift_changes_fingerprint(self):
        import hashlib
        original = hashlib.sha256
        owner_bytes = (ROOT / 'backend/app/services/per_check_packet_record_context.py').read_bytes()
        def changed(value=b''):
            return original(value + b'\n# synthetic drift' if value == owner_bytes else value)
        with patch.object(hashlib, 'sha256', side_effect=changed):
            drifted = catalog.build_runtime_capability_catalog(role='admin', include_resources=False)
        def fingerprint(value):
            return next(b['implementation_hash'] for e in value['entries'] if e['id']=='material.record.original_pages'
                        for b in e['bindings'] if b['adapter']=='per_check_packet/v2')
        self.assertNotEqual(fingerprint(drifted), fingerprint(self.original))

    def test_unused_optional_material_is_not_claimed_or_gated(self):
        candidate = self.candidate()
        prep = candidate['skill_spec']['material_plan']['fact_preparation']
        prep.update(columns=[], source_sets=[])
        requirements = catalog.packet_v2_selection_requirements(candidate['skill_spec'])
        self.assertEqual({r[0] for r in requirements}, {'input.record_source_rows', 'guarantee.per_check_packet'})
        records = [r for r in self.proofs() if r.entry_ref.id not in
                   ('material.record.fact_preparation', 'material.record.background_source_rows')]
        self.assertEqual(catalog.validate_catalog_selection(candidate, self.build(records, role='member')), [])

    def test_legacy_paths_keep_their_original_template_gate_and_no_v2_requirements(self):
        from app.services.material_blocks.templates import TEMPLATES, assert_template_selection
        template = next(t for t in TEMPLATES if t.variant == 'general_record_check')
        candidate = {'input_schema': template.catalog()['input_schema'],
                     'template': template.reference(), 'material_plan': template.default_plan()}
        member = catalog.build_runtime_capability_catalog(role='member', include_resources=False)
        before = catalog.validate_catalog_selection(candidate, member)
        without_new = deepcopy(member)
        without_new['entries'] = [e for e in member['entries'] if e.get('variant') != 'per_check_packet_v2']
        self.assertEqual(before, catalog.validate_catalog_selection(candidate, without_new))
        self.assertFalse(catalog.assert_packet_v2_catalog_selection(candidate))
        assert_template_selection(candidate, privileged=False)
        untemplated = dict(candidate); untemplated.pop('template')
        with self.assertRaisesRegex(ValueError, 'material_blocks_trial_admin_required'):
            assert_template_selection(untemplated, privileged=False)

    def test_pending_shared_guard_denies_member_and_allows_admin_evidence_collection(self):
        config = self.candidate()['skill_spec']
        pending = self.index.model_copy(update={'records': self.unapproved_v2_records()})
        with patch.object(catalog, '_load_catalog_metadata', return_value=(self.policy, pending)):
            with self.assertRaisesRegex(ValueError, 'packet_v2_capability_unavailable'):
                catalog.assert_packet_v2_catalog_selection(config)
            self.assertTrue(catalog.assert_packet_v2_catalog_selection(config, privileged=True))

    def test_exact_proofs_do_not_override_runtime_or_actor_flags(self):
        from dataclasses import replace
        for flag in ('feature_general_engine', 'deep_agent_tool_runtime_enabled'):
            with self.subTest(flag=flag), patch.object(catalog, 'get_settings',
                    return_value=replace(self.settings, **{flag: False})):
                self.assertTrue(catalog.validate_catalog_selection(self.candidate(), self.build(self.proofs(), role='member')))
        for role in ('inactive', 'viewer'):
            self.assertTrue(catalog.validate_catalog_selection(self.candidate(), self.build(self.proofs(), role=role)))


if __name__ == '__main__':
    unittest.main()
