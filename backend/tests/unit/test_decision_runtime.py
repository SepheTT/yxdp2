"""PR3: fake model, real tool loop, executor, delivery checks and result seal."""
from tests.support import test_env  # noqa: F401
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from app.services import decision_rules_lifecycle as lifecycle
from app.services.decision_rules import rules_hash
from app.services.decision_rules.common import data, EXECUTOR_VERSION
from app.services.decision_runtime_service import DecisionSession, NAME, fact_snapshot, recompute_example, batch_projection
from app.services.common_result_exit_service import submit_result, verify_submission
from tests.unit.test_decision_rules import load, a_facts, b_facts, text_rule


def version_at(root, name='a_drug_selection', rule=None):
    rule = data(rule or load(name))
    path = Path(root) / 'rules' / 'decision.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(lifecycle.canonical_json(rule))
    return dict(skill_id='skill', skill_version_id='version', runtime_mode='deep_agent', execution_protocol='tool_runtime_v1',
        bundle_root_path=str(root), output_schema=dict(result_contract=dict(kind='text'), decision_rules=dict(
            schema_version='decision/v1', path='rules/decision.json', sha256=rules_hash(rule), executor_version=EXECUTOR_VERSION)))


def sources(facts, ref='run_input'):
    facts = deepcopy(facts)
    def walk(value):
        if isinstance(value, dict):
            if 'status' in value: value['sources'] = [dict(source_ref=ref)]
            for k, v in value.items():
                if k != 'sources': walk(v)
        elif isinstance(value, list):
            for v in value: walk(v)
    walk(facts)
    return facts


def reply(name, args, ident='submit'):
    return dict(content='', tool_calls=[dict(id=ident, type='function', function=dict(name=name, arguments=json.dumps(args)))])


class DecisionRuntimeTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.version = version_at(self.temp.name)
        self.session = DecisionSession(self.version, run_id='run', original_text='合成材料')

    def finish(self, facts=None, **raw):
        if facts is not None: self.session.submit(dict(inputs=facts))
        return submit_result(dict(output='模型写：不选用。8维度说明。', **raw), version=self.version,
            run_id='run', original_input='合成材料', decision_session=self.session)

    def test_text_user_input_cannot_be_declared_or_replaced_by_model(self):
        self.version = version_at(self.temp.name, rule=text_rule())
        text = '  原发性高胆固醇血症（高危）  '
        self.session = DecisionSession(self.version, run_id='run', run_inputs=dict(general_input=dict(indication=text)))
        props = self.session.schema()['function']['parameters']['properties']['inputs']['properties']
        self.assertNotIn('indication', props)
        self.assertFalse(self.session.submit(dict(inputs=dict(indication=dict(status='value', value='模型改写'))))['ok'])
        result = self.finish()['output_object']['decision']
        self.assertEqual(result['accepted_facts']['indication']['value'], text)
        self.assertEqual(result['conclusion']['id'], 'ready')
        self.assertEqual(result['submission_count'], 0)

    def test_host_conclusion_sealed_and_repeated_exit_does_not_recalculate_or_lose_prose(self):
        result = self.finish(sources(a_facts()))
        d = result['output_object']['decision']
        self.assertEqual(d['conclusion']['id'], 'strong')
        self.assertEqual(d['calculations']['total'], 100)
        self.assertTrue(result['output'].startswith('结论：强推荐'))
        self.assertIn('模型写：不选用', d['supplementary_output'])
        self.assertTrue(verify_submission(result, run_id='run', version_id='version'))
        self.assertEqual(submit_result(result, version=self.version, run_id='run')['output_object'], result['output_object'])
        for key in ('conclusion', 'accepted_facts', 'rules', 'trace'):
            changed = deepcopy(result)
            changed['output_object']['decision'][key] = '篡改'
            self.assertFalse(verify_submission(changed, run_id='run'))

    def test_missing_invalid_sources_and_missing_tool_never_accept_prose(self):
        cases = [(None, 'manual'), (sources(a_facts(), 'invented'), 'manual')]
        f = sources(a_facts())
        for k in ('efficacy', 'safety', 'economy'): f[k] = dict(status='absent', sources=[dict(source_ref='run_input')])
        cases.append((f, 'manual'))
        for facts, expected in cases:
            with self.subTest(facts=facts):
                self.session.submitted.clear()
                d = self.finish(facts)['output_object']['decision']
                self.assertEqual(d['conclusion']['id'], expected)
                if facts and facts['efficacy']['sources'][0]['source_ref'] == 'invented':
                    self.assertEqual(d['accepted_facts']['efficacy']['status'], 'unreadable')
                    self.assertIsNone(d['calculations']['efficacy_score'])
                    self.assertIn('出处', d['input_audit'][0]['degradation_reason'])
        self.session.submitted.clear()
        f = sources(a_facts()); f.pop('economy')
        d = self.finish(f)['output_object']['decision']
        self.assertEqual(d['accepted_facts']['economy']['status'], 'incomplete')
        self.assertEqual(d['calculations']['economy_score'], 2)  # explicit rule default

    def test_partial_submissions_merge_user_fields_are_host_bound_and_schema_is_plain_chinese(self):
        rule = load('a_drug_selection')
        rule['inputs'][-1].update(source='user_field', binding='request.purpose', evidence='user_value')
        self.version = version_at(self.temp.name, rule=rule)
        self.session = DecisionSession(self.version, run_id='run', run_inputs=dict(request=dict(purpose='introduce')), original_text='材料')
        schema = self.session.schema()['function']
        self.assertNotIn('purpose', schema['parameters']['properties']['inputs']['properties'])
        self.assertIn('不要自己算分', schema['description'])
        self.assertFalse(self.session.submit(dict(inputs=dict(purpose=dict(status='value', value='other'))))['ok'])
        f = sources(a_facts()); f.pop('purpose')
        self.session.submit(dict(inputs=f))
        self.session.submit(dict(inputs={'black_box': dict(status='value', value=True, sources=[dict(source_ref='run_input')])}))
        d = self.finish()['output_object']['decision']
        self.assertEqual(d['accepted_facts']['purpose']['value'], 'introduce')
        self.assertEqual(d['calculations']['total'], 90)
        self.assertEqual(d['submission_count'], 2)

    def test_events_invalid_child_source_unknown_count_kept(self):
        v = version_at(self.temp.name, 'b_record_quality')
        self.version = v
        self.session = DecisionSession(v, run_id='run', original_text='材料')
        f = sources(b_facts(copies=2)); f['copies']['value'][1]['value']['duplicate']['sources'] = [dict(source_ref='foreign')]
        d = self.finish(f)['output_object']['decision']
        check = d['checks']['copy_problem'] if 'copy_problem' in d['checks'] else next(c for c in d['checks'].values() if c['unknown_count'])
        self.assertEqual(check['hit_count'], 1)
        self.assertEqual(check['unknown_count'], 1)
        self.assertEqual(d['conclusion']['id'], 'manual')
        children = [a for a in d['input_audit'] if a['input_id'] == 'copies.duplicate']
        self.assertEqual([a['event_index'] for a in children], [0, 1])
        self.assertTrue(all(a['applicability'] == 'applicable' for a in children))
        self.assertNotIn('reason_category', children[0])
        self.assertEqual(children[1]['reason_category'], 'submission')
        self.assertIn('是否复制雷同', children[1]['reason_detail'])
        self.assertNotIn('foreign', children[1]['reason_detail'])
        self.assertFalse(d['sources_verified'])
        snapshot = fact_snapshot(d)
        snapshot['inputs']['copies']['value'][0] = {}
        self.assertEqual(recompute_example(snapshot, load('b_record_quality'))['status'], 'needs_trial')

    def test_upload_receipts_grant_only_actual_returned_content(self):
        p = self.session.read_upload(lambda args: json.dumps(dict(ok=True, content='前段材料', file_id='f')), {})
        ref = p['decision_source_ref']
        self.assertFalse(self.session.source_valid(dict(source_ref=ref, quote='前段')))
        from app.services.tool_loop_budget import ToolLoopBudget
        budget = ToolLoopBudget(SimpleNamespace())
        self.session.collection.bind(budget, [])
        p['content'] = '前段'
        budget.input_sent([dict(role='tool', content=json.dumps(p))])
        self.assertTrue(self.session.source_valid(dict(source_ref=ref, quote='前段')))
        self.assertFalse(self.session.source_valid(dict(source_ref=ref, quote='材料')))
        self.assertFalse(self.session.source_valid(dict(source_ref=ref, quote='后段')))
        self.assertFalse(self.session.source_valid(dict(source_ref='f')))
        self.assertFalse(self.session.source_valid(dict(source_ref=ref, subrange=dict(start=0, end=100))))

    def test_prepared_returned_and_foreign_windows_do_not_count_as_sent_material(self):
        from app.services.knowledge_source_projection_service import HostReceiptRegistry
        registry = HostReceiptRegistry(request_id='run', run_id='run', scope='skill_kb')
        registry.prepare_window('r', start=10, end=16, text='abcdef', source=dict(origin_run_id='run',
            source_role='reference', runtime_owner='tool_runtime', channel='read_skill_kb_section'))
        self.session.dispatch = SimpleNamespace(knowledge_receipt_registry=registry)
        self.assertFalse(self.session.source_valid(dict(source_ref='r')))
        registry.return_window('r'); registry.send_window('r', 10, 'abc')
        self.assertTrue(self.session.source_valid(dict(source_ref='r')))
        self.assertTrue(self.session.source_valid(dict(source_ref='r', quote='abc')))
        self.assertFalse(self.session.source_valid(dict(source_ref='r', quote='def')))
        self.assertFalse(self.session.source_valid(dict(source_ref='r', subrange=dict(start=10, end=16))))
        registry.run_id = 'other'
        self.assertFalse(self.session.source_valid(dict(source_ref='r')))

    def test_recompute_changed_conclusion_scores_and_changed_definition_requires_new_trial(self):
        snapshot = fact_snapshot(self.finish(sources(a_facts()))['output_object']['decision'])
        rule = load('a_drug_selection')
        result = recompute_example(snapshot, rule)
        self.assertFalse(result['conclusion_changed'])
        for row in rule['conclusion']['rows']: row['result'] = 'no'
        result = recompute_example(snapshot, rule)
        self.assertTrue(result['conclusion_changed'])
        for key, value in [('instruction', '重新找另一项事实'), ('type', 'boolean'), ('id', 'other')]:
            changed = load('a_drug_selection'); changed['inputs'][0][key] = value
            if key == 'type': changed['inputs'][0].pop('options')
            # signature mismatch is checked before executing the changed rule.
            self.assertEqual(recompute_example(snapshot, changed)['status'], 'needs_trial')
        snapshot['inputs'].pop('safety')
        self.assertEqual(recompute_example(snapshot, load('a_drug_selection'))['status'], 'needs_trial')

    def test_author_shape_host_conclusion_and_score_without_second_model_and_human_edits_stay_separate(self):
        from app.services.author_result_service import organize
        from app.services.author_result_edits import effective, result_hash
        self.version['output_schema']['author_shape'] = dict(kind='row', conclusion=dict(options=['强推荐', '不选用']),
            fields=[dict(key='total', label='总分', type='text')])
        self.session = DecisionSession(self.version, run_id='run', original_text='材料')
        result = self.finish(sources(a_facts()))
        view = organize(self.version, result, call_model=lambda *a: self.fail('禁止模型改写结论或总分'))
        self.assertEqual(view['conclusion'], '强推荐'); self.assertEqual(view['values']['total'], '100')
        self.assertEqual(result['output_object']['decision']['calculations']['total'], 100)
        # Existing separate edit storage projects an override without touching the computed result.
        changed = effective(view, [dict(path='conclusion', revision=1, result_hash=result_hash(view), after_json=json.dumps('不选用'),
            before_json=json.dumps('强推荐'), user_id='admin', created_at='now', reason='人工改判')])
        self.assertEqual(changed['conclusion'], '不选用')
        self.assertEqual(result['output_object']['decision']['conclusion']['label'], '强推荐')

    def test_decision_supplement_is_clean_at_published_and_author_boundaries(self):
        from app.services.author_result_service import organize

        self.version['output_schema']['author_shape'] = dict(kind='row', conclusion=dict(options=['强推荐', '不选用']))
        self.session = DecisionSession(self.version, run_id='run', original_text='合成材料')
        facts = sources(a_facts())
        facts['efficacy']['sources'][0]['quote'] = '合成材料'
        self.session.submit(dict(inputs=facts))
        body = '## 事实说明\n合成业务正文。[[source:run_input]]\n'
        diagnostic = '- 调用工具：`search_skill_kb` · `retrieval_deadline_exceeded`\n'
        trace = dict(steps=[dict(tool='search_skill_kb',
            result_preview=dict(ok=False, error_code='retrieval_deadline_exceeded'))])
        early = submit_result(dict(output=body + diagnostic), version=self.version,
            run_id='run', original_input='合成材料', decision_session=self.session)
        self.assertIn('search_skill_kb', early['output_object']['decision']['supplementary_output'])
        result = submit_result(dict(output=body + diagnostic, output_object=early['output_object'], trace=trace), version=self.version,
            run_id='run', original_input='合成材料', decision_session=self.session)
        decision = result['output_object']['decision']
        self.assertEqual(decision['conclusion']['label'], '强推荐')
        self.assertIn('[[source:run_input]]', decision['supplementary_output'])
        self.assertNotIn('retrieval_deadline_exceeded', decision['supplementary_output'])
        self.assertNotIn('search_skill_kb', result['output'])
        self.assertTrue(verify_submission(result, run_id='run', version_id='version'))
        self.assertEqual(submit_result(result, version=self.version, run_id='run')['output'], result['output'])

        arranged = organize(self.version, result, call_model=lambda *a: self.fail('规则报告不应另发整理请求'))
        section, = arranged['supplementary_sections']
        self.assertEqual(section['title'], '事实说明')
        self.assertIn('合成业务正文。', section['text'])
        self.assertNotIn('search_skill_kb', section['text'])
        self.assertTrue(section['sources'])
        self.assertIn('合成材料', [arranged['refs'][ref]['quote'] for ref in section['sources']])

    def test_unsupported_version_rejected_and_plain_skill_has_no_decision(self):
        self.version['output_schema']['decision_rules']['executor_version'] = 'future'
        with self.assertRaisesRegex(ValueError, '不支持'): self.finish()
        plain = submit_result(dict(output='普通回答'), version={}, run_id='plain')
        self.assertNotIn('decision', plain.get('output_object') or {})
        self.assertNotIn('decision_trial', plain['trace'])

    def test_three_record_projection_separates_manual_and_technical_failure(self):
        # This fixture represents production collection, not a preview snapshot.
        self.session.collection.active = True
        normal = self.finish(sources(a_facts()))['output_object']['decision']
        manual = self.finish(sources(a_facts(), 'invalid'))['output_object']['decision']
        p = batch_projection([dict(execution_status='success', decision=normal), dict(execution_status='success', decision=manual),
                              dict(execution_status='failed', decision=normal)])
        self.assertEqual((p['total'], p['completed'], p['manual'], p['unfinished']), (3, 1, 0, 2))
        self.assertEqual(p['conclusions']['strong']['count'], 1)

    def test_text_a_actual_tool_loop_fake_model(self):
        from app.services import deep_agent_tool_runtime_service as runtime, general_task_service as tasks
        rounds = []
        def call(messages, tools, **kw):
            rounds.append(deepcopy(tools))
            self.assertIn('【规则包事实采集】', messages[0]['content'])
            self.assertIn('不要自行查找或解读评分规则', messages[0]['content'])
            self.assertIn(NAME, [s['function']['name'] for s in tools])
            self.assertNotIn('execute_command', [s['function']['name'] for s in tools])
            if len(rounds) == 1: return reply(NAME, dict(inputs=sources(a_facts())))
            return dict(content='不选用。8维度补充说明。')
        with patch.object(tasks, '_call_llm_with_tools', side_effect=call), \
             patch('app.services.sandbox_backend_adapter.create_sandbox_session', side_effect=AssertionError('text sandbox')):
            result = runtime.run_tool_runtime_agent(run_id='run', system_prompt='系统', user_input='合成材料', bound_files=[],
                agent_policy={'max_steps':5}, version_meta=self.version)
        self.assertEqual(result['status'], 'success', result)
        self.assertEqual(result['output_object']['decision']['conclusion']['id'], 'strong')
        self.assertTrue(verify_submission(result, run_id='run'))
        self.assertEqual(len(rounds), 2)

    def test_fact_prompt_no_declaration_record_included_compact_rows_and_no_user_fields(self):
        from app.services.deep_agent_tool_runtime_service import _append_decision_fact_prompt as append
        self.assertEqual(append('base', dispatch_ctx=SimpleNamespace(), patient_report_bound=False), 'base')
        ctx = SimpleNamespace(decision_session=self.session)
        self.assertIn('【规则包事实采集】', append('base', dispatch_ctx=ctx, patient_report_bound=True))
        self.session.rules['inputs'][-1].update(source='user_field', label='用户填写不应列出')
        self.session.rules['inputs'][0]['instruction'] = '长说明' * 2000
        prompt = append('base', dispatch_ctx=ctx, patient_report_bound=False)
        self.assertIn('submit_decision_inputs', prompt)
        self.assertIn('最后一次为准', prompt)
        self.assertIn('incomplete=', prompt)
        self.assertNotIn('用户填写不应列出', prompt)
        self.assertLess(len(prompt), 2400)

    def test_host_only_rules_do_not_require_model_submission(self):
        rule = load('a_drug_selection')
        for node in rule['inputs']:
            node.update(source='user_field', binding=node['id'], evidence='user_value')
        self.version = version_at(self.temp.name, rule=rule)
        self.session = DecisionSession(self.version, run_id='run',
            run_inputs=dict(general_input={k: f['value'] for k, f in a_facts().items()}))
        self.assertFalse(self.session.needs_submission())
        self.assertEqual(self.finish()['output_object']['decision']['conclusion']['id'], 'strong')

    def test_input_cap_closing_compacts_history_and_accepts_facts_in_one_round(self):
        from app.services.tool_loop_budget import ToolLoopBudget
        from app.services.material_blocks.run_budget import estimate_tokens
        budget = ToolLoopBudget(SimpleNamespace(skill_tool_loop_max_input_tokens=16000))
        messages = [dict(role='system', content='按事实清单提交'), dict(role='user', content='合成材料')]
        for index in range(16):
            call = reply('read_skill_kb_section', {}, str(index))['tool_calls'][0]
            messages.extend([dict(role='assistant', content=None, tool_calls=[call]),
                dict(role='tool', tool_call_id=str(index), content=json.dumps(dict(
                    ok=True, results=[dict(source_ref='read-'+str(index), content='合成资料原文。' * 300)]), ensure_ascii=False))])
        calls = []
        def model(history, tools, **kwargs):
            calls.append(deepcopy(history))
            self.assertEqual([s['function']['name'] for s in tools], [NAME])
            self.assertLessEqual(estimate_tokens(budget.payload(history, tools, kwargs)), budget.max_input)
            return reply(NAME, dict(inputs=sources(a_facts())))
        self.assertGreater(estimate_tokens(budget.payload(messages, [self.session.schema()], {})), budget.max_input)
        closing = budget.finalize(messages, call_model=model, kwargs={}, reason='input_cap',
            submission_tools=[self.session.schema()], submit_tool=self.session.submit,
            submission_instruction='仅此一次补交事实，不得继续读取。', max_submission_rounds=1)
        self.assertEqual(len(calls), 1, closing)
        self.assertEqual(closing['audit']['submitted_batches'], 1, closing)
        self.assertGreater(closing['audit']['compressed_results'], 0)
        self.assertEqual(self.finish()['output_object']['decision']['conclusion']['id'], 'strong')

    def test_event_level_sources_and_host_bound_event_lists(self):
        v = version_at(self.temp.name, 'b_record_quality')
        session = DecisionSession(v, run_id='run', original_text='材料')
        facts = sources(b_facts(copies=2))
        facts['copies']['sources'] = []
        session.submit(dict(inputs=facts))
        decision = submit_result(dict(output='说明'), version=v, run_id='run', decision_session=session)['output_object']['decision']
        self.assertEqual(decision['conclusion']['id'], 'a')
        self.assertEqual(decision['accepted_facts']['copies']['status'], 'value')
        rule = load('b_record_quality')
        next(n for n in rule['inputs'] if n['id'] == 'copies').update(source='user_field', binding='copies')
        v = version_at(self.temp.name, rule=rule)
        session = DecisionSession(v, run_id='run', original_text='材料', run_inputs=dict(general_input=dict(copies=[dict(duplicate=True)])))
        facts = sources(b_facts()); facts.pop('copies')
        session.submit(dict(inputs=facts))
        decision = session.calculate()
        self.assertEqual(decision['accepted_facts']['copies']['value'][0]['value']['duplicate']['value'], True)
        self.assertEqual(decision['conclusion']['id'], 'a')

    def test_bad_source_shapes_degrade_and_prepared_reader_alone_is_not_actual_material(self):
        for source in [dict(source_ref='run_input', quote=3), dict(source_ref='run_input', subrange=dict(start=True, end=2)),
                       dict(source_ref='run_input', subrange=dict(start=0, end=2, extra=1))]:
            self.assertFalse(self.session.source_valid(source))
        session = DecisionSession(self.version, run_id='run', dispatch=SimpleNamespace(
            decision_record_input=SimpleNamespace(delivery=SimpleNamespace(ranges={})), knowledge_receipt_registry=None))
        self.assertFalse(session.calculate()['actual_material'])
        self.assertFalse(lifecycle.trial_evidence(dict(trace_json='broken', output_object_json='broken'),
            version_id='v', rule_hash='h', version_hash='f'))

    def test_table_batch_rules_are_explicitly_rejected_before_material_reads(self):
        from contextlib import nullcontext
        from app.services import user_table_review as tables
        from app.services.general_workflow_v2_executors import NodeFailure
        ctx = SimpleNamespace(conn_factory=lambda:nullcontext(None), manifest=dict(skills=dict(check=dict(skill_version_id='version'))))
        with patch.object(tables, 'fetch_one', return_value=self.version), patch.object(tables, 'read_material', side_effect=AssertionError('read before reject')):
            with self.assertRaisesRegex(NodeFailure, '暂不支持表格批量'):
                tables.prepare(ctx, {})


class RecordDecisionPG(TestCase):
    from tests.unit.test_record_skill_input import RecordSkillInputPG as fixture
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
        self.fixture.setUp(self)
        self.temp = TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        from tests.unit.test_patient_record_material_blocks import plan, declaration
        from app.services.material_blocks.skill_input import CONTRACT
        v = version_at(self.temp.name, 'b_record_quality')
        v['output_schema']['result_contract'] = dict(kind='patient_record_report', description='规则病历结果', required_keys=[])
        self.version['output_schema_json'] = json.dumps(v['output_schema'])
        self.version['bundle_root_path'] = self.temp.name
        self.version['skill_config_json'] = json.dumps(dict(record_reading_contract=CONTRACT,
            material_plan=plan([declaration('record.original_pages', {'pages':[1]})])))
        with self.connection() as conn:
            self.install_original(conn)
            conn.execute('UPDATE skill_versions SET output_schema_json=%s,bundle_root_path=%s,skill_config_json=%s WHERE skill_version_id=%s',
                (self.version['output_schema_json'], self.temp.name, self.version['skill_config_json'], self.svid))

    def model(self, mode):
        calls = []
        def call(messages, tools, **kw):
            calls.append(deepcopy(messages))
            self.assertIn('【规则包事实采集】', messages[0]['content'])
            names = [s['function']['name'] for s in tools]
            self.assertIn(NAME, names)
            if len(calls) == 1: return reply('patient_record_read_original', dict(page_no=1), 'read')
            if len(calls) == 2:
                payload = json.loads(messages[-1]['content'])
                ref = payload['items'][0]['source']['source_ref']
                facts = sources(b_facts(copies=2), ref)
                if mode == 'missing': facts.pop('first_note')
                if mode == 'invalid': facts['first_note']['sources'] = [dict(source_ref='foreign')]
                return reply(NAME, dict(inputs=facts))
            return dict(content='模型补充：丙级 0 分。此处只是说明文字。')
        return call, calls

    def test_b_encounter_fake_model_through_sync_and_async_terminal_database_writes(self):
        from app.services import general_task_service as tasks
        for entry in ('sync', 'async'):
            for mode, expected in (('normal','a'), ('missing','manual'), ('invalid','manual')):
                with self.subTest(entry=entry, mode=mode):
                    with self.connection() as conn:
                        if entry == 'sync':
                            from uuid import uuid4
                            from app.services.encounter_skill_run_launch import create_child
                            from app.services.patient_record_publish_service import version_fingerprint
                            parent = str(uuid4())
                            conn.execute("INSERT INTO general_runs(run_id,skill_id,user_id,input_text,status,created_at) VALUES(%s,%s,%s,'','success','fixture')", (parent, self.sid, self.owner))
                            run_id = create_child(conn, skill_id=self.sid, version_id=self.svid, inputs=self.raw(),
                                user_id=self.owner, parent_run_id=parent, content_hash=version_fingerprint(self.version))['run_id']
                        else:
                            run_id = self.launch(conn, False)
                        text = conn.execute('SELECT input_text FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()['input_text']
                    model, calls = self.model(mode)
                    with patch.object(tasks, 'get_conn', self.connection), patch.object(tasks, '_call_llm_with_tools', side_effect=model):
                        if entry == 'async': tasks._run_task(run_id, dict(input_text=text), self.version)
                        else:
                            with self.connection() as conn:
                                tasks.run_skill_sync(conn, skill_id=self.sid, version=self.version, input_text=text,
                                    user_id=self.owner, is_admin=False, lifecycle_enforcement='active_published',
                                    run_purpose='production_review', frozen_encounter_run_id=run_id)
                    with self.connection() as conn:
                        row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
                    self.assertEqual(row['status'], 'success', row.get('error_text'))
                    obj = json.loads(row['output_object_json']); trace = json.loads(row['trace_json'])
                    d = obj['decision']
                    self.assertEqual(d['conclusion']['id'], expected, d['input_audit'])
                    self.assertTrue(row['output'].startswith('结论：'))
                    self.assertTrue(verify_submission(dict(output=row['output'], output_object=obj, trace=trace), run_id=run_id, version_id=self.svid))
                    self.assertEqual(trace['decision_trial']['conclusion'], d['conclusion']['label'])
                    self.assertEqual(trace['decision_trial']['fact_snapshot']['inputs'], d['accepted_facts'])
                    self.assertEqual(d['completed'], mode == 'normal')
                    # This fixture has a reading contract: unresolved facts now
                    # get one submit-only response after three no-progress actions.
                    self.assertEqual(len(calls), 3 if mode == 'normal' else 6)
                    if mode != 'normal':
                        self.assertIn('[宿主本批只提交]', calls[-1][-1]['content'])

    def test_a_text_sync_async_and_host_snapshot_saved_in_example(self):
        from tests.support.old_form_freeze import lift_old_form_freeze
        lift_old_form_freeze(self)  # examples are saved on a kept rule-package draft
        from app.services import general_task_service as tasks, authoring_form_service as forms, authoring_examples_service as examples
        from app.schemas.authoring_form import AuthoringFormInput
        from uuid import uuid4
        v = version_at(self.temp.name)
        self.version.update(input_schema_json=json.dumps(dict(fields=[dict(key='question', type='text', required=True)])),
            output_schema_json=json.dumps(v['output_schema']), skill_config_json='{}')
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET input_schema_json=%s,output_schema_json=%s,skill_config_json=%s WHERE skill_version_id=%s',
                (self.version['input_schema_json'], self.version['output_schema_json'], '{}', self.svid))
        saved_runs = []
        for entry in ('sync', 'async'):
            count = []
            def model(messages, tools, **kw):
                count.append(1)
                if len(count) == 1: return reply(NAME, dict(inputs=sources(a_facts())))
                return dict(content='模型写不选用。补充8维度。')
            with patch.object(tasks, 'get_conn', self.connection), patch.object(tasks, '_call_llm_with_tools', side_effect=model):
                if entry == 'sync':
                    with self.connection() as conn:
                        result = tasks.run_skill_sync(conn, skill_id=self.sid, version=self.version, input_text='合成药品材料',
                            user_id=self.owner, lifecycle_enforcement='allow_non_active', run_purpose='studio_eval')
                        run_id = result['run_id']
                else:
                    run_id = str(uuid4())
                    with self.connection() as conn:
                        conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,inputs_json,status,run_purpose,created_at)
                            VALUES(%s,%s,%s,%s,'合成药品材料',%s,'queued','studio_eval',NOW())""",
                            (run_id, self.sid, self.svid, self.owner, json.dumps(dict(input_text='合成药品材料'))))
                    tasks._run_task(run_id, dict(input_text='合成药品材料'), self.version)
            with self.connection() as conn:
                row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            self.assertEqual(row['status'], 'success', row.get('error_text'))
            decision = json.loads(row['output_object_json'])['decision']
            self.assertEqual(decision['conclusion']['id'], 'strong')
            self.assertEqual(decision['calculations']['total'], 100)
            self.assertTrue(lifecycle.trial_evidence(row, version_id=self.svid, rule_hash=rules_hash(load('a_drug_selection')),
                version_hash=lifecycle.version_fingerprint(self.version)))
            saved_runs.append(row)
        row = saved_runs[0]
        with self.connection() as conn:
            draft = forms.create_form(conn, create_request_id=str(uuid4()), user_id=self.owner,
                form=AuthoringFormInput(name='规则例子'))
            conn.execute('UPDATE authoring_form_drafts SET generation_json=%s WHERE form_draft_id=%s',
                (json.dumps(dict(generations=[dict(source_revision=0, apply_result=dict(skill_id=self.sid, version_id=self.svid))])), draft['form_draft_id']))
            conn.commit()
            snapshot_input = json.loads(row['inputs_json'])
            saved = examples.save_example(conn, form_draft_id=draft['form_draft_id'], user_id=self.owner, is_admin=False,
                run_id=row['run_id'], label='合成A', input=snapshot_input, conclusion='强推荐')
            self.assertEqual(saved['expected']['decision_facts']['inputs'], json.loads(row['output_object_json'])['decision']['accepted_facts'])
            gate = lifecycle.publish_gate(conn, self.version)
            self.assertTrue(next(i['passed'] for i in gate['items'] if i['code'] == 'examples_match'))
            rule = load('a_drug_selection')
            for r in rule['conclusion']['rows']: r['result'] = 'no'
            changed = version_at(self.temp.name, rule=rule)
            self.version['output_schema_json'] = json.dumps(changed['output_schema'])
            gate = lifecycle.publish_gate(conn, self.version)
            self.assertIn(saved['example_id'], gate['mismatched_example_ids'])
            with self.assertRaisesRegex(forms.AuthoringFormError, 'example_input_mismatch'):
                examples.save_example(conn, form_draft_id=draft['form_draft_id'], user_id=self.owner, is_admin=False,
                    run_id=row['run_id'], label='伪造输入', input=dict(other='different'), conclusion='强推荐')


class DecisionBatchPG(TestCase):
    from tests.unit.test_batch_check_s3s4_pg import BatchLedgerPG as fixture
    setUpClass = classmethod(fixture.setUpClass.__func__)
    tearDownClass = classmethod(fixture.tearDownClass.__func__)
    connection = fixture.connection
    client = fixture.client
    upload = fixture.upload
    encounter = fixture.encounter
    readable = fixture.readable
    raw = fixture.raw
    freeze = fixture.freeze
    rows = fixture.rows

    def setUp(self):
        self.fixture.setUp(self)
        self.temp = TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        v = version_at(self.temp.name, 'b_record_quality')
        self.version.update(output_schema_json=json.dumps(v['output_schema']), bundle_root_path=self.temp.name)
        from app.services import general_workflow_v2_service as v2
        from app.services.encounter_batch_workflow import fixed_batch_definition
        with self.connection() as conn, patch.object(v2, 'require_workflow_v2_enabled'):
            conn.execute('UPDATE skill_versions SET output_schema_json=%s,bundle_root_path=%s WHERE skill_version_id=%s',
                (self.version['output_schema_json'], self.temp.name, self.svid))
            _, _, self.definition = v2.compile_workflow_v2_for_version(conn, parent_skill=self.skill,
                workflow_definition=fixed_batch_definition(self.version), user_id=self.owner, is_admin=False, freeze_dependencies=True)
            conn.execute('UPDATE skill_versions SET compiled_dsl_json=%s WHERE skill_version_id=%s', (json.dumps(self.definition), self.wrapper_id))

    def test_shared_user_fields_freeze_into_every_child_and_replay_detects_drift(self):
        from app.services import general_workflow_v2_service as v2, batch_check_service as batch
        from app.services.decision_input_fields import merge_schema
        from app.services.encounter_batch_workflow import fixed_batch_definition
        rule = load('b_record_quality')
        node = next(n for n in rule['inputs'] if n['id'] == 'surgery')
        node.update(source='user_field', binding='request.surgery')
        version = version_at(self.temp.name, rule=rule)
        self.version.update(output_schema_json=json.dumps(version['output_schema']),
            input_schema_json=json.dumps(merge_schema(json.loads(self.version['input_schema_json']), lifecycle.data(rule))))
        with self.connection() as conn, patch.object(v2, 'require_workflow_v2_enabled'):
            conn.execute('UPDATE skill_versions SET input_schema_json=%s,output_schema_json=%s WHERE skill_version_id=%s',
                (self.version['input_schema_json'], self.version['output_schema_json'], self.svid))
            _, _, self.definition = v2.compile_workflow_v2_for_version(conn, parent_skill=self.skill,
                workflow_definition=fixed_batch_definition(self.version), user_id=self.owner, is_admin=False, freeze_dependencies=True)
            conn.execute('UPDATE skill_versions SET compiled_dsl_json=%s WHERE skill_version_id=%s', (json.dumps(self.definition), self.wrapper_id))
            conn.execute('UPDATE general_runs SET inputs_json=%s WHERE run_id=%s',
                (json.dumps(dict(general_input={'request.surgery': 'false'})), self.parent))
            from app.services.skill_run_service import _parse_input_schema
            projected = _parse_input_schema(dict(compiled_dsl_json=json.dumps(self.definition), runtime_mode='workflow'), conn=conn)
            self.assertEqual(next(f['key'] for f in projected['fields'] if f.get('decision_input')), 'request.surgery')
        resources = self.freeze()
        with self.connection() as conn:
            for item in self.rows():
                row = conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s', (item['child_run_id'],)).fetchone()
                inputs = json.loads(row['inputs_json'])
                self.assertEqual(inputs['general_input']['request.surgery'], 'false')
                session = DecisionSession(self.version, run_id=item['child_run_id'], run_inputs=inputs)
                self.assertIs(session._binding(node)['value'], False)
            parent = conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s', (self.parent,)).fetchone()
            inputs = json.loads(parent['inputs_json'])
            self.assertEqual(inputs['_batch_check']['decision_inputs'], {'request.surgery': 'false'})
            inputs['general_input']['request.surgery'] = 'true'
            conn.execute('UPDATE general_runs SET inputs_json=%s WHERE run_id=%s', (json.dumps(inputs), self.parent))
            with self.assertRaisesRegex(ValueError, 'freeze_drift'):
                batch.freeze_batch_if_eligible(conn, self.parent, self.definition, {'encounters': resources, 'focus': '固定范围'}, user_id=self.owner)

    def test_three_persisted_children_and_summary_host_counts_and_rejected_tampering(self):
        from app.services import general_task_service as tasks, batch_check_service as batch
        from app.services.patient_record_run_context import start_run_context
        self.freeze()
        count = []
        def runtime(run_id, version, text, *args, **kw):
            count.append(1)
            if len(count) == 3: raise RuntimeError('合成技术失败')
            context, _, _ = start_run_context(kw['conn'], run_id)
            session = DecisionSession(version, run_id=run_id, original_text='合成材料')
            # The stub bypasses the real loop that enables production collection.
            session.collection.active = True
            facts = sources(b_facts(copies=3 if len(count) == 1 else 1))
            if len(count) == 2: facts.pop('first_note')
            session.submit(dict(inputs=facts))
            return submit_result(dict(status='success', output='补充说明', artifacts=[],
                output_object=dict(schema_version='decision_record/v1', encounter_ref={k:context[k] for k in ('encounter_id','version_id')})),
                version=version, run_id=run_id, original_input=text, decision_session=session)
        with patch.object(tasks, '_execute_deep_agent', side_effect=runtime):
            batch.execute_iteration(self.ctx)
        with self.connection() as conn:
            summary = batch.summary(conn, self.parent, user_id=self.owner)
            p = summary['decision_projection']
            self.assertEqual((p['total'],p['completed'],p['manual'],p['unfinished']), (3,1,0,2))
            check = next(c for c in p['checks'].values() if c['occurrences'] == 3)
            self.assertEqual(check['records'], 1)
            # Host stats read only signed child results; DB corruption becomes unfinished.
            child = summary['items'][0]['child_run_id']
            row = conn.execute('SELECT output_object_json FROM general_runs WHERE run_id=%s', (child,)).fetchone()
            obj = json.loads(row['output_object_json']); obj['decision']['conclusion']['id'] = 'forged'
            conn.execute('UPDATE general_runs SET output_object_json=%s WHERE run_id=%s', (json.dumps(obj), child)); conn.commit()
            changed = batch.summary(conn, self.parent, user_id=self.owner)['decision_projection']
            self.assertEqual(changed['unfinished'], 3)
