from tests.support import test_env  # noqa: F401
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from openpyxl import load_workbook
from app.services import result_item_review_service as reviews


def scope_report():
    ids = ('a', 'b', 'c')
    gaps = (['no_drug_label'], ['label_unconfirmed'], ['needs_product_confirmation'])
    return dict(schema_version='check_items/v1', items=[], coverage_snapshot=dict(objects=[
        dict(object_id='o1', name='合成药', members=[{}, {}]), dict(object_id='o2', name='合成药'),
        dict(object_id='o3', name='合成药')]), preparation_coverage=dict(target_selection=dict(
            schema_version='target-selection/v2',
            decisions=[dict(object_id=f'o{i+1}', state='unknown', reason='资料未核实。', identity_ids=identities)
                       for i, identities in enumerate([['a', 'b'], ['a'], ['c']])],
            classification_result=dict(identities=[dict(identity_id=identity_id,
                identity=dict(generic_name='合成药', specifications=[spec]), gap_codes=gap,
                source_lookup=dict(tool_name='read_drug_label')) for identity_id, gap, spec in
                zip(ids, gaps, ('5 mg', '10 mg', '20 mg'))]))))


class ResultExportTests(unittest.TestCase):
    def test_current_scope_reviews_in_saved_batch_word_and_excel_downloads(self):
        from docx import Document
        from openpyxl import Workbook
        items = reviews.enumerate_items(scope_report())
        history = [dict(item_key=items[0]['item_key'], item_hash=items[0]['item_hash'], status='confirmed',
                        note='已对照', user_label='合成复核人', revision=1, created_at='2026-11-29T10:00:00Z'),
                   dict(item_key=items[1]['item_key'], item_hash=items[1]['item_hash'], status='dismissed',
                        note='', user_label='合成复核人', revision=1, created_at='2026-11-29T10:00:00Z')]
        value = reviews.project(items, history, editable=False)
        row = dict(label='合成记录', child_run_id='child', scope_reviews=reviews.scope_counts(value))
        with TemporaryDirectory() as tmp, \
                patch('app.services.skill_result_view_service.batch_rows', return_value=([row, dict(result_unverified=True)], None)), \
                patch.object(reviews, 'export_groups', return_value=[(row['label'], value)]) as groups:
            doc = Document()
            doc.add_paragraph('原文不动')
            doc_path, book_path = Path(tmp) / 'saved.docx', Path(tmp) / 'saved.xlsx'
            doc.save(doc_path)
            Workbook().save(book_path)
            actor = dict(user_id='viewer', role='viewer')
            out = Document(BytesIO(reviews.batch_scope_export(None, 'batch', doc_path, verified_children={'child'}, **actor)))
            paragraphs = [p.text for p in out.paragraphs]
            self.assertEqual(paragraphs[0], '原文不动')
            self.assertIn('已复核 2 个 · 未复核 1 个', paragraphs)
            self.assertIn('合成药 · 规格 5 mg · 属于检查范围 · ' + reviews.SCOPE_NOT_CHECKED +
                          ' · 已对照 · 合成复核人 · 2026-11-29T10:00:00Z', paragraphs)
            self.assertIn('合成药 · 规格 10 mg · 不属于检查范围 · 合成复核人 · 2026-11-29T10:00:00Z', paragraphs)
            book = load_workbook(BytesIO(reviews.batch_scope_export(None, 'batch', book_path, verified_children={'child'}, **actor)))
            rows = list(book['复核处理'].values)
            self.assertEqual(rows[1],
                ('合成记录', '合成药 · 规格 5 mg', '范围未能确认', '属于检查范围', '已对照', '合成复核人',
                 '2026-11-29T10:00:00Z', reviews.SCOPE_NOT_CHECKED))
            self.assertEqual(rows[2][1:4], ('合成药 · 规格 10 mg', '范围未能确认', '不属于检查范围'))
            groups.assert_called_with(None, 'batch', rows=[row], **actor)
            self.assertNotIn('范围未能确认', [p.text for p in Document(doc_path).paragraphs])

    def test_native_reader_workbook_withholds_conflicted_child_and_keeps_other_results(self):
        for profile in ('_batch_check', '_table_review'):
            with self.subTest(profile=profile):
                rows = [dict(item_index=0, label='合成未核对资料', result_unverified=True, execution_status='success'),
                        dict(item_index=1, label='合成已核对资料')]
                if profile == '_batch_check':
                    fields = dict.fromkeys(('issue_count', 'blocked_issue_count', 'not_checked_count',
                        'ledger_status', 'expected_complete', 'record_evidence_status', 'basis_status',
                        'clinical_review_status', 'report_url'))
                    items = [{**fields, 'item_index': index, 'record_label': row['label'], 'status':'success',
                              'execution_status':'success', 'issues':[], 'summary_notes':[text], 'safe_reason':None}
                             for index, (row, text) in enumerate(zip(rows, ['有冲突的子报告文字', '有效子报告文字']))]
                else:
                    items = [dict(item_index=index, row_indices=[index+2],
                                  result=dict(findings=[dict(verdict='不合理', reason=text)]))
                             for index, text in enumerate(['有冲突的子报告文字', '有效子报告文字'])]
                summary = dict(kind='user_table_review/v1', status='success', unfinished=False, counts={}, items=items)
                summary_module = 'batch_check_service' if profile == '_batch_check' else 'table_review_service'
                with patch.object(reviews, '_read_run'), \
                        patch.object(reviews, 'fetch_one', return_value=dict(inputs_json=json.dumps({profile: True}))), \
                        patch(f'app.services.{summary_module}.summary', return_value=summary):
                    data = reviews.result_workbook(None, 'r', user_id='u', role='member', rows=rows)
                book = load_workbook(BytesIO(data))
                cells = repr([list(sheet.values) for sheet in book])
                self.assertNotIn('有冲突的子报告文字', cells)
                self.assertIn('这份检查结果未能核对。', cells)
                self.assertIn('有效子报告文字', cells)

    def test_result_view_export_passes_role_to_both_native_workbooks(self):
        from app.api.v1.skill_runs import export_result_view_endpoint

        table = dict(kind='user_table_review/v1', items=[dict(item_index=0, row_indices=[1],
            tool_calls=[{'detail': 'synthetic-tool'}], deliveries=[{'detail': 'synthetic-delivery'}])])
        packet = dict(schema_version='check_items/v1', items=[], completion=dict(
            status='complete', expected_pairs=0, addressed_pairs=0, resolved_pairs=0,
            model_submitted_pairs=0, host_missing_pairs=0, stop_reason=None))
        for inputs, saved, technical_sheet, public_sheet in (
            ({'_table_review': {'kind': 'user_table_review/v1'}}, {}, '技术明细', '逐对象汇总'),
            ({}, packet, '技术详情', '原文依据'),
        ):
            for role in ('member', 'admin'):
                with self.subTest(inputs=inputs, role=role), TemporaryDirectory() as out:
                    path = Path(out) / 'export.xlsx'
                    run = dict(inputs_json=json.dumps(inputs), output_object_json=json.dumps(saved))
                    def register(conn, run_id, data, **kwargs):
                        path.write_bytes(data)
                        return path

                    with patch('app.core.database.fetch_one', return_value=run), \
                            patch.object(reviews, 'fetch_one', return_value=run), \
                            patch.object(reviews, '_read_run'), \
                            patch.object(reviews, 'export_groups', return_value=[]), \
                            patch('app.services.table_review_service.summary', return_value=deepcopy(table)), \
                            patch('app.services.skill_result_view_service.batch_rows', return_value=([{'item_index': 0}], None)), \
                            patch('app.services.batch_export_presentation.register_export', side_effect=register):
                        response = export_result_view_endpoint('r', conn=None,
                            current_user=SimpleNamespace(user_id='u', role=role))
                    book = load_workbook(BytesIO(Path(response.path).read_bytes()))
                    self.assertIn(public_sheet, book.sheetnames)
                    self.assertEqual(technical_sheet in book.sheetnames, role == 'admin')
                    cells = repr([list(sheet.values) for sheet in book])
                    self.assertEqual('synthetic-tool' in cells, role == 'admin' and bool(inputs))
                    self.assertEqual('synthetic-delivery' in cells, role == 'admin' and bool(inputs))


class ItemEnumerationTests(unittest.TestCase):
    def test_scope_groups_by_frozen_identity_and_retains_every_original_member(self):
        report = scope_report()
        first, second, third = reviews.enumerate_items(report)
        self.assertEqual([item['scope']['action'] for item in (first, second, third)], ['upload', 'confirm', 'confirm'])
        self.assertEqual(first['scope'], dict(rows=['o1:0', 'o2:0'], action='upload', search='合成药'))
        self.assertEqual(second['scope']['rows'], ['o1:1'])
        self.assertEqual(third['scope']['rows'], ['o3:0'])
        self.assertEqual(len({item['item_key'] for item in (first, second, third)}), 3)
        report['preparation_coverage']['target_selection']['schema_version'] = 'target-selection/v1'
        self.assertEqual(reviews.enumerate_items(report), [])

    def test_scope_label_action_routes_hospital_and_package_candidates_separately(self):
        report = scope_report()
        receipt = report['preparation_coverage']['target_selection']['classification_result']
        for local_miss in ('no_drug_label', 'no_exact_product_label'):
            with self.subTest(local_miss=local_miss):
                receipt['identities'][2]['gap_codes'] = [local_miss, 'needs_product_confirmation']
                first, second, third = reviews.enumerate_items(report)
                self.assertEqual((first['scope']['action'], second['scope']['action'], third['scope']['action']),
                                 ('upload', 'confirm', 'search'))
                self.assertEqual(third['scope']['search'], '合成药')
        receipt['identities'][2]['gap_codes'] = ['needs_product_confirmation']
        self.assertEqual(reviews.enumerate_items(report)[2]['scope']['action'], 'confirm')

    def test_scope_titles_use_frozen_route_and_disambiguate_incomplete_identities_by_original_row(self):
        report = scope_report()
        identities = report['preparation_coverage']['target_selection']['classification_result']['identities']
        for identity in identities:
            identity['identity'].update(specifications='5 mg', dosage_form='片剂', route='oral')
        base = '合成药 · 规格 5 mg · 剂型 片剂 · 给药途径 口服'
        self.assertEqual([item['title'] for item in reviews.enumerate_items(report)],
                         [f'{base} · 待核对原记录第 {n} 条' for n in (1, 2, 4)])

    def test_batch_scope_counts_and_pending_filter_do_not_change_original_outcome(self):
        from app.services.skill_result_view_service import batch_view
        rows = [dict(item_index=i, bucket='clear', display_bucket='completed', review_pending_count=0)
                for i in range(2)]
        rows[0]['scope_reviews'] = dict(reviewed=2, unreviewed=0)
        rows[1]['scope_reviews'] = dict(reviewed=1, unreviewed=3)
        with patch('app.services.skill_result_view_service.batch_rows', return_value=(rows, None)):
            value = batch_view(None, 'batch', user_id='u', role='member', only_pending=True, limit=1)
        self.assertEqual(value['scope_reviews'], dict(reviewed=3, unreviewed=3))
        self.assertEqual(value['counts']['clear'], 2)
        self.assertEqual(value['filtered'], 1)
        self.assertEqual(value['rows'][0]['item_index'], 1)

    def test_three_contracts_and_rejected_packet(self):
        report = dict(schema_version='check_items/v1', items=[
            dict(object_id='o', check_id='c', conclusion_code='issue', reason='原因', basis=[dict(quote='原句')]),
            dict(object_id='o', check_id='n', conclusion_code='no_concern')])
        before = deepcopy(report)
        items = reviews.enumerate_items(report)
        self.assertEqual([i['item_key'] for i in items], ['items/0'])
        changed = deepcopy(report); changed['items'][0]['basis'][0]['quote'] = '新原句'
        self.assertNotEqual(items[0]['item_hash'], reviews.enumerate_items(changed)[0]['item_hash'])
        self.assertEqual(report, before)
        report['evidence_policy'] = 'layered_evidence/v1'
        self.assertEqual(reviews.enumerate_items(report), [])
        report['items'][0].update(adoption_status='adopted', execution_status='completed', normalized_label='issue')
        self.assertEqual(len(reviews.enumerate_items(report)), 1)
        self.assertEqual(len(reviews.enumerate_items(dict(schema_version='check_runner/v1', cells=[dict(code='issue')]))), 1)
        legacy = dict(encounter_ref={'version_id':'v'}, issues=[dict(issue_id='I1', problem='问题'),
            dict(issue_id='I2', problem='已阻断', record_evidence_status='blocked')], ledger=[
            dict(verdict='issue:I1'), dict(verdict='class_confirmation_required', name='类别')])
        self.assertEqual([i['item_key'] for i in reviews.enumerate_items(legacy)], ['issues/0', 'ledger/1'])

    def test_old_table_without_child_and_fixed_statuses(self):
        raw = dict(result=dict(findings=[dict(verdict='不合理', reason='问题'), dict(verdict='需人工', reason='缺材料'),
            dict(verdict='合理')]))
        entries = reviews.enumerate_items(reviews.table_report(raw), prefix='table/4/')
        self.assertEqual([i['item_key'] for i in entries], ['table/4/findings/0', 'table/4/findings/1'])
        self.assertEqual(list(reviews.STATUS_LABELS.values()), ['待处理', '已确认问题', '不是问题', '已处理'])

    def test_stale_status_is_not_applied_and_history_remains(self):
        item = reviews.enumerate_items(dict(schema_version='check_items/v1', items=[dict(conclusion_code='issue')]))[0]
        history = [dict(item_key=item['item_key'], item_hash='old', status='resolved', revision=1,
            note='已处理', user_id='u', user_label='复核人', created_at='2026-11-18')]
        value = reviews.project([item], history, editable=False)
        self.assertEqual(value['pending_count'], 1)
        self.assertEqual(value['items'][0]['status'], 'pending')
        self.assertEqual(value['items'][0]['revision'], 1)
        self.assertEqual(value['items'][0]['history'][0]['current_result'], False)

    def test_table_findings_with_text_child_use_the_parent_report(self):
        import json
        item=dict(profile='user_table_review/v1',item_index=3,
            result_json=json.dumps(dict(result=dict(findings=[dict(verdict='不合理',reason='问题')]))))
        run,index,entries=reviews.batch_scope('parent',item,dict(run_id='child',output_object_json='{}'))
        self.assertEqual((run,index),('parent',3))
        self.assertEqual(entries[0]['item_key'],'table/3/findings/0')

    def test_structured_table_uses_the_same_child_scope_as_single_report(self):
        import json
        report=dict(schema_version='check_items/v1',items=[dict(conclusion_code='manual_required')])
        item=dict(profile='user_table_review/v1',item_index=3,result_json=json.dumps(dict(result=dict(check_items_report=report))))
        run,index,entries=reviews.batch_scope('parent',item,dict(run_id='child',output_object_json=json.dumps(report)))
        self.assertEqual((run,index),('child',None))
        self.assertEqual(entries,reviews.enumerate_items(report))


if __name__ == '__main__':
    unittest.main()
