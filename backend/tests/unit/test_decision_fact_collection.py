"""Offline host replays. No provider calls; clinical values are not rejudged."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from app.core.config import get_settings
from app.services.decision_runtime_service import DecisionSession, NAME
from app.services.decision_fact_collection import applicability
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from app.services.tool_loop_budget import ToolLoopBudget
from app.services.material_blocks.run_budget import CAL3_ESTIMATE, LEGACY_ESTIMATE, estimate_tokens
from tests.unit.test_decision_runtime import version_at, reply
from tests.unit.test_decision_rules import text_rule


FIXTURE = Path(__file__).parents[1] / 'fixtures' / '632ffc69_collection_replay.json'


class CollectionTextInputs(TestCase):
    def test_complete_request_uses_frozen_policy_for_batch_and_submit_only_fallback(self):
        with TemporaryDirectory() as root:
            def prepare(policy, text, cap, *, fallback=False):
                rules = text_rule()
                rules['inputs'] += [dict(id=key, label=key, instruction='查证', type='boolean',
                                         evidence='user_value') for key in ('first', 'second')]
                session = DecisionSession(version_at(root, rule=rules), run_id='capacity',
                    run_inputs=dict(general_input=dict(indication='已给定')))
                budget = ToolLoopBudget(get_settings())
                budget.estimate_policy = policy
                budget.frozen_limits = dict(model_name='qwen3.6-35b-a3b')
                budget.max_input = cap
                collection = session.collection
                collection.batch_size = 1 if fallback else 2
                collection.bind(budget, [])
                messages = [dict(role='user', content='a' * 9500 if fallback else '合成输入')]
                tools = [session.schema(), dict(type='function',
                    function=dict(name='read_original', description=text))]
                projected, stop = collection.prepare(messages, tools, {})
                return collection.current, stop, projected, budget.payload(messages, projected, {})

            for text, fitting_policy, crossing_policy in (
                    ('0' * 4000, LEGACY_ESTIMATE, CAL3_ESTIMATE),
                    ('a' * 12000, CAL3_ESTIMATE, LEGACY_ESTIMATE)):
                with self.subTest(policy=fitting_policy):
                    _, _, _, full = prepare(fitting_policy, text, 100000)
                    cap = 8500 if fitting_policy == CAL3_ESTIMATE else 6500
                    self.assertLess(estimate_tokens(full, fitting_policy), .8 * cap)
                    self.assertGreaterEqual(estimate_tokens(full, crossing_policy), .8 * cap)
                    ids, stop, _, _ = prepare(fitting_policy, text, cap)
                    self.assertEqual((ids, stop), (['first', 'second'], None))
                    ids, stop, tools, _ = prepare(crossing_policy, text, cap)
                    self.assertEqual((ids, stop), (['first'], None))
                    self.assertEqual([t['function']['name'] for t in tools], [NAME])

            cap = 7200
            ids, stop, tools, payload = prepare(CAL3_ESTIMATE, '0' * 7000, cap, fallback=True)
            self.assertEqual((ids, stop), (['first'], None))
            self.assertEqual([t['function']['name'] for t in tools], [NAME])
            self.assertLess(estimate_tokens(payload, CAL3_ESTIMATE), .8 * cap)
            self.assertGreaterEqual(estimate_tokens(payload, LEGACY_ESTIMATE), .8 * cap)

    def test_original_user_text_survives_batch_release_in_model_task_context(self):
        rules = text_rule()
        rules['inputs'] += [dict(id=key, label=key, instruction='查证', type='boolean',
                                evidence='user_value') for key in ['first', 'second']]
        text = '  中文适应证\n（本次危险分层）  '
        with TemporaryDirectory() as root:
            session = DecisionSession(version_at(root, rule=rules), run_id='text',
                run_inputs=dict(general_input=dict(indication=text)))
            collection = session.collection
            collection.batch_size = 1
            budget = ToolLoopBudget(SimpleNamespace(skill_tool_loop_max_input_tokens=100000))
            steps = []
            collection.bind(budget, steps)
            messages = [dict(role='system', content='仅合成回放'), dict(role='user', content='本次任务')]
            tools = [session.schema()]
            for key in ['first', 'second']:
                projected, stop = collection.prepare(messages, tools, {})
                self.assertIsNone(stop)
                summary = json.loads(messages[collection.summary_index]['content'])
                self.assertEqual(summary['saved_facts']['indication']['value'], text)
                props = projected[0]['function']['parameters']['properties']['inputs']['properties']
                self.assertEqual(set(props), {key})
                instruction = messages[-1]
                self.assertEqual(instruction['role'], 'user')
                self.assertIn(f'{key} | {key} | 查证', instruction['content'])
                self.assertIn('查完本批即调用 submit_decision_inputs', instruction['content'])
                self.assertIn('不是原文证据', instruction['content'])
                self.assertIn('首批' if key == 'first' else '上一批已结束，不再查上一批的话题', instruction['content'])
                self.assertFalse(session.source_valid(dict(source_ref=instruction['content'])))
                messages.extend([dict(role='assistant', content='合成已查原文'), dict(role='tool', content='合成原文')])
                self.assertTrue(session.submit(dict(inputs={key: dict(status='value', value=False)}))['ok'])
            collection.prepare(messages, tools, {})
            self.assertEqual(json.loads(messages[collection.summary_index]['content'])['saved_facts']['indication']['value'], text)
            self.assertTrue(any(step['step'] == 'decision_batch_context_released' for step in steps))


class CollectionReplay(TestCase):
    def setUp(self):
        self.replay = json.loads(FIXTURE.read_text())
        self.root = TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.version = version_at(self.root.name, rule=self.replay['rules'])
        self.registry = HostReceiptRegistry(request_id='replay', run_id='replay', scope='skill_kb')
        self.session = DecisionSession(self.version, run_id='replay',
            run_inputs=dict(general_input=self.replay['run_fields']),
            dispatch=SimpleNamespace(knowledge_receipt_registry=self.registry))
        self.budget = ToolLoopBudget(SimpleNamespace(skill_tool_loop_max_input_tokens=100000))
        self.steps = []
        self.session.bind_delivery(self.budget, self.steps)
        self.collection = self.session.collection
        self.collection.bind(self.budget, self.steps)
        self.messages = [dict(role='system', content='合成宿主回放'), dict(role='user', content='本次输入')]

    def read(self, keys=None, *, repeats=1):
        results = []
        for ref, windows in self.replay['materials'].items():
            if keys is not None and ref not in keys:
                continue
            window = windows[0]
            self.registry.prepare_window(ref, start=window['start'], end=window['end'], text=window['excerpt'],
                source=dict(origin_run_id='replay', source_role='reference', source_kind='reference',
                            runtime_owner='tool_runtime', channel=window['channel']))
            results.append(dict(source_ref=ref, content=window['excerpt'], delivered_start=window['start'],
                                document_name=window.get('document_name'), page_no=window.get('page_no')))
        raw = dict(ok=True, results=results * repeats)
        self.session.delivery.returned('read_skill_kb_section', raw)
        projected = self.collection.project('read_skill_kb_section', raw)
        self.messages.extend([dict(role='assistant', tool_calls=reply('read_skill_kb_section', {})['tool_calls']),
                              dict(role='tool', content=json.dumps(projected, ensure_ascii=False))])
        self.budget.input_sent(self.messages)
        return projected

    def prepare(self):
        tools, stop = self.collection.prepare(self.messages, [self.session.schema()], {})
        self.assertIsNone(stop)
        self.assertLess(estimate_tokens(self.budget.payload(self.messages, tools, {})), .8*self.budget.max_input)
        return tools[0]['function']['parameters']['properties']['inputs']['properties']

    def test_real_package_excludes_exactly_eleven_and_unknown_guards_keep_branches(self):
        coverage = self.collection.coverage()
        excluded = {k for k, v in coverage.items() if not v['applicable']}
        self.assertEqual(excluded, {'tcm_trial','tcm_experience','tcm_theory','iv_form','iv_solvent',
            'iv_dissolve','iv_stability','iv_pretreat','iv_set','iv_no_light','iv_speed'})
        self.assertTrue(all(coverage[k]['selected_rows'] for k in excluded))
        decision = self.session.calculate()
        audit = {a['input_id']: a for a in decision['input_audit']}
        self.assertEqual({k for k, a in audit.items() if a['applicability'] == 'not_applicable'}, excluded)
        for key in excluded:
            self.assertTrue(audit[key]['applicability_reason'])
            self.assertNotIn('reason_category', audit[key])
            self.assertNotIn('reason_detail', audit[key])
            self.assertEqual(decision['collection']['coverage'][key], coverage[key])
        costs = {'same_min_cost', 'same_eval_cost', 'alt_min_cost', 'alt_eval_cost'}
        self.assertEqual({k for k, a in audit.items() if a.get('reason_category') == 'user_input'}, costs)
        for key in costs:
            self.assertEqual(audit[key]['applicability'], 'applicable')
            self.assertIn(next(n['label'] for n in self.session.rules['inputs'] if n['id'] == key),
                          audit[key]['reason_detail'])
            self.assertEqual(audit[key]['priority'], 'safety')
            self.assertEqual(audit[key]['affected_chapters'], ['经济性', '综合结论'])
        for a in audit.values():
            self.assertIn(a['applicability'], ('applicable', 'not_applicable', 'undetermined'))
            if a['accepted']['status'] == 'value':
                self.assertNotIn('reason_category', a)
                self.assertNotIn('reason_detail', a)
        shared = deepcopy(self.session.rules)
        shared['calculations'].append(dict(id='shared_output', label='独立输出仍消费该事实', op='sum', init=0,
            terms=[dict(ref='tcm_trial', weight=1)]))
        self.assertTrue(applicability(shared, self.session.facts()[0])['tcm_trial']['applicable'])
        self.session.run_inputs = {}
        self.assertTrue(all(v['applicable'] for v in self.collection.coverage().values()))
        # A default from a missing branch selector is not proof of applicability.
        facts, _ = self.session.facts()
        facts['drug_class'] = dict(status='incomplete', value=None, sources=[])
        self.assertTrue(applicability(self.session.rules, facts)['tcm_trial']['applicable'])

    def test_gap_categories_are_public_prose_and_keep_original_diagnostics_in_coverage(self):
        payload = self.read()
        original_reason = 'U01/Q04：调用 submit_decision_inputs，使用 source_ref=src-test；按模型指令提交'
        for kind, status, category in (
                ('material_missing', 'incomplete', 'author_material'),
                ('author_judgement', 'incomplete', 'author_policy'),
                ('conflict', 'conflict', 'author_policy'),
                ('unreadable', 'unreadable', 'unreadable'),
                ('needs_user_input', 'incomplete', 'user_input')):
            with self.subTest(kind=kind):
                gap = dict(kind=kind, reason=original_reason,
                           observation_ids=[payload['decision_observation_id']])
                receipt = self.session.submit(dict(inputs=dict(ven=dict(status=status, sources=[], gap=gap))))
                self.assertTrue(receipt['ok'], receipt)
                decision = self.session.calculate()
                item = next(a for a in decision['input_audit'] if a['input_id'] == 'ven')
                self.assertEqual(item['reason_category'], category)
                self.assertIn('评价适应证的临床必需性和用药顺位', item['reason_detail'])
                for diagnostic in ('U01', 'Q04', 'submit_decision_inputs', 'source_ref', 'src-test', '模型指令'):
                    self.assertNotIn(diagnostic, item['reason_detail'])
                self.assertEqual(decision['collection']['coverage']['ven']['gap'], gap)

    def test_pending_needs_correction_and_stalled_are_not_reported_as_material_gaps(self):
        def item():
            return next(a for a in self.session.calculate()['input_audit'] if a['input_id'] == 'ven')
        self.assertEqual(item()['reason_category'], 'execution')
        receipt = self.session.submit(dict(inputs=dict(ven=dict(status='value', value='not_an_option',
            sources=[dict(source_ref='unknown-source')]))))
        self.assertFalse(receipt['ok'])
        self.assertEqual(self.collection.coverage()['ven']['state'], 'needs_correction')
        self.assertEqual(item()['reason_category'], 'submission')
        self.assertNotIn('unknown-source', item()['reason_detail'])
        self.prepare()
        self.assertIn('ven', self.collection.current)
        for _ in range(3):
            self.collection.after_action()
        # Three actions now reserve a submit-only response before stalling.
        self.prepare()
        self.assertEqual(self.collection.coverage()['ven']['state'], 'needs_correction')
        self.collection.after_action()
        self.prepare()
        self.assertEqual(self.collection.coverage()['ven']['state'], 'stalled')
        self.assertEqual(item()['reason_category'], 'execution')

    def test_input_impact_follows_transitive_rule_structure_and_ignores_labels(self):
        rule = deepcopy(self.replay['rules'])
        for node in rule['inputs']:
            if node['id'] == 'same_min_cost':
                node['label'] = '普通项目'
            elif node['id'] == 'alt_min_cost':
                node['label'] = '危险安全黑框警告'
        # The immediate consumer has no group: keep walking to grouped ancestors.
        next(n for n in rule['calculations'] if n['id'] == 'raw_economy_same').pop('group')
        rule['calculations'].extend([
            dict(id='cost_review', label='重复章名', group='经济性', op='sum', terms=[dict(ref='raw_economy_same')]),
            dict(id='cost_policy', label='中间计算', group='费用复核', op='sum', terms=[dict(ref='cost_review')]),
        ])
        rule['manual'] = [dict(id='manual_indirect', label='普通人工规则',
            when=dict(op='gt', left=dict(ref='cost_policy'), right=dict(literal=0)), reason='需人工确认')]
        session = DecisionSession(version_at(self.root.name, rule=rule), run_id='impact',
                                  run_inputs=dict(general_input=self.replay['run_fields']))
        audit = {a['input_id']: a for a in session.calculate()['input_audit']}
        for key in ('same_min_cost', 'same_eval_cost'):
            self.assertEqual(audit[key]['priority'], 'safety')
            self.assertEqual(audit[key]['affected_chapters'], ['经济性', '费用复核', '综合结论'])
        self.assertEqual(audit['alt_min_cost']['priority'], 'normal')
        self.assertEqual(audit['alt_min_cost']['affected_chapters'], ['经济性', '综合结论'])
        self.assertEqual(audit['no_three_toxicities']['priority'], 'normal')
        self.assertEqual(audit['no_three_toxicities']['affected_chapters'], ['安全性', '综合结论'])
        self.assertEqual(audit['purpose']['affected_chapters'], ['综合结论'])

    def test_real_status_and_elderly_quote_errors_return_immediately_and_can_be_corrected(self):
        self.read()
        inputs = {k: self.replay['submitted'][k] for k in ('adr_severe', 'elderly')}
        receipt = self.session.submit(dict(inputs=inputs))
        self.assertFalse(receipt['ok'])
        self.assertIn('no_data', str(receipt['errors']['adr_severe']))
        self.assertIn('src94-', str(receipt['errors']['elderly']))
        # The exported catalog lacks rejected src94's full original. Withdraw
        # it; src26 is a real delivered and exactly matching elderly excerpt.
        fixed = deepcopy(inputs)
        fixed['elderly']['sources'] = [s for s in fixed['elderly']['sources'] if s['source_ref'].startswith('src26-')]
        fixed['adr_severe'] = dict(status='value', value='no_data', sources=[
            inputs['adr_severe']['sources'][0]])
        good = self.session.submit(dict(inputs=fixed))
        self.assertTrue(good['ok'], good)
        self.assertEqual(self.session.facts()[0]['adr_severe']['value'], 'no_data')
        bad = deepcopy(fixed['elderly']); bad['sources'][0]['quote'] = '改写且不存在的引文'
        rejected = self.session.submit(dict(inputs=dict(elderly=bad)))
        self.assertFalse(rejected['ok'])
        self.assertEqual(self.session.facts()[0]['elderly'], self.collection.attempts[-1]['before']['elderly'])
        self.assertIn('引文', str(rejected['errors']))
        self.assertIn('elderly', self.collection.pending())
        revision = self.collection.revision
        self.assertTrue(self.session.submit(dict(inputs=dict(elderly=fixed['elderly'])))['ok'])
        self.assertNotIn('elderly', self.collection.pending())
        self.assertGreater(self.collection.revision, revision)
        revision = self.collection.revision
        same_value = deepcopy(fixed['elderly']); same_value['sources'][0].pop('quote')
        self.session.submit(dict(inputs=dict(elderly=same_value)))
        self.assertEqual(self.collection.revision, revision)  # changing a receipt is not a new fact

    def test_three_batches_interleaved_submissions_omission_and_short_original_release(self):
        first = self.prepare()
        self.assertEqual(len(first), 6)
        for batch in range(3):
            keys = list(self.collection.current)
            payload = self.read(repeats=3)
            # Real original values where accepted; explicit material gaps for
            # this mechanical replay's unknown facts, grounded in this read.
            inputs = {}
            for key in keys:
                raw = deepcopy(self.replay['submitted'].get(key, dict(status='incomplete', sources=[])))
                if raw['status'] != 'value' or key == 'adr_severe':
                    raw = dict(status='incomplete', sources=[], gap=dict(kind='author_judgement',
                        reason='回放只验证宿主协议，不重新作临床判断', observation_ids=[payload['decision_observation_id']]))
                inputs[key] = raw
            # Interleave partial submissions; an omitted item prevents release.
            self.session.submit(dict(inputs={k: inputs[k] for k in keys[:-1]}))
            self.collection.after_action()
            self.prepare()
            self.assertEqual(self.collection.batch_number, batch+1)
            self.assertTrue(any(m.get('role') == 'tool' for m in self.messages))
            result = self.session.submit(dict(inputs={keys[-1]: inputs[keys[-1]]}))
            # Elderly has a rejected source absent from the export: repair it.
            if 'elderly' in result['errors'] or 'elderly' in self.collection.corrections:
                elderly = deepcopy(self.replay['submitted']['elderly'])
                elderly['sources'] = [s for s in elderly['sources'] if s['source_ref'].startswith('src26-')]
                self.session.submit(dict(inputs=dict(elderly=elderly)))
            self.collection.after_action()
            self.prepare()
            self.assertEqual(self.collection.batch_number, batch+2)
            self.assertFalse(any(m.get('role') == 'tool' for m in self.messages))
        self.assertTrue(self.session.needs_submission())  # later batches still required
        self.assertGreater(len(self.collection.archived_messages), 0)
        ref = next(k for k in self.replay['materials'] if k.startswith('src26-'))
        self.assertTrue(self.session.source_valid(dict(source_ref=ref, quote=self.replay['materials'][ref][0]['excerpt'])))
        self.assertTrue(any(s['step'] == 'decision_batch_context_released' for s in self.steps))

    def test_naked_incomplete_is_pending_and_gap_requires_real_sent_observation(self):
        gap = dict(kind='material_missing', reason='指定资料中没有此项', observation_ids=['decision_read_1'])
        self.session.submit(dict(inputs=dict(ven=dict(status='incomplete', sources=[]))))
        self.assertIn('ven', self.collection.pending())
        raw = dict(status='incomplete', sources=[], gap=gap)
        self.assertFalse(self.session.submit(dict(inputs=dict(ven=raw)))['ok'])
        projected = self.collection.project('search_skill_kb', dict(ok=True, results=[]))
        self.assertFalse(self.session.submit(dict(inputs=dict(ven=raw)))['ok'])
        self.budget.input_sent([dict(role='tool', content=json.dumps(projected))])
        self.assertTrue(self.session.submit(dict(inputs=dict(ven=raw)))['ok'])
        self.assertEqual(self.collection.coverage()['ven']['state'], 'gap')
        self.assertTrue(self.session.needs_submission())

    def test_three_no_progress_actions_require_submission_then_stop_only_this_batch(self):
        self.prepare()
        first = list(self.collection.current)
        for _ in range(3):
            self.collection.after_action()
        self.prepare()
        self.assertEqual(self.collection.current, first)
        self.assertEqual(self.collection.submit_only_round, 1)
        self.assertFalse(self.collection.stalled)
        self.assertIn('[宿主本批只提交]', self.messages[-1]['content'])
        self.collection.after_action()  # The submit-only response still makes no submission.
        self.prepare()
        self.assertTrue(set(first).isdisjoint(self.collection.current))
        for key in first:
            self.assertEqual(self.collection.coverage()[key]['reason']['code'], 'three_actions_without_fact_progress')
            self.assertEqual(self.collection.coverage()[key]['reason']['submission_rounds'], 1)
        self.assertTrue(self.session.needs_submission())

    def test_submit_only_accepts_grounded_gaps_without_stalling_or_adding_evidence(self):
        self.prepare()
        keys = list(self.collection.current)
        for _ in range(3):
            payload = self.read()
            self.collection.after_action('read_skill_kb_section')
        observations = deepcopy(self.collection.observations)
        read_schema = dict(type='function', function=dict(name='read_skill_kb_section'))
        tools, stop = self.collection.prepare(self.messages, [read_schema, self.session.schema()], {})
        self.assertIsNone(stop)
        self.assertEqual([s['function']['name'] for s in tools], [NAME])
        self.assertEqual(self.collection.observations, observations)
        self.assertFalse(self.collection.stalled)
        receipt = self.session.submit(dict(inputs={key: dict(status='incomplete', sources=[], gap=dict(
            kind='author_judgement', reason='合成回放尚未作判断',
            observation_ids=[payload['decision_observation_id']])) for key in keys}))
        self.assertTrue(receipt['ok'], receipt)
        self.collection.after_action(NAME)
        self.prepare()
        self.assertFalse(self.collection.stalled)
        self.assertTrue(all(self.collection.coverage()[key]['state'] == 'gap' for key in keys))
        self.assertEqual(self.collection.batch_number, 2)

    def test_rejected_submit_only_calls_get_one_response_to_correct_before_stalling(self):
        self.prepare()
        keys = list(self.collection.current)
        for _ in range(3):
            self.collection.after_action()
        self.prepare()
        for _ in range(2):  # Parallel rejected calls must not consume the correction response.
            receipt = self.session.submit(dict(inputs={keys[0]: dict(status='not_a_status')}))
            self.assertFalse(receipt['ok'])
            self.collection.after_action(NAME)
        self.prepare()
        self.assertEqual(self.collection.submit_only_round, 2)
        self.assertFalse(self.collection.stalled)
        self.assertIn('按工具回执改正一次', self.messages[-1]['content'])
        receipt = self.session.submit(dict(inputs={keys[0]: dict(status='not_a_status')}))
        self.assertFalse(receipt['ok'])
        self.collection.after_action(NAME)
        self.prepare()
        self.assertTrue(all(self.collection.coverage()[key]['state'] == 'stalled' for key in keys))
        self.assertEqual(self.collection.coverage()[keys[0]]['reason']['submission_rounds'], 2)

    def test_projection_bounds_many_short_long_table_and_empty_results_without_granting_unsent_tail(self):
        self.prepare()
        self.collection.request_room = 1200
        text = '表格单元原文。' * 2000
        self.registry.prepare_window('large', start=0, end=len(text), text=text, source=dict(
            origin_run_id='replay', source_kind='reference', source_role='reference', runtime_owner='tool_runtime', channel='read_skill_kb_section'))
        raw = dict(ok=True, results=[dict(source_ref='large', content=text, delivered_start=0)]*200)
        self.session.delivery.returned('read_skill_kb_section', raw)
        small = self.collection.project('read_skill_kb_section', raw)
        self.assertLessEqual(estimate_tokens(small), 1200)
        self.budget.input_sent([dict(role='tool', content=json.dumps(small, ensure_ascii=False))])
        length = len(small['results'][0]['content'])
        self.assertGreater(length, 0)
        self.assertTrue(self.session.source_valid(dict(source_ref='large', subrange=dict(start=0, end=length))))
        self.assertFalse(self.session.source_valid(dict(source_ref='large', subrange=dict(start=length, end=len(text)))))
        self.assertEqual(self.registry.delivery_windows['large']['text'], text)
        entries = [entry for step in self.collection.steps for entry in step.get('limit_hits') or []]
        self.assertTrue(any(entry['limit_key'] == 'decision.model_visible.items' for entry in entries))
        self.assertTrue(any(entry['limit_key'] == 'decision.model_visible.text' for entry in entries))
        self.assertNotIn(text, json.dumps(entries, ensure_ascii=False))
        self.assertEqual(self.collection.project('search_skill_kb', dict(ok=True, results=[]))['results'], [])

    def test_batch_schema_shrinks_for_size_and_never_raises_S(self):
        self.prepare()
        self.budget.max_input = 10000
        # Leave room for the required user batch notice, while descriptions
        # still force six fields down to fewer fields under the same 10k S.
        for node in self.session.rules['inputs']:
            if node['source'] == 'material':
                node['instruction'] += '完整选项边界不得截断。' * 120
        props = self.prepare()
        self.assertLess(len(self.collection.current), 6)
        self.assertEqual(self.budget.max_input, 10000)
        key = self.collection.current[0]
        instruction = next(n['instruction'] for n in self.session.rules['inputs'] if n['id'] == key)
        self.assertIn(instruction, props[key]['description'])  # Only the user notice is abbreviated.
        self.assertIn('完整采集说明见本项工具字段', self.messages[-1]['content'])

    def test_shrinking_an_open_batch_cannot_release_its_unresolved_siblings(self):
        self.prepare()
        keys = list(self.collection.current)
        self.read(keys=[next(iter(self.replay['materials']))])
        self.session.materials['run_input'] = '合成来源'
        self.session.material_metadata['run_input'] = dict(source_kind='run_input')
        for key in keys[:3]:
            node = next(n for n in self.session.rules['inputs'] if n['id']==key)
            value = node['options'][0]['id'] if node['type']=='choice' else True
            self.session.submit(dict(inputs={key:dict(status='value', value=value, sources=[dict(source_ref='run_input')])}))
        self.collection.current = keys[:3]  # a request-size shrink of an open batch
        self.collection.compact_history(self.messages, [], {}, force=True)
        self.assertTrue(any(m.get('role')=='tool' for m in self.messages))
        self.assertFalse(self.collection.archived_messages)

    def test_failed_or_partial_read_cannot_be_reported_as_real_material_gap(self):
        for payload in (dict(ok=False, error='synthetic read failed'),
                        dict(ok=True, results=[], continuation='next'),
                        dict(ok=True, results=[], truncated=True)):
            projected = self.collection.project('search_skill_kb', payload)
            self.budget.input_sent([dict(role='tool', content=json.dumps(projected))])
            raw = dict(status='incomplete', sources=[], gap=dict(kind='material_missing', reason='声称无资料',
                observation_ids=[projected['decision_observation_id']]))
            self.assertFalse(self.session.submit(dict(inputs=dict(ven=raw)))['ok'])
            self.assertIn('ven', self.collection.pending())

    def test_unselected_missing_sources_do_not_block_but_applicable_missing_sources_do(self):
        self.read()
        inputs = {}
        observation = next(iter(self.collection.sent_observations))
        for key, state in self.collection.coverage().items():
            if state['applicable'] and key not in {n['id'] for n in self.session.rules['inputs'] if n['source']=='user_field'}:
                inputs[key] = dict(status='incomplete', sources=[], gap=dict(kind='material_missing',
                    reason='仅用于机械覆盖验收的有据缺口', observation_ids=[observation]))
        self.assertTrue(self.session.submit(dict(inputs=inputs))['ok'])
        d = self.session.calculate()
        self.assertTrue(d['sources_verified'])
        self.assertTrue(self.collection.complete())
        key = next(iter(inputs))
        self.session.submit(dict(inputs={key:dict(status='value', value='forged', sources=[])}))
        self.assertFalse(self.session.calculate()['sources_verified'])
        self.assertFalse(self.collection.complete())

    def test_real_loop_rejects_early_finish_then_advances_three_synthetic_batches(self):
        from app.services import deep_agent_tool_runtime_service as runtime, general_task_service as tasks
        rule = deepcopy(self.replay['rules'])
        # Use the real definitions as a 14-field standalone mechanical fixture.
        rule['inputs'] = [n for n in rule['inputs'] if n['source']=='material'][:14]
        rule['calculations'], rule['checks'], rule['manual'] = [], [], []
        rule['conclusion']['rows'] = [dict(rule['conclusion']['rows'][-1], when=dict(
            op='eq', left=dict(literal=True), right=dict(literal=True)))]
        version = version_at(self.root.name, rule=rule)
        requests = []
        original_build = runtime._build_tool_runtime_tool_set
        def build(**kwargs):
            from app.services.deep_agent_tool_runtime_service import _build_generic_kb_receipt_minter
            from app.services.tool_runtime.registry import ToolDispatchResult
            result = original_build(**kwargs)
            def section(args):
                registry = kwargs['dispatch_ctx'].knowledge_receipt_registry
                mint = _build_generic_kb_receipt_minter(registry, channel='read_skill_kb_section', preserve_delivery_window=True)
                ref = mint(dict(doc_id='synthetic', doc_title='合成资料', source_chunk_id=str(len(requests)),
                    parse_run_id='parse', projection_id='projection', text='合成原文'))
                return ToolDispatchResult(dict(ok=True, results=[dict(source_ref=ref, content='合成原文')]))
            result.executors['read_skill_kb_section'] = section
            return result
        def model(messages, tools, **kwargs):
            requests.append(deepcopy(messages))
            if len(requests) == 1:
                return dict(content='提前结束')
            props = next(t for t in tools if t['function']['name']==NAME)['function']['parameters']['properties']['inputs']['properties']
            if not props:
                return dict(content='事实均已提交')
            if messages[-1].get('role') != 'tool':
                return reply('read_skill_kb_section', {}, str(len(requests)))
            payload = json.loads(messages[-1]['content'])
            ref = payload['results'][0]['source_ref']
            facts = {}
            for key, node in props.items():
                schema = node['properties']['value']
                value = schema.get('enum', [True if schema.get('type')=='boolean' else 1])[0]
                facts[key] = dict(status='value', value=value, sources=[dict(source_ref=ref, quote='合成原文')])
            return reply(NAME, dict(inputs=facts), str(len(requests)))
        with patch.object(tasks, '_call_llm_with_tools', side_effect=model), \
             patch.object(runtime, '_build_tool_runtime_tool_set', side_effect=build):
            result = runtime.run_tool_runtime_agent(run_id='test-loop', system_prompt='系统', user_input='合成原文',
                bound_files=[], agent_policy=dict(max_steps=12), version_meta=version)
        d = result['output_object']['decision']
        self.assertTrue(d['completed'], d['collection'])
        self.assertEqual(d['collection']['batches'], 3)
        self.assertEqual(d['submission_count'], 3)
        self.assertTrue(any(s.get('tool')=='decision_premature_finish_rejected' for s in result['trace']['steps']))
        self.assertEqual(len(d['accepted_facts']), 14)
        batch_requests = [s for s in result['trace']['steps'] if s.get('step')=='decision_batch_request']
        self.assertTrue(all(s['input_tokens'] < .8*s['max_input'] for s in batch_requests))
        self.assertTrue(any(s['components']['originals']['bytes'] > 2 for s in batch_requests))
        self.assertTrue(all('schema' in s['components'] for s in batch_requests))
