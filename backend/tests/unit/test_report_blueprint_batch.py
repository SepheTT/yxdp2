from collections import Counter
from io import BytesIO
import json
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from docx import Document
from openpyxl import load_workbook

from app.schemas.report_blueprint import Count, Outline, Prose, default_blueprint
from app.services import report_blueprint_analysis as analysis, report_blueprint_batch as batch
from app.services.report_blueprint_metrics import automatic_rate, metric, validate_query
from app.services.report_blueprint_word import render_word


def entry(key, status, row):
    return dict(id=key, check='test', status=status, row=row)


def source(row, fields, *, scope=None):
    return dict(row=row, identities=[row], fields=fields, scope=scope)


def member(index, entries, sources=None, *, unknown=False):
    return dict(id=index, entries=entries, sources=sources or {}, unknown=unknown)


def snapshot(members, fields=None, *, writing=False, counts=None, checks=None):
    summary = batch.ledger.Summary([(f'第 {m["id"] + 1} 份', '已保存', '') for m in members],
                                   [], {}, Counter(counts or {}), 0, [])
    return batch.BatchSnapshot(summary, members, fields or {}, {'test': '核查内容'} if checks is None else checks, writing)


def statistic(groups, **query):
    return Count(kind='metric', id='stat', title='分布',
                 query=dict(group_by=[dict(field=field) if isinstance(field, str) else field for field in groups], **query))


class BlueprintBatchTest(unittest.TestCase):
    def test_writing_word_uses_the_same_source_label_as_the_single_reader(self):
        from app.schemas.auth import CurrentUser
        from app.services.skill_result_view_service import with_record_source_labels, writing_source_labels

        view = dict(writing_metrics={}, refs={'R1': dict(source_kind='mda_medcase', locator=dict(
            kind='snapshot_detail', version_id='v', parse_run_id='p', detail_id='d', record_document_id='doc'))})
        directory = dict(items=[dict(document_id='doc', detail_ids=['d'], document_type='合成记录',
                                     detail_labels={'d': {'date': '2026-08-12'}})])
        actor = CurrentUser(user_id='reader', role='member', display_name='', auth_method='test')
        with patch('app.services.patient_record_run_context.load_user', return_value=actor), \
                patch('app.services.patient_record_access.parse_binding', return_value=({'source_kind': 'mda_medcase'}, {})), \
                patch('app.services.patient_record_snapshots.snapshot_directory', return_value=directory):
            single = with_record_source_labels(None, view, user_id='reader', role='member')
        labels = writing_source_labels(single['refs'])
        self.assertEqual(labels, {'R1': '合成记录 · 08-12'})
        self.assertNotIn('reader_label', single['refs']['R1'])
        section = dict(title='摘要', text='内容',
            reader_parts=[dict(text='### 小标题\n- **内容**【出处：R1】', reason='细节尚未核实')])
        self.assertEqual(batch._writing_paragraph(section, single['refs'], labels),
                         '摘要\n小标题\n• 内容（出处：合成记录 · 08-12）（待核）')

    def test_empty_unconfirmed_member_is_not_a_ratio_denominator(self):
        members = [member(0, [], unknown=True)]
        ratio = statistic([], unit='object', measures=['ratio'])
        self.assertEqual(metric(ratio, members, {}, {})['rows'], [['—（分母为 0）']])
        report = metric(statistic([], unit='item', measures=['automatic']), members, {}, {})
        self.assertIn('1 份应查范围待核对', report['note'])

    def test_source_group_default_object_ratio_uses_only_cited_rows(self):
        field = 'table:类别'
        entries = [dict(entry(0, 'issue', 'combined'), links=[2], links_only=True)]
        members = [member(0, entries, {'table': [source(2, {field: '甲'}), source(3, {field: '乙'})]})]
        fields = {field: '类别'}
        ratio = statistic([field], unit='object', measures=['ratio'])
        self.assertEqual(metric(ratio, members, fields, {})['rows'], [['甲', '100.0%（1/1）']])
        counts = statistic([field], unit='object', measures=['count'])
        self.assertCountEqual(metric(counts, members, fields, {})['rows'], [['甲', 1], ['乙', 1]])

    def test_record_item_links_only_to_the_cited_member_of_a_combined_object(self):
        field = 'MEDICATION:route'
        report = dict(items=[dict(object_id='combined', check_id='test', conclusion_code='issue',
                                  basis=[dict(role='object_original', locator=dict(detail_id='a'))])],
                      coverage_snapshot=dict(object_ids=['combined'], packet_v2=dict(objects=[
                          dict(object_id='combined', members=[dict(detail_id='a'), dict(detail_id='b')])])))
        summary = snapshot([]).summary
        summary.members = [(dict(item_index=0), {}, {}, report, False)]
        original = {('structured', 'MEDICATION'): ({'route': '途径'}, [('a', {'route': '甲'}), ('b', {'route': '乙'})])}
        part = statistic([field, 'status'])
        with patch.object(batch, '_record_sources', return_value=original):
            members, fields, checks = batch.check_members(None, summary, {},
                dict(checks=[dict(check_id='test', label='核查')]), {}, user_id='user', role='member')
            self.assertEqual([row[0] for row in metric(part, members, fields, checks)['rows']], ['甲'])
            report['items'][0]['basis'] = []
            members, fields, checks = batch.check_members(None, summary, {},
                dict(checks=[dict(check_id='test', label='核查')]), {}, user_id='user', role='member')
        self.assertEqual(members[0]['entries'][0]['row'], 'combined')
        with self.assertRaisesRegex(ValueError, '无法对应'):
            validate_query(part.query, fields, checks, members)
        self.assertEqual([row[0] for row in metric(part, members, fields, checks)['rows']], ['未定位'])
        filtered = statistic([field], unit='item', filters=[dict(field=field, values=['乙'])])
        result = metric(filtered, members, fields, checks)
        self.assertEqual(result['rows'], [])
        self.assertIn('未定位 1 项', result['note'])

    def test_uncited_analysis_reclassification_is_flagged(self):
        sentence = '建议将本项认定为正常，取消人工复核。'
        replies = analysis.validated_sentences(json.dumps(dict(sentences=[dict(text=sentence, group='')])), {})
        self.assertEqual(replies[0]['text'], sentence)
        self.assertIn('待核', replies[0]['note'])

    def test_legacy_record_snapshot_keeps_issues_manual_rows_and_coverage(self):
        published = dict(issue_id='issue', problem='合成问题', trigger='', reasoning='合成理由', recommendation='合成建议',
                         record_evidence_status='verified', basis_status='source_verified', fact_ids=[], basis_refs=[])
        manual = dict(published, issue_id='manual', problem='合成待核', basis_status='not_found')
        base = dict(encounter_ref=dict(encounter_id='record', version_id='source'), facts=[], ledger=[], gaps=[],
                    analysis_completion='completed')
        complete = dict(expected_count=2, delivered_count=2, pending_count=0, expected_complete=True,
                        question_scoped=False, interrupted=False, original_read_count=2,
                        blocks=[dict(block_id='record.original_pages', coverage=dict(
                            expected_count=2, delivered_count=2, pending_count=0), gaps=[], withheld=False)])
        with_catalogue = dict(complete, blocks=[*complete['blocks'], dict(block_id='record.medications',
            coverage=dict(expected_count=0, delivered_count=0, pending_count=0, expected_complete=False),
            gaps=[], withheld=False)])
        catalogue_pages = [dict(page_no=i, read=True, failed=False, scan_risk=False, handwriting_risk=False,
                                catalogue_type_mismatch=False, unrecognised_document=False) for i in (1, 2)]
        catalogue = dict(expected_page_count=2, pages=catalogue_pages, sources={'order': dict(
            status='not_found_in_catalogue', completeness='absence_not_verified_by_catalogue_alone', returned_items=0)})
        present = dict(catalogue, sources={'order': dict(status='partial', expected_pages=[1])})
        risky = dict(present, pages=[catalogue_pages[0], dict(catalogue_pages[1], scan_risk=True)])
        notes = [dict(text='在整份病历范围内，未检索到“合成词”的记录。')]
        reports = [dict(base, issues=[published, manual], material_coverage=dict(question_scoped=True)),
                   dict(base, issues=[], material_coverage=with_catalogue, summary_notes=notes),
                   dict(base, issues=[], material_coverage=with_catalogue, summary_notes=notes),
                   dict(base, issues=[], material_coverage=dict(with_catalogue, delivered_count=1, pending_count=1),
                        summary_notes=notes),
                   dict(base, issues=[], material_coverage=with_catalogue, summary_notes=notes)]
        items = [dict(item_index=i, child_run_id=f'run-{i}', profile='encounter_batch_v1', status='success',
                      encounter_id='record', version_id='source') for i in range(len(reports))]
        rows = [dict(item_index=i, child_run_id=item['child_run_id'], state='legacy', display='已完成')
                for i, item in enumerate(items)]
        children = {}
        for item, report in zip(items, reports):
            run_id = item['child_run_id']
            trace_json = dict(agent_trace=dict(steps=[dict(step='search_mention_delivery', tool='patient_record_search',
                general_run_id=run_id, version_id='source', encounter_id='record', parse_run_id='parse',
                payload_hash='synthetic', keywords=['合成词'], zero_hits=True, search_scope=dict(kind='whole_record', document_types=[],
                    record_document_ids=[]))])) if item['item_index'] else {}
            children[run_id] = dict(run_id=run_id, status='success', output_object_json=report,
                                    trace_json=trace_json, parse_run_id='parse')
        with patch.object(batch, '_verify_manifest', return_value=(items, [])), \
                patch.object(batch, 'fetch_all', return_value=list(children.values())), \
                patch('app.services.skill_result_view_service.batch_rows', return_value=(rows, None)), \
                patch('app.services.patient_record_run_context.start_run_context',
                      return_value=(dict(encounter_id='record', version_id='source', parse_run_id='parse'), {}, {})), \
                patch('app.services.patient_record_medication_tool.load_list',
                      side_effect=[dict(coverage=c) for c in (present, catalogue, present, risky)]) as load_catalogue:
            frozen = batch._other_snapshot(None, {'run_id': 'batch'}, 'encounter_batch_v1', {},
                {'result_contract': {'kind': 'patient_record_report'}}, {}, user_id='user', role='member', lock_children=False)
        self.assertEqual([e['status'] for e in frozen.members[0]['entries']], ['issue', 'manual_required'])
        self.assertTrue(frozen.summary.aspects)
        self.assertTrue(frozen.members[0]['unknown'])
        self.assertFalse(frozen.members[1]['unknown'])
        self.assertIn('全文检索范围已核对', frozen.summary.objects[1][-1])
        self.assertIn('未检索到“合成词”的记录', frozen.summary.objects[1][-1])
        self.assertIn('缺少所需资料', frozen.summary.objects[2][-1])
        self.assertEqual(frozen.members[2]['state'], 'manual')
        with self.subTest('zero hits with incomplete delivery'):
            self.assertIn('部分所需原文未交付', frozen.summary.objects[3][-1])
            self.assertNotIn('未检索到', frozen.summary.objects[3][-1])
            self.assertEqual(frozen.members[3]['state'], 'not_finished')
        with self.subTest('zero hits with unknown catalogue'):
            self.assertNotIn('未检索到', frozen.summary.objects[4][-1])
            self.assertNotIn('缺少所需资料', frozen.summary.objects[4][-1])
            self.assertEqual(frozen.members[4]['state'], 'manual')
        self.assertEqual(load_catalogue.call_count, 4)
        self.assertIn('合成问题', str(batch.render(default_blueprint(), frozen)))

    def test_legacy_record_catalogue_gap_requires_review_without_whole_search_receipt(self):
        binding = dict(encounter_id='record', version_id='version')
        item = dict(binding, item_index=0, child_run_id='run', status='success')
        coverage = dict(expected_count=2, delivered_count=2, pending_count=0, expected_complete=True,
                        question_scoped=False, interrupted=False,
                        blocks=[dict(block_id='record.medications', withheld=False)])
        report = dict(encounter_ref=binding, facts=[], issues=[], ledger=[], gaps=[],
                      analysis_completion='completed', material_coverage=coverage)
        child = dict(run_id='run', status='success', output_object_json=report, trace_json={}, parse_run_id='parse')
        row = dict(item_index=0, child_run_id='run', state='legacy', display='已完成')
        page = dict(page_no=1, read=True, failed=False, scan_risk=False, handwriting_risk=False,
                    catalogue_type_mismatch=False, unrecognised_document=False)
        catalogue = dict(expected_page_count=1, pages=[page], sources={'order': dict(
            status='not_found_in_catalogue', completeness='absence_not_verified_by_catalogue_alone', returned_items=0)})
        with patch.object(batch, '_verify_manifest', return_value=([item], [])), \
                patch.object(batch, 'fetch_all', return_value=[child]), \
                patch('app.services.skill_result_view_service.batch_rows', return_value=([row], None)), \
                patch('app.services.patient_record_run_context.start_run_context',
                      return_value=(dict(binding, parse_run_id='parse'), {}, {})), \
                patch('app.services.patient_record_medication_tool.load_list',
                      return_value=dict(coverage=catalogue)) as load_catalogue:
            frozen = batch._other_snapshot(None, {'run_id': 'batch'}, 'encounter_batch_v1', {},
                {'result_contract': {'kind': 'patient_record_report'}}, {}, user_id='user', role='member', lock_children=False)
        self.assertEqual(frozen.summary.objects[0][1], '需人工核对')
        load_catalogue.assert_called_once()
        self.assertEqual(frozen.summary.counts['clear'], 0)
        self.assertNotIn('全文检索范围已核对', frozen.summary.objects[0][-1])
        self.assertIn('缺少所需资料', frozen.summary.details['manual_required'][0][4])

    def test_actual_word_and_excel_open_with_the_same_count(self):
        for code in ('problem', 'issue'):
            with self.subTest(code=code):
                frozen = snapshot([member(0, [])], counts={code: 1}, checks={})
                view = batch.render(default_blueprint(), frozen)
                word = Document(BytesIO(render_word(view)))
                excel = load_workbook(BytesIO(batch.workbook(frozen, view)), read_only=True)
                try:
                    headline = next(p.text for p in word.paragraphs if '共 1 份' in p.text)
                    self.assertRegex(headline, r'(发现问题|有问题) 1 份')
                    self.assertEqual(headline, excel.worksheets[0]['A1'].value)
                finally:
                    excel.close()

    def test_default_word_reuses_the_issue_row_with_local_reference_notice(self):
        check = 'test'
        found = dict(object_id='a', object_name='合成对象', check_id=check, conclusion_code='issue',
                     reason='保存的理由。依据E0919需人工核对。', recommendation='有问题', basis=[])
        report = dict(items=[found], coverage_snapshot=dict(object_ids=['a']))
        notes = {('a', check): [dict(notice='该检查项的参考资料缺失',
                                    review_entry=dict(label='打开复核', href='/review?file_id=example'))]}
        contract = dict(checks=[dict(check_id=check, label='核查')])
        item = dict(item_index=0, frozen_input_json={}, attempt=1)
        with patch.object(batch.ledger, '_verified_report', return_value=(report, '')), \
                patch.object(batch.ledger, '_object_result', return_value=(dict(
                    manual_count=0, state='complete', coverage_known=True), [])), \
                patch('app.services.reference_lookup.gap_notes', return_value=notes):
            summary = batch.ledger._summarize(contract, [(item, {}, None, None)], retain_members=True, record_names={})
        members, fields, checks = batch.check_members(None, summary, {}, contract, {}, user_id='user', role='member')
        frozen = batch.BatchSnapshot(summary, members, fields, checks)
        view = batch.render(default_blueprint(), frozen)
        word = Document(BytesIO(render_word(view)))
        issue_row = next(row for table in word.tables for row in table.rows
                         if any('保存的理由' in cell.text for cell in row.cells))
        text = ' '.join(cell.text for cell in issue_row.cells)
        self.assertIn('该检查项的参考资料缺失', text)
        self.assertIn('/review?file_id=example', text)
        self.assertIn('（出处待核对）需人工核对', text)
        self.assertNotIn('其他材料需人工核对', text)
        self.assertEqual(issue_row.cells[5].text, '')
        book = load_workbook(BytesIO(batch.workbook(frozen, view)), read_only=True)
        try:
            for name in ('发现的问题', '完整检查明细'):
                headers, row = list(book[name].values)
                self.assertEqual(row[headers.index('结论')], '有问题')
                self.assertIsNone(row[headers.index('建议')])
                self.assertIn('（出处待核对）需人工核对', row[headers.index('理由')])
                self.assertNotIn('其他材料需人工核对', str(row))
        finally:
            book.close()

    def test_automatic_rate_counts_known_denominator_and_marks_unknown_objects(self):
        statuses = ['issue'] * 2 + ['no_concern'] * 3 + ['manual_required', 'not_checked', 'not_checked',
                                                       'out_of_scope', 'not_applicable']
        entries = [entry(i, status, i) for i, status in enumerate(statuses)]
        result = automatic_rate(entries, unknown=1)
        self.assertEqual(result, '62.5%（5/8）（另有 1 份应查范围待核对）')
        view = batch.render(default_blueprint(), snapshot([member(0, entries), member(1, [], unknown=True)]))
        self.assertIn(result, view['blocks'][0]['text'])

    def test_same_source_two_rows_never_cross_pair_even_in_one_object(self):
        fields = {'MEDICATION:drug_name': '药品', 'MEDICATION:route': '途径'}
        rows = [source('a', {'MEDICATION:drug_name': '甲', 'MEDICATION:route': '静脉'}),
                source('b', {'MEDICATION:drug_name': '乙', 'MEDICATION:route': '口服'})]
        members = [member(0, [entry(0, 'issue', 'a'), entry(1, 'no_concern', 'b')], {'MEDICATION': rows})]
        part = statistic([*fields, 'status'], unit='object')
        validate_query(part.query, fields, {'test': '核查内容'}, members)
        result = metric(part, members, fields, {'test': '核查内容'})
        self.assertEqual({tuple(row[:2]) for row in result['rows']}, {('甲', '静脉'), ('乙', '口服')})
        self.assertEqual({row[-1] for row in result['rows']}, {1})
        other = statistic(['MEDICATION:drug_name', 'CASE_INFO:department'])
        with self.assertRaisesRegex(ValueError, '来自不同资料行'):
            validate_query(other.query, {**fields, 'CASE_INFO:department': '科室'}, {}, members)
        no_link = [member(0, [entry(0, 'issue', 'missing')], {'MEDICATION': rows})]
        with self.assertRaisesRegex(ValueError, '无法对应'):
            validate_query(part.query, fields, {'test': '核查内容'}, no_link)
        rates = statistic(['MEDICATION:route'], unit='object', measures=['automatic'])
        with self.assertRaisesRegex(ValueError, '无法对应'):
            validate_query(rates.query, fields, {'test': '核查内容'}, no_link)
        members[0]['entries'].append(entry(2, 'manual_required', 'b'))
        self.assertEqual(metric(rates, members, fields, {})['rows'], [
            ['口服', '50.0%（1/2）'], ['静脉', '100.0%（1/1）']])

    def test_frozen_cases_share_renderer_and_preserve_missing_fields(self):
        cases = [('CASE_INFO', 'department', '科室', '内科', 'issue', 'member'),
                 ('table', '收费类目', '收费类目', '治疗项目', 'manual_required', None),
                 ('LAB_ITEM', 'item', '检验项目', '血钾', 'not_checked', None)]
        for origin, key, title, value, status, scope in cases:
            with self.subTest(origin=origin):
                field = f'{origin}:{key}'
                members = [member(0, [entry(0, status, '1')], {origin: [source('1', {field: value}, scope=scope)]}),
                           member(1, [entry(0, 'no_concern', '2')])]
                part = statistic([field, 'status'])
                outline = default_blueprint().model_copy(update={'batch': Outline(parts=[part])})
                view = batch.render(outline, snapshot(members, {field: title}))
                self.assertEqual(view['blocks'][0]['columns'][0], title)
                self.assertEqual({(row[0], row[2]) for row in view['blocks'][0]['rows']}, {(value, 1), ('未定位', 1)})

    def test_grouped_table_item_links_only_to_cited_original_rows(self):
        frozen = dict(item_key='group', rows=[dict(row=2, fields={'类别': '甲'}), dict(row=3, fields={'类别': '乙'})])
        table = dict(columns=[dict(column='A', field='类别', levels=[dict(text='类别')])], rows=[
            dict(row=row['row'], cells=[dict(column='A', text=row['fields']['类别'])]) for row in frozen['rows']])
        report = dict(items=[dict(object_id='group', check_id='test', conclusion_code='issue',
                                  basis=[dict(role='object_original', source_ref='table_2')])],
                      coverage_snapshot=dict(object_ids=['group'], objects=[dict(object_id='group', sources=[
                          dict(unit_id='table_2', row_no=2), dict(unit_id='table_3', row_no=3)])]))
        summary = snapshot([]).summary
        summary.members = [(dict(item_index=0), frozen, {}, report, False)]
        with patch('app.services.table_review_entry_service.frozen_source_table', return_value=table):
            members, fields, checks = batch.check_members(None, summary, {},
                dict(checks=[dict(check_id='test', label='核查')]), {}, user_id='user', role='member', table=True)
        part = statistic(['table:类别', 'status'])
        self.assertEqual([row[0] for row in metric(part, members, fields, checks)['rows']], ['甲'])
        members[0]['entries'][0]['links'].clear()
        with self.assertRaisesRegex(ValueError, '无法对应'):
            validate_query(part.query, fields, checks, members)

    def test_split_distinct_denominator_and_limit_applied_after_measure(self):
        field = 'table:部门'
        members = [
            member(0, [entry(0, 'issue', 'a')], {'table': [source('a', {field: '甲/乙/甲'})]}),
            member(1, [entry(0, 'no_concern', 'b')], {'table': [source('b', {field: '甲'})]}),
            member(2, [entry(0, 'not_checked', 'c')], {'table': [source('c', {field: '乙'})]}),
            member(3, [entry(0, 'no_concern', 'd')], {'table': [source('d', {field: '丙'})]}),
        ]
        part = statistic([dict(field=field, split='/')], unit='object', measures=['count', 'ratio'],
                         numerator=[dict(field='status', values=['issue'])], sort_by='ratio', limit=1)
        result = metric(part, members, {field: '部门'}, {'test': '核查内容'})
        self.assertEqual(result['rows'], [['乙', 2, '100.0%（1/1）', 1]])
        self.assertIn('3 个不同对象', result['note'])
        self.assertIn('3 组', result['note'])
        self.assertIn('截取前', result['note'])

    def test_word_limit_excel_all_rows_and_empty_failed_writing(self):
        members = [member(i, [entry(0, 'issue', i)]) for i in range(51)]
        frozen = snapshot(members, counts={'issue': 51})
        blueprint = default_blueprint()
        limited = batch.render(blueprint, frozen, limit=50)
        full = batch.render(blueprint, frozen)
        self.assertEqual(len(limited['blocks'][2]['rows']), 50)
        self.assertIn('完整内容见明细 Excel', limited['blocks'][2]['note'])
        first = render_word(limited)
        with ZipFile(BytesIO(first)) as doc, ZipFile(BytesIO(render_word(limited))) as again:
            for path in ('word/document.xml', 'word/styles.xml'):
                self.assertEqual(doc.read(path), again.read(path))
        workbook = batch.workbook(frozen, full)
        self.assertEqual(batch.cells_hash(workbook), batch.cells_hash(batch.workbook(frozen, full)))
        book = load_workbook(BytesIO(workbook), read_only=True)
        self.assertEqual(len(list(book['完整检查明细'].values)), 52)
        self.assertIn('共 0 份', batch.render(blueprint, snapshot([]))['blocks'][0]['text'])
        failed = snapshot([member(0, [], unknown=True)], counts={'not_finished': 1}, checks={})
        self.assertIn('未完成 1 份', batch.render(blueprint, failed)['blocks'][0]['text'])
        writing = snapshot([member(0, []), member(1, []), member(2, [])], writing=True,
                           counts={'clear': 1, 'partial': 1, 'not_finished': 1}, checks={})
        self.assertEqual(batch.render(blueprint, writing)['blocks'][0]['text'], '共 3 份，完成 1 份，部分完成 1 份，未完成 1 份。')
        book.close()

    def test_analysis_exact_references_local_flags_budget_and_call_counts(self):
        view = dict(blocks=[dict(kind='metric', title='分布', columns=['分组', '数量'],
                                rows=[['甲组', 2], ['乙组', 2]], group_columns=1)])
        members = [member(0, [dict(entry(i, 'issue', i), check=f'c{i}') for i in range(30)])]
        frozen = snapshot(members, checks={f'c{i}': '核查项' * 8 + str(i) for i in range(30)})
        messages, cells, ledger_rows, note = analysis.analysis_input(view, frozen, '给出建议', budget=1250)
        payload = json.loads(messages[1]['content'])
        self.assertGreater(len(payload['findings']), 0)
        self.assertIn('问题数排序后的前', note)
        self.assertLessEqual(sum(len(item['content'].encode()) for item in messages) + 128, 1250)
        body = json.dumps(dict(sentences=[
            dict(text='本次统计显示[S1]。', group='分布 / 甲组'),
            dict(text='这批共 99 份。', group=''),
            dict(text='本次统计显示[S1]。', group='分布 / 乙组'),
            dict(text='建议把这一份改为合格。', group=''),
            dict(text='建议复核相关流程。', group=''),
        ]), ensure_ascii=False)
        replies = analysis.validated_sentences(body, cells)
        self.assertEqual([reply.get('note') for reply in replies], [
            None, '数字未能核对', '数字未能核对', '数字未能核对', '结论待核对'])
        verdict = analysis.validated_sentences(
            '{"sentences":[{"text":"建议直接改为合格。","group":""}]}', cells)
        self.assertEqual(verdict[0]['note'], '结论待核对')
        judgment = dict(text='', group='')
        claims = [
            dict(judgment, judgments=[dict(entry_id='J1', status='issue')]),
            dict(judgment, judgments=[dict(entry_id='J1', status='no_concern')]),
            dict(judgment, judgments=[dict(entry_id='J999', status='issue')]),
            dict(judgment, text='建议取消人工复核。', judgments=[dict(entry_id='J1', status='issue')]),
        ]
        checked = analysis.validated_sentences(json.dumps(dict(sentences=claims)), cells, ledger_rows)
        self.assertEqual(checked[0]['checks'], checked[1]['checks'])
        self.assertNotIn('note', checked[0])
        self.assertIn('不一致', checked[1]['note'])
        self.assertNotIn('checks', checked[2])
        self.assertIn('待核对', checked[3]['note'])
        self.assertIn('甲组 · 数量 2', replies[0]['text'])
        call = Mock(return_value=dict(content=body))
        blueprint = default_blueprint()
        analysis.generate('run', blueprint, frozen, view, call_model=call)
        call.assert_not_called()
        blueprint.batch.parts = [Prose(kind='prose', id='prose', title='说明', requirement='给出建议')]
        result, _ = analysis.generate('run', blueprint, frozen, view, call_model=call)
        self.assertEqual(len(result['sentences']), 5)
        call.assert_called_once()
        self.assertTrue(call.call_args.kwargs['single_attempt'])
        call.reset_mock(side_effect=True)
        call.side_effect = TimeoutError()
        result, _ = analysis.generate('run', blueprint, frozen, view, call_model=call)
        call.assert_called_once()
        self.assertEqual(result['note'], analysis.MISSING_ANALYSIS)
