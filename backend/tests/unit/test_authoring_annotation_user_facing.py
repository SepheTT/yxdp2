"""User-facing annotation projection: public synthetic walkthrough reproduction."""
import json
import unittest

from tests.unit.test_authoring_annotations import field, loc, model, output, snapshot
from app.schemas.authoring_annotations import RelatedLocation
from app.services.authoring_annotation_service import (
    AnnotationOutputError, AuthoringAnnotationAnalysisService, project_annotations,
)


FILE_ID = '4be69e38-0000-4000-8000-000000000000'
FILE_HASH = '097b13cd' + '0' * 56
CONTEXT_JSON = json.dumps(dict(
    assets=[dict(file_id=FILE_ID, role='input_sample')], basis_file_ids=[],
    files=[dict(file_hash=FILE_HASH, file_id=FILE_ID, title='走查样例图.png')]),
    ensure_ascii=False, sort_keys=True)


class UserFacingAnnotationTests(unittest.TestCase):
    def project(self, *refs, text='核对材料', **changes):
        s = snapshot(text, location=loc('purpose', 'purpose'), context=(
            field(CONTEXT_JSON, loc('input', 'assets')),
            field('input 为普通文字字段', loc('input', 'input')),
            field('走查-文件继承', loc('purpose', 'name')),
            field('{"processing": "material"}', loc('input', 'processing'))))
        item = model(text, loc('purpose', 'purpose'), related_locations=list(refs), **changes)
        return project_annotations(s, 't1', output(item))

    def test_context_json_reference_is_rejected_but_legal_reference_survives(self):
        bad = dict(section='input', field_key='assets', quote=CONTEXT_JSON)
        good = dict(section='input', field_key='input', quote='input 为普通文字字段')
        result = self.project(bad, good)
        self.assertEqual(result.annotations[0].related_locations, (RelatedLocation(**good),))
        public = result.annotations[0].model_dump_json()
        self.assertNotIn(FILE_ID, public)
        self.assertNotIn(FILE_HASH, public)

    def test_non_column_context_is_not_an_original_even_for_short_quotes(self):
        for key, quote in [('assets', '走查样例图.png'), ('assets', FILE_ID),
                           ('processing', 'material'), ('name', '走查-文件继承')]:
            with self.subTest(key=key):
                section = 'purpose' if key == 'name' else 'input'
                result = self.project(dict(section=section, field_key=key, quote=quote))
                self.assertEqual(result.annotations[0].related_locations, ())
                self.assertEqual(result.annotations[0].kind, 'suggestion')

    def test_legal_reference_mismatch_still_fails(self):
        for ref in [dict(section='input', field_key='input', quote='不存在'),
                    dict(section='input', field_key='unknown', quote='不存在')]:
            with self.subTest(ref=ref), self.assertRaises(AnnotationOutputError) as caught:
                self.project(ref)
            self.assertEqual(caught.exception.reason_code, 'analysis_envelope_quote_mismatch')

    def test_user_written_column_json_remains_a_legal_exact_quote(self):
        # Eligibility is source identity, not a JSON/English substring blacklist.
        for section in ('input', 'checks', 'steps', 'output', 'basis', 'notes'):
            with self.subTest(section=section):
                ref = dict(section=section, field_key=section, quote=CONTEXT_JSON)
                s = snapshot('核对材料', location=loc('purpose', 'purpose'),
                             context=(field(CONTEXT_JSON, loc(section, section)),))
                result = project_annotations(s, 't1', output(model('核对材料', loc('purpose', 'purpose'), related_locations=[ref])))
                self.assertEqual(result.annotations[0].related_locations[0].quote, CONTEXT_JSON)

    def test_walkthrough_body_uses_chinese_and_quotes_are_untouched(self):
        quote = 'purpose/input/assets/input_sample 原文😀\r\n'
        related = dict(section='input', field_key='input', quote='input 为普通文字字段')
        result = self.project(related, text=quote,
            problem='上下文 assets 又登记了 PNG 样例图；input 为普通文字字段',
            advice='建议在 purpose 中明确输入来源，并核对 input_sample')
        item = result.annotations[0]
        self.assertEqual(item.problem, '上下文 随附文件 又登记了 PNG 样例图；输入说明 为普通文字字段')
        self.assertEqual(item.advice, '建议在 用途 中明确输入来源，并核对 输入样例')
        self.assertEqual(item.quote, quote)
        self.assertEqual(item.related_locations[0].quote, related['quote'])
        self.assertEqual(item.anchor.status, 'unique')
        self.assertEqual((item.section, item.field_key, item.kind), ('purpose', 'purpose', 'suggestion'))

    def test_known_names_replace_with_ascii_token_boundaries(self):
        item = self.project(problem='purpose/input/checks/steps/output/basis/notes/assets',
            advice='input_sample/output_sample/template/reference/file_id/file_hash/basis_file_ids；在purpose中；INPUT；purposeful input_count my_file_id').annotations[0]
        self.assertEqual(item.problem, '用途/输入说明/检查项和判断规则/处理步骤/输出要求/依据资料说明/注意事项和举例/随附文件')
        self.assertEqual(item.advice, '输入样例/输出样例/模板/参考文件/文件编号/文件校验信息/依据资料；在用途中；输入说明；purposeful input_count my_file_id')

    def test_required_information_words_replace_but_quote_does_not(self):
        quote = 'input 与 output'
        s = snapshot(quote, location=loc('checks', 'checks'))
        info = dict(section='checks', field_key='checks', quote=quote,
                    label='input_sample 的 input', reason='依据 checks 和 basis 核对')
        r = project_annotations(s, 't1', output(required_information=[info]))
        self.assertEqual(r.required_information[0].label, '输入样例 的 输入说明')
        self.assertEqual(r.required_information[0].reason, '依据 检查项和判断规则 和 依据资料说明 核对')
        self.assertEqual(r.required_information[0].quote, quote)

    def test_workflow_card_original_references_remain_valid(self):
        ref = dict(section='steps', field_key='description', step_id='second', quote='下一步原文')
        s = snapshot('本步原文', location=loc('steps', 'description', 'first'),
                     mode='workflow', context=(field('下一步原文', loc('steps', 'description', 'second')),))
        r = project_annotations(s, 't1', output(model('本步原文', loc('steps', 'description', 'first'), related_locations=[ref])))
        self.assertEqual(r.annotations[0].related_locations, (RelatedLocation(**ref),))

    def test_display_translation_does_not_change_exact_header_matching(self):
        from app.schemas.authoring_analysis import TargetDependencies
        from app.schemas.authoring_dependencies import InputContractFact, SampleStructure, SampleColumn, HeaderCell
        s = snapshot('检查 input', location=loc('checks', 'checks'))
        raw = output(required_information=[dict(section='checks', field_key='checks', quote='input', label='input', reason='请核对 input_sample')])
        for header, expected in [('input', 'present'), ('输入说明', 'missing')]:
            with self.subTest(header=header):
                dependency = TargetDependencies(target_id='t1',
                    contract=InputContractFact(processing_kind='table', status='verified', owner_ref='fixture'),
                    sample=SampleStructure(status='confirmed', columns=(SampleColumn(column='A', levels=(
                        HeaderCell(coordinate='A1', anchor='A1', text=header, formula=False),)),)))
                envelope = AuthoringAnnotationAnalysisService._envelope(s, 't1', dependency, raw)
                comparison = envelope.dependencies.comparisons[0]
                self.assertEqual((comparison.label, comparison.status), ('输入说明', expected))
                self.assertEqual(comparison.columns, ('A',) if expected == 'present' else ())
                self.assertEqual(comparison.model_information.quote, 'input')
                self.assertEqual(comparison.model_information.reason, '请核对 输入样例')
                self.assertEqual(envelope.dependencies.sample.columns[0].levels[0].text, header)

    def test_persisted_envelope_is_safe_on_read_without_changing_quote_or_ids(self):
        from tests.unit.test_authoring_analysis import snapshot as analysis_snapshot
        s, deps = analysis_snapshot('offline-user-facing')
        envelope = AuthoringAnnotationAnalysisService._envelope(s, 't0', deps[0])
        projection = json.loads(output(model('年龄', loc('checks', 'checks'),
            problem='input 为普通文字字段', advice='建议在 purpose 中明确输入来源',
            related_locations=[dict(section='input', field_key='assets', quote=CONTEXT_JSON)])))['annotations'][0]
        projection.update(id='old-note', source='model', rule_evidence=None,
                          anchor=dict(status='unique', start_utf16=2, end_utf16=4, matches=[]))
        saved = envelope.model_dump(mode='json')
        saved['projection']['annotations'] = [projection]
        payload = dict(analysis_id='old-analysis', form_draft_id=s.form_draft_id, revision=s.revision,
            form_hash=s.form_hash, snapshot_hash=s.snapshot_hash, dependency_hash=s.dependency_hash,
            status='completed', full_scope=False, started_at=1000.0, deadline=1100.0, scope=['t0'],
            frozen_snapshot=s.model_dump(mode='json'), targets=[dict(target_id='t0', status='completed',
            reason_code=None, attempt_id='a1', attempt_count=1, model_analyzed=True, attempts={}, envelope=saved)])
        state = AuthoringAnnotationAnalysisService._state(payload)
        item = state.targets[0].envelope.projection.annotations[0]
        self.assertEqual((item.id, item.quote, item.related_locations), ('old-note', '年龄', ()))
        self.assertEqual(item.problem, '输入说明 为普通文字字段')
        self.assertEqual(payload['targets'][0]['envelope'], saved)


class UserFacingAnnotationDOMTests(unittest.TestCase):
    def test_annotation_list_dom(self):
        import os
        from pathlib import Path
        import re
        import subprocess
        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        deps = Path(os.environ.get('FRONTEND_TEST_NODE_MODULES') or frontend / 'node_modules')
        # Feed the actual host projection to the DOM test, including exact quotes.
        ref = dict(section='input', field_key='input', quote='input 为普通文字字段')
        projection = UserFacingAnnotationTests().project(
            dict(section='input', field_key='assets', quote=CONTEXT_JSON), ref,
            text='purpose 原文', problem='上下文 assets 又登记了 PNG 样例图',
            advice='建议在 purpose 中明确输入来源')
        result = subprocess.run([str(deps / '.bin/tsx'),
            'src/components/skill-studio/authoring-v3/AnnotationList.dom.test.tsx'],
            cwd=frontend, env=dict(os.environ, NODE_PATH=str(deps),
                ANNOTATION_TEST_PROJECTION=projection.model_dump_json()),
            capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        summary = dict(re.findall(r'^(?:#|ℹ) (tests|pass|fail|cancelled|skipped|todo) (\d+)\s*$', result.stdout, re.MULTILINE))
        self.assertEqual(summary.get('tests'), '2', result.stdout)
        self.assertEqual(summary.get('pass'), '2', result.stdout)
        for status in ('fail', 'cancelled', 'skipped', 'todo'):
            self.assertEqual(summary.get(status), '0', result.stdout)
