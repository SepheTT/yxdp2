"""Narrow member template wiring and durable phase projection; no model calls."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import runtime_capability_catalog_service as catalog
from app.services.material_blocks.templates import assert_template_selection
from app.services.packet_v2_progress import project
from backend.tests.unit import test_runtime_capability_catalog_acceptance as catalog_fixtures

ROOT = Path(__file__).resolve().parents[3]


class MemberTemplateGuardTests(unittest.TestCase):
    setUp = catalog_fixtures.CatalogAcceptanceTests.setUp
    proofs = catalog_fixtures.CatalogAcceptanceTests.proofs

    def config(self, domain='medication', *, fixed=False):
        from tests.support.authoring_bridge import candidate
        config = candidate(domain)['skill_spec']
        if fixed:
            from tests.unit.test_fixed_calculation import expand, plan, segment
            config['material_plan']['fact_preparation']['calculation_plan'] = plan(expand(), segment())
        return config

    def pending_v2_index(self):
        return self.index.model_copy(update={'records': [
            r for r in self.index.records if r.entry_ref.variant != 'per_check_packet_v2']})

    def test_pending_does_not_bypass_template_guard(self):
        with patch.object(catalog, '_load_catalog_metadata', return_value=(self.policy, self.pending_v2_index())):
            for domain in ('medication', 'laboratory'):
                with self.subTest(domain=domain), self.assertRaisesRegex(ValueError, 'packet_v2_capability_unavailable'):
                    assert_template_selection(self.config(domain), privileged=False)

    def test_exact_passed_catalog_releases_untemplated_member_only_in_memory(self):
        index = self.index.model_copy(update={'records': self.proofs()})
        with patch.object(catalog, '_load_catalog_metadata', return_value=(self.policy, index)):
            for domain in ('medication', 'laboratory'):
                assert_template_selection(self.config(domain), privileged=False)

    def test_wrong_version_binding_or_pending_material_proof_still_denied(self):
        records = self.proofs()
        for proof in records:
            if proof.entry_ref.variant != 'per_check_packet_v2':
                continue
            for change in ({'binding_ref': proof.binding_ref + ':wrong'},
                           {'entry_ref': proof.entry_ref.model_copy(update={'version': 'wrong'})},
                           {'status': 'pending'}):
                changed = [r.model_copy(update=change) if r.record_id == proof.record_id else r for r in records]
                index = self.index.model_copy(update={'records': changed})
                # The original-pages v2 binding gates the declared material block.
                expected = ('material_block_unavailable:record.original_pages'
                            if proof.entry_ref.id == 'material.record.original_pages' else 'packet_v2_capability_unavailable')
                with self.subTest(binding=proof.binding_ref, change=change), patch.object(catalog, '_load_catalog_metadata',
                        return_value=(self.policy, index)), self.assertRaisesRegex(ValueError, expected):
                    assert_template_selection(self.config(fixed=proof.entry_ref.id == 'material.record.fixed_calculation'),
                                              privileged=False)

    def test_catalog_approved_stale_policy_is_preserved(self):
        records = [r.model_copy(update={'implementation_hash': '0' * 64}) for r in self.proofs()]
        index = self.index.model_copy(update={'records': records})
        with patch.object(catalog, '_load_catalog_metadata', return_value=(self.policy, index)):
            assert_template_selection(self.config(), privileged=False)

    def test_admin_collection_and_legacy_template_behavior(self):
        assert_template_selection(self.config(), privileged=True)
        assert_template_selection({}, privileged=False)
        with self.assertRaisesRegex(ValueError, 'material_blocks_trial_admin_required'):
            assert_template_selection(dict(material_plan={}), privileged=False)
        with self.assertRaisesRegex(ValueError, 'material_template_invalid'):
            assert_template_selection(dict(template={'id': 'unknown', 'version': 1}), privileged=True)
        legacy = dict(material_plan={}, packet_execution=dict(mode='per_check_packet/v1'))
        with self.assertRaisesRegex(ValueError, 'material_blocks_trial_admin_required'):
            assert_template_selection(legacy, privileged=False)

    def test_runtime_authority_rechecks_catalog_and_retains_legacy_admin_gate(self):
        from app.services import per_check_packet_service as runtime
        host = SimpleNamespace(run_id='synthetic', item_snapshot={'snapshot_hash': 'coverage'},
            item_contract={'object_collection': 'record_source_rows'}, item_input=SimpleNamespace(context={}))
        frozen = dict(snapshot_hash='version-hash', skill_version_id='v', content_hash='content')
        row = dict(cancel_requested_at=None, status='running', run_purpose='studio_eval', user_id='member',
                   options_json={'_packet_execution': frozen})
        resource = dict(version_snapshot_hash='version-hash', parent_coverage_hash='coverage')
        config = self.config()
        index = self.index.model_copy(update={'records': self.proofs()})
        for passed, mode in ((True, 'per_check_packet/v2'), (False, 'per_check_packet/v2'), (True, 'per_check_packet/v1')):
            value = deepcopy(config); value['packet_execution']['mode'] = mode
            version = dict(skill_config_json=json.dumps(value))
            with self.subTest(passed=passed, mode=mode), patch.object(runtime, 'fetch_one', side_effect=[row, version]), \
                 patch('app.services.patient_record_publish_service.version_fingerprint', return_value='content'), \
                 patch('app.services.patient_record_run_context.revalidate'), \
                 patch('app.services.patient_record_run_context.load_user', return_value=SimpleNamespace(role='member')), \
                 patch.object(catalog, '_load_catalog_metadata', return_value=(self.policy, index if passed else self.pending_v2_index())):
                if mode.endswith('/v1'):
                    with self.assertRaisesRegex(runtime.ItemIdentityError, 'packet_admin_trial_required'):
                        runtime.authority(None, host, resource)
                elif not passed:
                    with self.assertRaisesRegex(ValueError, 'packet_v2_capability_unavailable'):
                        runtime.authority(None, host, resource)
                else:
                    self.assertEqual(runtime.authority(None, host, resource), row)


class PhaseProjectionTests(unittest.TestCase):
    def row(self, **extra):
        return dict(run_id='synthetic', status='running',
            skill_version_snapshot_json=dict(packet_execution=dict(mode='per_check_packet/v2')),
            options_json={'_packet_execution': {'fact_preparation': {'columns': [{}]}}}, **extra)

    def test_no_timer_or_unobserved_stage(self):
        row = self.row()
        first = project(row)
        row.update(started_at='1900-01-01', duration_ms=999999999)
        self.assertEqual(project(row), first)
        self.assertEqual(first['stage'], 'waiting')
        self.assertTrue(all(s['state'] == 'pending' for s in first['stages']))
        self.assertIsNone(first['completion'])

    def test_real_source_marker_then_narrative_ledger(self):
        events = [dict(payload=dict(stage='source_read'))]
        self.assertEqual(project(self.row(), events=events)['stage'], 'source_read')
        value = project(self.row(), events=events, narrative=[dict(status='running')])
        self.assertEqual(value['stage'], 'narrative')
        self.assertEqual(value['stages'][0]['state'], 'completed')
        self.assertEqual(value['stages'][1]['segments'], dict(total=1, completed=0, failed=0, running=1, pending=0))
        self.assertIsNone(value['completion'])

    def test_followup_is_from_committed_round_not_page_elapsed_time(self):
        page = dict(status='running', attempts_json=[dict(logical_calls=1, packet_responses=[])])
        self.assertEqual(project(self.row(), packets=[page])['stage'], 'judgement')
        page['attempts_json'][0]['logical_calls'] = 2
        followup = project(self.row(), packets=[page])
        self.assertEqual(followup['stage'], 'followup')
        self.assertEqual(followup['stages'][3]['requested_pages'], 1)
        self.assertEqual(followup['stages'][3]['response_pages'], 0)
        page['attempts_json'][0]['packet_responses'] = [dict(round=1)]
        self.assertEqual(project(self.row(), packets=[page])['stage'], 'judgement')

    def test_claimed_page_before_first_call_has_no_invented_followup(self):
        page = dict(status='running', attempts_json=[dict(logical_calls=None, packet_responses=None)])
        value = project(self.row(), packets=[page])
        self.assertEqual(value['stage'], 'judgement')
        self.assertEqual(value['stages'][3]['requested_pages'], 0)

    def test_parallel_pages_do_not_hide_pending_first_judgement(self):
        pages = [dict(status='running', attempts_json=[dict(logical_calls=2)]),
                 dict(status='running', attempts_json=[dict(logical_calls=1)])]
        value = project(self.row(), packets=pages)
        self.assertEqual(value['stage'], 'followup')
        self.assertEqual(value['stages'][2]['pages']['running'], 2)

    def test_partial_final_is_preserved_and_not_success_percent(self):
        completion = dict(status='partial', expected_pairs=4, model_pairs=3, host_pairs=0, uncompleted_pairs=1,
                          clinical_manual_pairs=1)
        row = self.row(output_object_json=dict(execution_mode='per_check_packet/v2', completion=completion))
        value = project(row)
        self.assertEqual(value['stage'], 'finished')
        self.assertEqual(value['completion'], completion)
        self.assertNotIn('percent', value)
        self.assertEqual(value['stages'][3]['state'], 'pending')
        self.assertEqual(value['stages'][3]['response_pages'], 0)

    def test_summarizing_requires_actual_marker_and_failure_keeps_counts(self):
        row = self.row()
        pages = [dict(status='failed', attempts_json=[dict(logical_calls=1)])]
        value = project(row, packets=pages, events=[dict(payload=dict(stage='summarizing'))])
        self.assertEqual(value['stage'], 'summarizing')
        row['status'] = 'cancelled'
        value = project(row, packets=pages, events=[dict(payload=dict(stage='source_read'))])
        self.assertEqual(value['stage'], 'stopped')
        self.assertIsNone(value['completion'])
        self.assertEqual(value['stages'][2]['pages']['failed'], 1)

    def test_old_runtime_has_no_projection_and_no_declaration_is_invented(self):
        row = self.row(); row['skill_version_snapshot_json'] = {}
        self.assertIsNone(project(row))
        row = self.row(); row['options_json'] = {}
        self.assertEqual(project(row)['stages'][1]['state'], 'pending')


if __name__ == '__main__':
    unittest.main()
