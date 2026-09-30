"""V2-only authoring and structured non-blocking evidence advisories."""
from copy import deepcopy
import importlib.util
import sys
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch
from tests.unit.test_general_authoring_session import _store, _seed_session, _skill_snapshot
from app.services import general_authoring_session_service as svc


class TestLegacyAuthoringRefusal(unittest.TestCase):
    def test_legacy_turn_and_manual_submit_do_not_call_model_or_change_revision(self):
        for action in ('turn', 'manual'):
            store = _store()
            session = _seed_session(store)
            store._session_update(user_id='u1', session_id='gas_test', mutate=lambda s: {**s, 'object_type': 'workflow', 'workflow_format': 'general_workflow_v1'})
            with patch.object(svc, '_assert_route_stable') as model:
                with self.assertRaises(svc.AuthoringError) as error:
                    if action == 'turn':
                        svc.run_turn(MagicMock(), session_id='gas_test', turn_id='t1', expected_revision=0, message='修改', user_id='u1', is_admin=False, store=store)
                    else:
                        svc.submit_candidate(MagicMock(), session_id='gas_test', expected_revision=0, candidate={'object_type':'workflow'}, user_id='u1', is_admin=False, store=store)
                self.assertEqual(error.exception.reason_code, 'workflow_v1_authoring_unsupported')
                model.assert_not_called()
            latest=store.get_session(user_id='u1', session_id='gas_test')
            self.assertEqual(latest['revision'], 0)
            self.assertIsNone(latest['active_turn'])


class TestEvidenceAdvisory(unittest.TestCase):
    def test_only_structured_true_requires_reference_resource(self):
        candidate = _skill_snapshot()
        candidate['skill_spec']['prompt_template'] = '必须引用指南规范说明书'
        self.assertEqual(svc.candidate_validation_warnings(candidate, session={}), [])
        candidate['skill_spec']['evidence_required'] = True
        warnings=svc.candidate_validation_warnings(candidate, session={})
        self.assertEqual(warnings[0]['code'], 'evidence_source_missing')
        self.assertEqual(svc.validate_skill_candidate(candidate), [])
        for role in ('sample','data_source'):
            self.assertTrue(svc.candidate_validation_warnings(candidate, session={'resources':[{'file_id':'f','role':role}]}))
        self.assertEqual(svc.candidate_validation_warnings(candidate, session={'resources':[{'file_id':'f','role':'reference'}]}), [])
        candidate['resources']=[]
        self.assertTrue(svc.candidate_validation_warnings(candidate, session={'resources':[{'file_id':'f','role':'reference'}]}))

    def test_signal_change_alone_is_visible_in_diff(self):
        before=_skill_snapshot();after=deepcopy(before)
        after['skill_spec']['evidence_required']=True
        self.assertEqual([e['path'] for e in svc.build_diff(before,after)['entries']], ['skill_spec.evidence_required'])

    def test_warning_persists_on_manual_submit_without_blocking(self):
        store=_store();_seed_session(store, snapshot=_skill_snapshot())
        candidate=_skill_snapshot();candidate['skill_spec']['evidence_required']=True
        updated=svc.submit_candidate(MagicMock(), session_id='gas_test',expected_revision=1,candidate=candidate,user_id='u1',is_admin=False,store=store)
        self.assertEqual(updated['revision'],2)
        self.assertEqual(updated['validation']['blocking'],[])
        self.assertEqual(updated['validation']['warnings'][0]['code'],'evidence_source_missing')

    def test_authoring_meta_and_projection_preserve_declaration(self):
        from app.services.general_authoring_service import _authoring_meta
        from tests.unit.test_general_authoring_session import _legacy_version_row
        candidate=_skill_snapshot(); candidate.update(draft_id='d',request_id='r')
        candidate['skill_spec']['evidence_required']=True
        meta=_authoring_meta(candidate)
        import json
        with patch.object(svc,'fetch_one',return_value=_legacy_version_row(authoring_meta_json=json.dumps(meta))):
            projected=svc.project_baseline_snapshot(MagicMock(),skill_id='s',version_id='v',user_id='u1',is_admin=False)
        self.assertTrue(projected['snapshot']['skill_spec']['evidence_required'])


class TestFixtureCleanup(unittest.TestCase):
    def test_reserved_fixture_cleanup_runs_on_success_failure_and_exception(self):
        path=Path(__file__).resolve().parents[3]/'scripts/validation/workflow_v2_model_context_redaction_check.py'
        spec=importlib.util.spec_from_file_location('redaction_check',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        for outcome in (0,2,RuntimeError('failed')):
            with patch.object(sys,'argv',['check','--connection','m6_fixture_hospital','--operation','read_patient','--patient','P-0001']), patch.object(module,'deactivate_m6_fixture') as cleanup, patch.object(module,'_check_model_context') as check:
                if isinstance(outcome,Exception):
                    check.side_effect=outcome
                    with self.assertRaises(RuntimeError):module.main()
                else:
                    check.return_value=outcome;self.assertEqual(module.main(),outcome)
                cleanup.assert_called_once()
        with patch.object(sys,'argv',['check','--connection','real_hospital','--operation','read_patient','--patient','P-0001']), patch.object(module,'deactivate_m6_fixture') as cleanup, patch.object(module,'_check_model_context',return_value=0):
            self.assertEqual(module.main(),0);cleanup.assert_not_called()

class TestV2ToolDescriptions(unittest.TestCase):
    def test_removing_legacy_tools_preserves_every_v2_description(self):
        from app.services.general_authoring_agent_service import _V2_TOOL_DESCRIPTIONS, _TOOL_DESCRIPTIONS, workflow_v2_tool_schemas
        self.assertEqual(set(_V2_TOOL_DESCRIPTIONS), set(workflow_v2_tool_schemas()))
        self.assertNotIn('set_condition_branch', _TOOL_DESCRIPTIONS)
        self.assertFalse(any('workflow' in name for name in _TOOL_DESCRIPTIONS))
