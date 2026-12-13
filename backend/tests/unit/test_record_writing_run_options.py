"""Frozen writing options with synthetic SQL, sources and transport only.

No production model or database endpoint is used. The standard test bootstrap
is unchanged; the R9 pure runner supplies independent no-network/DB guards.
"""
from tests.support import test_env  # noqa: F401

from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app.services import author_result_service as author
from app.services import general_task_service as tasks
from app.services.check_result_completion import for_saved_run, record_writing_parts
from app.services.material_blocks import record_writing as writing, full_read
from app.services.tool_loop_budget import ToolLoopBudget
from tests.unit.test_record_writing import (
    detailed_fake_model, engine, original, prose, record_resolver, version,
)
from tests.unit.test_record_writing_projection import (
    claim as saved_claim, proof_report, report as legacy_report, version as saved_version,
)


OPTION = 'record_writing_optional_missing_check'
MODE = 'record_writing_generation_mode'
SEMANTIC = 'record_writing_semantic_review'
NOTICE = '本次初版未请求可选查缺证明'


def claims(host):
    return [row for row in host.segments if row['kind'] == 'claim']


class FrozenWritingOptionsTests(unittest.TestCase):
    def host(self, options, *, text='完整原文。', memory_value=None):
        seed = engine([original(text)])
        seed.tools.schemas = [dict(type='function', function=dict(name=name,
            parameters=dict(type='object', properties={}))) for name in (
                'search_skill_kb', 'read_skill_kb_section', 'read_skill_rules', 'unrelated_tool')]
        ctx = SimpleNamespace(run_id='run', encounter_context=seed.context,
            runtime_options={OPTION: memory_value}, options={OPTION: memory_value})
        with patch.object(writing, 'fetch_one', return_value=dict(options_json=writing.encoded(options))) as read, \
                patch('app.services.material_blocks.full_read.build_manifest', return_value=seed.manifest), \
                patch('app.services.tool_runtime.bound_record_reader.BoundRecordReader', return_value=seed.reader):
            host = writing.RecordWriting(conn=Mock(), run_ctx=ctx, version=version(),
                tool_set=seed.tools, registry=seed.registry, budget=ToolLoopBudget(SimpleNamespace()),
                prompt=seed.prompt, user_input=seed.user_input, call_model=Mock(), kwargs=seed.kwargs,
                cancelled=lambda: False, max_steps=30)
        self.assertEqual(read.call_count, 1)
        self.assertEqual(read.call_args.args[1], 'SELECT options_json, inputs_json, created_at FROM general_runs WHERE run_id=%s')
        self.assertEqual(read.call_args.args[2], ('run',))
        host.originals = deepcopy(seed.originals)
        host.coverage.observe(host.originals, stage='acquired')
        host.batches = [host.batch(host.originals, set())]
        host.save = Mock()
        return host

    def result(self, host):
        with patch('app.services.material_blocks.transaction.validate_report', side_effect=lambda *args, **kwargs: dict(
                output_object=deepcopy(args[2]), output='', audit=dict(rejections=[]), warnings=[])):
            return json.loads(writing.encoded(host.validate()))

    def test_new_launch_freezes_strict_boolean_and_default_false(self):
        for incoming, expected in (({}, False), ({OPTION: True}, True), ({OPTION: False}, False)):
            with self.subTest(incoming=incoming):
                options = deepcopy(incoming)
                writing.freeze_run_options(version(), options)
                self.assertIs(options[OPTION], expected)
                inputs = tasks.build_inputs_snapshot(input_text='合成写作', options=options)
                self.assertIs(inputs['options'][OPTION], expected)
                self.assertEqual(json.loads(tasks.dumps_json(options)), inputs['options'])
                self.assertEqual(options[MODE], 'sections')
                self.assertIs(options[SEMANTIC], False)
        options = {OPTION: False, 'other': 'kept'}
        writing.freeze_run_options({}, options)
        self.assertEqual(options, {OPTION: False, 'other': 'kept'})

    def test_existing_run_saved_false_true_and_absent_beat_restart_parameters(self):
        for saved, memory, expected in (({OPTION: False}, True, False),
                ({OPTION: True}, False, True), ({}, False, True)):
            with self.subTest(saved=saved, memory=memory):
                options = {OPTION: memory, '_resume': True}
                writing.freeze_run_options(version(), options, saved_options=saved)
                self.assertIs(options.get(OPTION, True), expected)
                self.assertEqual(OPTION in options, OPTION in saved)
                self.assertTrue(options['_resume'])
                self.assertEqual(saved, {} if not saved else {OPTION: expected})

    def test_resume_discards_memory_option_even_when_saved_key_is_absent(self):
        for saved, memory, expected in (({OPTION: False}, True, False),
                ({OPTION: True}, False, True), ({}, False, True)):
            with self.subTest(saved=saved, memory=memory):
                restored = tasks._load_saved_run_options(dict(options_json=writing.encoded(saved)),
                    run_id='run', version_id='v', runtime_options={OPTION: memory, '_resume': True})
                self.assertIs(restored.get(OPTION, True), expected)
                self.assertTrue(restored['_resume'])
                if OPTION not in saved:
                    self.assertNotIn(OPTION, restored)

    def test_generation_mode_is_new_default_only_and_saved_absence_stays_absent(self):
        for incoming, expected in (({}, 'sections'), ({MODE: 'whole'}, 'whole'),
                ({MODE: 'sections'}, 'sections')):
            with self.subTest(incoming=incoming):
                options = deepcopy(incoming)
                writing.freeze_run_options(version(), options)
                self.assertEqual(options[MODE], expected)
        for saved, transient, expected in (({}, 'sections', 'whole'),
                ({MODE: 'whole'}, 'sections', 'whole'),
                ({MODE: 'sections'}, 'whole', 'sections')):
            with self.subTest(saved=saved):
                options = tasks._load_saved_run_options(dict(options_json=writing.encoded(saved)),
                    run_id='run', version_id='v', runtime_options={MODE: transient, '_resume': True})
                self.assertEqual(options.get(MODE, 'whole'), expected)
                writing.freeze_run_options(version(), options, saved_options=saved)
                self.assertEqual(options.get(MODE, 'whole'), expected)
                self.assertEqual(MODE in options, MODE in saved)
                self.assertTrue(options['_resume'])
                self.assertEqual(saved, {} if not saved else {MODE: expected})
        for invalid in (None, False, 0, 'section', '', [], {}):
            with self.subTest(invalid=invalid):
                with self.assertRaisesRegex(ValueError, 'writing_generation_mode_invalid'):
                    writing.freeze_run_options(version(), {MODE: invalid})
                with self.assertRaisesRegex(ValueError, 'writing_generation_mode_invalid'):
                    writing.freeze_run_options(version(), {}, saved_options={MODE: invalid})

    def test_runtime_uses_saved_effective_value_once_and_never_memory_override(self):
        for saved, memory, expected in (({OPTION: False}, True, False),
                ({OPTION: True}, False, True), ({}, False, True), (None, False, True)):
            with self.subTest(saved=saved, memory=memory):
                host = self.host(saved, memory_value=memory)
                self.assertIs(host.optional_missing_check, expected)
                # Mutating a dispatch object after construction cannot replace
                # the single already-read saved choice.
                host.run_ctx.runtime_options[OPTION] = not expected
                self.assertIs(host.optional_missing_check, expected)

    def test_new_frozen_defaults_reach_runtime_and_packing_trace(self):
        options = {}
        writing.freeze_run_options(version(), options)
        host = self.host(options)
        self.assertEqual(host.generation_mode, 'sections')
        self.assertIs(host.semantic_review, False)
        self.assertIs(host.optional_missing_check, False)
        materials = deepcopy(host.originals)
        host.originals = []
        host.batches = []
        host.coverage = full_read.Coverage(host.manifest)
        host.reader.read.return_value = dict(items=materials, complete=True)
        host.prepare()
        packing = next(step for step in host.steps if step['step'] == 'record_writing_packing')
        self.assertEqual(packing['generation_mode'], 'sections')
        self.assertEqual(packing['sections'], len(host.shape.sections))
        self.assertEqual(packing['minimum_calls'], len(host.shape.sections))
        self.assertEqual(len(packing['generation_inputs_estimated']), len(host.shape.sections))
        self.assertEqual(host.budget.attempts, 0)

    def test_invalid_option_types_fail_in_launch_and_saved_runtime(self):
        for invalid in (None, 0, 1, 'false', 'true', [], {}):
            with self.subTest(kind=type(invalid).__name__, value=invalid):
                with self.assertRaisesRegex(ValueError, 'writing_optional_missing_check_invalid'):
                    writing.freeze_run_options(version(), {OPTION: invalid})
                with self.assertRaisesRegex(ValueError, 'writing_optional_missing_check_invalid'):
                    self.host({OPTION: invalid})
        with self.assertRaisesRegex(ValueError, 'writing_optional_missing_check_invalid'):
            writing.freeze_run_options(version(), {OPTION: True}, saved_options={OPTION: 'false'})

    def test_tool_schema_and_generation_prompt_follow_one_saved_choice(self):
        enabled = self.host({OPTION: True})
        disabled = self.host({OPTION: False})
        default = self.host({})
        names = lambda host: [row['function']['name'] for row in host.generation_tools()]
        self.assertIn(writing.MISSING_TOOL, names(enabled))
        self.assertEqual(enabled.generation_tools(), default.generation_tools())
        self.assertEqual(enabled.generation_messages(), default.generation_messages())
        self.assertNotIn(writing.MISSING_TOOL, names(disabled))
        self.assertEqual(names(disabled), [name for name in names(enabled) if name != writing.MISSING_TOOL])
        self.assertNotIn('unrelated_tool', names(disabled))
        for section in (None, 'context'):
            message = disabled.generation_messages(section)[0]['content']
            self.assertNotIn(writing.MISSING_TOOL, message)
            self.assertIn('尚未核实', message)
            self.assertIn('零关键词命中不能证明', message)
            self.assertIn('原文明示否定', message)

    def test_reference_tool_hint_lists_only_offered_reference_tools(self):
        enabled = self.host({OPTION: True})
        self.assertIn(writing.MISSING_TOOL, [row['function']['name'] for row in enabled.generation_tools()])
        for section, scope in ((None, '各章节'), ('context', '本节')):
            system = enabled.generation_messages(section)[0]['content']
            hint = system[system.index('本次可用的参考资料工具有：'):]
            self.assertIn('本次可用的参考资料工具有：search_skill_kb、read_skill_kb_section、read_skill_rules。', hint)
            self.assertIn(scope + '要求引用外部资料依据时，先用对应工具读取', hint)
            self.assertIn('不得把病历或运行信息作为外部资料依据', hint)
            self.assertNotIn(writing.MISSING_TOOL, hint)
            self.assertNotIn('unrelated_tool', hint)
        label = self.host({OPTION: False})
        label.tools.schemas = [dict(type='function', function=dict(name=name,
            parameters=dict(type='object', properties={}))) for name in ('read_drug_label', 'unrelated_tool')]
        system = label.generation_messages('context')[0]['content']
        self.assertIn('本次可用的参考资料工具有：read_drug_label。', system)

    def test_reference_tool_hint_absent_without_reference_tools(self):
        for options in ({OPTION: True}, {OPTION: False}):
            host = self.host(options)
            host.tools.schemas = [dict(type='function', function=dict(name='unrelated_tool',
                parameters=dict(type='object', properties={})))]
            for section in (None, 'context'):
                with self.subTest(options=options, section=section):
                    self.assertNotIn('参考资料工具', host.generation_messages(section)[0]['content'])

    def test_requested_unoffered_tool_still_fails_original_protocol_without_receipt(self):
        host = self.host({OPTION: False})
        host.targeted_check = Mock(side_effect=AssertionError('unoffered check executed'))
        host.call_model = Mock(return_value=dict(content=None, tool_calls=[dict(
            id='synthetic-unoffered', type='function', function=dict(name=writing.MISSING_TOOL,
                arguments=writing.encoded(dict(target='缺项', search_terms=['不存在']))))],
            finish_reason='tool_calls'))
        with self.assertRaisesRegex(ValueError, '^writing_tool_not_allowed$'):
            host.generate()
        host.targeted_check.assert_not_called()
        host.call_model.assert_called_once()
        self.assertEqual(host.tool_calls, 0)
        self.assertEqual(host.checks, {})
        self.assertEqual(host.sent_checks, set())
        self.assertEqual(host.generation_parts[0]['error'], 'writing_tool_not_allowed')

    def test_snapshot_and_trace_record_unrequested_choice_without_budget_stop(self):
        host = self.host({OPTION: False})
        result = self.result(host)
        snapshot = result['output_object']['record_writing']
        self.assertIs(snapshot['optional_missing_check'], False)
        self.assertEqual(snapshot['optional_missing_check_notice'], NOTICE)
        options_steps = [row for row in result['trace']['steps'] if row['step'] == 'record_writing_options']
        self.assertEqual(len(options_steps), 1)
        self.assertIs(options_steps[0]['optional_missing_check'], False)
        self.assertEqual(options_steps[0]['optional_missing_check_notice'], NOTICE)
        self.assertEqual(snapshot['missing_checks'], {})
        self.assertIsNone(snapshot['stop_reason'])
        self.assertEqual(host.logical_calls, 0)
        self.assertEqual(host.budget.attempts, 0)
        self.assertEqual(host.budget.total_input, 0)

    def test_three_object_literal_positive_negative_and_unproved_absence_keep_semantics(self):
        cases = (
            ('用药', '甲药已服用，乙药未服用。', '未见甲药用药记录。'),
            ('收费', '甲项已收费，乙项尚未退费。', '未见甲项收费记录。'),
            ('检验', '甲项已送检，乙项尚未出结果。', '未见甲项检验记录。'),
        )
        for subject, source_text, absent in cases:
            with self.subTest(subject=subject):
                host = self.host({OPTION: False}, text=source_text)
                body = '活动背景\n' + source_text + '[S1]\n' + absent
                prose(host, body)
                detailed_fake_model(host)
                with record_resolver(host):
                    host.review_prose()
                self.assertEqual([row['status'] for row in claims(host)], ['verified', 'unreviewed'])
                self.assertEqual([row['text'].strip() for row in claims(host)], [source_text + '[S1]', absent])
                self.assertEqual(host.checks, {})
                self.assertEqual(host.sent_checks, set())
                result = self.result(host)
                self.assertEqual(result['status'], 'failed')
                self.assertEqual(result['output_object']['analysis_completion'], 'incomplete')
                projected = author.project_record_writing(host.version, result['output_object'])
                self.assertIn(source_text, projected['sections']['context'])
                self.assertIn(absent, projected['sections']['context'])
                self.assertEqual(projected['sections']['context'].count('（待核：'), 1)
                saved = dict(status=result['status'], output_object_json=writing.encoded(result['output_object']),
                    skill_version_snapshot_json=writing.encoded(tasks.build_skill_version_snapshot(host.version)))
                completion = for_saved_run(saved)
                self.assertEqual(completion['state'], 'incomplete')
                self.assertEqual(completion['record_writing']['segments']['unreviewed'], 1)

    def test_old_valid_proof_and_old_no_proof_readback_do_not_depend_on_new_option(self):
        valid = proof_report()
        before = deepcopy(valid)
        expected = author.project_record_writing(saved_version(), valid)
        self.assertEqual(expected['state'], 'done')
        for value in (None, True, False):
            data = deepcopy(valid)
            if value is not None:
                data['record_writing'].update(optional_missing_check=value,
                    optional_missing_check_notice=NOTICE if not value else None)
            output = author.project_record_writing(saved_version(), data)
            self.assertEqual(output['sections'], expected['sections'])
            self.assertEqual(output['result_completion'], expected['result_completion'])
        self.assertEqual(valid, before)
        no_proof = legacy_report()
        row = saved_claim(no_proof, 2)
        row.update(evidence_refs=[], missing_check_ids=['S5'], status='verified')
        self.assertEqual(no_proof['record_writing']['missing_checks'], {})
        output = author.project_record_writing(saved_version(), no_proof)
        self.assertEqual(output['state'], 'not_checked')
        self.assertEqual(output['result_completion']['record_writing']['segments']['unreviewed'], 1)
        self.assertEqual(record_writing_parts(no_proof)[2][-1]['claims'][0]['projection_status'], 'unreviewed')

    def test_false_does_not_weaken_the_existing_targeted_proof_owner(self):
        host = self.host({OPTION: False}, text='甲项已执行，乙项未执行。')
        prose(host, '活动背景\n甲项已执行，乙项未执行。[S1]')
        body = host.targeted_check(dict(target='交接日期', search_terms=['交接日期']))
        check_id = body['check_id']
        self.assertEqual(body['matches'], [])
        self.assertFalse(host.checks[check_id]['checked'])
        with self.assertRaisesRegex(ValueError, 'writing_missing_unchecked'):
            host.proof(check_id)
        host.budget.input_sent([dict(role='tool', content=writing.encoded(body))])
        projection = host.proof(check_id)
        self.assertEqual(projection['source_kind'], 'proof')
        self.assertIn('甲项已执行，乙项未执行。', projection['text'])
        self.assertFalse(host.checks[check_id]['checked'])
        host.checks[check_id]['body']['reading_scope'] = 'different-manifest'
        with self.assertRaisesRegex(ValueError, 'writing_missing_unchecked'):
            host.proof(check_id)


if __name__ == '__main__':
    unittest.main()
