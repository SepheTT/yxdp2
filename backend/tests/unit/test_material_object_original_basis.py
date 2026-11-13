"""Current-input provenance across the real general result exits; no model calls."""
from tests.support import test_env  # noqa: F401
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from app.services import general_task_service as tasks
from app.services import deep_agent_tool_runtime_service as deep
from app.services.common_result_exit_service import submit_result
from app.services.evidence_floor_service import original_records
from app.services.tool_runtime.kb_citation_audit import audit_kb_citations
from tests.unit import test_text_skill_delivery as delivery
from tests.unit.test_evidence_floors import registry, SOURCE
from tests.unit import test_deep_agent_runtime as runtime

RAW = '【禁忌】对本品任何成分过敏者禁用。严重肝功能不全者禁用。【注意事项】肾功能不全者慎用；老年患者应减量。'
QUOTES = ['【禁忌】对本品任何成分过敏者禁用。', '严重肝功能不全者禁用。', '【注意事项】肾功能不全者慎用；老年患者应减量。']

def answer(quotes=QUOTES):
    return '\n\n'.join('- 摘录条目\n  - 原文：' + q for q in quotes)


class MaterialObjectOriginalBasisTests(unittest.TestCase):
    def test_reference_notice_dom(self):
        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        deps = Path(os.environ.get('FRONTEND_TEST_NODE_MODULES') or frontend / 'node_modules')
        result = subprocess.run([str(deps / '.bin/tsx'), 'src/components/skill-run/RunWarningContent.material.dom.test.tsx'],
            cwd=frontend, env=dict(os.environ, NODE_PATH=str(deps)), capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('pass 1', result.stdout)

    def floor(self, text, original=RAW, **kwargs):
        return submit_result({'output': text}, original_input=original, run_id='floor-run', **kwargs)['trace']['evidence_floor']

    def test_verbatim_material_has_one_verified_finding_per_bullet(self):
        floor = self.floor(answer())
        self.assertEqual(len(floor['findings']), 3)
        self.assertFalse(floor['needs_manual'])
        self.assertEqual([f['basis'][0]['quote'] for f in floor['findings']], QUOTES)
        self.assertTrue(all(f['basis'][0]['role'] == 'object_original' for f in floor['findings']))

    def test_each_whole_quote_must_match_not_a_sibling_or_common_fragment(self):
        for fake in ('【禁忌】严重肝功能不全者禁用。', '严重肝功能不全者慎用。', '严重肝功能不全者禁用。虚构条件禁用。',
                     '“' + QUOTES[0] + '”“伪造原文”', '“' + QUOTES[0] + '”伪造原文'):
            with self.subTest(fake=fake):
                floor = self.floor(answer([QUOTES[0], fake, QUOTES[2]]))
                self.assertEqual([f['verdict'] for f in floor['findings']], ['已核对依据', '需人工', '已核对依据'])
                self.assertIn('citation_rejected', floor['findings'][1]['gap_reasons'])

    def test_explicit_object_quote_rewrite_cannot_use_approximate_match(self):
        for quote in (RAW.replace('应减量', '应增量'), QUOTES[0] + '虚构条件'):
            floor = self.floor('1. 检查：禁用\n审核对象原文：“' + quote + '”')
            self.assertTrue(floor['needs_manual'])
            self.assertEqual(floor['findings'][0]['basis'], [])

    def test_unbulleted_and_quoted_originals_survive_visible_audit(self):
        for line in ('原文：' + QUOTES[0], '引用原文：“' + QUOTES[0] + '”', '  - 原文：' + QUOTES[0]):
            with self.subTest(line=line):
                outcome = audit_kb_citations(line, [], records=original_records(RAW))
                self.assertEqual(outcome.new_text, line)
                self.assertEqual(outcome.warnings, [])
                self.assertTrue(audit_kb_citations(line, [], records=original_records('另一个对象')).warnings)

    def test_named_reference_claim_cannot_be_rescued_by_input(self):
        for citation in ('依据：《伪造资料》第1页\n', '依据：《通用标准》第99页\n'):
            floor = self.floor('1. 检查：不合理\n' + citation + '原文：' + QUOTES[0], registry=registry())
            self.assertTrue(floor['needs_manual'])
            self.assertIn('citation_rejected', floor['findings'][0]['gap_reasons'])

    def test_mixed_items_without_blank_line_keep_their_own_origin(self):
        text = '1. 检查：不合理\n依据：《通用标准》第3页\n原文：' + SOURCE + '\n2. 对象：禁用\n原文：' + QUOTES[0]
        floor = self.floor(text, registry=registry())
        self.assertFalse(floor['needs_manual'])
        outcome = audit_kb_citations(text, [], registry=registry(), records=original_records(RAW))
        self.assertEqual(outcome.new_text, text)
        self.assertEqual(outcome.warnings, [])

    def test_captured_run_replay_only_reassembled_header_is_manual(self):
        text = ('### 禁忌\n- 对本品任何成分过敏者禁用。\n  - 原文：' + QUOTES[0] +
                '\n\n- 严重肝功能不全者禁用。\n  - 原文：【禁忌】严重肝功能不全者禁用。' +
                '\n\n### 慎用\n- 肾功能不全者慎用。\n  - 原文：' + QUOTES[2])
        floor = self.floor(text)
        self.assertEqual([f['verdict'] for f in floor['findings']], ['已核对依据', '需人工', '已核对依据'])


    def test_mixed_reference_and_object_original_and_strict_requirement(self):
        version = {'skill_config': {'evidence_requirements': [{'item': '检查', 'require': 'source_text'}]}}
        text = '1. 检查：不合理\n原文：' + QUOTES[0] + '\n\n依据：《通用标准》第3页\n原文：' + SOURCE
        floor = self.floor(text, version=version, registry=registry())
        self.assertFalse(floor['needs_manual'])
        self.assertEqual({b['kind'] for b in floor['findings'][0]['basis']}, {'record', 'kb'})
        self.assertIn('source_text_required', self.floor('1. 检查：不合理\n原文：'+QUOTES[0], version=version)['findings'][0]['gap_reasons'])

    def test_cross_object_quote_cannot_join_inputs(self):
        objects = [{'rows': [{'row': 1, 'fields': {'原文': '对象甲严重肝功能不全'}}]},
                   {'rows': [{'row': 2, 'fields': {'原文': '对象乙禁用。'}}]}]
        self.assertTrue(self.floor('1. 检查：禁用\n原文：对象甲严重肝功能不全对象乙禁用。', objects)['needs_manual'])
        self.assertTrue(self.floor(answer(), '另一个对象')['needs_manual'])

    def test_native_finalizer_keeps_verified_object_quotes(self):
        with patch.object(tasks, '_call_llm_raw', return_value=answer()):
            result = tasks._execute_default({}, 'input: ' + RAW)
        self.assertFalse(result['trace']['evidence_floor']['needs_manual'])
        self.assertEqual(result['output'], answer())
        self.assertNotIn('tool_runtime_kb_citation_unverified', result['warnings'])

    def test_unnumbered_material_claim_uses_same_floor_in_both_exits(self):
        text = '材料摘录如下。\n原文：“' + QUOTES[0] + '”'
        with patch.object(tasks, '_call_llm_raw', return_value=text):
            native = tasks._execute_default({}, RAW)
        original = deep.run_tool_runtime_agent
        def with_input(**kwargs):
            return original(**{**kwargs, 'user_input': RAW})
        with patch.object(deep, 'run_tool_runtime_agent', side_effect=with_input):
            agent, _, _ = delivery.TextSkillDeliveryTests.run_agent(self, delivery.meta(), 'none', [{'content': text, 'tool_calls': []}]*2)
        for result in (native, agent):
            self.assertEqual(result['output'], text)
            self.assertFalse(result['trace']['evidence_floor']['needs_manual'])
            self.assertEqual(result['trace']['evidence_floor']['findings'][0]['basis'][0]['role'], 'object_original')

    def test_unnumbered_claim_cannot_bypass_source_only_requirement_or_forged_locator(self):
        text = '材料摘录如下。\n原文：“' + QUOTES[0] + '”'
        strict = {'skill_config': {'evidence_requirements': [{'item': '另一个检查项', 'require': 'source_text'}]}}
        self.assertTrue(self.floor(text, version=strict)['needs_manual'])
        self.assertTrue(self.floor('依据：《伪造资料》第99页\n\n' + text)['needs_manual'])
        self.assertTrue(self.floor(text.replace(QUOTES[0], '没有提供的原文'))['needs_manual'])

    def test_deep_finalizer_keeps_verified_object_quotes(self):
        original = deep.run_tool_runtime_agent
        def with_input(**kwargs):
            return original(**{**kwargs, 'user_input': 'input: ' + RAW})
        with patch.object(deep, 'run_tool_runtime_agent', side_effect=with_input):
            result, _, _ = delivery.TextSkillDeliveryTests.run_agent(self, delivery.meta(), 'none', [{'content': answer(), 'tool_calls': []}]*2)
        self.assertFalse(result['trace']['evidence_floor']['needs_manual'])
        self.assertEqual(result['output'], answer())
        self.assertNotIn('tool_runtime_kb_citation_unverified', result['warnings'])

    def test_uploaded_original_keeps_full_passage_and_file_boundaries(self):
        replies = [{'content': '', 'tool_calls': [{'id': 'read', 'function': {'name': 'read_uploaded_file', 'arguments': '{"file_id":"input"}'}}]},
                   {'content': '1. 检查：不合理\n原文：字段甲：原始内容甲字段乙：原始内容乙', 'tool_calls': []}]
        with patch.object(tasks, '_call_llm_with_tools', side_effect=replies):
            result = tasks._execute_default({}, '检查上传材料', tools=[{'function': {'name': 'read_uploaded_file'}}],
                tool_executors={'read_uploaded_file': lambda args, **kw: json.dumps({'content': '字段甲：原始内容甲\n字段乙：原始内容乙'})})
        self.assertFalse(result['trace']['evidence_floor']['needs_manual'])
        self.assertNotIn('tool_runtime_kb_citation_unverified', result['warnings'])

    def test_separate_uploads_do_not_create_a_joined_original(self):
        replies = [{'content': '', 'tool_calls': [runtime._tool_call('read_uploaded_file', {'file_id': 'a'}),
                                                runtime._tool_call('read_uploaded_file', {'file_id': 'b'})]},
                   {'content': '1. 检查：不合理\n原文：字段甲：原始内容甲字段乙：原始内容乙', 'tool_calls': []}]
        with patch.object(tasks, '_call_llm_with_tools', side_effect=replies):
            result = tasks._execute_default({}, '检查上传材料', tools=[{'function': {'name': 'read_uploaded_file'}}],
                tool_executors={'read_uploaded_file': lambda args, **kw: json.dumps({'content':
                    '字段甲：原始内容甲' if args['file_id'] == 'a' else '字段乙：原始内容乙'})})
        self.assertTrue(result['trace']['evidence_floor']['needs_manual'])

    def test_deep_upload_read_only_registers_current_original_path(self):
        original = deep.run_tool_runtime_agent
        version = delivery.meta()
        version.pop('output_schema_json')
        for path, manual in (('/input/material.txt', False), ('/output/generated.txt', True),
                             ('/input/unrelated.txt', True)):
            with self.subTest(path=path):
                def with_upload(**kwargs):
                    return original(**{**kwargs, 'runtime_files': [{'filename': 'material.txt', '_staged_name': 'material.txt'}]})
                session = runtime._FakeToolRuntimeSession({path: '字段甲：原始内容甲\n字段乙：原始内容乙'})
                with patch.object(deep, 'run_tool_runtime_agent', side_effect=with_upload):
                    result, _, _ = delivery.TextSkillDeliveryTests.run_agent(self, version, 'docker', [
                        {'tool_calls': [runtime._tool_call('read_file', {'path': path})]},
                        {'content': '1. 检查：不合理\n原文：字段甲：原始内容甲字段乙：原始内容乙', 'tool_calls': []},
                        {'content': '1. 检查：不合理\n原文：字段甲：原始内容甲字段乙：原始内容乙', 'tool_calls': []}], session=session)
                self.assertEqual(result['trace']['evidence_floor']['needs_manual'], manual)
