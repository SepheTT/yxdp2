"""D21 result replay with synthetic material and no real service calls, including D23 reader notices."""
from copy import deepcopy
from io import BytesIO
import json
import unittest
from unittest.mock import patch

from openpyxl import load_workbook

from app.services import skill_result_view_service as views
from app.services.tool_runtime import reference_data_tools as reference


TIME = '检查时间已用完，部分内容没查完，请人工核对。'
GAP = '存在未交付原文、未完成检查或预算收尾，需人工复核'
SCOPE = ('本次按问题读取；其余预先整理的条目未全读，尚未确认是否属于本次要求。'
         '完成判断另以明确缺口、执行中断及实际提交为准。')
SHAPE = dict(kind='row', conclusion=dict(label='判断结论', options=['有问题', '正常']),
             fields=[dict(key='main', label='存在问题', type='text')], sections=[])


def completion():
    stop = '本次检查时间已用完'
    pending = [dict(label=label, reason=reason, next_step='人工核对') for label, reason in
               [('本次检查', stop), ('检查范围', GAP), ('费用明细', '没找到所需资料'),
                ('检查报告', '没找到所需资料')]]
    return dict(state='incomplete', label='未完成', scope_note=SCOPE, checked=3, issue_count=1,
                manual_count=0, pending=pending, manual=[], stop_reasons=[stop],
                runtime_limits=dict(message=stop, hits=[dict(code='time_cap', effect='incomplete')]))


def author():
    return dict(shape=SHAPE, conclusion='待人工判断', values={'main': '合成结论'}, refs={})


class ResultPresentationTests(unittest.TestCase):
    def test_reader_attention_explains_same_stop_once_and_keeps_two_unchecked_objects(self):
        c = completion()
        before = deepcopy(c)
        view = views.completion_view(views.author_view(author()), {}, completion=c)
        view = views.with_run_warnings(view, ['tool_loop_time_cap_reached'], admin=True)
        attention = [msg['text'] for msg in view['attention']]
        self.assertEqual(attention.count(TIME), 1)
        self.assertIn('费用明细：没找到所需资料', attention)
        self.assertIn('检查报告：没找到所需资料', attention)
        self.assertEqual(sum('时间' in text for text in attention), 1)
        for word in ('交付', '预算', '收尾', '执行中断', '实际提交'):
            self.assertNotIn(word, ''.join(attention))
        self.assertEqual(c, before)
        self.assertEqual(view['attention_technical'], ['tool_loop_time_cap_reached'])
        self.assertEqual(view['result_completion']['issue_count'], 1)
        self.assertEqual(view['result_completion']['state'], 'incomplete')

    def test_unconfirmed_gap_does_not_claim_time_out(self):
        c = dict(completion(), pending=[dict(label='检查范围', reason=GAP, next_step='人工核对')],
                 stop_reasons=[], runtime_limits={})
        result = views.completion_view(views.author_view(author()), {}, completion=c)
        text = ''.join(item['text'] for item in result['attention'])
        self.assertIn('部分内容没查完', text)
        self.assertNotIn('时间', text)
        self.assertNotIn('预算', text)

    def test_cumulative_capacity_is_one_notice_and_does_not_imply_timeout(self):
        stop = '本次检查已达到使用限额'
        c = dict(completion(), stop_reasons=[stop], runtime_limits=dict(
            hits=[dict(code='cumulative_input_cap', effect='incomplete', phase='read')],
            message='资料读取超过本次累计输入限额；尚有 2 条材料未交付'),
            pending=[dict(label='本次检查', reason=stop, next_step='人工核对'),
                     dict(label='检查范围', reason=GAP, next_step='人工核对')])
        text = [item['text'] for item in views.with_run_warnings(
            {'result_completion': c}, ['tool_loop_cumulative_input_cap_reached'])['attention']]
        self.assertEqual(sum('部分内容没查完' in line for line in text), 1)
        self.assertNotIn('限额', ''.join(text))
        self.assertNotIn('时间', ''.join(text))

    def test_question_scoped_coverage_and_banner_show_one_reading_notice(self):
        c = dict(completion(), state='coverage_unknown', pending=[], stop_reasons=[], runtime_limits=dict(
            hits=[], message='本次按问题读取，覆盖范围待核对；已列出5条材料、实际交付2条，'
            '其余条目未全读，尚未确认是否属于本次要求；请按当前问题核对范围，必要时补读。'))
        value = views.result_reader_view(dict(result_completion=c), role='member')['result_completion']
        messages = value['reader_attention']
        self.assertEqual(len(messages), 1)
        self.assertIn('runtime_limits', messages[0]['sources'])
        self.assertIn('已提供2条', messages[0]['text'])
        self.assertNotIn('交付', messages[0]['text'])

    def test_question_reading_without_limit_keeps_detail_and_both_batch_exports_in_sync(self):
        from app.services import skill_run_router_service as router

        from app.services.runtime_limit_visibility import build_visibility
        c = dict(completion(), state='coverage_unknown', pending=[], stop_reasons=[], runtime_limits={})
        banner = '本次按问题读取，覆盖范围待核对；已列出5条材料、实际交付2条，' \
            '其余条目未全读，尚未确认是否属于本次要求；请按当前问题核对范围，必要时补读。'
        report = dict(encounter_ref=dict(encounter_id='synthetic', version_id='v'),
                      material_coverage=dict(expected_count=5, delivered_count=2, pending_count=3))
        version = dict(_material_plan_snapshot=dict(plan=dict(ledger_mode='not_applicable')))
        for unavailable in ([], [dict(display_name='合成参考资料', reason='找不到原文')]):
            with self.subTest(reference_unavailable=bool(unavailable)):
                version['_unavailable_references'] = unavailable
                visibility = build_visibility(report=report, status='success', completion=c, version=version)
                self.assertEqual(visibility['hits'], [])
                self.assertTrue(visibility['message'].endswith(banner))
                if unavailable:
                    self.assertTrue(visibility['message'].startswith('资料“合成参考资料”不可用'))
                run = dict(run_id='synthetic', parent_run_id='parent', skill_version_id='v', version_label='1',
                           created_at='2026-11-23T01:00:00Z', status='success', output_object_json=json.dumps(report),
                           skill_version_snapshot_json=json.dumps(version), author_result_json=json.dumps(author()))
                before = dict(item_index=0, child_run_id=run['run_id'], label='合成对象', display='正常', state='done',
                              view=views.completion_view(views.author_view(author()), {}, completion=c), result_completion=c)
                with patch.object(views, '_row_without_limits', side_effect=lambda *args, **kwargs: deepcopy(before)):
                    row = views.project_batch_row(views._row({}, run, [], label=before['label']))
                    snapshot = views.project_batch_row(views._row({}, run, [], label=before['label'], reader=False), reader=False)
                self.assertEqual((row['bucket'], row['state'], row['result_completion']['state']),
                                 (snapshot['bucket'], 'done', 'coverage_unknown'))
                self.assertEqual(snapshot['result_completion'], c)
                row['view'] = views.with_run_warnings(row['view'], [])
                row = views.result_reader_view(row, role='member')
                detail = views.result_reader_view(dict(result_completion=dict(c, runtime_limits=visibility)), role='member')
                expected = detail['result_completion']['reader_attention'][0]['text']
                self.assertIn('已列出5条材料、已提供2条', expected)
                self.assertIn(expected, [entry['text'] for entry in row['view']['attention']])
                with patch.object(views, 'batch_rows', return_value=([row], SHAPE)):
                    runs = router._batch_children_as_shown(None, [run], user_id='reader', role='member')
                for data in (views.author_rows_xlsx(SHAPE, [row]), views.author_runs_workbook(runs, {}, role='member')):
                    titles, cells = list(load_workbook(BytesIO(data)).active.values)
                    self.assertEqual(dict(zip(titles, cells))['检查完成情况'].count(expected), 1)

    def test_unshaped_material_shortfall_is_one_fact_and_retains_named_followup(self):
        from app.services.runtime_limit_visibility import message
        report = dict(material_coverage=dict(expected_count=5, delivered_count=2, pending_count=3))
        c = dict(completion(), scope_note=None, stop_reasons=[], pending=[
            dict(label='所需材料', reason='尚有 3 条原文未交付', next_step='人工核对'),
            dict(label='材料交付范围', reason='已列出 5 条材料，实际交付 2 条，尚有 3 条未交付', next_step='人工核对'),
            dict(label='费用明细', reason='所需原文未交付', next_step='补读原表'),
            dict(label='检查报告', reason='尚未核对报告范围', next_step='人工核对')])
        c['runtime_limits'] = dict(hits=[], message=message([], report=report, completion=c))
        self.assertIn('尚有3条未交付', c['runtime_limits']['message'])
        before = deepcopy(c)
        value = views.result_reader_view(dict(result_completion=c), role='member')['result_completion']
        messages = value['reader_attention']
        aggregates = [item['text'] for item in messages if 'runtime_limits' in item['sources']]
        self.assertEqual(len(aggregates), 1)
        self.assertIn('已提供2条', aggregates[0])
        self.assertEqual(sum('条未提供' in item['text'] or '条原文未提供' in item['text']
                             for item in messages), 1)
        self.assertIn('费用明细：所需原文未提供；下一步：补读原表', [m['text'] for m in messages])
        self.assertIn('检查报告：尚未核对报告范围；下一步：人工核对', [m['text'] for m in messages])
        self.assertEqual(c, before)

    def test_writing_time_stop_explains_reading_and_sections_only(self):
        from app.services.runtime_limits import stop_label
        stop = stop_label('time_cap')
        c = dict(completion(), label='已保留部分正文', scope_note=None, stop_reasons=[stop],
                 record_writing=dict(reading=dict(completed=False), sections=dict(expected=3, completed=1),
                                     segments=dict(unreviewed=1), partial_delivery=True),
                 runtime_limits=dict(hits=[dict(code='time_cap', phase='run', effect='incomplete')],
                                     message='执行时间达到本次上限'))
        before = deepcopy(c)
        view = views.with_run_warnings(dict(result_completion=c, state='partial'), ['tool_loop_time_cap_reached'])
        messages = view['attention']
        text = ' '.join(item['text'] for item in messages)
        for expected in ('病历原文尚未读完', '有 2 节正文尚未写完', '有些句子的出处尚未核对完', '停止原因：' + stop):
            self.assertIn(expected, text)
        self.assertNotIn('没查完', text)
        self.assertEqual(text.count(stop), 1)
        self.assertTrue(any('runtime_limits' in item['sources'] for item in messages))
        self.assertEqual((view['state'], view['result_completion']), ('partial', before))

    def test_filtered_native_workbooks_keep_the_page_bucket_and_original_columns(self):
        from app.services import result_item_review_service as exports
        from app.services.batch_check_service import project_item
        from backend.tests.unit.test_batch_check_export import item, report

        record = project_item(item(), {'run_id': 'synthetic', 'status': 'success'}, report())
        table_item = dict(item_index=0, row_indices=[1], execution_status='success')
        cases = [
            ('_batch_check', 'batch_check_service', '逐份汇总',
             dict(items=[record, dict(record, item_index=1)], counts={}, status='success', unfinished=False),
             '摘要说明（不计问题）'),
            ('_table_review', 'table_review_service', '逐对象汇总',
             dict(kind='user_table_review/v1', items=[table_item, dict(table_item, item_index=1)]), '未完成原因'),
            ('_table_review', 'table_review_service', '检查结果',
             dict(kind='user_table_review/v1', check_runner_summary={}, check_runner_checks=[dict(check_id='c', label='合成检查')],
                  items=[table_item, dict(table_item, item_index=1)]), '未完成原因'),
        ]
        row = dict(item_index=0, bucket='problem', display='结果已生成，覆盖范围待核对')
        for marker, module, sheet, projection, original_column in cases:
            with self.subTest(sheet=sheet), patch.object(exports, '_read_run'), patch.object(
                exports, 'fetch_one', return_value=dict(inputs_json=json.dumps({marker: {}}))), patch(
                    f'app.services.{module}.summary', return_value=deepcopy(projection)):
                data = exports.result_workbook(None, 'run', user_id='reader', role='member', rows=[row])
                book = load_workbook(BytesIO(data))
                headers, cells = list(book[sheet].values)
                self.assertEqual(headers[-2:], (original_column, '结果分类'))
                self.assertEqual(cells[-1], '有问题')
                self.assertFalse({'技术明细', '技术详情'} & set(book.sheetnames))

    def test_member_xlsx_reuses_final_row_attention_and_bucket(self):
        c = completion()
        raw = views.completion_view(views.author_view(author()), {}, completion=c)
        raw = views.with_run_warnings(raw, [], admin=True)
        raw['conclusion']['display'] = '待人工判断'
        row = dict(label='合成对象', display='待人工判断', view=raw, result_completion=c, bucket='problem')
        row = views.result_reader_view(row, role='member')
        sheet = load_workbook(BytesIO(views.author_rows_xlsx(SHAPE, [row]))).active
        titles, cells = list(sheet.values)
        data = dict(zip(titles, cells))
        self.assertEqual(data['判断结论'], '待人工判断')
        self.assertEqual(data['结果分类'], '有问题')
        self.assertEqual(data['检查完成情况'].count(TIME), 1)
        self.assertEqual((data['说明'] or '').count(TIME), 0)
        for msg in row['view']['attention']:
            self.assertIn(msg['text'], data['检查完成情况'] + (data['说明'] or ''))

    def test_batch_report_snapshot_matches_d21_workbook_cells(self):
        from app.services.batch_report_service import cells_hash
        c = completion()
        view = views.with_run_warnings(
            views.completion_view(views.author_view(author()), {}, completion=c),
            ['tool_loop_time_cap_reached'], admin=True, reader=False)
        row = dict(label='合成对象', display='待人工判断', view=view, result_completion=c, bucket='not_finished')
        self.assertEqual(cells_hash(views.author_rows_xlsx(SHAPE, [row], reader=False)),
                         '6eda3b27547b3415fa5d0778326f8864a0adfcea38a5951d1377c03546f6aaf1')

    def test_skill_workbook_keeps_saved_run_warning_in_reader_cells(self):
        raw = reference.unavailable_notice(reference.DRUG_LABEL_TOOL, ['label_package_not_installed'])
        run = dict(run_id='synthetic', skill_version_id='v', version_label='1', parent_run_id=None,
                   created_at='2026-11-23T01:00:00Z', status='success', output_object_json='{}',
                   author_result_json=json.dumps(author()), warnings_json=json.dumps([raw]),
                   result_completion=completion())
        book = load_workbook(BytesIO(views.author_runs_workbook([run], {}, role='member')))
        titles, cells = list(book.active.values)
        data = dict(zip(titles, cells))
        self.assertIn('本次无法查阅药品说明书', data['说明'])
        self.assertNotIn('不要再调用', data['说明'])
        self.assertEqual(data['检查完成情况'].count(TIME), 1)

    def test_reader_removes_nested_runtime_config_and_fingerprints_for_member_only(self):
        diagnostic = dict(runtime_config={'route': 'synthetic-route'}, api_base_fingerprint='synthetic-fingerprint')
        source = dict(source_ref='R1', quote='合成原文')
        detail = dict(analysis_result=dict(diagnostic, output_object=dict(diagnostic, output='合成结论', refs=[source])),
                      output_object=dict(diagnostic, refs=[source]),
                      skill_version_snapshot=dict(nested=[diagnostic]))
        before = deepcopy(detail)
        member = views.result_reader_view(detail, role='member')
        self.assertNotIn('runtime_config', json.dumps(member))
        self.assertNotIn('api_base_fingerprint', json.dumps(member))
        self.assertEqual(member['analysis_result']['output_object'], dict(output='合成结论', refs=[source]))
        self.assertEqual(member['output_object']['refs'], [source])
        self.assertEqual(views.result_reader_view(detail, role='admin'), before)
        self.assertEqual(detail, before)

    def test_reference_notices_are_translated_in_saved_results_and_author_publish_only(self):
        cases = {reference.DRUG_LABEL_TOOL: ['label_package_not_installed'],
                 reference.DRUG_INTERACTION_TOOL: ['ddi_package_not_installed']}
        for tool, reasons in cases.items():
            raw = reference.unavailable_notice(tool, reasons)
            self.assertIn('不要再调用', raw)
            for role in ('admin', 'member'):
                with self.subTest(tool=tool, role=role):
                    shown = views.result_reader_view(dict(warnings=[raw]), role=role)['reader_warnings']
                    self.assertEqual(len(shown), 1)
                    self.assertNotIn('不要再调用', shown[0])
                    self.assertIn('请人工核对', shown[0])
            with patch.object(reference, 'unavailable_reference_tools', return_value={tool: reasons}):
                [message] = reference.reference_package_warnings(dict(execution_protocol='tool_runtime_v1'))
            self.assertIn('说明书' if tool == reference.DRUG_LABEL_TOOL else '相互作用', message)
            self.assertNotIn('不要再调用', message)

    def test_unshaped_reader_and_dedicated_workbook_use_same_completion_attention(self):
        from app.services.table_review_export_service import check_items_workbook_bytes
        c = completion()
        read = views.result_reader_view(dict(result_completion=c), role='member')
        lines = [m['text'] for m in read['result_completion']['reader_attention']]
        counts = dict.fromkeys(('expected_pairs', 'addressed_pairs', 'resolved_pairs',
                               'model_submitted_pairs', 'host_missing_pairs'), 0)
        output = check_items_workbook_bytes(dict(schema_version='check_items/v1', items=[],
            result_completion=c, completion={**counts, 'stop_reason': None}), technical=False)
        book = load_workbook(BytesIO(output))
        cells = '\n'.join(str(cell) for sheet in book for row in sheet.values for cell in row if cell is not None)
        self.assertEqual(cells.count(TIME), 1)
        for line in lines:
            self.assertIn(line, cells)


    def test_d23_reference_search_notices_describe_only_this_run_for_all_readers(self):
        cases = {
            'tool_runtime_search_skill_kb_no_readable_docs': '本次没有可读取的参考资料，未进行参考资料检索。',
            'tool_runtime_search_skill_kb_document_context_unmapped': '本次无法从当前文档中检索原文。',
            'tool_runtime_network_tools_disabled': '本次未开放联网查询。',
        }
        for code, expected in cases.items():
            for role in ('member', 'admin'):
                with self.subTest(code=code, role=role):
                    result = views.with_run_warnings({}, [code], admin=role == 'admin')
                    self.assertEqual([m['text'] for m in result['attention']], [expected])
                    self.assertEqual(result['warning_messages'], [expected])
                    if role == 'admin':
                        self.assertEqual(result['attention_technical'], [code])
                        self.assertEqual(result['warning_originals'], [code])
                    else:
                        detail = views.result_reader_view(dict(warnings=[code]), role=role)
                        self.assertEqual(detail['warnings'], [expected])

    def test_d23_author_manual_items_show_reason_without_repeating_body(self):
        from app.services.author_result_service import organize
        from app.services.check_result_completion import derive

        # Production writes the duplicate from the raw issue into author_result.notes.
        # The finish projection also carries the same issue's concise review reason.
        finding = '建议继续人工审核。合成材料有一项需补核，请检查相应原文位置。'
        title = '处理结论'
        shape = dict(kind='row', fields=[dict(key='f1', label=title, type='text')])
        issue = dict(problem=f'{title}：{finding}', evidence_floor_verdict='需人工',
                     evidence_floor_reasons=['引用的依据未全部核实'], basis_status='not_found',
                     record_evidence_status='verified')
        other = dict(issue, problem='处理时限：建议核对生效日期。', evidence_floor_reasons=['日期出处尚未核实'])
        for issues in ([issue], [issue, other]):
            with self.subTest(issue_count=len(issues)):
                report = dict(encounter_ref=dict(encounter_id='synthetic', version_id='v'),
                              facts=[], issues=issues, ledger_status='not_applicable',
                              analysis_completion='completed')
                raw = organize(dict(output_schema=dict(author_shape=shape)),
                    dict(status='success', output_object=report),
                    call_model=lambda *_: dict(tool_calls=[dict(
                        function=dict(name='submit_result', arguments={title: finding}))]))
                saved = deepcopy(raw)
                c = derive(report, status='success')
                before_completion = deepcopy(c)
                baseline = views.author_view(raw)
                raw_note = next(note for note in raw['notes'] if finding in note)
                self.assertIn(f'{title}：{finding}', raw_note)
                view = views.completion_view(baseline, report, completion=c)
                view = views.with_run_warnings(view, [])
                attention = views.attention_explanation(view)
                self.assertIn(f'{title}：引用的依据未全部核实', attention)
                self.assertNotIn(finding, attention)
                if len(issues) == 2:
                    self.assertIn('处理时限：日期出处尚未核实', attention)
                self.assertEqual(view['fields'], baseline['fields'])
                self.assertEqual(view['fields'][0]['value'], finding)
                self.assertEqual((view['state'], view['conclusion']), (baseline['state'], baseline['conclusion']))
                self.assertEqual(view['result_completion'], before_completion)
                self.assertEqual(c['pending'], [])
                self.assertEqual(c['manual_count'], len(issues))
                self.assertEqual(raw, saved)
                row = views.project_batch_row(dict(
                    label='合成对象', state=view['state'], display=view['state_label'], view=view, result_completion=c))
                old_row = views.project_batch_row(dict(
                    label='合成对象', state=baseline['state'], display=baseline['state_label'], view=baseline, result_completion=c))
                self.assertEqual(row['bucket'], old_row['bucket'])
                sheet = load_workbook(BytesIO(views.author_rows_xlsx(shape, [row]))).active
                headers, cells = list(sheet.values)
                data = dict(zip(headers, cells))
                self.assertEqual(data[title], finding)
                self.assertNotIn(finding, data['说明'])
                self.assertIn(f'{title}：引用的依据未全部核实', data['说明'])
                # A note is only redundant when every one of its issues has a structured reason.
                fallback = views.completion_view(baseline, report, completion=dict(c, manual=c['manual'][:-1]))
                self.assertIn(finding, views.attention_explanation(fallback))
                self.assertTrue(any(finding in item['text'] and item['group'] == 'manual' for item in fallback['attention']))
                self.assertNotIn('supplementary_notes', fallback)
                canonical = views.completion_view(baseline, report, completion=c, reader=False)
                self.assertEqual(canonical['notes'], baseline['notes'])
                self.assertIn(finding, views.attention_explanation(canonical, reader=False))

    def test_d24_model_summary_notes_match_visible_fields_or_stay_as_supplements(self):
        from app.services.author_result_service import organize

        conclusion = '建议补核'
        reason = '费用记录（病历）载明数量1.5条，已有原始凭据。'
        duplicate = '核对结论：建议补核。费用记录载明数量1.5条，已有原始凭据。'
        new_notes = [
            duplicate + '另外还有一张合成附件。',
            duplicate.replace('已有原始凭据', '已有原始凭据（仅限前一日）'),
            duplicate.replace('数量1.5条', '数量15条'),
        ]
        shape = dict(kind='row', fields=[
            dict(key='f1', label='核对结论', type='text'),
            dict(key='f2', label='核对理由', type='text'),
        ])
        version = dict(output_schema=dict(author_shape=shape))
        for model_note, supplements in [(duplicate, []), *[(note, [note]) for note in new_notes]]:
            with self.subTest(supplement=bool(supplements), note=model_note):
                report = dict(encounter_ref=dict(encounter_id='synthetic', version_id='v'),
                              facts=[], issues=[], ledger_status='not_applicable', analysis_completion='completed',
                              material_coverage=dict(expected_count=5, delivered_count=2, pending_count=3, question_scoped=True),
                              summary_notes=[dict(text=model_note, fact_ids=[])])
                raw = organize(version, dict(status='success', output_object=report),
                    call_model=lambda *_: dict(tool_calls=[dict(function=dict(name='submit_result',
                        arguments={'核对结论': conclusion, '核对理由': reason}))]))
                self.assertEqual(raw['notes'], [model_note])
                saved = deepcopy((raw, report))
                c = views.for_saved_run(dict(status='success', output_object=report))
                base = views.author_view(raw)
                canonical = views.completion_view(base, report, completion=c, reader=False)
                reader = views.completion_view(base, report, completion=c)
                member = views.result_reader_view(
                    views.with_run_warnings(reader, [views.NO_KNOWLEDGE_DOCS]), role='member')
                self.assertEqual([item['sources'] for item in member['attention']],
                                 [['runtime_limits', 'coverage'], ['warnings']])
                self.assertIn('已提供2条', member['attention'][0]['text'])
                self.assertEqual(member['attention'][1]['text'], '本次没有可读取的参考资料，未进行参考资料检索。')
                self.assertEqual(member.get('supplementary_notes', []), supplements)
                self.assertEqual(member['fields'], base['fields'])
                self.assertEqual((member['state'], c['manual_count'], c['issue_count'], c['pending']),
                                 (base['state'], 0, 0, []))
                self.assertEqual((raw, report), saved)
                self.assertEqual(canonical['notes'], [model_note])
                self.assertNotIn('supplementary_notes', canonical)
                self.assertIn(model_note, views.attention_explanation(canonical, reader=False))
                admin = views.with_run_warnings(reader, [views.NO_KNOWLEDGE_DOCS], admin=True)
                self.assertEqual(admin['attention_technical'], [views.NO_KNOWLEDGE_DOCS])
                self.assertEqual(admin['warning_originals'], [views.NO_KNOWLEDGE_DOCS])
                row = dict(label='合成对象', display='完成', state=member['state'], view=member, result_completion=c)
                self.assertEqual(views.row_bucket(row), views.row_bucket(dict(row, view=canonical)))
                headers, cells = list(load_workbook(BytesIO(views.author_rows_xlsx(shape, [row]))).active.values)
                data = dict(zip(headers, cells))
                self.assertEqual([data['核对结论'], data['核对理由']], [conclusion, reason])
                self.assertNotIn('需要人工核对的问题：' + model_note, data['说明'])
                if supplements:
                    self.assertIn('补充说明：' + model_note, data['说明'])
                else:
                    self.assertNotIn(model_note, data['说明'])
                    self.assertNotIn('补充说明', data['说明'])

    def test_d24_only_model_summary_copies_move_out_of_attention(self):
        from app.services.check_result_completion import derive

        model_note = '合成备注，原始记录还包含一张附件。'
        report = dict(encounter_ref=dict(encounter_id='synthetic', version_id='v'), facts=[], issues=[],
                      analysis_completion='completed', summary_notes=[dict(text=model_note)])
        host_note = '独立核对来源仍需复核。'
        view = views.completion_view(views.author_view(dict(author(), notes=[host_note, model_note])), report,
                                     completion=derive(report, status='success'))
        self.assertIn(dict(text=host_note, sources=['notes'], group='manual', originals=[host_note]),
                      view['attention'])
        self.assertNotIn(model_note, [item['text'] for item in view['attention']])
        self.assertEqual(view['supplementary_notes'], [model_note])
