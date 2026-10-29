"""Real submitted excerpts replayed offline; no model or live business DB."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from app.services import decision_rules_lifecycle as lifecycle
from app.services.decision_runtime_service import DecisionSession, _quote_range
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from app.services.tool_loop_budget import ToolLoopBudget
from tests.unit.test_decision_runtime import version_at, reply


FIXTURE = Path(__file__).parents[1] / 'fixtures' / 'decision_source_replay.json'


class DecisionSources(TestCase):
    def setUp(self):
        self.fixture = json.loads(FIXTURE.read_text())
        self.registry = HostReceiptRegistry(request_id='run', run_id='run', scope='skill_kb', registry_token='replay')
        self.dispatch = SimpleNamespace(knowledge_receipt_registry=self.registry)
        rules = dict(inputs=self.fixture['input_definitions'], calculations=[], checks=[])
        with patch.object(lifecycle, 'read_bundle_rules', return_value=rules):
            self.session = DecisionSession(dict(_decision_version_hash='fixture'), run_id='run',
                original_text=self.fixture['materials']['run_input'], dispatch=self.dispatch,
                run_inputs=dict(general_input=self.fixture['run_fields']))
        self.budget = ToolLoopBudget(SimpleNamespace())
        self.steps = []
        self.session.bind_delivery(self.budget, self.steps)

    def deliver_fixture(self, *, send=True):
        results = []
        for ref, text in self.fixture['materials'].items():
            if ref == 'run_input':
                continue
            self.registry.prepare_window(ref, start=0, end=len(text), text=text,
                source=dict(origin_run_id='run', source_role='reference', source_kind='reference',
                    runtime_owner='tool_runtime', channel='read_skill_kb_section'))
            results.append(dict(source_ref=ref, content=text, delivered_start=0, delivered_end=len(text)))
        payload = dict(ok=True, results=results)
        self.session.delivery.returned('read_skill_kb_section', payload)
        if send:
            self.budget.input_sent([dict(role='tool', content=json.dumps(payload, ensure_ascii=False))])

    def test_original_40_submissions_keep_states_and_values_only_after_real_delivery(self):
        self.deliver_fixture(send=False)
        self.session.submit(dict(inputs=self.fixture['submitted']))
        facts, audit = self.session.facts()
        self.assertEqual(sum(f['status'] == 'unreadable' for f in facts.values()), 36)
        self.assertEqual(sum(f['status'] == 'value' for f in facts.values()), 6)
        self.assertIn('尚未实际发送', next(a for a in audit if a['input_id'] == 'composition')['degradation_reason'])

        self.deliver_fixture()
        facts, audit = self.session.facts()
        self.assertEqual(sum(f['status'] == 'unreadable' for f in facts.values()), 3)
        self.assertEqual(sum(f['status'] == 'value' for f in facts.values()), 20)
        errors = {a['input_id']: a for a in audit if a['degradation_reason']}
        for key, raw in self.fixture['submitted'].items():
            with self.subTest(input_id=key):
                if key in ('elderly', 'pk', 'adr_severe'):
                    self.assertEqual(facts[key]['status'], 'unreadable')
                else:
                    self.assertEqual(facts[key]['status'], raw['status'])
                    self.assertEqual(facts[key]['value'], raw.get('value'))
        self.assertIn('src122-replay', errors['elderly']['degradation_reason'])
        self.assertIn('引文', errors['elderly']['source_errors'][0]['reason'])
        self.assertEqual([e['source_ref'] for e in errors['pk']['source_errors']], ['src136-replay', 'src138-replay'])
        self.assertIn('no_data', errors['adr_severe']['degradation_reason'])
        self.assertFalse(errors['adr_severe']['source_errors'])

    def test_exact_excerpts_can_pass_without_silently_rewriting_the_submitted_values(self):
        self.deliver_fixture()
        submitted = deepcopy(self.fixture['submitted'])
        for key, ref in [('elderly', 'src122-replay'), ('pk', 'src136-replay'), ('pk', 'src138-replay')]:
            for source in submitted[key]['sources']:
                if source['source_ref'] == ref:
                    source['quote'] = self.fixture['materials'][ref]
        self.session.submit(dict(inputs=submitted))
        facts, _ = self.session.facts()
        for key in ('elderly', 'pk'):
            self.assertEqual(facts[key]['status'], 'value')
            self.assertEqual(facts[key]['value'], submitted[key]['value'])
        self.assertEqual(facts['adr_severe']['status'], 'unreadable')

    def test_ellipsis_whitespace_literal_order_and_width(self):
        text = '甲 150 mg；中间说明\n乙\t20 mg。'
        for quote in ('甲150mg……乙20mg', '甲 150 mg...乙\n20 mg', '甲150mg……'):
            self.assertIsNotNone(_quote_range(text, quote), quote)
        for quote in ('乙20mg……甲150mg', '甲１５０mg……乙20mg', '甲150mg……不存在', '……', '...', ' \n'):
            self.assertIsNone(_quote_range(text, quote), quote)
        self.assertIsNone(_quote_range(r'年龄\geqslant 65', '年龄≥65'))

    def test_all_reference_channels_accept_only_sent_bytes_from_this_run(self):
        for channel in ('search_skill_kb', 'read_skill_kb_section', 'read_drug_label', 'confirmed_label', 'unknown_tool'):
            with self.subTest(channel=channel):
                text = '开头\n剂量150 mg；其他文字；每日一次；未交付尾部'
                receipt = self.registry.mint(document_id='doc', document_name='合成材料', chunk_id=channel,
                    usage='citation', runtime_owner='tool_runtime', origin_run_id='run', channel=channel,
                    excerpt=text, delivery_window=(10, 10+len(text)))
                ref = receipt.source_ref
                source = dict(source_ref=ref, quote='剂量150mg...每日一次')
                self.assertFalse(self.session.source_valid(source))
                payload = dict(results=[dict(source_ref=ref, content=text, delivered_start=10)])
                self.session.delivery.returned(channel, payload)
                self.assertFalse(self.session.source_valid(source))
                served = text[:text.index('；未交付')]
                payload['results'][0]['content'] = served + '（已截断）'
                self.budget.input_sent([dict(role='tool', content=json.dumps(payload, ensure_ascii=False))])
                accepted = channel != 'unknown_tool'
                self.assertEqual(self.session.source_valid(source), accepted)
                self.assertFalse(self.session.source_valid(dict(source_ref=ref, quote='未交付尾部')))
                self.assertFalse(self.session.source_valid(dict(source_ref=ref, quote='（已截断）')))
                self.assertEqual(self.session.source_valid(dict(source_ref=ref,
                    subrange=dict(start=10, end=10+len(served)), quote=source['quote'])), accepted)
                self.assertFalse(self.session.source_valid(dict(source_ref=ref, subrange=dict(start=10, end=10+len(text)))))
                self.assertFalse(self.session.source_valid(dict(source_ref=ref, subrange=dict(start=10, end=12), quote='剂量150mg')))
                self.registry.run_id = 'other'
                self.assertFalse(self.session.source_valid(source))
                self.registry.run_id = 'run'

    def test_unknown_refs_foreign_receipts_and_split_unsent_ranges_stay_rejected(self):
        self.deliver_fixture()
        self.assertFalse(self.session.source_valid(dict(source_ref='src999-other', quote='替代药：依洛尤单抗')))
        self.assertTrue(self.session.source_valid(dict(source_ref='run_input', quote='替代药： 依洛尤单抗')))
        self.assertFalse(self.session.source_valid(dict(source_ref='run_input', quote='替代药：伪造')))
        text = '甲原文中间未发送乙原文'
        receipt = self.registry.mint(document_id='doc', document_name='合成材料', chunk_id='split',
            usage='citation', runtime_owner='tool_runtime', origin_run_id='run', channel='read_skill_kb_section',
            excerpt=text, delivery_window=(0, len(text)))
        ref = receipt.source_ref
        self.registry.return_window(ref)
        self.registry.send_window(ref, 0, '甲原文')
        self.registry.send_window(ref, len(text)-3, '乙原文')
        self.assertFalse(self.session.source_valid(dict(source_ref=ref, quote='甲原文中间未发送乙原文')))
        self.assertFalse(self.session.source_valid(dict(source_ref=ref, quote='甲原文...乙原文')))
        self.registry.delivery_windows[ref]['source']['origin_run_id'] = 'other'
        self.assertFalse(self.session.source_valid(dict(source_ref=ref, quote='甲原文')))

    def test_legacy_receipts_check_channels_run_and_quotes_without_claiming_unread_text(self):
        registry = HostReceiptRegistry(request_id='run', run_id='run', scope='skill_kb')
        self.dispatch.knowledge_receipt_registry = registry
        for channel in ('search_skill_kb', 'read_skill_kb_section', 'read_drug_label', 'confirmed_label', 'unknown_tool'):
            ref = registry.mint(document_id='doc', document_name='已返回资料', chunk_id=channel,
                usage='citation', runtime_owner='tool_runtime', origin_run_id='run', channel=channel,
                excerpt='甲 150mg，中间；乙每日一次').source_ref
            self.assertEqual(self.session.source_valid(dict(source_ref=ref, quote='甲150mg...乙每日一次')),
                             channel != 'unknown_tool')
            self.assertFalse(self.session.source_valid(dict(source_ref=ref, quote='未交付')))
        foreign = registry.mint(document_id='doc', document_name='其他运行', chunk_id='foreign',
            usage='citation', runtime_owner='tool_runtime', origin_run_id='other', channel='read_drug_label', excerpt='原文')
        self.assertFalse(self.session.source_valid(dict(source_ref=foreign.source_ref)))

    def test_record_quote_matching_preserves_original_offsets_and_delivered_bounds(self):
        text = '未读前文；剂量 150 mg；间隔\n每日一次；未读后文'
        start, end = text.index('剂量'), text.index('；未读后文')
        delivery = SimpleNamespace(ranges={'record':[(start, end)]}, allows=lambda ref, a, b: start <= a < b <= end)
        self.dispatch.decision_record_input = SimpleNamespace(conn=None, delivery=delivery)
        with patch('app.services.patient_record_result_contract._record_ref', return_value=(
                dict(source_ref='record', start=0, end=len(text), excerpt=text), None)):
            self.assertTrue(self.session.source_valid(dict(source_ref='record', quote='剂量150mg……每日一次')))
            self.assertFalse(self.session.source_valid(dict(source_ref='record', quote='未读前文...剂量150mg')))
        cited = self.session.source_catalog['record'][0]
        self.assertEqual((cited['start'], cited['end']), (start, end))
        self.assertEqual(cited['excerpt'], text[start:end])

    def test_invalid_value_is_not_coerced_and_schema_explains_format(self):
        from app.services.decision_runtime_service import _fact_schema
        node = dict(id='amount', label='剂量', instruction='原样填写', source='material', evidence='required', type='number')
        self.session.rules['inputs'] = [node]
        self.session.submit(dict(inputs=dict(amount=dict(status='value', value='150mg', sources=[dict(source_ref='run_input')]))))
        facts, audit = self.session.facts()
        self.assertEqual(facts['amount']['status'], 'unreadable')
        self.assertIsNone(facts['amount']['value'])
        self.assertIn('值、范围或时间精度不符合声明', audit[0]['degradation_reason'])
        schema = _fact_schema(node)['properties']
        self.assertIn('JSON 数字', schema['value']['description'])
        self.assertIn('no_data不是合法状态', schema['status']['description'])

    def test_submit_only_recovery_observes_unsent_text_and_retains_compacted_original(self):
        text = '前文' * 250 + '剂量150 mg；其他说明；每日一次'
        receipt = self.registry.mint(document_id='doc', document_name='回放原文', chunk_id='recovery',
            usage='citation', runtime_owner='tool_runtime', origin_run_id='run', channel='read_skill_kb_section',
            excerpt=text, delivery_window=(0, len(text)))
        source = dict(source_ref=receipt.source_ref, quote='剂量150mg……每日一次')
        payload = dict(ok=True, results=[dict(source_ref=receipt.source_ref, content=text)])
        self.session.delivery.returned('read_skill_kb_section', payload)
        messages = [dict(role='system', content='仅提交事实'), dict(role='tool', content=json.dumps(payload, ensure_ascii=False))]
        for previously_sent in (False, True):
            with self.subTest(previously_sent=previously_sent):
                self.assertEqual(self.session.source_valid(source), previously_sent)
                def call(history, tools, **kwargs):
                    content = next(m['content'] for m in history if m['role'] == 'tool')
                    self.assertEqual('previously_delivered_original' in content, previously_sent)
                    return reply('submit_decision_inputs', dict(inputs=dict(dose=dict(
                        status='value', value='fixed', sources=[source]))))
                result = self.budget.finalize(messages, call_model=call, kwargs={}, reason='input_cap',
                    submission_tools=[self.session.schema()], submit_tool=self.session.submit,
                    submission_instruction='仅此一次补交事实', max_submission_rounds=1)
                self.assertNotIn('failure', result['audit'], result)
                self.assertEqual(result['audit']['submitted_batches'], 1, result)
                self.assertEqual(self.session.facts()[0]['dose']['status'], 'value')
                self.assertTrue(self.session.source_valid(source))

    def test_fake_model_real_loop_marks_section_receipt_sent_before_final_submission(self):
        from app.services import deep_agent_tool_runtime_service as runtime, general_task_service as tasks
        from app.services.deep_agent_tool_runtime_service import _build_generic_kb_receipt_minter
        from app.services.tool_runtime.registry import ToolDispatchResult
        from tests.unit.test_decision_runtime import a_facts, sources
        with TemporaryDirectory() as root:
            version = version_at(root)
            original_build = runtime._build_tool_runtime_tool_set
            def build(**kwargs):
                tool_set = original_build(**kwargs)
                dispatch = kwargs['dispatch_ctx']
                def section(args):
                    registry = dispatch.knowledge_receipt_registry
                    minter = _build_generic_kb_receipt_minter(registry, channel='read_skill_kb_section', preserve_delivery_window=True)
                    ref = minter(dict(doc_id='doc', doc_title='公开资料', source_chunk_id='chunk',
                        parse_run_id='parse', projection_id='projection', text='真实交付的原文'))
                    return ToolDispatchResult(dict(ok=True, results=[dict(source_ref=ref, content='真实交付的原文')]))
                tool_set.executors['read_skill_kb_section'] = section
                return tool_set
            rounds = []
            def call(messages, tools, **kwargs):
                rounds.append(None)
                if len(rounds) == 1:
                    return reply('read_skill_kb_section', {})
                if len(rounds) == 2:
                    payload = json.loads(next(m['content'] for m in messages if m['role'] == 'tool'))
                    ref = payload['results'][0]['source_ref']
                    return reply('submit_decision_inputs', dict(inputs=sources(a_facts(), ref)))
                return dict(content='补充说明')
            with patch.object(runtime, '_build_tool_runtime_tool_set', side_effect=build), \
                 patch.object(tasks, '_call_llm_with_tools', side_effect=call):
                result = runtime.run_tool_runtime_agent(run_id='run', system_prompt='系统', user_input='当前输入',
                    bound_files=[], agent_policy={'max_steps':5}, version_meta=version)
            self.assertEqual(result['status'], 'success', result)
            self.assertEqual(result['output_object']['decision']['conclusion']['id'], 'strong')
            self.assertTrue(any(s.get('step') == 'document_delivery_actual_send' for s in result['trace']['steps']))
