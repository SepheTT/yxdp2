"""Offline host boundaries; these tests never call a real model."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import MagicMock, patch

from tests.unit.test_general_authoring_session import _store, _seed_session, _skill_snapshot
from app.services.skill_brief import make_brief, options_from_catalog, bind_requirements, coverage_for, digest, choice_errors
from app.services.general_authoring_session_service import edit_brief, confirm_brief, run_turn, submit_candidate, apply_session
from app.services.general_authoring_draft_store import DraftConflict, DraftAccessDenied
from app.services.general_authoring_service import _authoring_meta, _session_draft_payload
from app.schemas.general_authoring import SkillBriefConfirmRequest, SkillBriefEditRequest


def catalog():
    entries = []
    for typ in ('file', 'text', 'encounter', 'list<encounter>'):
        entries.append(dict(id='input.'+typ, version=1, selectable=True, bindings=[dict(id='bind.'+typ,
            availability={'available': True}, selectable_as=['input_schema.fields', 'workflow_v2.start_input.fields'])]))
    return dict(catalog_revision='catalog1', entries=entries, templates=[dict(id='check_one_record', variant='medication_review', selectable=True,
        catalog_entry_ref={'id': 'template.check_one_record', 'version': 1, 'variant': 'medication_review'})], nodes=[dict(type='llm', selectable=True)], operations={'connections': []})


def choices(**overrides):
    return dict(object='question', source='runtime', result='text', multiple_steps=False, template_variant=None, operation=None, **overrides)


class BriefTests(TestCase):
    def setUp(self):
        self.store = _store()
        session = _seed_session(self.store)
        self.brief = make_brief('原文😀\n不要估算；0.5 mg/kg，例外单列。\n', choices(), catalog())
        def add(s):
            s['brief'] = deepcopy(self.brief); s['brief_phase'] = 'review'; return s
        self.session = self.store._session_update(user_id='u1', session_id='gas_test', mutate=add)
        self.confirm_payload = dict(expected_revision=0, expected_brief_revision=1, content_hash=self.brief['content_hash'], turn_id='brief_turn_1')

    def confirmed(self):
        return self.store.update_brief(user_id='u1', session_id='gas_test', expected_revision=0, expected_brief_revision=1, brief=deepcopy(self.brief), confirm=True)

    def promote(self):
        self.confirmed()
        candidate = bind_requirements(_skill_snapshot(), self.brief)
        self.store.begin_turn(user_id='u1', session_id='gas_test', turn_id='brief_turn_1', expected_revision=0)
        return self.store.commit_turn(user_id='u1', session_id='gas_test', turn_id='brief_turn_1', expected_revision=0, candidate=candidate, diff={}, validation={'blocking': []})

    def test_code_point_spans_preserve_units_negation_and_exception(self):
        b = self.brief
        self.assertEqual(b['raw_text'], b['original_text'])
        for p in b['points']:
            span = p['source_spans'][0]
            self.assertEqual(b['raw_text'][span['start']:span['end']], span['quote'])
        self.assertEqual(b['points'][1]['source_spans'][0]['start'], 4)
        self.assertIn('0.5 mg/kg', b['points'][1]['text'])

    def test_unconfirmed_turn_does_not_enter_model_or_lease(self):
        with patch('app.services.general_authoring_session_service._run_skill_turn') as model:
            with self.assertRaisesRegex(ValueError, 'brief_confirmation_required'):
                run_turn(None, session_id='gas_test', turn_id='brief_turn_1', expected_revision=0, message='好', user_id='u1', is_admin=False, store=self.store)
            model.assert_not_called()
        self.assertIsNone(self.store.get_session(user_id='u1', session_id='gas_test')['current_valid_snapshot'])

    def test_plain_turn_cannot_reuse_confirmation(self):
        self.confirmed()
        with self.assertRaisesRegex(ValueError, 'candidate_invalid'):
            run_turn(None, session_id='gas_test', turn_id='brief_turn_1', expected_revision=0, message='好', user_id='u1', is_admin=False, store=self.store)

    def test_fake_confirmation_fields_are_rejected_at_schema(self):
        from pydantic import ValidationError
        with self.assertRaises(ValidationError):
            SkillBriefConfirmRequest.model_validate(dict(self.confirm_payload, confirmed_by='model'))
        with self.assertRaises(ValidationError):
            SkillBriefEditRequest.model_validate(dict(expected_revision=0, expected_brief_revision=1, raw_text='test', choices=choices(), confirmation={}))

    def test_confirmation_actor_and_hash_are_host_owned(self):
        s = self.confirmed()
        self.assertEqual(s['brief']['confirmation']['confirmed_by'], 'u1')
        self.assertEqual(s['brief']['confirmation']['content_hash'], self.brief['content_hash'])
        self.assertGreater(s['brief']['confirmation']['confirmed_at'], 0)

    def test_long_text_after_2000_chars_is_retained(self):
        text = '甲'*9000 + '\n最后一条：不能估算、不能改单位。'
        b = make_brief(text, choices(), catalog())
        c = bind_requirements(_skill_snapshot(), b)
        self.assertIn(text, c['skill_spec']['prompt_template'])
        self.assertEqual(b['points'][-1]['text'], '最后一条：不能估算、不能改单位。')

    def test_edit_invalidates_confirmation_and_coverage_keeps_old_candidate(self):
        old = self.promote()
        payload = dict(expected_revision=1, expected_brief_revision=1, raw_text='新版用户要求', choices=choices())
        with patch('app.services.runtime_capability_catalog_service.build_runtime_capability_catalog', return_value=catalog()):
            s = edit_brief(None, session_id='gas_test', payload=payload, user_id='u1', is_admin=False, store=self.store)
        self.assertIsNone(s['brief']['confirmation']); self.assertIsNone(s['coverage'])
        self.assertEqual(s['brief']['original_text'], self.brief['raw_text'])
        self.assertEqual(s['current'], old['current_valid_snapshot'])
        with self.assertRaisesRegex(ValueError, 'brief_confirmation_required'):
            self.store.acquire_session_apply(user_id='u1', session_id='gas_test', expected_revision=1, apply_request_id='apply_test')

    def test_edit_during_lease_cannot_replace_inflight_requirement(self):
        self.confirmed()
        self.store.begin_turn(user_id='u1', session_id='gas_test', turn_id='brief_turn_1', expected_revision=0)
        with self.assertRaises(DraftConflict):
            self.store.update_brief(user_id='u1', session_id='gas_test', expected_revision=0, expected_brief_revision=1, brief=self.brief)

    def test_catalog_drift_requires_new_confirmation_and_no_model(self):
        cat = catalog(); cat['catalog_revision'] = 'catalog2'
        with patch('app.services.runtime_capability_catalog_service.build_runtime_capability_catalog', return_value=cat), patch('app.services.general_authoring_session_service.run_turn') as model:
            s = confirm_brief(None, session_id='gas_test', payload=self.confirm_payload, user_id='u1', is_admin=False, store=self.store)
        model.assert_not_called(); self.assertIsNone(s['brief']['confirmation']); self.assertEqual(s['brief']['revision'], 2)

    def test_stale_hash_and_revision_cannot_confirm(self):
        with self.assertRaisesRegex(ValueError, 'candidate_invalid'):
            confirm_brief(None, session_id='gas_test', payload=dict(self.confirm_payload, content_hash='0'*64), user_id='u1', is_admin=False, store=self.store)
        with self.assertRaises(DraftConflict):
            self.store.update_brief(user_id='u1', session_id='gas_test', expected_revision=0, expected_brief_revision=2, brief=self.brief, confirm=True)

    def test_owner_acl(self):
        with self.assertRaises(DraftAccessDenied):
            self.store.update_brief(user_id='u2', session_id='gas_test', expected_revision=0, expected_brief_revision=1, brief=self.brief, confirm=True)

    def test_cancelled_late_candidate_is_not_promoted(self):
        self.confirmed()
        self.store.begin_turn(user_id='u1', session_id='gas_test', turn_id='brief_turn_1', expected_revision=0)
        self.store.cancel_turn(user_id='u1', session_id='gas_test', turn_id='brief_turn_1')
        with self.assertRaises(DraftConflict):
            self.store.commit_turn(user_id='u1', session_id='gas_test', turn_id='brief_turn_1', expected_revision=0, candidate=bind_requirements(_skill_snapshot(), self.brief), diff={}, validation={})
        self.assertIsNone(self.store.get_session(user_id='u1', session_id='gas_test')['current_valid_snapshot'])

    def test_manual_candidate_cannot_fake_coverage_in_metadata(self):
        self.confirmed()
        c = _skill_snapshot(); c['metadata'] = {'coverage': {'structural_check': 'passed'}}
        with self.assertRaisesRegex(ValueError, 'brief_coverage_invalid'):
            self.store.begin_turn(user_id='u1', session_id='gas_test', turn_id='brief_turn_1', expected_revision=0)
            self.store.commit_turn(user_id='u1', session_id='gas_test', turn_id='brief_turn_1', expected_revision=0, candidate=c, diff={}, validation={})

    def test_undo_old_requirement_is_blocked(self):
        self.promote()
        def add(s):
            s['previous_valid_snapshot'] = _skill_snapshot('旧专业要求'); return s
        self.store._session_update(user_id='u1', session_id='gas_test', mutate=add)
        with self.assertRaisesRegex(ValueError, 'brief_coverage_invalid'):
            self.store.undo_session(user_id='u1', session_id='gas_test', expected_revision=1)

    def test_apply_requires_explicit_review_of_current_candidate_hash(self):
        s = self.promote()
        with self.assertRaisesRegex(ValueError, 'brief_review_required'):
            self.store.acquire_session_apply(user_id='u1', session_id='gas_test', expected_revision=1, apply_request_id='apply_test')
        s = self.store.acquire_session_apply(user_id='u1', session_id='gas_test', expected_revision=1, apply_request_id='apply_test', brief_review_hash=s['coverage']['candidate_hash'])
        meta = _authoring_meta(_session_draft_payload(s))
        self.assertEqual(meta['brief']['raw_text'], self.brief['raw_text'])
        self.assertEqual(meta['coverage']['semantic_review_state'], 'user_reviewed')
        self.assertEqual(meta['coverage']['candidate_hash'], digest(s['current_valid_snapshot']))

    def test_workflow_dead_llm_does_not_count_and_overflow_is_not_truncated(self):
        c = {'object_type': 'workflow', 'workflow_spec': {'workflow_definition': {'nodes': [
            {'id': 'start', 'type': 'start_input'}, {'id': 'judge', 'type': 'llm', 'config': {'prompt_template': 'x'}}, {'id': 'output', 'type': 'output'}], 'edges': []}}}
        with self.assertRaisesRegex(ValueError, '没有可交付'):
            bind_requirements(c, self.brief)
        c['workflow_spec']['workflow_definition']['edges'] = [{'source': 'start', 'target': 'judge'}, {'source': 'judge', 'target': 'output'}]
        b = make_brief('甲'*8000, choices(), catalog())
        with self.assertRaisesRegex(ValueError, '8000'):
            bind_requirements(c, b)
        self.assertEqual(b['raw_text'], '甲'*8000)

    def test_member_trial_and_batch_gap_are_not_bypassed(self):
        cat = catalog(); cat['templates'][0]['selectable'] = False
        self.assertFalse(next(o for o in options_from_catalog(cat)['objects'] if o['id'] == 'single')['available'])
        for kind in ('single', 'batch'):
            ch = choices(); ch.update(object=kind, source='records', result='report', template_variant='medication_review')
            self.assertTrue(make_brief('要求', ch, cat)['platform_gaps'])

    def test_request_replay_compares_initial_brief_input(self):
        # Creating a session with different requirements under the same key is
        # never an idempotent replay, even when the type stayed the same.
        def mark(s):
            s['brief_input_hash'] = 'old'; return s
        s = self.store._session_update(user_id='u1', session_id='gas_test', mutate=mark)
        s['brief_input_hash'] = 'new'
        with self.assertRaises(DraftConflict):
            self.store.create_session(user_id='u1', request_id='req_testtest', session=s)

    def test_confirm_build_uses_existing_validator_and_retains_prompt(self):
        from dataclasses import replace
        from app.core.config import get_settings
        self.enterContext(patch('app.services.runtime_capability_catalog_service.get_settings',
            return_value=replace(get_settings(), feature_general_engine=True, deep_agent_tool_runtime_enabled=True)))
        from app.services.runtime_capability_catalog_service import build_runtime_capability_catalog
        real_catalog = build_runtime_capability_catalog(None, user_id='u1', role='member')
        b = make_brief(self.brief['raw_text'], choices(), real_catalog)
        def replace(s):
            s['brief'] = b; return s
        self.store._session_update(user_id='u1', session_id='gas_test', mutate=replace)
        payload = dict(self.confirm_payload, content_hash=b['content_hash'])
        with patch('app.services.general_authoring_session_service._assert_route_stable', return_value=MagicMock()), \
             patch('app.services.general_authoring_session_service.route_provenance', return_value=self.session['authoring_model_provenance']), \
             patch('app.services.general_authoring_session_service._run_skill_turn', return_value=(_skill_snapshot(), '已生成', [])) as build:
            s = confirm_brief(None, session_id='gas_test', payload=payload, user_id='u1', is_admin=False, store=self.store, llm_client=MagicMock())
        build.assert_not_called()
        self.assertEqual(s['revision'], 1)
        self.assertEqual(s['validation']['blocking'], [])
        self.assertIn(self.brief['raw_text'], s['current']['skill_spec']['system_prompt'])
        self.assertEqual(s['coverage']['structural_check'], 'passed')
        self.assertEqual(s['coverage']['semantic_review_state'], 'needs_human')

    def test_workflow_requirement_reaches_real_executor_with_fake_model(self):
        from tests.support.workflow_v2_graphs import start, llm_node, output, ref, edge, definition, workflow_v2_harness, run
        graph = definition([start(), llm_node('judge'), output(value=ref('judge', 'text'))], [edge('a', 'start', 'judge'), edge('b', 'judge', 'out')])
        ch = choices(); ch['multiple_steps'] = True
        b = make_brief('不得估算；保留 0.5 mg/kg，例外并列。', ch, catalog())
        candidate = bind_requirements({'object_type': 'workflow', 'workflow_spec': {'workflow_definition': graph}}, b)
        with workflow_v2_harness() as harness, patch('app.services.general_task_service._call_llm_raw', return_value='核对提示') as fake_model:
            result = run(harness, candidate['workflow_spec']['workflow_definition'])
        self.assertEqual(result['status'], 'success')
        self.assertEqual(fake_model.call_count, 1)
        delivered = str(fake_model.call_args)
        self.assertIn(b['raw_text'], delivered)

    def test_cancel_before_confirm_acquires_lease_prevents_future_model(self):
        self.store.cancel_turn(user_id='u1', session_id='gas_test', turn_id='brief_turn_1')
        self.confirmed()
        with self.assertRaisesRegex(DraftConflict, 'cancelled_by_user'):
            self.store.begin_turn(user_id='u1', session_id='gas_test', turn_id='brief_turn_1', expected_revision=0)
        self.assertIsNone(self.store.get_session(user_id='u1', session_id='gas_test')['current_valid_snapshot'])

    def test_bound_document_does_not_demand_an_extra_runtime_upload(self):
        ch = choices(); ch.update(object='document', source='bound')
        resources = [{'file_id': 'bound_doc', 'role': 'background'}]
        b = make_brief('整理绑定的资料', ch, catalog(), resources=resources)
        candidate = _skill_snapshot(); candidate['skill_spec']['input_schema']['fields'] = []
        candidate['resources'] = resources
        self.assertNotIn('brief_input_not_connected', choice_errors(b, candidate))
        ch['source'] = 'runtime'
        b = make_brief('整理上传的资料', ch, catalog())
        self.assertIn('brief_input_not_connected', choice_errors(b, candidate))

    def test_workflow_result_choice_checks_actual_primary_output_type(self):
        from tests.support.workflow_v2_graphs import start, llm_node, output, ref, edge, definition
        graph = definition([start(), llm_node('judge'), output(value=ref('judge', 'text'))], [edge('a', 'start', 'judge'), edge('b', 'judge', 'out')])
        ch = choices(); ch.update(multiple_steps=True)
        candidate = {'object_type': 'workflow', 'workflow_spec': {'workflow_definition': graph}}
        b = make_brief('返回文字', ch, catalog())
        self.assertNotIn('brief_result_not_connected', choice_errors(b, candidate))
        ch['result'] = 'file'
        b = make_brief('返回文件', ch, catalog())
        self.assertIn('brief_result_not_connected', choice_errors(b, candidate))
