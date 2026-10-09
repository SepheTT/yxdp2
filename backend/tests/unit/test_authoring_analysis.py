"""PR3 model substitutes + private real Redis CAS; never call a provider."""
import concurrent.futures
import json
import threading
import unittest
import uuid
from unittest.mock import MagicMock, patch

import httpx
import redis
from app.core.config import get_settings
from app.schemas.authoring_annotations import (
    AnalysisSnapshot, AnalysisTarget, SourceField, PlatformSnapshot, content_hash,
)
from app.schemas.authoring_analysis import TargetDependencies
from app.schemas.authoring_dependencies import (
    InputContractFact, SampleStructure, SampleSelection, SampleColumn, HeaderCell,
)
from app.services.authoring_annotation_service import AuthoringAnnotationAnalysisService
from app.services.general_authoring_draft_store import GeneralAuthoringDraftStore, DraftConflict, DraftNotFound

OWNER = 'offline-owner'
ROUTE = dict(provider_id='p', model_id='m', config_version=57,
    model_name='qwen3.8-27b', api_base_fingerprint='a' * 64,
    technical_config_fingerprint='b' * 64, route_fingerprint='c' * 64)
RESOLVED = MagicMock(model_name='qwen3.8-27b', model_id='m', api_base='https://example.invalid/v1')


def response(output=None, **changes):
    output = {**dict(annotations=[], required_information=[]), **(output or {})}
    call = dict(id='c1', name='submit_annotations', arguments=json.dumps(output))
    return dict(content=None, tool_calls=[call], raw_tool_calls=[{'function': call}],
        finish_reason='tool_calls', usage={'prompt_tokens': 50, 'completion_tokens': 10},
        logical_call_id='llml_test', request_hash='d' * 64, **changes)


def snapshot(form_id, texts=('检查年龄', '输出结果'), revision=1, mode='ability'):
    sections = ('checks', 'output')
    fields = tuple(SourceField(section=sections[i], step_id=f'step-{i}' if mode == 'workflow' else None,
                               field_key='description' if mode == 'workflow' else sections[i], text=text)
                   for i, text in enumerate(texts))
    targets = tuple(AnalysisTarget(target_id=f't{i}', fields=(f,), context=tuple(g for g in fields if g != f))
                    for i, f in enumerate(fields))
    deps = tuple(TargetDependencies(target_id=t.target_id,
        contract=InputContractFact(processing_kind='table', status='verified', owner_ref='offline-owner-contract'),
        sample=SampleStructure(status='not_selected')) for t in targets)
    snap = AnalysisSnapshot(form_draft_id=form_id, revision=revision, mode=mode, processing_kind='table',
        targets=targets, dependency_hash=AuthoringAnnotationAnalysisService.dependency_hash(deps),
        platform_snapshot=PlatformSnapshot(status='verified', catalog_revision='offline-catalog'))
    return snap, deps


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        self.form_id = 'pr3-' + uuid.uuid4().hex
        self.now = [1000.0]
        self.redis = redis.Redis.from_url(get_settings().redis_url, decode_responses=True)
        self.store = GeneralAuthoringDraftStore(self.redis)
        self.model = MagicMock()
        self.model.chat_tools_exact.return_value = response()
        self.service = AuthoringAnnotationAnalysisService(store=self.store, llm_client=self.model,
                                                          clock=lambda: self.now[0])
        self.route_patch = patch.object(self.service, '_route', return_value=(RESOLVED, ROUTE))
        self.route_patch.start()
        self.addCleanup(self.route_patch.stop)
        self.snap, self.deps = snapshot(self.form_id)
        self.states = []

    def tearDown(self):
        for state in self.states:
            self.redis.delete(*self.store.analysis_keys(OWNER, self.form_id, state.analysis_id))

    def begin(self, **kw):
        state = self.service.begin(None, user_id=OWNER, request_id=kw.pop('request_id', 'r1'),
            snapshot=kw.pop('snapshot', self.snap), dependencies=kw.pop('dependencies', self.deps), **kw)
        self.states.append(state)
        return state

    def run_target(self, state, target='t0', attempt='a1', **kw):
        return self.service.analyze_target(None, user_id=OWNER, analysis_id=state.analysis_id,
            snapshot=kw.pop('snapshot', self.snap), dependencies=kw.pop('dependencies', self.deps),
            target_id=target, attempt_id=attempt, **kw)

    def get(self, state):
        return self.service.get(user_id=OWNER, form_id=self.form_id, analysis_id=state.analysis_id)

    def test_separate_target_calls_bind_originals_scope_route_and_usage(self):
        state = self.begin()
        state = self.run_target(state)
        self.assertEqual(state.status, 'partial')
        self.assertIsNone(state.message)
        state = self.run_target(state, 't1')
        self.assertEqual(state.status, 'completed')
        self.assertEqual(state.message, '没发现明显问题')
        self.assertEqual(self.model.chat_tools_exact.call_count, 2)
        for index, call in enumerate(self.model.chat_tools_exact.call_args_list):
            args = call.kwargs
            self.assertEqual(args['task_name'], 'general_capability_authoring_v1')
            self.assertEqual(args['tools'][0]['function']['name'], 'submit_annotations')
            self.assertEqual(len(args['tools']), 1)
            context = json.loads(args['messages'][1]['content'])
            self.assertEqual(context['target']['target_id'], f't{index}')
            self.assertEqual(context['target']['context'][0]['text'], self.snap.targets[1-index].fields[0].text)
            self.assertEqual(args['source_context']['user_id'], OWNER)
            envelope = state.targets[index].envelope
            self.assertEqual(envelope.projection.form_hash, self.snap.form_hash)
            self.assertEqual(envelope.projection.dependency_hash, self.snap.dependency_hash)
            self.assertEqual(envelope.projection.route_provenance.route_fingerprint, ROUTE['route_fingerprint'])
            self.assertEqual(json.loads(envelope.usage.final_usage_json)['prompt_tokens'], 50)

    def test_workflow_step_calls_own_only_one_card(self):
        self.snap, self.deps = snapshot(self.form_id, mode='workflow')
        state = self.begin()
        self.run_target(state)
        self.run_target(state, 't1')
        fields = [json.loads(c.kwargs['messages'][1]['content'])['target']['fields']
                  for c in self.model.chat_tools_exact.call_args_list]
        self.assertEqual([f[0]['step_id'] for f in fields], ['step-0', 'step-1'])

    def test_empty_skips_model_and_never_claims_ai_no_issues(self):
        self.snap, self.deps = snapshot(self.form_id, texts=('', ''))
        state = self.begin()
        self.run_target(state)
        self.model.chat_tools_exact.assert_not_called()
        self.assertIsNone(state.message)

    def test_selected_scope_is_explicit(self):
        state = self.run_target(self.begin(targets=['t0']))
        self.assertFalse(state.full_scope)
        self.assertEqual(state.message, '仅分析所选栏目，没发现明显问题')

    def test_begin_and_attempt_are_idempotent_and_completed_not_repeated(self):
        first = self.begin()
        second = self.begin()
        self.assertEqual(first, second)
        state = self.run_target(first)
        self.assertEqual(self.run_target(state), state)
        self.assertEqual(self.run_target(state, attempt='new'), state)
        self.assertEqual(self.model.chat_tools_exact.call_count, 1)
        with self.assertRaises(DraftConflict):
            self.begin(targets=['t0'])

    def test_illegal_scope_and_dependency_hash_rejected(self):
        for targets in ([], ['wrong'], ['t0', 't0']):
            with self.subTest(targets=targets), self.assertRaises(DraftConflict):
                self.begin(targets=targets)
        bad = self.snap.model_copy(update={'dependency_hash': '0' * 64})
        with self.assertRaises(DraftConflict):
            self.begin(snapshot=bad)
        self.model.chat_tools_exact.assert_not_called()

    def test_invalid_output_matrix_fails_without_repair_or_no_issues(self):
        base = response()
        bad_outputs = [
            {**base, 'tool_calls': [], 'raw_tool_calls': []},
            {**base, 'content': '没发现明显问题'},
            {**base, 'finish_reason': None}, {**base, 'finish_reason': 'length'},
            {**base, 'finish_reason': 'content_filter'},
            {**base, 'tool_calls': base['tool_calls'] * 2, 'raw_tool_calls': base['raw_tool_calls'] * 2},
            {**base, 'tool_calls': [{**base['tool_calls'][0], 'name': 'execute'}]},
            {**base, 'tool_calls': [{**base['tool_calls'][0], 'arguments': '{'}]},
            {**base, 'tool_calls': [{**base['tool_calls'][0], 'arguments': '{}'}]},
            response({'annotations': [], 'required_information': [], 'replacement': '改稿'}),
            response({'annotations': [dict(section='checks', field_key='checks', quote='年龄', kind='bad',
                        category='other', problem='问题', advice='建议')]}),
        ]
        expected = ['analysis_tool_call_count', 'analysis_non_empty_content',
            'analysis_invalid_finish_reason', 'analysis_invalid_finish_reason', 'analysis_invalid_finish_reason',
            'analysis_tool_call_count', 'analysis_tool_call_name', 'analysis_arguments_json',
            'analysis_arguments_keys', 'analysis_arguments_keys', 'analysis_schema_error']
        for i, value in enumerate(bad_outputs):
            with self.subTest(i=i):
                self.model.chat_tools_exact.return_value = value
                state = self.run_target(self.begin(request_id=f'bad{i}', targets=['t0']))
                self.assertEqual(state.status, 'failed')
                self.assertEqual(state.targets[0].reason_code, expected[i])
                self.assertIsNone(state.message)
        self.assertEqual(self.model.chat_tools_exact.call_count, len(bad_outputs))

    def test_location_cross_target_dropped_but_related_forgery_fails(self):
        annotation = dict(section='checks', field_key='checks', quote='年龄', kind='suggestion',
                          category='contradiction', problem='矛盾', advice='核对')
        for i, bad in enumerate((dict(annotation, section='output', field_key='output'),
                                dict(annotation, related_locations=[dict(section='output', field_key='output', quote='伪造')]),
                                dict(annotation, step_id='invented'))):
            self.model.chat_tools_exact.return_value = response({'annotations': [bad]})
            state = self.run_target(self.begin(request_id=f'loc{i}', targets=['t0']))
            if i == 1:
                self.assertEqual(state.targets[0].reason_code, 'analysis_envelope_quote_mismatch')
            else:
                self.assertEqual(state.targets[0].status, 'completed')
                self.assertEqual(state.targets[0].envelope.projection.annotations, ())
                self.assertEqual(json.loads(state.targets[0].attempts_json)['a1']['out_of_target_dropped'], 1)

    def test_must_fix_downgraded_and_missing_quote_retained(self):
        self.model.chat_tools_exact.return_value = response({'annotations': [dict(
            section='checks', field_key='checks', quote='不存在的quote', kind='must_fix', category='platform_limit',
            problem='不能做', advice='修改', cannot_do_id='invented')]})
        state = self.run_target(self.begin(targets=['t0']))
        a = state.targets[0].envelope.projection.annotations[0]
        self.assertEqual((a.kind, a.anchor.status, a.cannot_do_id), ('suggestion', 'missing', None))

    def test_pr2_existing_age_column_and_unknown_remain_separate(self):
        sample = SampleStructure(status='confirmed', file_hash='1'*64, sheet='Sheet1', header_rows=(1,),
            selection=SampleSelection(file_id='f', role='input_sample', sheet='Sheet1', header_rows=(1,)),
            columns=(SampleColumn(column='A', levels=(HeaderCell(coordinate='A1', anchor='A1', text='年龄', formula=False),)),))
        dep = self.deps[0].model_copy(update={'sample': sample})
        self.deps = (dep, self.deps[1])
        self.snap = self.snap.model_copy(update={'dependency_hash': self.service.dependency_hash(self.deps)})
        self.model.chat_tools_exact.return_value = response({'required_information': [dict(
            section='checks', field_key='checks', quote='年龄', label='年龄')]})
        state = self.run_target(self.begin(targets=['t0']))
        comparison = state.targets[0].envelope.dependencies
        self.assertEqual(comparison.comparisons[0].status, 'present')
        self.assertEqual(comparison.values_status, 'not_checked')
        self.assertEqual(self.service.dependency_hash(self.deps), state.dependency_hash)

    def test_timeout_then_manual_retry_keeps_group_deadline_and_history(self):
        state = self.begin(targets=['t0'])
        self.model.chat_tools_exact.side_effect = httpx.ReadTimeout('fake')
        failed = self.run_target(state)
        self.assertEqual(failed.status, 'failed')
        self.assertIsNone(failed.message)
        self.assertEqual(failed.targets[0].reason_code, 'analysis_timeout')
        self.model.chat_tools_exact.side_effect = None
        self.now[0] += 10
        completed = self.run_target(state, attempt='a2')
        self.assertEqual(completed.deadline, state.deadline)
        self.assertEqual(completed.targets[0].attempt_count, 2)
        self.assertEqual(set(json.loads(completed.targets[0].attempts_json)), {'a1', 'a2'})
        self.run_target(state, attempt='a1')
        self.assertEqual(self.model.chat_tools_exact.call_count, 2)

    def test_cancel_immediate_and_late_response_cannot_commit(self):
        state = self.begin()
        def delayed(**kwargs):
            result = self.service.cancel(user_id=OWNER, form_id=self.form_id, analysis_id=state.analysis_id)
            self.assertEqual(result.status, 'cancelled')
            self.assertFalse(kwargs['should_continue']())
            return response()
        self.model.chat_tools_exact.side_effect = delayed
        result = self.run_target(state)
        self.assertEqual(result.status, 'cancelled')
        self.assertFalse(result.targets[0].model_analyzed)
        self.assertIsNone(result.targets[0].envelope.usage)
        self.assertIn('usage', json.loads(result.targets[0].attempts_json)['a1'])
        with self.assertRaises(DraftConflict):
            self.run_target(state, 't1')
        self.assertEqual(self.model.chat_tools_exact.call_count, 1)

    def test_cancel_keeps_completed_results(self):
        state = self.run_target(self.begin())
        result = self.service.cancel(user_id=OWNER, form_id=self.form_id, analysis_id=state.analysis_id)
        self.assertEqual([t.status for t in result.targets], ['completed', 'cancelled'])
        self.assertEqual(result.targets[0].envelope, state.targets[0].envelope)

    def test_new_revision_late_return_stales_old_never_overwrites_new(self):
        old = self.begin()
        new_snap, new_deps = snapshot(self.form_id, texts=('新检查', '新输出'), revision=2)
        created = []
        def delayed(**kw):
            created.append(self.begin(request_id='new', snapshot=new_snap, dependencies=new_deps))
            return response()
        self.model.chat_tools_exact.side_effect = delayed
        result = self.run_target(old)
        self.assertEqual(result.status, 'stale')
        self.assertEqual(self.get(created[0]).form_hash, new_snap.form_hash)
        self.assertEqual(self.get(created[0]).targets[0].status, 'pending')
        with self.assertRaises(DraftConflict):
            self.begin(request_id='old-revision')

    def test_saved_edit_stales_without_new_analysis(self):
        state = self.begin()
        self.service.stale(user_id=OWNER, form_id=self.form_id, analysis_id=state.analysis_id)
        with self.assertRaises(DraftConflict):
            self.run_target(state)
        self.model.chat_tools_exact.assert_not_called()

    def test_late_timeout_retains_original_no_result_commit(self):
        state = self.begin()
        def late(**kw):
            self.now[0] = state.deadline + 1
            return response()
        self.model.chat_tools_exact.side_effect = late
        result = self.run_target(state)
        self.assertEqual(result.status, 'failed')
        self.assertEqual(result.form_hash, state.form_hash)
        self.assertIsNone(result.message)
        self.assertTrue(all(t.reason_code == 'analysis_timeout' for t in result.targets))

    def test_crash_lease_expiry_no_automatic_model_or_resume(self):
        state = self.begin()
        current = self.store.get_analysis(user_id=OWNER, form_id=self.form_id, analysis_id=state.analysis_id, now=self.now[0])
        self.store.claim_analysis_target(user_id=OWNER, form_id=self.form_id, analysis_id=state.analysis_id,
            target_id='t0', attempt_id='dead-process', snapshot_hash=current['snapshot_hash'], now=self.now[0])
        self.now[0] = state.deadline + 1
        result = self.get(state)
        self.assertEqual(result.status, 'failed')
        self.assertEqual(result.targets[0].reason_code, 'analysis_timeout')
        with self.assertRaises(DraftConflict):
            self.run_target(state, attempt='retry')
        self.model.chat_tools_exact.assert_not_called()

    def test_real_redis_ttl_expiry_does_not_recreate_result(self):
        state = self.begin()
        key, _ = self.store.analysis_keys(OWNER, self.form_id, state.analysis_id)
        self.assertGreater(self.redis.ttl(key), 86000)
        self.redis.expire(key, 0)
        with self.assertRaises(DraftNotFound):
            self.run_target(state)
        self.assertFalse(self.redis.exists(key))
        self.model.chat_tools_exact.assert_not_called()

    def test_parallel_same_attempt_one_model_and_different_attempt_conflict(self):
        state = self.begin()
        entered, release = threading.Event(), threading.Event()
        def blocked(**kw):
            entered.set()
            self.assertTrue(release.wait(5))
            return response()
        self.model.chat_tools_exact.side_effect = blocked
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            future = pool.submit(self.run_target, state)
            self.assertTrue(entered.wait(5))
            duplicate = self.run_target(state)
            self.assertEqual(duplicate.targets[0].status, 'running')
            with self.assertRaises(DraftConflict):
                self.run_target(state, 't1')
            release.set()
            self.assertEqual(future.result(5).targets[0].status, 'completed')
        self.assertEqual(self.model.chat_tools_exact.call_count, 1)

    def test_new_group_cannot_start_while_old_http_waits(self):
        old = self.begin()
        def blocked(**kw):
            new = self.begin(request_id='new')
            with self.assertRaises(DraftConflict):
                self.run_target(new)
            return response()
        self.model.chat_tools_exact.side_effect = blocked
        self.assertEqual(self.run_target(old).status, 'stale')
        self.assertEqual(self.model.chat_tools_exact.call_count, 1)

    def test_route_change_before_or_after_rejects_result(self):
        state = self.begin(targets=['t0'])
        changed = {**ROUTE, 'route_fingerprint': 'f'*64}
        with patch.object(self.service, '_route', return_value=(RESOLVED, changed)):
            result = self.run_target(state)
        self.assertEqual(result.targets[0].reason_code, 'analysis_route_changed')
        self.model.chat_tools_exact.assert_not_called()
        state = self.begin(request_id='after', targets=['t0'])
        with patch.object(self.service, '_route', side_effect=[(RESOLVED, ROUTE), (RESOLVED, changed)]):
            result = self.run_target(state)
        self.assertEqual(result.targets[0].reason_code, 'analysis_route_changed')
        self.assertIsNone(result.targets[0].envelope.usage)
        self.assertIn('usage', json.loads(result.targets[0].attempts_json)['a1'])

    def test_qualification_unavailable_fails_without_model(self):
        state = self.begin(targets=['t0'])
        with patch.object(self.service, '_route', side_effect=RuntimeError('unqualified')):
            result = self.run_target(state)
        self.assertEqual(result.targets[0].reason_code, 'analysis_route_or_provider_unavailable')
        self.model.chat_tools_exact.assert_not_called()

    def test_owner_isolation_and_invalid_attempt(self):
        state = self.begin()
        with self.assertRaises(DraftNotFound):
            self.service.get(user_id='other', form_id=self.form_id, analysis_id=state.analysis_id)
        with self.assertRaises(DraftConflict):
            self.run_target(state, attempt='')
        self.model.chat_tools_exact.assert_not_called()

    def test_oversize_context_fails_without_truncation(self):
        self.snap, self.deps = snapshot(self.form_id, texts=('原' * 32001, '输出'))
        state = self.run_target(self.begin(targets=['t0']))
        self.assertEqual(state.targets[0].reason_code, 'analysis_input_too_long')
        self.assertEqual(state.form_hash, self.snap.form_hash)
        self.model.chat_tools_exact.assert_not_called()

    def test_seven_ability_sections_are_seven_calls_with_full_fixed_context(self):
        sections = ('purpose', 'input', 'checks', 'steps', 'output', 'basis', 'notes')
        fields = tuple(SourceField(section=s, field_key=s, text=s + '原文') for s in sections)
        targets = tuple(AnalysisTarget(target_id=f.section, fields=(f,), context=tuple(g for g in fields if g != f)) for f in fields)
        self.deps = tuple(self.deps[0].model_copy(update={'target_id': s}) for s in sections)
        self.snap = self.snap.model_copy(update={'targets': targets, 'dependency_hash': self.service.dependency_hash(self.deps)})
        state = self.begin()
        for s in sections:
            state = self.run_target(state, target=s)
        self.assertEqual(state.status, 'completed')
        self.assertEqual(self.model.chat_tools_exact.call_count, 7)
        self.assertEqual([json.loads(c.kwargs['messages'][1]['content'])['target']['target_id']
                          for c in self.model.chat_tools_exact.call_args_list], list(sections))

    def test_fixed_related_original_cannot_be_omitted(self):
        bad_target = self.snap.targets[0].model_copy(update={'context': ()})
        bad = self.snap.model_copy(update={'targets': (bad_target, self.snap.targets[1])})
        with self.assertRaisesRegex(DraftConflict, 'analysis_context_incomplete'):
            self.begin(snapshot=bad)
        self.model.chat_tools_exact.assert_not_called()

    def test_deterministic_issue_survives_ai_failure(self):
        from app.schemas.authoring_annotations import RuleCheck, RuleParam, Location
        check = RuleCheck(code='AR_INPUT_CONTRACT', owner_ref='offline-form-owner',
            location=Location(section='checks', field_key='checks'), triggered=True,
            params=(RuleParam(name='required_input', value='材料'),))
        self.snap = self.snap.model_copy(update={'platform_snapshot': PlatformSnapshot(status='verified', checks=(check,))})
        self.model.chat_tools_exact.return_value = {**response(), 'finish_reason': 'length'}
        result = self.run_target(self.begin(targets=['t0']))
        self.assertEqual(result.status, 'failed')
        self.assertEqual(result.targets[0].envelope.projection.annotations[0].kind, 'must_fix')

    def test_changed_dependency_or_processing_snapshot_rejects_old_attempt(self):
        state = self.begin()
        changed = self.snap.model_copy(update={'processing_kind': 'material'})
        with self.assertRaisesRegex(DraftConflict, 'analysis_snapshot_conflict'):
            self.run_target(state, snapshot=changed)
        self.model.chat_tools_exact.assert_not_called()

    def test_exact_workflow_contract_changes_dependency_identity_and_is_not_generated(self):
        self.snap, self.deps = snapshot(self.form_id, mode='workflow')
        contract = dict(schema_version=1, skill_id='offline-skill', version_id='offline-version',
            callable=True, reason_code=None, input_fields=[dict(key='text', type='text', required=True)],
            output_fields=[dict(key='result_text', type='text')], result_contract=None)
        contract['contract_hash'] = content_hash(contract)
        dep = TargetDependencies(**self.deps[0].model_dump(exclude={'capability_contract_json'}),
                                 capability_contract_json=json.dumps(contract))
        self.deps = (dep, self.deps[1])
        self.snap = self.snap.model_copy(update={'dependency_hash': self.service.dependency_hash(self.deps)})
        original = self.snap.model_dump_json()
        state = self.run_target(self.begin())
        context = json.loads(self.model.chat_tools_exact.call_args.kwargs['messages'][1]['content'])
        self.assertEqual(json.loads(context['dependency']['capability_contract_json'])['version_id'], 'offline-version')
        self.assertEqual(self.snap.model_dump_json(), original)
        changed_contract = {**contract, 'version_id': 'other-version'}
        changed_contract['contract_hash'] = content_hash({k: v for k, v in changed_contract.items() if k != 'contract_hash'})
        changed = TargetDependencies(**dep.model_dump(exclude={'capability_contract_json'}),
                                    capability_contract_json=json.dumps(changed_contract))
        with self.assertRaises(DraftConflict):
            self.run_target(state, target='t1', dependencies=(changed, self.deps[1]))

    def test_same_request_id_on_distinct_forms_has_distinct_audit_identity(self):
        first = self.begin()
        other_snap, other_deps = snapshot(self.form_id + '-other')
        other = self.service.begin(None, user_id=OWNER, request_id='r1', snapshot=other_snap, dependencies=other_deps)
        try:
            self.assertNotEqual(first.analysis_id, other.analysis_id)
        finally:
            self.redis.delete(*self.store.analysis_keys(OWNER, other_snap.form_draft_id, other.analysis_id))
