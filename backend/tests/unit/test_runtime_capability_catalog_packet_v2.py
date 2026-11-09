"""Member discovery boundary. Passed records here are synthetic, never deployed."""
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


class PacketV2CatalogTests(unittest.TestCase):
    setUp = fixtures.CatalogAcceptanceTests.setUp
    proofs = fixtures.CatalogAcceptanceTests.proofs
    build = fixtures.CatalogAcceptanceTests.build

    def candidate(self, domain='medication'):
        return json.loads((ROOT / f'tasks/b2-bridge/example-{domain}.json').read_text())['prepared']['candidate']

    def test_pending_is_hidden_and_member_rejected_for_both_real_compiler_outputs(self):
        member = catalog.build_runtime_capability_catalog(role='member', include_resources=False)
        identities = {x[1] for x in PACKET_V2_CAPABILITIES}
        self.assertFalse(identities & {e['id'] for e in member['entries']})
        for domain in ('medication', 'laboratory'):
            with self.subTest(domain=domain):
                details = []
                errors = catalog.validate_catalog_selection(self.candidate(domain), member, issue_details=details)
                self.assertTrue(all('packet_v2_capability_unavailable:' + i in errors for i in identities))
                self.assertNotIn('material_template_required:check_one_record', errors)
                self.assertEqual(catalog.validate_catalog_selection(self.candidate(domain), self.original), [])
                self.assertTrue(all(d['location'] for d in details))

    def test_complete_exact_proofs_open_visibility_selection_and_shared_guard(self):
        index = catalog._load_catalog_metadata()[1].model_copy(update={'records': self.proofs()})
        with patch.object(catalog, '_load_catalog_metadata', return_value=(self.policy, index)):
            member = catalog.build_runtime_capability_catalog(role='member', include_resources=False)
            for item, identity, version, _, slot, *_ in PACKET_V2_CAPABILITIES:
                entry = next(e for e in member['entries'] if e['id'] == identity)
                self.assertEqual((entry['version'], entry['variant']), (version, 'per_check_packet_v2'))
                self.assertEqual(entry['status'], 'accepted')
                self.assertTrue(entry['selectable'])
                self.assertEqual(entry['bindings'][0]['selectable_as'], [slot])
            for domain in ('medication', 'laboratory'):
                candidate = self.candidate(domain)
                self.assertEqual(catalog.validate_catalog_selection(candidate, member), [])
                self.assertTrue(catalog.assert_packet_v2_catalog_selection(candidate['skill_spec']))

    def test_every_used_binding_is_independent_and_offline_or_legacy_proof_cannot_open(self):
        records = self.proofs()
        for item, identity, *_ in PACKET_V2_CAPABILITIES:
            proof = next(r for r in records if r.entry_ref.id == identity)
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
                    errors = catalog.validate_catalog_selection(self.candidate(), member)
                    self.assertIn('packet_v2_capability_unavailable:' + identity, errors)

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
