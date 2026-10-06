"""Creation-only regression: fixed graph and honest per-request coverage."""
from copy import deepcopy
from unittest import TestCase
from tests.unit.test_authoring_batch_wiring import batch_catalog, batch_brief, candidate
from app.services import skill_brief as brief


class BatchBriefInheritanceTests(TestCase):
    def make(self, text):
        b = brief.make_brief(text, batch_brief()['choices'], batch_catalog())
        b['confirmation'] = dict(content_hash=b['content_hash'], brief_revision=b['revision'])
        return b

    def test_reproduction_inherits_professional_text_and_fixed_summary_only(self):
        raw = '对选中的多份住院病历逐份运行所选单份检查，最后汇总每份问题数、各类问题出现份数、哪些需药师优先复核'
        b = self.make(raw)
        self.assertFalse(b['platform_gaps'])
        self.assertEqual(b['raw_text'], raw)
        self.assertEqual(b['inherited_requirements']['text'], '不得估算\n核对依据')
        self.assertEqual(b['route']['batch_proof']['quote'], '不得估算\n核对依据')
        assessments = {p['text']: p['assessment'] for p in b['points']}
        self.assertEqual(assessments['最后汇总每份问题数'], 'supported')
        self.assertEqual(assessments['各类问题出现份数'], 'unsupported')
        self.assertEqual(assessments['哪些需药师优先复核'], 'unsupported')
        c = brief.bind_requirements(candidate(), b)
        self.assertEqual(c, candidate(), 'presentation requests never modify the fixed graph or child input')
        coverage = brief.assert_coverage({'brief': b}, c)
        self.assertEqual(coverage['items'][0]['status'], 'retained')
        self.assertEqual(coverage['items'][0]['executable_targets'][0]['quote'], b['inherited_requirements']['text'])
        for item in coverage['items'][1:]:
            self.assertFalse(item['executable_targets'], 'summary prose must never borrow child prompt coverage')

    def test_optional_summary_can_be_empty(self):
        for raw in ('', '   '):
            b = self.make(raw)
            self.assertFalse(b['platform_gaps'])
            self.assertEqual(len(b['points']), 1)
            self.assertEqual(brief.assert_coverage({'brief': b}, candidate())['structural_check'], 'passed')

    def test_explanations_and_original_spans_for_compound_requests(self):
        b = self.make('显示每份问题数并新增肾功能检查；统计各类问题出现份数\n😀展示成红色')
        self.assertTrue(b['platform_gaps'])
        self.assertEqual([p['assessment'] for p in b['points'][1:]], ['supported', 'professional_change', 'unsupported', 'needs_confirmation'])
        for p in b['points'][1:]:
            span = p['source_spans'][0]
            self.assertEqual(b['raw_text'][span['start']:span['end']], p['text'])
        self.assertIn('先到单份检查', b['platform_gaps'][0]['message'])
        with self.assertRaisesRegex(ValueError, 'brief_confirmation_required'):
            brief.assert_coverage({'brief': b}, candidate())

    def test_known_professional_changes_block_and_unknowns_do_not_claim_support(self):
        for raw in ('新增肾功能检查', '调整用药剂量阈值', '判断用药是否合理', '检查并发症是否存在', '显示每份问题数并判定用药是否合理'):
            with self.subTest(raw=raw):
                self.assertTrue(self.make(raw)['platform_gaps'])
        for raw in ('汇总科室负担', '显示每份问题数后自动发短信', '不同病区分别展示', '补充待确认用药数量汇总'):
            with self.subTest(raw=raw):
                b = self.make(raw)
                self.assertFalse(b['platform_gaps'])
                self.assertEqual(b['points'][1]['assessment'], 'needs_confirmation')
                self.assertIn('需你确认', b['points'][1]['message'])

    def test_unsupported_summary_still_has_valid_proof_without_claiming_retention(self):
        for raw in ('各类问题出现份数', '哪些需药师优先复核', '按问题类别计数', '显示排序名单', '生成图表'):
            with self.subTest(raw=raw):
                b = self.make(raw)
                self.assertFalse(b['platform_gaps'])
                cov = brief.assert_coverage({'brief': b}, candidate())
                self.assertEqual(cov['items'][1]['status'], 'unsupported')
                self.assertFalse(cov['items'][1]['executable_targets'])

    def test_child_content_and_identity_cannot_be_borrowed(self):
        b = self.make('显示每份问题数')
        for field in ('text', 'skill_id', 'skill_version_id', 'content_hash', 'prompt_hash'):
            altered = deepcopy(b)
            altered['inherited_requirements'][field] = 'tampered'
            self.assertFalse(brief.batch_target(altered, candidate()))
        cat = batch_catalog()
        ch = b['choices']; ch['batch_child'] = {'skill_id': 'other', 'skill_version_id': 'v1'}
        self.assertTrue(brief.make_brief('', ch, cat)['platform_gaps'])

    def test_inventory_projection_exposes_only_published_professional_text(self):
        cat = batch_catalog()
        cat['batch_children'][0]['professional_requirements'] = '不得估算'
        options = brief.options_from_catalog(cat)
        selected = options['batch_children'][0]
        self.assertEqual(selected['professional_requirements'], '不得估算')
        self.assertNotIn('execution_prompt', selected)
        self.assertNotIn('prompt_hash', selected)

    def test_edit_empty_summary_schema_and_single_still_requires_text(self):
        from app.schemas.general_authoring import SkillBriefEditRequest
        SkillBriefEditRequest.model_validate(dict(expected_revision=0, expected_brief_revision=1,
            raw_text='', choices=batch_brief()['choices']))
        from tests.unit.test_skill_brief import catalog, choices
        with self.assertRaisesRegex(ValueError, '请先写下'):
            brief.make_brief('', choices(), catalog())

    def test_add_display_columns_is_not_a_professional_change(self):
        for raw in ('增加未检查项计数', '新增每份问题数', '补充失败病历份数'):
            with self.subTest(raw=raw):
                b = self.make(raw)
                self.assertFalse(b['platform_gaps'])
                self.assertEqual(b['points'][1]['assessment'], 'supported')

    def test_exact_reported_ellipsis_separates_known_summary_from_unfinished_run_sentence(self):
        b = self.make('对选中的多份住院病历逐份运行…最后汇总每份问题数、各类问题出现份数、哪些需药师优先复核')
        self.assertFalse(b['platform_gaps'])
        self.assertTrue(any(p['assessment'] == 'supported' and '每份问题数' in p['text'] for p in b['points']))
        self.assertEqual(sum(p['assessment'] == 'unsupported' for p in b['points']), 2)
