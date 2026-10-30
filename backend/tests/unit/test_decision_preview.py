"""Saved-version Studio HTTP preview -> real tool loop -> host facts, fake model only."""
from tests.support import test_env  # noqa: F401

from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.api.v1 import skill_test
from app.schemas.auth import CurrentUser
from app.services import general_task_service as tasks, skill_run_service as streams
from app.services import deep_agent_tool_runtime_service as runtime
from app.services.tool_runtime.registry import ToolDispatchResult
from app.services.decision_runtime_service import NAME
from app.services.decision_input_fields import merge_schema
from app.services.decision_rules.common import data
from tests.unit.test_decision_rules import load, a_facts
from tests.unit import test_decision_runtime as fixtures
from tests.unit.test_decision_runtime import reply, sources, version_at


class DecisionPreviewPG(TestCase):
    fixture = fixtures.RecordDecisionPG.fixture
    setUpClass = classmethod(fixture.setUpClass.__func__)
    tearDownClass = classmethod(fixture.tearDownClass.__func__)
    connection = fixture.connection
    client = fixture.client
    upload = fixture.upload
    encounter = fixture.encounter
    readable = fixture.readable
    raw = fixture.raw
    launch = fixture.launch
    install_original = fixture.install_original

    def setUp(self):
        fixtures.RecordDecisionPG.setUp(self)
        self.rule = load('a_drug_selection')
        self.rule['inputs'][-1].update(source='user_field', binding='request.purpose', evidence='user_value')
        self.rule['inputs'] += [
            dict(id='flag', label='明确选择', instruction='使用者填写', type='boolean', source='user_field'),
            dict(id='cost', label='实际费用', instruction='使用者填写', type='number', source='user_field'),
            dict(id='blank', label='未填写项', instruction='允许空缺', type='number', source='user_field'),
        ]
        self.fields = dict(input='合成材料', **{'request.purpose': 'introduce'}, flag=False, cost=0, blank='',
                           nested=dict(values=[False, 0, '原样']))
        self.rule = data(self.rule)
        version = version_at(self.temp.name, rule=self.rule)
        schema = merge_schema(dict(fields=[dict(key='input', type='textarea', required=True)]), self.rule)
        self.version.update(input_schema_json=json.dumps(schema), output_schema_json=json.dumps(version['output_schema']),
            skill_config_json='{}', agent_policy_json=json.dumps(dict(allow_code_execution=False, max_steps=5)),
            tool_runtime_tools_json=json.dumps(dict(schema_version='tool_runtime_tools_v1', enabled_tools=[])))
        self.save_version()

    def save_version(self):
        keys = ('input_schema_json', 'output_schema_json', 'skill_config_json', 'agent_policy_json', 'tool_runtime_tools_json')
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET ' + ','.join(k + '=%s' for k in keys) + ' WHERE skill_version_id=%s',
                         tuple(self.version[k] for k in keys) + (self.svid,))

    def preview(self, mode, *, fields=None):
        calls = []
        facts = sources(a_facts())
        facts.pop('purpose')

        def model(messages, tools, **kwargs):
            calls.append(dict(messages=deepcopy(messages), tools=deepcopy(tools)))
            prompt = messages[0]['content']
            self.assertIn('【规则包事实采集】', prompt)
            self.assertNotIn('request.purpose |', prompt)
            self.assertIn(NAME, [s['function']['name'] for s in tools])
            schema = next(s['function'] for s in tools if s['function']['name'] == NAME)
            props = schema['parameters']['properties']['inputs']['properties']
            if fields is not None:
                # Encounters without a reading contract keep the original loop.
                self.assertIn('efficacy |', prompt)
                self.assertEqual(set(props), set(facts))
            else:
                self.assertIn('宿主每批指定少量事实', prompt)
                self.assertIn('不要跨批一次提交全部事实', prompt)
                self.assertNotIn('需提交的事实项（编号 | 名称 | 采集说明）', prompt)
                summary = next(json.loads(m['content']) for m in messages if m['role'] == 'system'
                               and m['content'].startswith('{') and 'current_batch' in json.loads(m['content']))
                self.assertEqual(list(props), summary['current_batch'])
                if props:
                    instruction = next(m['content'] for m in reversed(messages)
                                       if m['role'] == 'user' and m['content'].startswith('[宿主事实采集第'))
                    for key in props:
                        node = next(n for n in self.rule['inputs'] if n['id'] == key)
                        self.assertIn(f"{key} | {node['label']} | {node['instruction']}", instruction)
                    if summary['batch_number'] > 1:
                        self.assertIn('上一批已结束，不再查上一批的话题', instruction)
                self.assertLessEqual(len(props), 6)
                self.assertTrue(set(props).issubset(facts))
                self.assertTrue(all('gap' in prop['properties'] for prop in props.values()))
                if mode.startswith('read_then_') and props:
                    if [s['function']['name'] for s in tools] == [NAME]:
                        self.assertIn('[宿主本批只提交]', messages[-1]['content'])
                        if mode == 'read_then_submit' or (mode == 'read_then_correct'
                                and '按工具回执改正一次' in messages[-1]['content']):
                            return reply(NAME, dict(inputs={key: facts[key] for key in props}), f'submit-{len(calls)}')
                        if mode == 'read_then_correct':
                            return reply(NAME, dict(inputs={key: dict(status='invalid') for key in props}),
                                         f'rejected-{len(calls)}')
                        return dict(content='仍然不提交')
                    return reply('read_drug_label', dict(name='合成药品'), f'read-{len(calls)}')
                if mode in ('direct', 'budget') or (mode == 'recover' and len(calls) > 1):
                    if props:
                        return reply(NAME, dict(inputs={key: facts[key] for key in props}), f'batch-{len(calls)}')
                elif mode == 'empty' and len(calls) == 1:
                    return reply(NAME, dict(inputs={}))
                return dict(content='合成补充说明')
            if '宿主事实提交补救' in messages[-1].get('content', ''):
                self.assertEqual([s['function']['name'] for s in tools], [NAME])
            elif mode == 'record' and len(calls) == 1:
                return reply('patient_record_read_original', dict(page_no=1), 'read')
            elif mode == 'record' and len(calls) == 2:
                payload = json.loads(messages[-1]['content'])
                return reply(NAME, dict(inputs=sources(facts, payload['items'][0]['source']['source_ref'])))
            return dict(content='合成补充说明')

        app = FastAPI()
        app.include_router(skill_test.router, prefix='/api/v1')
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(self.owner, 'member', 'fixture', 'fixture', 'standard')

        def db():
            with self.connection() as conn:
                yield conn
        app.dependency_overrides[get_db] = db
        original_build = runtime._build_tool_runtime_tool_set
        def build(**kwargs):
            result = original_build(**kwargs)
            if mode.startswith('read_then_'):
                result.schemas.append(dict(type='function', function=dict(name='read_drug_label',
                    description='读取合成材料', parameters=dict(type='object',
                        properties=dict(name=dict(type='string')), required=['name']))))
                result.executors['read_drug_label'] = lambda args: ToolDispatchResult(
                    dict(ok=True, content='合成材料'))
            return result
        with patch.object(streams, 'get_conn', self.connection), \
             patch.object(tasks, '_call_llm_with_tools', side_effect=model), \
             patch.object(runtime, '_build_tool_runtime_tool_set', side_effect=build), \
             patch('app.services.sandbox_backend_adapter.create_sandbox_session', side_effect=AssertionError('no sandbox')):
            response = TestClient(app).post(
                f'/api/v1/skill-editor/{self.sid}/versions/{self.svid}/preview-stream',
                json=dict(inputs=self.fields if fields is None else fields))
        self.assertEqual(response.status_code, 200, response.text)
        run_id = response.headers['X-Run-Id']
        with self.connection() as conn:
            row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
        self.assertEqual(row['status'], 'success', row.get('error_text'))
        return row, json.loads(row['output_object_json'])['decision'], calls

    def test_preview_preserves_exact_fields_and_executes_submitted_facts(self):
        row, decision, calls = self.preview('direct')
        inputs = json.loads(row['inputs_json'])
        self.assertEqual(inputs['general_input'], self.fields)
        self.assertEqual(inputs['options']['_source'], 'skill_studio_preview')
        self.assertEqual(row['run_purpose'], 'studio_eval')
        self.assertEqual(decision['accepted_facts']['purpose']['value'], 'introduce')
        self.assertIs(decision['accepted_facts']['flag']['value'], False)
        self.assertEqual(decision['accepted_facts']['cost']['value'], 0)
        self.assertEqual(decision['accepted_facts']['blank']['status'], 'incomplete')
        self.assertEqual(decision['accepted_facts']['efficacy']['value'], a_facts()['efficacy']['value'])
        self.assertEqual(decision['calculations']['total'], 100)
        self.assertEqual(decision['conclusion']['id'], 'strong')
        self.assertEqual(len(calls), 3)
        self.assertEqual(decision['submission_count'], 2)
        self.assertTrue(decision['sources_verified'])
        expected = sources(a_facts())
        expected.pop('purpose')
        self.assertEqual({key: decision['accepted_facts'][key] for key in expected}, expected)
        self.assertTrue(all(not attempt['errors'] for attempt in decision['collection']['submissions']))
        contract = next(s for s in json.loads(row['agent_trace_json'])['steps'] if s.get('tool') == 'decision_fact_contract')
        self.assertEqual((contract['path'], contract['prompt_injected'], contract['submission_tool']), ('text', True, NAME))

    def test_studio_eval_preview_requests_only_current_batch(self):
        row, decision, calls = self.preview('direct')
        self.assertEqual(row['run_purpose'], 'studio_eval')
        self.assertEqual(json.loads(row['inputs_json'])['options']['_source'], 'skill_studio_preview')
        expected = [['efficacy', 'safety', 'economy', 'access', 'suitability', 'innovation'],
                    ['black_box', 'alternative'], []]
        requests = [s for s in json.loads(row['agent_trace_json'])['steps']
                    if s.get('step') == 'decision_batch_request']
        self.assertEqual([s['input_ids'] for s in requests], expected)
        self.assertEqual([s['batch_number'] for s in requests], [1, 2, 2])
        schemas = [next(s['function'] for s in call['tools'] if s['function']['name'] == NAME) for call in calls]
        self.assertEqual([list(s['parameters']['properties']['inputs']['properties']) for s in schemas], expected)
        self.assertEqual([s['accepted_input_ids'] for s in decision['collection']['submissions']], expected[:2])
        self.assertEqual(decision['collection']['batches'], 2)

    def test_plain_text_exit_resumes_current_batch_without_reserved_recovery(self):
        row, decision, calls = self.preview('recover')
        self.assertEqual(len(calls), 4)
        self.assertEqual(decision['conclusion']['id'], 'strong')
        self.assertEqual(decision['submission_count'], 2)
        self.assertTrue(decision['sources_verified'])
        steps = json.loads(row['agent_trace_json'])['steps']
        rejected = [s for s in steps if s.get('tool') == 'decision_premature_finish_rejected']
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rejected[0]['pending_input_ids'], list(sources(a_facts()))[:-1])
        self.assertIn('还有适用事实未处理', calls[1]['messages'][-1]['content'])
        self.assertEqual(calls[0]['tools'], calls[1]['tools'])
        self.assertFalse(any(s.get('tool') == 'tool_loop_finalize' for s in steps))

    def test_missing_or_empty_submission_stalls_batches_without_claiming_material_gap(self):
        for mode in ('never', 'empty'):
            with self.subTest(mode=mode):
                row, decision, calls = self.preview(mode)
                # Each batch gets three actions plus one submit-only response.
                self.assertEqual(len(calls), 8)
                self.assertEqual(decision['submission_count'], 0 if mode == 'never' else 1)
                attempts = decision['collection']['submissions']
                self.assertEqual([a['accepted_input_ids'] for a in attempts], [] if mode == 'never' else [[]])
                self.assertEqual(decision['conclusion']['id'], 'manual')
                self.assertEqual(decision['accepted_facts']['purpose']['value'], 'introduce')
                self.assertFalse(decision['sources_verified'])
                coverage = decision['collection']['coverage']
                pending = list(sources(a_facts()))[:-1]
                self.assertEqual({key for key, value in coverage.items() if value['state'] == 'stalled'}, set(pending))
                self.assertTrue(all(coverage[key]['reason']['code'] == 'three_actions_without_fact_progress'
                                    and 'gap' not in coverage[key] for key in pending))
                self.assertEqual(decision['conclusion']['reasons'], ['适用事实尚未核验完成：' + '、'.join(pending)])
                audit = next(a for a in decision['input_audit'] if a['input_id'] == 'efficacy')
                self.assertEqual(audit['degradation_reason'], '模型未提交事实')
                self.assertEqual(audit['reason_category'], 'execution')
                self.assertEqual(audit['reason_detail'], '“有效性”多次查证仍未完成，本次未取得有效结果。')
                steps = json.loads(row['agent_trace_json'])['steps']
                self.assertEqual(sum(s.get('step') == 'decision_batch_stalled' for s in steps), 2)
                stopped = next(s for s in steps if s.get('tool') == 'decision_collection_stopped')
                self.assertEqual((stopped['reason'], stopped['pending_input_ids']), ('decision_collection_stalled', pending))
                self.assertFalse(any(s.get('tool') == 'tool_loop_finalize' for s in steps))

    def test_read_only_model_is_asked_to_submit_and_valid_facts_are_accepted(self):
        self.version['agent_policy_json'] = json.dumps(dict(allow_code_execution=False, max_steps=12))
        self.save_version()
        for mode in ('read_then_submit', 'read_then_correct'):
            with self.subTest(mode=mode):
                row, decision, calls = self.preview(mode)
                self.assertTrue(decision['completed'], decision['collection'])
                self.assertTrue(decision['sources_verified'])
                self.assertEqual(decision['conclusion']['id'], 'strong')
                self.assertEqual(decision['accepted_facts']['efficacy'], sources(a_facts())['efficacy'])
                self.assertFalse(any(v['state'] == 'stalled' for v in decision['collection']['coverage'].values()))
                steps = json.loads(row['agent_trace_json'])['steps']
                self.assertEqual(sum(s.get('tool') == 'read_drug_label' and isinstance(s.get('step'), int)
                                     for s in steps), 6)
                forced = [s for s in steps if s.get('step') == 'decision_batch_submit_only']
                self.assertEqual([s['submission_round'] for s in forced],
                                 [1, 2, 1, 2] if mode == 'read_then_correct' else [1, 1])
                self.assertTrue(any(s.get('tool') == 'tool_call_repeat_warning' for s in steps))
                if mode == 'read_then_correct':
                    for call in calls:
                        if '按工具回执改正一次' in call['messages'][-1].get('content', ''):
                            receipt = next(json.loads(m['content']) for m in reversed(call['messages']) if m['role'] == 'tool')
                            self.assertFalse(receipt['ok'])
                            self.assertTrue(receipt['errors'])

    def test_read_only_model_stalls_only_after_ignoring_submit_only_response(self):
        self.version['agent_policy_json'] = json.dumps(dict(allow_code_execution=False, max_steps=12))
        self.save_version()
        row, decision, calls = self.preview('read_then_never')
        self.assertEqual(len(calls), 8)
        self.assertEqual(decision['submission_count'], 0)
        pending = list(sources(a_facts()))[:-1]
        coverage = decision['collection']['coverage']
        self.assertTrue(all(coverage[key]['state'] == 'stalled' for key in pending))
        steps = json.loads(row['agent_trace_json'])['steps']
        for batch in (1, 2):
            forced_index = next(i for i, s in enumerate(steps)
                                if s.get('step') == 'decision_batch_submit_only' and s['batch_number'] == batch)
            stalled_index = next(i for i, s in enumerate(steps)
                                 if s.get('step') == 'decision_batch_stalled' and s['batch_number'] == batch)
            self.assertLess(forced_index, stalled_index)
        self.assertEqual(sum([s['function']['name'] for s in call['tools']] == [NAME] for call in calls), 2)

    def test_budget_stop_preserves_verified_batch_without_reserved_closing(self):
        self.version['agent_policy_json'] = json.dumps(dict(allow_code_execution=False, max_steps=1))
        self.save_version()
        row, decision, calls = self.preview('budget')
        self.assertEqual(len(calls), 1)
        self.assertEqual(decision['submission_count'], 1)
        self.assertEqual(decision['conclusion']['id'], 'manual')
        self.assertFalse(decision['sources_verified'])
        coverage = decision['collection']['coverage']
        for key in ('efficacy', 'safety', 'economy', 'access', 'suitability', 'innovation'):
            self.assertEqual(coverage[key]['state'], 'accepted')
            self.assertEqual(decision['accepted_facts'][key], sources(a_facts())[key])
        for key in ('black_box', 'alternative'):
            self.assertEqual(coverage[key]['state'], 'pending')
            self.assertEqual(decision['accepted_facts'][key]['status'], 'incomplete')
        steps = json.loads(row['agent_trace_json'])['steps']
        stopped = next(s for s in steps if s.get('tool') == 'decision_collection_stopped')
        self.assertEqual((stopped['reason'], stopped['pending_input_ids']), ('max_steps', ['black_box', 'alternative']))
        self.assertFalse(any(s.get('tool') == 'tool_loop_finalize' for s in steps))

    def test_record_without_reading_contract_uses_fact_enabled_loop(self):
        schema = merge_schema(dict(fields=[dict(key='record', type='encounter', required=True)]), self.rule)
        self.version['input_schema_json'] = json.dumps(schema)
        self.save_version()
        fields = {**self.fields, **self.raw()}
        for mode in ('never', 'record'):
            with self.subTest(mode=mode):
                row, decision, calls = self.preview(mode, fields=fields)
                self.assertEqual(len(calls), 2 if mode == 'never' else 3)
                if mode == 'never':
                    self.assertIn('模型未提交事实', row['output'])
                else:
                    self.assertEqual(decision['conclusion']['id'], 'strong')
                    self.assertEqual(decision['accepted_facts']['efficacy']['status'], 'value')
                contract = next(s for s in json.loads(row['agent_trace_json'])['steps'] if s.get('tool') == 'decision_fact_contract')
                self.assertEqual(contract['path'], 'record_skill_loop')
                self.assertEqual(decision['accepted_facts']['purpose']['value'], 'introduce')

    def test_sync_fields_and_precreated_snapshot_reach_host_binding(self):
        facts = sources(a_facts())
        facts.pop('purpose')

        def model(messages, tools, **kwargs):
            schema = next(s['function'] for s in tools if s['function']['name'] == NAME)
            props = schema['parameters']['properties']['inputs']['properties']
            return reply(NAME, dict(inputs={key: facts[key] for key in props})) if props else dict(content='合成补充说明')

        for precreated in (False, True):
            with self.subTest(precreated=precreated):
                run_id = str(uuid4())
                with self.connection() as conn:
                    if precreated:
                        conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,
                            input_text,inputs_json,status,run_purpose,created_at)
                            VALUES(%s,%s,%s,%s,'合成材料',%s,'queued','studio_eval',NOW())""",
                            (run_id, self.sid, self.svid, self.owner, json.dumps(dict(general_input=self.fields))))
                        conn.commit()
                    with patch.object(tasks, '_call_llm_with_tools', side_effect=model) as call_model:
                        tasks.run_skill_sync(conn, skill_id=self.sid, version=self.version, input_text='合成材料',
                            user_id=self.owner, run_id_override=run_id, lifecycle_enforcement='allow_non_active',
                            run_purpose='studio_eval', **({} if precreated else dict(general_input=self.fields)))
                    row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
                self.assertEqual(row['status'], 'success', row.get('error_text'))
                self.assertEqual(call_model.call_count, 3)
                self.assertEqual(json.loads(row['inputs_json'])['general_input'], self.fields)
                decision = json.loads(row['output_object_json'])['decision']
                self.assertEqual(decision['accepted_facts']['purpose']['value'], 'introduce')
                self.assertIs(decision['accepted_facts']['flag']['value'], False)
                self.assertEqual(decision['accepted_facts']['cost']['value'], 0)
                self.assertEqual(decision['conclusion']['id'], 'strong')
                self.assertEqual(decision['submission_count'], 2)
