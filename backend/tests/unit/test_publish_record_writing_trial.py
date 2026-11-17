"""Writing trial proof adopts the sealed writing owner, preserving publish gates."""
from tests.support import test_env  # noqa: F401

from copy import deepcopy
import unittest
from unittest.mock import MagicMock, patch

from app.core.database import dumps_json
from app.services import patient_record_publish_service as gate
from app.services.common_result_exit_service import seal_submission
from app.services.material_blocks import record_writing as writing
from tests.unit import test_record_writing_deterministic as synthetic
from tests.unit.test_record_writing import record_resolver


class WritingTrialProofTests(unittest.TestCase):
    def setUp(self):
        self.host = synthetic.host()
        identity = self.host.manifest['identity']
        for key in ('file_id', 'file_sha256', 'version_revision', 'source_manifest', 'manifest_ref'):
            identity[key] = None
        self.context = deepcopy(identity)
        self.version = dict(self.host.version, skill_id='writing-skill', skill_version_id='writing-version')
        self.host.version = self.version
        synthetic.generated(self.host, synthetic.body(self.host, '甲项日期2026-11-18。[S1]'))
        with record_resolver(self.host):
            self.host.audit_prose()
        self.result = synthetic.result(self.host)
        self.result['output_object'].update(record_evidence_status='verified',
            clinical_review_status='pending_pharmacist_review')
        self.result['output'] = '合成正文'
        self.run = dict(run_id='run', skill_id='writing-skill', skill_version_id='writing-version',
            run_purpose='studio_eval', status='success', inputs_json=dumps_json({'input_text': '合成输入'}),
            options_json='{}', skill_version_snapshot_json=dumps_json(dict(self.version,
                encounter_trial_content_hash='frozen-content')))
        self.audit = dict(audit_call_id='synthetic-remote', model_name='qwen3.8-27b')
        self.store_result()
        self.enterContext(patch.object(gate, 'version_fingerprint', return_value='frozen-content'))
        self.enterContext(patch.object(gate, 'fetch_one', side_effect=self.fetch))
        self.enterContext(patch('app.services.patient_record_run_context.start_run_context',
            side_effect=lambda *args, **kwargs: (self.context, {}, {})))

    def store_result(self):
        # The current streaming terminal writer seals without rebinding an
        # input envelope; do not manufacture check-items input semantics here.
        seal_submission(self.result, run_id='run', version=self.version, original_input=None)
        self.run.update(output=self.result['output'], output_object_json=dumps_json(self.result['output_object']),
            trace_json=dumps_json({'agent_trace': self.result['trace']}), agent_trace_json='{}')

    def fetch(self, conn, sql, params):
        if 'FROM skill_versions' in sql:
            return self.version
        if 'FROM general_runs' in sql:
            return self.run
        if 'FROM llm_call_audit' in sql:
            return self.audit
        self.fail('unexpected trial SQL')

    def proof(self):
        return gate.trial_proof(MagicMock(), 'writing-skill', 'writing-version', 'run', lock=False)

    def test_complete_source_audited_writing_with_flagged_details_can_reach_admin_gate(self):
        self.assertNotIn('patient_record_report', self.result['trace'])
        _, proof = self.proof()
        self.assertEqual(proof['run_id'], 'run')
        self.assertEqual(proof['content_hash'], 'frozen-content')
        # Valid proof does not synthesize admin approval.
        self.assertEqual(gate.encounter_publish_readiness(MagicMock(), 'writing-skill', 'writing-version',
            dict(self.version, last_dryrun_run_id='run'), lock=False), 'encounter_trial_fact_check_required')

    def test_partial_or_forged_completion_cannot_claim_a_valid_trial(self):
        for change in ('receipt', 'section', 'reading'):
            with self.subTest(change=change):
                original = deepcopy(self.result)
                writing_report = self.result['output_object']['record_writing']
                if change == 'receipt':
                    next(s for s in writing_report['segments'] if s['kind'] != 'structure')['deterministic_audit'] = {}
                elif change == 'section':
                    writing_report['sections'].pop()
                else:
                    writing_report['reading']['delivered_chars'] -= 1
                self.store_result()  # Even a sealed partial report must fail the owner.
                with self.assertRaisesRegex(ValueError, 'encounter_trial_analysis_not_completed'):
                    self.proof()
                self.result = original
        self.store_result()

    def test_existing_semantic_review_contract_keeps_its_own_completion_owner(self):
        from tests.unit.test_record_writing_projection import report
        semantic = report(manual=True)
        semantic.update(record_evidence_status='verified', clinical_review_status='pending_pharmacist_review')
        semantic['record_writing'].update(semantic_review=True)
        semantic['record_writing']['reading']['manifest'] = {'identity': deepcopy(self.context)}
        self.result['output_object'] = semantic
        self.store_result()
        self.assertEqual(self.proof()[1]['run_id'], 'run')

    def test_audit_identity_or_run_mismatch_is_rejected_even_with_a_fresh_seal(self):
        for field in ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id', 'document_id',
                'file_id', 'file_sha256', 'version_revision', 'source_kind', 'source_manifest', 'manifest_ref'):
            with self.subTest(field=field):
                self.context[field] = 'different-source'
                with self.assertRaisesRegex(ValueError, 'encounter_trial_report_gate_required'):
                    self.proof()
                self.context[field] = self.host.manifest['identity'][field]
        self.result['output_object']['record_writing']['audit_run_id'] = 'other-run'
        self.store_result()
        with self.assertRaisesRegex(ValueError, 'encounter_trial_report_gate_required'):
            self.proof()

    def test_report_tampering_real_model_and_exact_version_gates_remain_required(self):
        self.run['output'] += '未封签改写'
        with self.assertRaisesRegex(ValueError, 'encounter_trial_report_gate_required'):
            self.proof()
        self.store_result()
        self.audit = None
        with self.assertRaisesRegex(ValueError, 'encounter_trial_real_model_required'):
            self.proof()
        self.audit = dict(model_name='qwen3.8-27b')
        self.run['skill_version_id'] = 'other-version'
        with self.assertRaisesRegex(ValueError, 'encounter_trial_exact_version_required'):
            self.proof()


if __name__ == '__main__':
    unittest.main()
