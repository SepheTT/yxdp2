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
            self.assertIn('efficacy |', prompt)
            self.assertNotIn('request.purpose |', prompt)
            self.assertIn(NAME, [s['function']['name'] for s in tools])
            if '宿主事实提交补救' in messages[-1].get('content', ''):
                self.assertEqual([s['function']['name'] for s in tools], [NAME])
                if mode in ('recover', 'budget'):
                    return reply(NAME, dict(inputs=facts), 'recovery')
            elif mode == 'direct' and len(calls) == 1:
                return reply(NAME, dict(inputs=facts))
            elif mode == 'record' and len(calls) == 1:
                return reply('patient_record_read_original', dict(page_no=1), 'read')
            elif mode == 'record' and len(calls) == 2:
                payload = json.loads(messages[-1]['content'])
                return reply(NAME, dict(inputs=sources(facts, payload['items'][0]['source']['source_ref'])))
            elif mode in ('budget', 'empty') and len(calls) == 1:
                return reply(NAME, dict(inputs={}))
            return dict(content='合成补充说明')

        app = FastAPI()
        app.include_router(skill_test.router, prefix='/api/v1')
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(self.owner, 'member', 'fixture', 'fixture', 'standard')

        def db():
            with self.connection() as conn:
                yield conn
        app.dependency_overrides[get_db] = db
        with patch.object(streams, 'get_conn', self.connection), \
             patch.object(tasks, '_call_llm_with_tools', side_effect=model), \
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
        self.assertEqual(len(calls), 2)
        contract = next(s for s in json.loads(row['agent_trace_json'])['steps'] if s.get('tool') == 'decision_fact_contract')
        self.assertEqual((contract['path'], contract['prompt_injected'], contract['submission_tool']), ('text', True, NAME))

    def test_plain_text_exit_recovers_facts_once(self):
        row, decision, calls = self.preview('recover')
        self.assertEqual(len(calls), 2)
        self.assertEqual(decision['conclusion']['id'], 'strong')
        self.assertEqual(decision['submission_count'], 1)
        closing = next(s for s in json.loads(row['agent_trace_json'])['steps'] if s.get('tool') == 'tool_loop_finalize')
        self.assertEqual((closing['mode'], closing['rounds'], closing['submitted_batches']), ('submit_only', 1, 1))

    def test_never_submits_reports_model_failure_after_one_recovery(self):
        for mode in ('never', 'empty'):
            with self.subTest(mode=mode):
                row, decision, calls = self.preview(mode)
                self.assertEqual(len(calls), 2 if mode == 'never' else 3)
                self.assertEqual(sum('宿主事实提交补救' in c['messages'][-1].get('content', '') for c in calls), 1)
                self.assertEqual(decision['conclusion']['id'], 'manual')
                self.assertEqual(decision['accepted_facts']['purpose']['value'], 'introduce')
                self.assertIn('模型未提交事实', row['output'])
                self.assertNotIn('资料还没查完', row['output'])
                audit = next(a for a in decision['input_audit'] if a['input_id'] == 'efficacy')
                self.assertEqual(audit['degradation_reason'], '模型未提交事实')

    def test_budget_stop_retains_submission_tool_in_reserved_closing(self):
        self.version['agent_policy_json'] = json.dumps(dict(allow_code_execution=False, max_steps=1))
        self.save_version()
        row, decision, calls = self.preview('budget')
        self.assertEqual(len(calls), 2)
        self.assertEqual(decision['conclusion']['id'], 'strong')
        closing = next(s for s in json.loads(row['agent_trace_json'])['steps'] if s.get('tool') == 'tool_loop_finalize')
        self.assertEqual(closing['reason'], 'max_steps')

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
                    with patch.object(tasks, '_call_llm_with_tools', side_effect=[
                            reply(NAME, dict(inputs=facts)), dict(content='合成补充说明')]):
                        tasks.run_skill_sync(conn, skill_id=self.sid, version=self.version, input_text='合成材料',
                            user_id=self.owner, run_id_override=run_id, lifecycle_enforcement='allow_non_active',
                            run_purpose='studio_eval', **({} if precreated else dict(general_input=self.fields)))
                    row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
                self.assertEqual(row['status'], 'success', row.get('error_text'))
                self.assertEqual(json.loads(row['inputs_json'])['general_input'], self.fields)
                decision = json.loads(row['output_object_json'])['decision']
                self.assertEqual(decision['accepted_facts']['purpose']['value'], 'introduce')
                self.assertIs(decision['accepted_facts']['flag']['value'], False)
                self.assertEqual(decision['accepted_facts']['cost']['value'], 0)
                self.assertEqual(decision['conclusion']['id'], 'strong')
