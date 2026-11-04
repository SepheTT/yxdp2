"""Promotion boundary tests. All 'passed' proofs here are synthetic fixtures."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from dataclasses import replace
import unittest
from unittest.mock import MagicMock, patch

from app.core.config import get_settings
from app.schemas.runtime_capability_catalog import AcceptanceIndex, AcceptanceRef, EntryRef
from app.services import runtime_capability_catalog_service as catalog




class CatalogAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.settings = replace(get_settings(), feature_general_engine=True,
            deep_agent_tool_runtime_enabled=True, feature_general_workflow_v2=True)
        settings_patch = patch.object(catalog, 'get_settings', return_value=self.settings)
        settings_patch.start()
        self.addCleanup(settings_patch.stop)
        self.policy, self.index = catalog._load_catalog_metadata()
        with patch.object(catalog, '_catalog_hash', wraps=catalog._catalog_hash) as fingerprints:
            self.original = catalog.build_runtime_capability_catalog(role='admin', include_resources=False)
        self.dependencies = next(call.args[0]['dependencies'] for call in fingerprints.call_args_list
                                 if 'entry' in call.args[0])

    def proofs(self, entries=None):
        """Populate the EXISTING gate's required fields, never the deployed index."""
        return [AcceptanceRef(record_id='synthetic:' + binding['id'], kind='real_data',
            entry_ref=EntryRef(**{k: entry[k] for k in ('id', 'version', 'variant') if k in entry}),
            binding_ref=binding['id'], status='passed', code_revision='unit-test-revision',
            implementation_hash=binding['implementation_hash'], dependencies=self.dependencies,
            dataset_ref='tests/fixtures/synthetic', protocol_ref='tests/fixtures/synthetic',
            result_ref='tests/fixtures/synthetic', result_hash='0' * 64,
            approved_by='unit-test-fixture', approved_at='2026-10-05T00:00:00Z')
            for entry in (entries or self.original['entries']) for binding in entry['bindings']]

    def build(self, records, **kwargs):
        index = AcceptanceIndex(schema_version='runtime_capability_acceptance_v1', records=records)
        with patch.object(catalog, '_load_catalog_metadata', return_value=(self.policy, index)):
            return catalog.build_runtime_capability_catalog(include_resources=False, **kwargs)

    def test_deployed_index_covers_every_exact_binding_and_discloses_gaps(self):
        expected = {(e['id'], str(e['version']), e.get('variant'), b['id'])
                    for e in self.original['entries'] for b in e['bindings']}
        actual = {(r.entry_ref.id, str(r.entry_ref.version), r.entry_ref.variant, r.binding_ref)
                  for r in self.index.records if r.kind == 'real_data'}
        self.assertEqual(actual, expected)
        for record in self.index.records:
            with self.subTest(binding=record.binding_ref):
                # Approval and passed status travel together; everything else stays pending.
                approved = bool(record.approved_by and record.approved_at)
                self.assertEqual(record.status, 'passed' if approved else 'pending')
                self.assertTrue(record.limitations)
                self.assertTrue(record.result_ref)
                self.assertTrue(record.result_hash)
        # Complete historical approvals remain accepted; freshness is separate.
        for entry in self.original['entries']:
            with self.subTest(entry=entry['id']):
                proven = all(any(r['status'] in ('passed', 'stale') and r['approved_by'] and r['approved_at'] and
                                 r['implementation_hash'] and r['dependencies']
                                 for r in b['acceptance_refs']) for b in entry['bindings'])
                self.assertEqual(entry['status'], 'accepted' if proven else 'trial')

    def test_complete_proofs_promote_all_entries_and_compatibility_slices(self):
        accepted = self.build(self.proofs(), role='member')
        self.assertEqual(len(accepted['entries']), len(self.original['entries']))
        self.assertTrue(all(e['status'] == 'accepted' for e in accepted['entries']))
        by_id = {e['id']: e for e in accepted['entries']}
        for view in ('tools', 'input_types', 'material_blocks', 'templates', 'nodes'):
            for item in accepted[view]:
                self.assertEqual(item['catalog_status'], 'accepted')
                self.assertEqual(item['selectable'], by_id[item['catalog_entry_ref']['id']]['selectable'])
        self.assertFalse(by_id['guarantee.controlled_document_evidence']['selectable'])

    def test_every_required_proof_field_is_needed_and_offline_is_not_real_data(self):
        entry = next(e for e in self.original['entries'] if e['id'] == 'workflow.condition')
        proof = self.proofs([entry])[0]
        missing = {key: None for key in ('code_revision', 'implementation_hash', 'dataset_ref',
            'protocol_ref', 'result_ref', 'result_hash', 'approved_by', 'approved_at')}
        missing['dependencies'] = {}
        for key, value in missing.items():
            with self.subTest(missing=key):
                result = self.build([proof.model_copy(update={key: value})], role='admin')
                item = next(e for e in result['entries'] if e['id'] == entry['id'])
                self.assertEqual(item['status'], 'trial')
        for kind in ('offline_contract', 'consistency', 'business_review', 'authoring_regression'):
            with self.subTest(kind=kind):
                result = self.build([proof.model_copy(update={'kind': kind})], role='admin')
                self.assertEqual(next(e for e in result['entries'] if e['id'] == entry['id'])['status'], 'trial')

    def test_encounter_and_controlled_profiles_require_all_bindings(self):
        for identity in ('input.encounter', 'guarantee.controlled_document_evidence'):
            entry = next(e for e in self.original['entries'] if e['id'] == identity)
            proofs = self.proofs([entry])
            for absent in range(len(proofs)):
                with self.subTest(identity=identity, absent=absent):
                    result = self.build(proofs[:absent] + proofs[absent + 1:], role='admin')
                    self.assertEqual(next(e for e in result['entries'] if e['id'] == identity)['status'], 'trial')

    def test_inconsistent_dependencies_and_wrong_variant_do_not_promote(self):
        entry = next(e for e in self.original['entries'] if e.get('variant') == 'medication_review')
        proof = self.proofs([entry])[0]
        for mutation in ({'dependencies': {'old': 'hash'}},
                         {'entry_ref': proof.entry_ref.model_copy(update={'variant': 'general_record_check'})}):
            with self.subTest(mutation=list(mutation)):
                result = self.build([proof.model_copy(update=mutation)], role='admin')
                self.assertEqual(next(e for e in result['entries'] if e.get('variant') == 'medication_review')['status'], 'trial')

    def test_approved_code_drift_stays_usable_and_marks_catalog_and_slices(self):
        records = [r.model_copy(update={'implementation_hash': 'old-hash', 'dependencies': {'old.py': 'hash'}})
                   for r in self.proofs()]
        result = self.build(records, role='member')
        self.assertEqual(len(result['entries']), len(self.original['entries']))
        self.assertTrue(all(e['status'] == 'accepted' and e['acceptance_stale'] for e in result['entries']))
        self.assertTrue(all(e['visibility'] == 'public' for e in result['entries']))
        for view in ('tools', 'input_types', 'material_blocks', 'templates', 'nodes'):
            self.assertTrue(all(item['catalog_status'] == 'accepted' and item['acceptance_stale'] for item in result[view]))
        self.assertTrue(all(r['status'] == 'stale' for e in result['entries'] for r in e['acceptance_refs']))
        fresh = self.build(records + [r.model_copy(update={'record_id': 'fresh:' + r.record_id}) for r in self.proofs()], role='member')
        self.assertTrue(all(not e['acceptance_stale'] for e in fresh['entries']))
        # Expired approval does not turn a disabled runtime on.
        with patch.object(catalog, 'get_settings', return_value=replace(self.settings, deep_agent_tool_runtime_enabled=False)):
            disabled = self.build(records, role='member')
        self.assertTrue(all(not e['selectable'] and e['acceptance_stale'] for e in disabled['entries'] if e['kind'] == 'block'))

    def test_expired_incomplete_failed_or_unapproved_records_stay_trial(self):
        entry = next(e for e in self.original['entries'] if e.get('variant') == 'medication_review')
        proof = self.proofs([entry])[0].model_copy(update={'implementation_hash': 'old-hash'})
        mutations = [{key: None} for key in ('code_revision', 'implementation_hash', 'dataset_ref',
            'protocol_ref', 'result_ref', 'result_hash', 'approved_by', 'approved_at')]
        mutations += [{'dependencies': {}}, {'status': 'failed'}, {'status': 'pending'}, {'kind': 'offline_contract'}]
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                record = proof.model_copy(update=mutation)
                admin = self.build([record], role='admin')
                item = next(e for e in admin['entries'] if e.get('variant') == 'medication_review')
                self.assertEqual(item['status'], 'trial')
                self.assertFalse(item['acceptance_stale'])
                self.assertFalse(any(t['variant'] == 'medication_review' for t in self.build([record], role='member')['templates']))

    def test_stale_approval_opens_member_selection_save_publish_and_studio_eval_gates(self):
        from app.services.material_blocks.templates import TEMPLATES, assert_template_selection
        from app.services import general_authoring_session_service as sessions
        from app.services.skill_brief import options_from_catalog
        records = [r.model_copy(update={'implementation_hash': 'old-hash'}) for r in self.proofs()]
        index = AcceptanceIndex(schema_version='runtime_capability_acceptance_v1', records=records)
        candidate = {'input_schema': TEMPLATES[0].catalog()['input_schema'],
                     'template': TEMPLATES[0].reference(), 'material_plan': TEMPLATES[0].default_plan()}
        with patch.object(catalog, '_load_catalog_metadata', return_value=(self.policy, index)):
            result = catalog.assert_new_catalog_declarations(None, candidate, privileged=False)
            self.assertTrue(all(t['acceptance_stale'] for t in result['templates']))
            sessions._refuse_unavailable_selection(candidate, result)
            # The shared owner called by create/version/save-and-publish and studio_eval.
            assert_template_selection(candidate, privileged=False)
            self.assertTrue(next(o for o in options_from_catalog(result)['objects'] if o['id'] == 'single')['available'])
            workflow = {'workflow_definition': {'format': 'general_workflow_v2', 'nodes': [
                {'type': 'start_input', 'config': {'fields': [{'type': 'list<encounter>'}]}}]}}
            self.assertEqual(catalog.validate_catalog_selection(workflow, result), [])
        pending = self.build([], role='member')
        self.assertTrue(catalog.validate_catalog_selection(candidate, pending))
        self.assertIn('workflow_input_unavailable:list<encounter>', catalog.validate_catalog_selection(workflow, pending))

    def test_promotion_does_not_enable_flags_or_supply_runtime_authority(self):
        proofs = self.proofs()
        for flag in ('feature_general_engine', 'deep_agent_tool_runtime_enabled', 'feature_general_workflow_v2'):
            with self.subTest(flag=flag), patch.object(catalog, 'get_settings',
                    return_value=replace(self.settings, **{flag: False})):
                result = self.build(proofs, role='member')
                kinds = ('tool', 'block', 'template', 'node') if flag == 'feature_general_engine' else (
                    ('tool', 'block') if flag == 'deep_agent_tool_runtime_enabled' else ('node',))
                for entry in result['entries']:
                    if entry['kind'] in kinds:
                        self.assertFalse(entry['selectable'])
        for role in ('inactive', 'viewer'):
            result = self.build(proofs, role=role)
            self.assertTrue(all(not t['selectable'] for t in result['tools']))

    def test_template_directory_promotion_opens_member_save_gate_only_with_real_proof(self):
        from app.services.material_blocks.templates import TEMPLATES, assert_template_selection
        from app.services import general_authoring_session_service as sessions
        records = self.proofs()
        before = self.build([], role='member')
        after = self.build(records, role='member')
        candidate = {'input_schema': TEMPLATES[0].catalog()['input_schema'],
                     'template': TEMPLATES[0].reference(), 'material_plan': TEMPLATES[0].default_plan()}
        self.assertTrue(catalog.validate_catalog_selection(candidate, before))
        self.assertEqual(catalog.validate_catalog_selection(candidate, after), [])
        from app.services.general_authoring_agent_service import AuthoringReply
        with self.assertRaises(AuthoringReply):
            sessions._refuse_unavailable_selection(candidate, before)
        sessions._refuse_unavailable_selection(candidate, after)
        # A constant cannot grant selection. The exact-binding acceptance that
        # opened the directory must also open save/studio_eval, never publishing.
        with patch.object(catalog, 'build_runtime_capability_catalog', return_value=before), \
             self.assertRaisesRegex(ValueError, 'material_template_trial_admin_required'):
            assert_template_selection(candidate, privileged=False)
        index = AcceptanceIndex(schema_version='runtime_capability_acceptance_v1', records=records)
        with patch.object(catalog, '_load_catalog_metadata', return_value=(self.policy, index)):
            assert_template_selection(candidate, privileged=False)

    def test_stale_batch_input_passes_the_generated_wrapper_gate_for_members(self):
        from app.services.encounter_batch_workflow import fixed_batch_definition
        child = {'skill_id': 'child', 'skill_version_id': 'pin', 'input_schema': {'fields': [
            {'key': 'record', 'type': 'encounter', 'required': True}]}}
        candidate = {'runtime_mode': 'workflow', 'workflow_definition': fixed_batch_definition(child)}
        records = [r.model_copy(update={'implementation_hash': 'old-hash'}) for r in self.proofs()]
        index = AcceptanceIndex(schema_version='runtime_capability_acceptance_v1', records=records)
        resources = {'documents': [], 'collections': [], 'capabilities': [{
            'skill_id': 'child', 'version_id': 'pin', 'display_name': '病历检查',
            'callable': True, 'input_fields': child['input_schema']['fields']}]}
        with patch.object(catalog, '_load_catalog_metadata', return_value=(self.policy, index)), \
             patch.object(catalog, 'fetch_one', return_value={'role': 'member', 'is_active': True, 'access_profile': 'standard'}), \
             patch('app.services.general_workflow_v2_studio_projection.read_workflow_v2_resource_definitions', return_value=resources), \
             patch('app.services.managed_external_connection_service.build_operation_catalog', return_value={'connections': []}):
            result = catalog.assert_new_catalog_declarations(MagicMock(), candidate, user_id='actor', privileged=False)
            batch = next(e for e in result['entries'] if e['id'] == 'input.list<encounter>')
            self.assertTrue(batch['acceptance_stale'] and batch['selectable'])

    def test_workflow_compiler_keeps_shape_validation_when_directory_is_promoted(self):
        from app.services import general_workflow_v2_service as workflows
        from tests.unit.test_general_workflow_v2_service import graph, start_node, output_node, ref, edge
        definition = graph([start_node(), output_node(ref('start', 'question'))], [edge('e1', 'start', 'out')])
        candidate = {'workflow_definition': definition}
        with patch.object(workflows, 'workflow_v2_enabled', return_value=True):
            before = workflows.compile_workflow_v2_for_version(None, parent_skill={},
                workflow_definition=definition, user_id='fixture', is_admin=False, freeze_dependencies=False)
            after_catalog = self.build(self.proofs(), role='member')
            self.assertEqual(catalog.validate_catalog_selection(candidate, after_catalog), [])
            after = workflows.compile_workflow_v2_for_version(None, parent_skill={},
                workflow_definition=definition, user_id='fixture', is_admin=False, freeze_dependencies=False)
            self.assertEqual(before, after)
            self.assertEqual(after[0], 'pass')
            invalid = deepcopy(definition)
            invalid['nodes'][0]['config']['unsupported'] = True
            rejected = workflows.compile_workflow_v2_for_version(None, parent_skill={},
                workflow_definition=invalid, user_id='fixture', is_admin=False, freeze_dependencies=False)
            self.assertEqual(rejected[0], 'error')

    def test_ordinary_input_declarations_validate_types_and_select_options(self):
        from pydantic import ValidationError
        from app.schemas.general_authoring import AuthoringField
        for kind in ('text', 'number', 'textarea', 'select', 'date', 'switch'):
            declaration = {'key': 'value', 'label': '值', 'type': kind}
            if kind == 'select':
                declaration['options'] = [{'label': '一', 'value': 'one'}]
            with self.subTest(kind=kind):
                self.assertEqual(AuthoringField.model_validate(declaration).type, kind)
        for declaration in ({'key': 'value', 'label': '值', 'type': 'unknown'},
                            {'key': 'value', 'label': '值', 'type': 'select'},
                            {'key': 'value', 'label': '值', 'type': 'text',
                             'options': [{'label': '一', 'value': 'one'}]}):
            with self.subTest(declaration=declaration), self.assertRaises(ValidationError):
                AuthoringField.model_validate(declaration)
