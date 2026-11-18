"""Writing presentation over frozen synthetic receipts, with no model calls."""
from tests.support import test_env  # noqa: F401

from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from app.services import author_result_service as author
from app.services.author_result_edits import result_hash
from app.services.check_result_completion import derive, record_writing_parts
from app.services.material_blocks import record_writing as writing
from app.services.patient_record_sourceqa_enhanced import writing_segments
from app.services.skill_result_view_service import (
    NO_KNOWLEDGE_DOCS, author_view, project_batch_row, run_without_knowledge_scope, with_run_warnings,
)
from tests.unit.test_record_writing import record_resolver
from tests.unit.test_record_writing_deterministic import body, generated, host, result


def saved_report():
    """Freeze the old partition/audit so reading never repairs stored receipts."""
    e = host('用药日期2025-07-25，持续15天。')
    generated(e, body(e, '**患者基本情况**\n* **疗效监测**：\n用药日期2025-07-26，持续16天。[S1]'))
    for segment in e.segments:
        if segment.get('kind') == 'heading':
            segment['kind'] = 'claim'
    with record_resolver(e):
        e.audit_prose()
    return e.version, result(e)['output_object']


class WritingPresentationTests(unittest.TestCase):
    def test_batch_summary_uses_written_body_counts_even_when_sentences_need_review(self):
        version, report = saved_report()
        projected = author.project_record_writing(version, report)
        view = author_view(projected)
        row = project_batch_row(dict(state='done', display='完成', execution_status='success',
            view=view, result_completion=view['result_completion']))
        self.assertEqual(row['bucket'], 'clear')
        self.assertEqual(row['display'], '已完成')
        self.assertEqual(row['summary'], '共 3 节、63 字')
        self.assertEqual(view['writing_metrics'], dict(section_count=3, character_count=63,
            source_count=1, pending_sentence_count=3))

    def test_missing_sections_have_one_placeholder_and_one_summary_at_the_top(self):
        version, report = saved_report()
        report['record_writing'].update(prose='', prose_hash='', segments=[], sections=[],
            completed=False, status='partial', stop_reason='writing_full_source_too_large')
        view = author_view(author.project_record_writing(version, report))
        self.assertEqual([s['text'] for s in view['sections']], ['本节未生成'] * 3)
        self.assertEqual([i['text'] for i in view['attention'] if i['group'] == 'coverage'],
            ['有 3 节正文尚未写完。'])
        self.assertEqual(view['writing_metrics']['character_count'], 0)

    def test_neutral_headings_partition_losslessly_across_three_objects(self):
        labels = ['**患者基本情况**', '**1. 抗感染治疗监护**', '* **疗效监测**：',
            '**用药记录**', '1. **收费明细**', '### 检验项目', '备注：',
            '**主要诊断**', '**出院带药**', '**用药交代**']
        text = '\n'.join(labels) + '\n甲项日期2025-07-26。[S1]\n'
        rows = writing_segments(text)
        self.assertEqual([s['kind'] for s in rows], ['heading'] * len(labels) + ['claim', 'structure'])
        self.assertEqual(''.join(s['text'] for s in rows), text)
        self.assertTrue(all(s['text'] == text[s['start']:s['end']] for s in rows))

    def test_emphasis_never_exempts_assertions_or_cited_lists(self):
        for text in ('**用药错误**', '### 患者已治愈', '* **疗效监测**：体温下降[S1]',
                '**用药记录2025-07-26**', '**收费未结算**', '### 检验值5mg',
                '**没有收费记录**', '**检验结果正常**', '**收费记录**[S1]', '**已执行情况**',
                '**严重肾衰竭**', '**费用超标**'):
            with self.subTest(text=text):
                rows = writing_segments(text + '\n甲项已执行。[S1]')
                self.assertEqual(rows[0]['kind'], 'claim')

    def test_parenthetical_name_lists_and_adjective_labels_introduce_body(self):
        # Same four missed structures as the saved run; names are synthetic.
        labels = ('**1. 项目管理监测（第一项、第二项）**',
            '**3. 收费项目监测（基础项目、补充项目、其他项目）**',
            '**4. 实验室项目质量管理监测（常规项目、扩展项目、专项项目、补充项目）**',
            '* **不良反应监测**：', '**不良贷款管理**', '**不良事件记录**', '**不良品监测**',
            '**系统响应监测**', '**材料效应记录**')
        for label in labels:
            with self.subTest(label=label):
                text = label + '\n甲项已执行。[S1]'
                rows = writing_segments(text)
                self.assertEqual(rows[0]['kind'], 'heading')
                self.assertEqual(''.join(row['text'] for row in rows), text)
                self.assertTrue(all(row['text'] == text[row['start']:row['end']] for row in rows))

    def test_parenthetical_facts_and_negative_conclusions_stay_claims(self):
        for label in ('**项目监测（2025-07-26）**', '**项目监测（第一项、5mg）**',
                '**项目监测（第一项、mg）**', '**项目监测（第一项、毫克）**',
                '**项目监测（第一项、已完成）**', '**项目监测（第一项、费用超标）**',
                '**项目监测（第一项、第二项）**[S1]', '**项目、其他项目**',
                '**质量不良**', '**不良**', '**不良品已销毁**', '**不良反应**',
                '**不良反应已发生**', '**费用不合理**', '**用药错误**',
                '**应执行检查**', '**记录应补充**', '**反应应记录**'):
            with self.subTest(label=label):
                self.assertEqual(writing_segments(label + '\n甲项已执行。[S1]')[0]['kind'], 'claim')

    def test_dangling_short_label_does_not_infer_body_or_cross_author_section(self):
        rows = writing_segments('## 第一节\n**用药记录**\n## 第二节\n甲项已执行。[S1]', ['第一节', '第二节'])
        self.assertEqual(rows[1]['kind'], 'claim')

    def test_numbered_and_colon_dated_labels_and_plain_activity_heading(self):
        labels = ('**一、 项目筹备（2026-04-22至2026-04-29）：施工准备、材料验收**',
            '**二、 项目准备（2026-04-30至2026-05-07）**', '施工当日（2026-05-08）：', '不良反应观察')
        prose = '\n'.join(labels) + '\n事项已完成。[S1]'
        self.assertEqual([s['kind'] for s in writing_segments(prose)], ['heading'] * len(labels) + ['claim'])
        for statement in ('二、 项目已完成（2026-05-08）', '检验结果（2026-13-08）：',
                '化验结果（2026-05-08）[C362]', '药品用量增加观察',
                '**一、 项目筹备（2026-04-22至2026-04-29）：进度已确认、材料验收**'):
            self.assertEqual(writing_segments(statement + '\n事项已完成。[S1]')[0]['kind'], 'claim')

    def test_unknown_model_id_is_replaced_by_local_reason_and_valid_original_stays(self):
        e = host()
        generated(e, body(e, '甲项已执行。[S1][S1][C362]'))
        with record_resolver(e):
            e.audit_prose()
        projected = author.project_record_writing(e.version, result(e)['output_object'])
        self.assertEqual(projected['sections']['context'],
            '甲项已执行。【出处：R1】（待核：这句的出处标记无法识别）')
        self.assertIn('[C362]', projected['record_writing']['prose'])

    def test_only_confirmed_writing_without_a_knowledge_scope_omits_the_warning(self):
        version, report = saved_report()
        view = author_view(author.project_record_writing(version, report))
        scope = dict(options_json=json.dumps(dict(kb_scope=dict(doc_ids=[], collection_ids=[]))),
            skill_version_snapshot_json=json.dumps(dict(_unavailable_references=[])))
        self.assertTrue(run_without_knowledge_scope(scope))
        self.assertFalse(run_without_knowledge_scope({}))
        self.assertFalse(run_without_knowledge_scope(dict(scope, skill_version_snapshot_json=
            json.dumps(dict(_unavailable_references=[dict(doc_id='removed')])))))
        clean = with_run_warnings(view, [NO_KNOWLEDGE_DOCS], admin=True, empty_knowledge_scope=True)
        self.assertNotIn(NO_KNOWLEDGE_DOCS, clean['warning_originals'])
        self.assertIn(NO_KNOWLEDGE_DOCS, clean['attention_technical'])
        self.assertIn(NO_KNOWLEDGE_DOCS, with_run_warnings(view, [NO_KNOWLEDGE_DOCS])['warning_originals'])
        view.pop('writing_metrics')
        self.assertIn(NO_KNOWLEDGE_DOCS, with_run_warnings(view, [NO_KNOWLEDGE_DOCS],
            empty_knowledge_scope=True)['warning_originals'])

    def test_old_heading_with_nonmissing_diagnostic_or_bad_receipt_stays_claim(self):
        version, report = saved_report()
        target = next(s for s in report['record_writing']['segments'] if s['text'].startswith('**患者'))
        for fault in ('literal_unmatched', 'source_invalid', 'absence_unverified', 'missing_audit'):
            with self.subTest(fault=fault):
                bad = deepcopy(report)
                segment = next(s for s in bad['record_writing']['segments'] if s['segment_id'] == target['segment_id'])
                if fault == 'missing_audit':
                    segment.pop('deterministic_audit')
                else:
                    segment['diagnostics'][0]['code'] = fault
                self.assertIn(target['segment_id'], [s['segment_id']
                    for s in record_writing_parts(bad, version)[2][0]['claims']])

    def test_saved_headings_are_not_claims_and_original_audits_stay_exact(self):
        version, report = saved_report()
        before = deepcopy(report)
        decisions = [writing.writing_source_audit_decision(report['record_writing'], s)
            for s in report['record_writing']['segments'] if s['kind'] == 'claim']
        completion = derive(report, version=version)
        self.assertEqual(completion['manual_count'], 3)
        self.assertEqual(completion['record_writing']['heading_count'], 9)
        self.assertEqual(completion['record_writing']['segments']['unreviewed'], 3)
        self.assertEqual([len(p['claims']) for p in record_writing_parts(report, version)[2]], [1, 1, 1])
        projected = author.project_record_writing(version, report)
        for text in projected['sections'].values():
            self.assertIn('**患者基本情况**\n* **疗效监测**：', text)
            self.assertEqual(text.count('（待核：'), 1)
            self.assertIn('（待核：所引原文中没有找到 2025-07-26、16天）', text)
            self.assertNotIn('本句尚未核实', text)
            self.assertNotIn(writing.SEMANTIC_REVIEW_NOTICE, text)
        self.assertEqual(writing.render_author(projected).count(writing.SEMANTIC_REVIEW_NOTICE), 1)
        self.assertEqual(report, before)
        self.assertEqual(decisions, [writing.writing_source_audit_decision(report['record_writing'], s)
            for s in report['record_writing']['segments'] if s['kind'] == 'claim'])

    def test_new_partition_skips_headings_but_still_audits_all_facts(self):
        e = host('甲项已执行。')
        generated(e, body(e, '**用药记录**\n甲项已执行。[S1]'))
        with record_resolver(e):
            e.audit_prose()
        self.assertEqual(len([s for s in e.segments if s['kind'] == 'heading']), 3)
        self.assertTrue(all('deterministic_audit' not in s for s in e.segments if s['kind'] == 'heading'))
        report = result(e)['output_object']
        completion = derive(report, version=e.version)
        self.assertEqual(completion['state'], 'complete')
        self.assertEqual(completion['manual_count'], 0)
        self.assertEqual(completion['record_writing']['segments']['source_checked'], 3)
        self.assertIn('**用药记录**', author.project_record_writing(e.version, report)['sections']['context'])

    def test_no_source_uses_one_plain_reason(self):
        e = host('甲项已执行。')
        generated(e, body(e, '甲项已执行。'))
        with record_resolver(e):
            e.audit_prose()
        projected = author.project_record_writing(e.version, result(e)['output_object'])
        self.assertEqual(projected['sections']['context'], '甲项已执行。（待核：这句没有标出处）')

    def test_saved_author_view_refreshes_unedited_sections_without_edit_rebinding(self):
        version, report = saved_report()
        saved = author.project_record_writing(version, report)
        saved['sections'] = {key: '旧标题（本句尚未核实）（本句没有自己的出处，尚未核实）'
            for key in saved['sections']}
        original = deepcopy(saved)
        viewed = author_view(saved)
        self.assertIn('**患者基本情况**', viewed['sections'][0]['text'])
        self.assertNotIn('本句尚未核实', viewed['sections'][0]['text'])
        self.assertEqual(saved, original)

    def test_human_section_and_old_refs_survive_new_unedited_projection(self):
        version, report = saved_report()
        saved = author.project_record_writing(version, report)
        saved['sections']['context'] = '保存时的正文【出处：R1】'
        saved['refs']['R1'] = dict(source_ref='old-human-bound-ref', excerpt='原编辑所见出处')
        saved['sources']['context'] = ['R1']
        edit = dict(revision=1, result_hash=result_hash(saved), path='sections.context',
            after_json=json.dumps('人工确认正文【出处：R1】'), before_json=json.dumps(saved['sections']['context']),
            user_id='synthetic-editor', created_at='2026-11-18T00:00:00Z')
        original = deepcopy(saved)
        view = author_view(saved, [edit])
        self.assertEqual(view['sections'][0]['text'], '人工确认正文【出处：R1】')
        self.assertEqual(view['refs']['R1'], saved['refs']['R1'])
        self.assertEqual(view['sections'][0]['sources'], ['R1'])
        self.assertIsNotNone(view['sections'][0]['edit'])
        self.assertEqual(view['stale_edits'], [])
        self.assertEqual(view['revision'], 1)
        self.assertIn('**患者基本情况**', view['sections'][1]['text'])
        self.assertNotEqual(view['sections'][1]['sources'], ['R1'])
        self.assertEqual(saved, original)

    def test_cross_record_claim_stays_hidden_and_audit_reason_stays_frozen(self):
        e = host()
        generated(e, body(e, '**患者基本情况**\n这句不能成为有效正文。[S1]'))
        with patch('app.services.patient_record_result_contract._record_ref', return_value=(None, 'frozen_identity_mismatch')):
            e.audit_prose()
        report = result(e)['output_object']
        before = deepcopy(report)
        projected = author.project_record_writing(e.version, report)
        self.assertNotIn('这句不能成为有效正文', projected['sections']['context'])
        self.assertIn('来源不属于本次病历', projected['sections']['context'])
        self.assertEqual(projected['result_completion']['record_writing']['segments']['blocked'], 3)
        self.assertEqual(report, before)


if __name__ == '__main__':
    unittest.main()
