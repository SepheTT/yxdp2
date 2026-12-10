"""Counterexamples: coverage is neither lifecycle success nor evidence quality."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from openpyxl import load_workbook

from app.services.check_result_completion import derive, batch_counts, explanation, table_projection, saved_trace, for_saved_run
from app.services.table_review_export_service import check_items_workbook_bytes, structured_workbook_bytes


def check_report(codes):
    items = [dict(object_id='o', check_id=str(n), object_name='合成对象', check_label=f'检查{n}',
        conclusion_code=code, conclusion='合成结论', reason='合成原因', recommendation='人工核对',
        gap_reasons=['依据不足'] if code == 'manual_required' else [], basis=[],
        basis_status=dict(object_original='verified', reference_original='not_found'), evidence_floor_verdict='需人工',
        clinical_review_status='pending_pharmacist_review') for n,code in enumerate(codes)]
    return dict(schema_version='check_items/v1', items=items, clinical_review_status='pending_pharmacist_review',
        completion=dict(expected_pairs=len(items), addressed_pairs=len(items), resolved_pairs=0,
            model_submitted_pairs=len(items), host_missing_pairs=0, stop_reason=None, status='not_completed', counts={}))


class CompletionTests(unittest.TestCase):
    def test_model_gap_detail_is_the_manual_reason_with_legacy_fallback(self):
        r = dict(encounter_ref='synthetic', facts=[], issues=[], ledger_status='not_applicable',
            analysis_completion='completed', gaps=[dict(code='record_evidence_missing', fact_ids=[],
                detail='治疗开始时间', detail_origin='model', citation_eligible=False)])
        before = deepcopy(r)
        completion = derive(r, status='success')
        self.assertEqual(completion['manual'][0]['reason'], '病历未记载：治疗开始时间（模型说明，不可引用）')
        self.assertEqual(r, before)
        r['gaps'] = [dict(code='record_evidence_missing', fact_ids=[])]
        self.assertEqual(derive(r)['manual'][0]['reason'], '病历缺少所需记载')

    def test_model_gap_detail_cannot_impersonate_a_host_coverage_annotation(self):
        for detail in ('问题 I1 已移除，需人工复核', '保留已核实事实支持的问题，需人工核对', '未形成治疗用药检查结论'):
            with self.subTest(detail=detail):
                r = dict(encounter_ref='synthetic', facts=[], issues=[], ledger_status='complete',
                    ledger=[dict(entry_id='synthetic', name='合成条目', verdict='no_concern', reason='已核对')],
                    material_coverage=dict(expected_complete=True, expected_count=1, delivered_count=1, pending_count=0),
                    gaps=[dict(code='coverage_incomplete', fact_ids=[], detail=detail,
                        detail_origin='model', citation_eligible=False)])
                result = derive(r, status='success')
                # Still the model's own words: a "still missing" for a person, never a host annotation.
                self.assertEqual((result['state'], result['pending']), ('complete', []))
                self.assertEqual(result['manual'][0]['label'], '还缺')
                self.assertEqual(result['manual'][0]['reason'], detail + '（需要补充材料后核对）')

    def test_all_manual_are_delivered_and_completed(self):
        c = derive(check_report(['manual_required'] * 3), status='success')
        self.assertEqual(c['label'], '已完成，需人工 3 项')
        self.assertFalse(c['pending'])
        self.assertFalse(c['can_claim_clear'])

    def test_missing_item_and_duplicate_pair_cannot_claim_complete(self):
        r = check_report(['no_concern'])
        r['completion']['expected_pairs'] = 2
        self.assertEqual(derive(r)['state'], 'incomplete')
        r['items'] *= 2
        self.assertEqual(derive(r)['state'], 'incomplete')
        r = check_report(['manual_required'])
        r['items'][0]['origin'] = 'host_missing'
        self.assertEqual(derive(r)['state'], 'incomplete')

    def test_question_without_denominator_completes_without_claiming_clear(self):
        r = dict(encounter_ref={'version_id':'synthetic'}, facts=[], issues=[], gaps=[], ledger_status='not_applicable',
            analysis_completion='completed', material_coverage=dict(expected_complete=True, expected_count=9, delivered_count=9))
        c = derive(r, status='success')
        self.assertEqual(c['label'], '已完成')
        self.assertEqual(c['scope_note'], '此技能无逐项清单，覆盖范围由技能自述')
        self.assertIsNone(c['expected'])
        self.assertFalse(c['can_claim_clear'])

    def test_question_normal_and_every_limited_stop_have_two_completion_states(self):
        from app.services.batch_check_service import project_item
        from tests.unit.test_batch_check_export import item
        r = dict(encounter_ref=dict(encounter_id='e',version_id='v'),facts=[],issues=[],gaps=[],
            ledger=[],ledger_status='not_applicable',analysis_completion='completed',
            material_coverage=dict(ledger_mode='not_applicable',question_scoped=True,pending_count=10))
        normal = project_item(item(),dict(run_id='c',status='success'),r)
        self.assertEqual(normal['status'],'success')
        self.assertFalse(normal['retry_available'])
        self.assertEqual(batch_counts([normal['result_completion']])['label'],
            '共 1 份 = 已完成 1（其中需人工 0） + 未完成 0 + 运行中 0')
        for stop in ('tool_call_repeated','findings_required','input_cap','cumulative_input_cap',
                     'max_steps','time_cap','model_attempt_cap','unknown_protective_stop'):
            trace = dict(agent_trace=dict(steps=[dict(tool='tool_loop_finalize',reason=stop)]))
            projected = project_item(item(),dict(run_id='c',status='success',trace_json=json.dumps(trace)),r)
            self.assertEqual(projected['status'],'not_completed',stop)
            self.assertEqual(projected['result_completion']['state'],'incomplete',stop)
            self.assertTrue(projected['retry_available'],stop)
            self.assertTrue(projected['result_completion']['stop_reasons'])
        for status in ('failed','cancelled','stopped'):
            self.assertEqual(derive(r,status=status)['state'],'incomplete')
        r['material_coverage']['stop_reason'] = 'findings_complete'
        self.assertEqual(derive(r,status='success')['state'],'complete')

    def test_question_mode_never_overrides_table_checker_or_rule_contracts(self):
        from app.services.check_result_completion import question_report
        report = check_report(['not_checked'])
        report.update(encounter_ref='e',ledger_status='not_applicable',material_coverage=dict(ledger_mode='not_applicable'))
        self.assertFalse(question_report(report))
        self.assertEqual(derive(report)['state'],'incomplete')
        for extra in [dict(schema_version='check_runner/v1'),dict(decision=dict(completed=True))]:
            self.assertFalse(question_report(dict(encounter_ref='e',ledger_status='not_applicable',**extra)))

    def test_rule_result_keeps_original_manual_status_and_retry_policy(self):
        from app.services.batch_check_service import project_item
        from tests.unit.test_batch_check_export import item
        r = dict(encounter_ref=dict(encounter_id='e',version_id='v'),
            decision=dict(completed=True,conclusion=dict(id='manual'),checks={}))
        child = dict(run_id='c',status='success',output='synthetic rule report',
            trace_json=json.dumps(dict(agent_trace=dict(steps=[dict(tool='tool_loop_finalize',reason='time_cap')]))))
        with patch('app.services.common_result_exit_service.verify_submission',return_value=True):
            projected = project_item(item(),child,r)
        self.assertEqual(projected['status'],'partial')
        self.assertFalse(projected['retry_available'])

    def test_historical_navigation_ledger_uses_frozen_plan_without_rewriting_report(self):
        from app.services.batch_check_service import project_item
        from tests.unit.test_batch_check_export import item
        r = dict(encounter_ref=dict(encounter_id='e',version_id='v'),facts=[],issues=[],ledger_status='partial',
            analysis_completion='partial',ledger=[dict(entry_id='nav',verdict='not_checked',reason='病历原文未交付，需补查')],
            gaps=[dict(code='coverage_incomplete',reasons=['items_not_checked','material_incomplete'])],
            material_coverage=dict(pending_count=10))
        before = deepcopy(r)
        plan = dict(ledger_mode='not_applicable',blocks=[dict(block='record.original_pages')])
        version = dict(skill_config_json=json.dumps(dict(material_plan=plan)))
        child = dict(run_id='c',status='success',skill_version_snapshot_json=json.dumps(version))
        projected = project_item(item(),child,r)
        self.assertEqual(projected['status'],'success')
        self.assertEqual(projected['ledger_status'],'not_applicable')
        self.assertIsNone(projected['not_checked_count'])
        self.assertEqual(projected['result_completion']['pending'],[])
        self.assertEqual(r,before)
        implicit = deepcopy(version)
        implicit['skill_config_json'] = json.dumps(dict(material_plan=dict(blocks=plan['blocks'])))
        self.assertEqual(derive(r,status='success',version=implicit)['state'],'complete')
        # A child run's snapshot freezes the plan under _material_plan_snapshot.
        frozen = dict(_material_plan_snapshot=dict(plan=deepcopy(plan), record_reading_contract='skill_loop_v1'))
        self.assertEqual(derive(r,status='success',version=frozen)['state'],'complete')
        plan.update(ledger_mode='medication_entries',blocks=[dict(block='record.medications')])
        version['skill_config_json'] = json.dumps(dict(material_plan=plan))
        self.assertEqual(derive(r,status='success',version=version)['state'],'incomplete')

    def test_incomplete_keeps_verified_issue_and_manual_issue(self):
        r = dict(encounter_ref={'version_id':'synthetic'}, facts=[], gaps=[], ledger_status='partial',
            ledger=[dict(entry_id='a', name='合成药物', verdict='issue:I1', dimensions={
                'dose':dict(verdict='not_checked', reason='尚未检查')})],
            material_coverage=dict(expected_complete=True), issues=[
                dict(problem='已核实问题', record_evidence_status='verified', basis_status='source_verified'),
                dict(problem='保留但需人工问题', evidence_floor_verdict='需人工', record_evidence_status='partial', basis_status='verified')])
        before = deepcopy(r)
        c = derive(r)
        self.assertEqual(c['state'], 'incomplete')
        self.assertEqual(c['issue_count'], 1)
        self.assertEqual(c['manual_count'], 1)
        self.assertIn('保留但需人工问题', explanation(c))
        self.assertEqual(r, before, 'never rewrite saved reports or seals')

    def test_stops_are_interruptions_and_unchanged_closeout_is_not_coverage_proof(self):
        for stop in ('tool_call_repeated', 'findings_required', 'time_cap'):
            r = check_report(['no_concern'])
            r['completion']['stop_reason'] = stop
            c = derive(r)
            self.assertEqual(c['state'], 'incomplete')
            self.assertNotIn('本次未能形成完整结果', explanation(c))
        r['completion']['stop_reason'] = None
        c = derive(r, trace=dict(agent_trace=dict(steps=[dict(step='findings_complete_submit',
            trigger='unchanged_findings', stop_reason='findings_complete')])))
        # Like an explicit finish, the closeout neither interrupts nor proves coverage:
        # the saved ledger decides.
        self.assertEqual(c['state'], 'complete')
        self.assertEqual(derive(dict(encounter_ref='e', facts=[], issues=[]), trace=dict(agent_trace=dict(
            steps=[dict(step='findings_complete_submit', trigger='unchanged_findings')])))['state'], 'coverage_unknown')

    def test_table_budget_stop_after_every_item_submitted_is_complete(self):
        def table(codes, stop):
            r = check_report(codes)
            r['table_ref'] = dict(sheet='合成表', row_indices=[2])
            r['completion'].update(status='complete', stop_reason=stop)
            return r
        for stop in ('cumulative_input_cap', 'time_cap'):
            c = derive(table(['no_concern', 'manual_required'], stop), status='success')
            self.assertEqual(c['label'], '已完成，需人工 1 项')
            self.assertFalse(c['pending'])
            self.assertTrue(c['stop_reasons'][0].endswith('（各项结论已全部提交）'))
        # Other stops, unfinished ledgers and records keep meaning "not finished".
        self.assertEqual(derive(table(['no_concern'], 'unknown_protective_stop'))['state'], 'incomplete')
        r = table(['no_concern', 'not_checked'], 'cumulative_input_cap')
        r['completion']['status'] = 'not_completed'
        self.assertEqual(derive(r)['state'], 'incomplete')
        r = check_report(['no_concern'])
        r['completion'].update(status='complete', stop_reason='cumulative_input_cap')
        self.assertEqual(derive(r)['state'], 'incomplete')

    def test_repeat_stop_uses_actual_table_ledger_in_saved_and_batch_views(self):
        from tests.unit.test_table_check_items import TableItems
        from app.services.runtime_limit_visibility import build_visibility
        trace = dict(agent_trace=dict(steps=[
            dict(tool='tool_call_repeat_stop', disposition='submit_only_finalize'),
            dict(tool='tool_loop_finalize', reason='tool_call_repeated')]))
        for full in (True, False):
            with self.subTest(full=full):
                f = TableItems(); f.setUp()
                rows = [f.row(), f.row('c1', basis=[])]
                if full:
                    rows.append(f.row('c2'))
                receipt = f.append(rows)
                self.assertEqual(receipt['remaining_pairs'], 0 if full else 1)
                report = f.finish('tool_call_repeated')['output_object']
                before = deepcopy(report)
                # Evidence resolution stays partial even with all pairs saved.
                self.assertEqual(report['completion']['status'], 'partial')
                expected = 'complete' if full else 'incomplete'
                completions = [derive(report, status='success', trace=trace),
                    for_saved_run(dict(status='success', output_object=report, trace=trace)),
                    build_visibility(report=report, status='success', trace=trace)['result_completion']]
                projected = table_projection(dict(status='success', items=[dict(status='success',
                    result=dict(check_items_report=report), child_run=dict(trace=trace))]))
                completions.append(projected['items'][0]['result_completion'])
                for completion in completions:
                    self.assertEqual(completion['state'], expected)
                    self.assertEqual(completion['manual_count'], 1)
                    self.assertEqual(completion['checked'], 2 if full else 1)
                    self.assertEqual(completion['coverage_known'], True)
                    self.assertFalse(completion['can_claim_clear'])
                    if full:
                        self.assertEqual(completion['label'], '已完成，需人工 1 项')
                        self.assertEqual(completion['pending'], [])
                self.assertEqual(report, before)

    def test_full_table_repeat_stop_never_overrides_other_incomplete_evidence(self):
        report = check_report(['manual_required', 'no_concern'])
        report['table_ref'] = dict(sheet='合成表', row_indices=[2])
        report['completion'].update(status='partial', stop_reason='tool_call_repeated')
        variants = []
        missing = deepcopy(report); missing['items'][0]['origin'] = 'host_missing'; variants.append(missing)
        duplicate = deepcopy(report); duplicate['items'][1] = deepcopy(duplicate['items'][0]); variants.append(duplicate)
        unknown = deepcopy(report); unknown['completion']['expected_pairs'] = 3; variants.append(unknown)
        unchecked = deepcopy(report); unchecked['items'][1]['completion_state'] = 'not_checked'; variants.append(unchecked)
        record = deepcopy(report); record.pop('table_ref'); variants.append(record)
        for value in variants:
            with self.subTest(value=value):
                self.assertEqual(derive(value, status='success')['state'], 'incomplete')
        self.assertEqual(derive(report, status='failed')['state'], 'incomplete')
        self.assertEqual(derive(report, status='success', trace=dict(stop_reason='unknown_protective_stop'))['state'], 'incomplete')

    def test_citation_downgrade_is_manual_not_unchecked_but_unnamed_history_stays_unfinished(self):
        removed = dict(code='coverage_incomplete', fact_ids=[], removed_issue=dict(problem='合成问题'),
            detail='问题 I1 已移除，需人工复核；原因：问题正文或引用写法不对')
        def record(generic):
            return dict(encounter_ref='e', facts=[], issues=[], gaps=[removed, generic])
        named = dict(code='coverage_incomplete', fact_ids=[], reasons=['degraded_to_manual'], detail='部分结论依据不足，已逐条降为需人工核对')
        c = derive(record(named))
        self.assertEqual(c['state'], 'coverage_unknown')
        self.assertEqual(c['manual_count'], 1)
        self.assertIn('问题 I1 已移除', explanation(c))
        self.assertEqual(derive(record(dict(named, reasons=['degraded_to_manual', 'interrupted'])))['state'], 'incomplete')
        legacy = dict(code='coverage_incomplete', fact_ids=[], detail='存在未交付原文、未完成检查或预算收尾，需人工复核')
        self.assertEqual(derive(record(legacy))['state'], 'incomplete')

    def test_manual_issue_label_is_a_short_title_and_scope_note_is_not_unchecked(self):
        issue = dict(problem='儿童单次剂量未按体重核对：患者体重（{fact:f6}），实际单次用量（{fact:f4}、{fact:f5}）偏高',
            record_evidence_status='partial', basis_status='verified', evidence_floor_verdict='需人工')
        c = derive(dict(encounter_ref='e', facts=[], issues=[issue], gaps=[]))
        self.assertEqual(c['manual'][0]['label'], '儿童单次剂量未按体重核对')
        self.assertEqual(c['pending'], [])
        self.assertEqual(c['scope_note'], '没有可核对的逐项结果，查了哪些还需确认。')
        self.assertIn(c['scope_note'], explanation(c))

    def test_normal_finish_is_not_listed_as_a_stop(self):
        r = check_report(['no_concern'])
        r['completion']['stop_reason'] = 'findings_complete'
        self.assertEqual(derive(r)['stop_reasons'], [])

    def test_legacy_agent_trace_column_is_used_without_rewriting_the_unified_trace(self):
        row = dict(trace_json='{"result_submission":{"seal":"synthetic"}}',
            agent_trace_json=json.dumps(dict(steps=[dict(tool='tool_loop_finalize', reason='tool_call_repeated')])))
        before = deepcopy(row)
        c = derive(check_report(['no_concern']), trace=saved_trace(row))
        self.assertEqual(c['state'], 'incomplete')
        self.assertIn('工具和参数连续重复', explanation(c))
        self.assertEqual(row, before)

    def test_table_batch_and_author_rows_share_the_same_scope_failure(self):
        from app.services.skill_result_view_service import _row
        report = check_report(['no_concern'])
        result = dict(check_items_report=report, verdict='合理')
        item = dict(item_index=0, item_key='k', status='success', execution_status='success',
            profile='user_table_review/v1', child_id=None, legacy_verdict='合理',
            result_json=json.dumps(dict(result=result)), frozen_input_json=json.dumps(dict(gaps=[dict(reason='group_key_missing')])))
        row = _row(item, None, [], label='合成组')
        projection = table_projection(dict(status='success', items=[dict(item_index=0,status='success',result=result,
            gaps=[dict(reason='group_key_missing')])]))
        self.assertEqual(row['result_completion'], projection['items'][0]['result_completion'])
        self.assertEqual(row['display'], '未完成')

    def test_missing_historical_check_report_is_unknown_but_file_generation_is_unchanged(self):
        c = for_saved_run(dict(status='success', options_json=json.dumps(dict(_table_object_binding=dict(item_key='k')))))
        self.assertEqual(c['state'], 'coverage_unknown')
        c = for_saved_run(dict(status='success', skill_version_snapshot_json=json.dumps(dict(
            output_schema_json=dict(result_contract=dict(kind='patient_record_report'))))))
        self.assertEqual(c['state'], 'coverage_unknown')
        self.assertIsNone(for_saved_run(dict(status='success', output_object=dict(files=['synthetic']))))

    def test_manual_kept_issue_gets_its_own_excel_area_with_sources(self):
        from tests.unit.test_batch_check_export import report, item
        from app.services.batch_check_service import project_item
        from app.services.batch_check_export_service import workbook_bytes
        row = project_item(item(), dict(run_id='c', status='success'), report())
        row['issues'][0].update(evidence_floor_verdict='需人工', evidence_floor_reasons=['部分出处不足'],
            original_sources=[dict(excerpt='合成已核实出处')])
        book = load_workbook(BytesIO(workbook_bytes(dict(items=[row], counts={}, status='success', unfinished=False))))
        self.assertIn('合成已核实出处', str(list(book['待人工问题'].values)))
        self.assertIn('部分出处不足', str(list(book['待人工问题'].values)))

    def test_batch_numbers_close_and_unknown_is_its_own_bucket(self):
        values = [derive(check_report(['no_concern'])), derive(check_report(['manual_required'])),
            derive(check_report(['not_checked'])), derive(), derive(status='running')]
        c = batch_counts(values)
        self.assertEqual((c['completed'],c['manual'],c['incomplete'],c['processing'],c['coverage_unknown']), (2,1,1,1,1))
        self.assertEqual(c['total'], c['completed']+c['coverage_unknown']+c['incomplete']+c['processing'])
        self.assertEqual(c['label'], '共 5 份 = 已完成 2（其中需人工 1） + 覆盖待核对 1 + 未完成 1 + 运行中 1')

    def test_checker_manual_is_not_technical_missing(self):
        r = dict(schema_version='check_runner/v1', units=[dict(status='decided')], checks=[],
            cells=[dict(code='manual_required', explanation='出处不足')], completion=dict(total=1, technical_incomplete=False))
        self.assertEqual(derive(r)['label'], '已完成，需人工 1 项')
        r['cells'][0]['gap'] = 'not_submitted'
        self.assertEqual(derive(r)['state'], 'incomplete')
        r['cells'] = []; r['completion']['total'] = 0; r['units'][0]['status'] = 'pending'
        self.assertEqual(derive(r)['state'], 'incomplete')

    def test_document_manual_rows_vs_unread_sections(self):
        r = dict(sections=[dict(section_index=1,status='complete',gaps=[])], rows=[dict(status='需人工', review_reasons=['出处不足'])])
        self.assertEqual(derive(r)['label'], '已完成，需人工 1 项')
        r['sections'].append(dict(section_index=2,status='partial',gaps=['unread_source']))
        self.assertEqual(derive(r)['state'], 'incomplete')
        self.assertIn('下一步：重新运行', explanation(derive(r)))

    def test_page_contract_and_excel_use_same_label_and_keep_issue(self):
        report = check_report(['issue', 'not_checked'])
        before = deepcopy(report)
        c = derive(report)
        book = load_workbook(BytesIO(check_items_workbook_bytes(report)))
        self.assertEqual(book['检查状态']['B2'].value, c['label'])
        self.assertIn(explanation(c), str(list(book['完成度'].values)))
        self.assertIn('合成结论', str(list(book['逐项明细'].values)))
        self.assertEqual(report, before)

    def test_shared_frontend_fixture_is_the_backend_contract(self):
        fixtures = json.loads((Path(__file__).parents[1]/'fixtures/check_result_completion.json').read_text())
        for case in fixtures:
            with self.subTest(case=case['name']):
                self.assertEqual(derive(case['report'], status=case['status']), case['completion'])


if __name__ == '__main__':
    unittest.main()


class LegacySummaryTextTests(unittest.TestCase):
    def test_summary_hides_fact_and_basis_markers(self):
        from app.services.skill_result_view_service import _legacy_summary
        child = dict(status='success', legacy_issues=json.dumps(['剂量偏低（{fact:f1}），见指南{basis:src1-ab}', '疗程过长{fact:f2}']))
        verdict, text = _legacy_summary(dict(profile='encounter_check/v1'), child)
        self.assertEqual(verdict, '发现问题')
        self.assertNotIn('{', text)
        self.assertEqual(text, '剂量偏低，见指南；疗程过长')


class PlainUnfinishedAndManualTests(unittest.TestCase):
    """Three structural classes, the same for every object a question-scoped record skill reads."""
    OBJECTS = (('用药', '药品名称: 雷贝拉唑钠肠溶片'), ('收费', '项目名称: 静脉输液 数量: 3'), ('检验', '血红蛋白 85 g/L'))

    def report(self, dimension, excerpt, **extra):
        return dict(encounter_ref=dict(encounter_id='e', version_id='v'), ledger=[], ledger_status='not_applicable',
                    facts=[dict(fact_id='f1', dimension=dimension, record_evidence_status='verified',
                                record_refs=[dict(excerpt=excerpt)])], issues=[], summary_notes=[],
                    material_coverage=dict(ledger_mode='not_applicable', question_scoped=True), **{'gaps': [], **extra})

    def page(self, completion):
        from app.services.skill_result_view_service import attention_messages
        return [m['text'] for m in attention_messages(dict(result_completion=completion, state='done'))]

    def test_no_usable_result_says_one_plain_thing_and_keeps_the_reasons_internally(self):
        from app.services.check_result_completion import NO_RESULT_TEXT, NO_VERIFIABLE_RESULT
        from app.services.runtime_limit_visibility import hit
        for dimension, excerpt in self.OBJECTS:
            degraded = self.report(dimension, excerpt, report_degradation=dict(reason='ProviderQuotaExhausted', detail='合成'))
            degraded['gaps'] = [dict(code='coverage_incomplete', fact_ids=[], detail='收尾未形成可用报告，未完成检查，需人工复核')]
            no_fact = {**self.report(dimension, excerpt), 'facts': [], 'gaps': [
                dict(code='coverage_incomplete', fact_ids=[], detail=NO_VERIFIABLE_RESULT)]}
            for name, report, status in (('degraded', degraded, 'success'), ('no_fact', no_fact, 'success'),
                                         ('provider_error', self.report(dimension, excerpt), 'failed')):
                with self.subTest(dimension=dimension, case=name):
                    # A provider error stops with no reason of its own (3fe15484); the others carry a confusing stop.
                    trace = {} if status == 'failed' else dict(steps=[dict(tool='tool_loop_finalize', reason='findings_required')])
                    c = derive(report, status=status, trace=trace)
                    self.assertEqual(c['state'], 'incomplete')
                    self.assertEqual(c['pending'], [dict(label='本次运行', reason=NO_RESULT_TEXT, next_step='重新运行')])
                    self.assertEqual((c['manual'], c['stop_reasons']), ([], []))
                    self.assertTrue(c['no_usable_result']['pending'])  # traceability: the original reasons stay
                    limited = {**c, 'runtime_limits': dict(message='合成限额', hits=[hit('time_cap', effect='incomplete')])}
                    self.assertEqual(self.page(limited), [NO_RESULT_TEXT])
        # A failure the host can explain (a system stop) keeps its explanation.
        self.assertNotIn(NO_RESULT_TEXT, str(derive({}, status='failed', trace=dict(steps=[dict(tool='tool_loop_finalize', reason='time_cap')]))))
        # A user stop keeps its own wording.
        self.assertNotIn(NO_RESULT_TEXT, str(derive(self.report('用药', 'x'), status='cancelled')))

    def test_some_citations_not_matching_is_one_manual_line_without_a_rerun(self):
        from app.services.check_result_completion import CITATION_MISMATCH_TEXT
        for dimension, excerpt in self.OBJECTS:
            with self.subTest(dimension):
                report = self.report(dimension, excerpt, gaps=[dict(code='coverage_incomplete', fact_ids=[],
                    detail=f'事实 {n} 的病历原文引用未通过核对，已移除，需人工复核') for n in ('f2', 'f3')])
                c = derive(report, status='success')
                self.assertEqual((c['state'], c['pending']), ('complete', []))
                self.assertEqual(c['manual'], [dict(label='出处核对', reason=CITATION_MISMATCH_TEXT, next_step='人工核对')])
                self.assertEqual(self.page(c), ['出处核对：' + CITATION_MISMATCH_TEXT])

    def test_model_still_missing_is_manual_in_plain_words_without_internal_codes(self):
        for dimension, excerpt in self.OBJECTS:
            with self.subTest(dimension):
                report = self.report(dimension, excerpt, gaps=[dict(code='coverage_incomplete', fact_ids=[],
                    detail_origin='model', detail='逐日明细（original_navigation_only、material_pending）')])
                c = derive(report, status='success')
                self.assertEqual((c['state'], c['pending']), ('complete', []))
                self.assertEqual(self.page(c), ['还缺：逐日明细（需要补充材料后核对）'])
                report['gaps'][0]['detail'] = '疑点原文material_pending'
                self.assertEqual(self.page(derive(report, status='success')), ['还缺：疑点原文（需要补充材料后核对）'])
                self.assertNotIn('模型自述', str(c))

    def test_list_and_detail_badges_follow_the_live_reading_of_an_old_run(self):
        from app.services.saved_run_status import project_verified_report
        model_gap = self.report('收费', 'x', gaps=[dict(code='coverage_incomplete', fact_ids=[], detail_origin='model', detail='逐日明细')])
        degraded = self.report('收费', 'x', report_degradation=dict(reason='report_format_invalid', detail='合成'))
        stale = dict(state='incomplete', manual_count=0)  # saved at run end by the old reading
        for report, key in ((model_gap, 'manual'), (degraded, 'unfinished'), (self.report('收费', 'x'), 'completed')):
            with self.subTest(key):
                facts = project_verified_report('success', 'other', report, trace={}, author_completion=dict(stale))
                from app.services.run_result_status_projection import get_run_result_status_key
                self.assertEqual(get_run_result_status_key('success', facts), key)

    def test_reader_words_drop_internal_markers_and_failed_empty_runs_say_one_thing(self):
        from app.services.check_result_completion import NO_RESULT_TEXT
        from app.services.skill_result_view_service import attention_text
        self.assertEqual(attention_text('指定页原文未随首条交付，准备时有缺口（original_navigation_only、material_pending），'
                                        '已计入未完成，需按需补读或人工复核'), '指定页原文没能一并提供，请对照原文核对')
        self.assertNotIn('{fact', attention_text('问题 I1 已移除，需人工复核；原问题：请核对 {fact:f1}'))
        # Outside record question reports a failure keeps its own wording (and the limit notice its trace).
        self.assertNotIn(NO_RESULT_TEXT, str(derive({}, status='failed')))
        from app.services.runtime_limit_visibility import build_visibility
        trace = dict(steps=[dict(tool='tool_loop_finalize', reason='time_cap')])
        visibility = build_visibility(report={'schema_version': 'decision_record/v1'}, status='failed', trace=trace)
        self.assertNotIn(NO_RESULT_TEXT, str(visibility))
        self.assertTrue(visibility['message'])
        # A record question that failed with nothing to say still gets the one sentence; list rows carry only a flag.
        from app.services.check_result_completion import list_summary
        failed = derive(self.report('用药', 'x'), status='failed')
        self.assertEqual(self.page(failed), [NO_RESULT_TEXT])
        self.assertIs(list_summary(failed)['no_usable_result'], True)
