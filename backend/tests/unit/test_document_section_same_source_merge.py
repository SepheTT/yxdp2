"""Deterministic row selection on delivered source locations, without a model."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from io import BytesIO
import unittest
from openpyxl import load_workbook
from app.services import document_section_organize as org
from app.services.table_review_export_service import structured_workbook_bytes

COLUMNS = ['药名', '超说明书类型', '具体内容', '推荐用法']


def row(content='肝肾综合征：推荐药甲', start=10, end=60, drug='药甲', kind='超适应证', use='1mg'):
    return dict(cells=dict(zip(COLUMNS, [drug, kind, content, use])), status='已核对依据',
                review_reasons=[], basis=[dict(source_ref='s', document_id='d', document_name='资料',
                page_no=1, quote='（1）肝肾综合征：推荐药甲，1mg。')],
                source_spans=[dict(document_id='d', chunk_id='c', start=start, end=end)])


def fixtures(groups, primaries=None):
    objects, values = [], []
    for i, rows in enumerate(groups):
        objects.append(dict(item_key=f'section{i}', identity={'exact': {'doc_id': 'd'}},
            pages=[1], section_path=[], gaps=[], primary=[dict(chunk_id='c',
            start=(primaries or [(0, 100), (100, 200), (200, 300)])[i][0],
            end=(primaries or [(0, 100), (100, 200), (200, 300)])[i][1], order=0)]))
        findings = [dict(conclusion=f'第{j+1}行', verdict=r['status'], basis=deepcopy(r['basis']),
                    gap_reasons=['boundary_pending'] if r['review_reasons'] else [],
                    review_reasons=deepcopy(r['review_reasons'])) for j, r in enumerate(rows)]
        values.append(dict(item_index=i, result=dict(child_run_id=f'child{i}',
            table=dict(columns=COLUMNS, rows=deepcopy(rows), completion=dict(status='complete')),
            evidence_floor=dict(findings=findings, needs_manual=bool(rows and rows[0]['review_reasons'])))))
    return objects, values


class SameSourceMerge(unittest.TestCase):
    def merge(self, groups, **kwargs):
        objects, values = fixtures(groups, **kwargs)
        before = deepcopy((objects, values))
        merged = org.merge_results(objects, list(reversed(values)))
        self.assertEqual((objects, values), before)
        self.assertEqual(merged, org.merge_results(objects, values))
        return merged

    def test_adjacent_overlap_selects_owner_and_audits_discarded_floor(self):
        owner = row('肝肾综合征：归属段的整理')
        duplicate = row('肝肾综合征：相邻段另一种表述', end=55)
        duplicate['status'] = '需人工'
        duplicate['review_reasons'] = ['条目起始原文不在主范围或定位缺失，边界待补。']
        table = self.merge([[owner], [duplicate]])
        self.assertEqual(len(table['rows']), 1)
        self.assertEqual(table['rows'][0]['cells'], owner['cells'])
        self.assertEqual(table['rows'][0]['status'], '已核对依据')
        self.assertFalse(table['evidence_floor']['needs_manual'])
        self.assertEqual(len(table['evidence_floor']['findings']), 1)
        audit = table['duplicate_sources'][0]
        self.assertEqual(audit['kind'], '重复来源')
        self.assertEqual(audit['discarded_row']['cells'], duplicate['cells'])
        self.assertEqual(audit['discarded_finding']['gap_reasons'], ['boundary_pending'])
        book = load_workbook(BytesIO(structured_workbook_bytes(table)))
        self.assertEqual(book['整理结果'].max_row, 2)

    def test_owner_can_arrive_after_supplement(self):
        table = self.merge([[row('肝肾综合征：补读')], [row('肝肾综合征：主段')]],
                           primaries=[(100, 200), (0, 100)])
        self.assertEqual(table['rows'][0]['cells']['具体内容'], '肝肾综合征：主段')
        self.assertEqual(len(table['rows'][0]['origins']), 2)

    def test_missing_owner_uses_more_complete_basis(self):
        short, full = row(end=40), row('肝肾综合征：完整表述', end=70)
        full['basis'][0]['quote'] += '完整原文依据'
        table = self.merge([[], [short], [full]])
        self.assertEqual(len(table['rows']), 1)
        self.assertEqual(table['rows'][0]['cells'], full['cells'])

    def test_same_section_rephrasing_is_also_merged(self):
        table = self.merge([[row(), row('肝肾综合征：另一种整理')]])
        self.assertEqual(len(table['rows']), 1)
        self.assertEqual(len(table['duplicate_sources']), 1)

    def test_same_source_two_independent_recommendations_are_retained(self):
        a, b = row(), row('感染性休克：推荐药甲')
        for r in (a, b):
            r['basis'][0]['quote'] = '（1）肝肾综合征：推荐药甲。（2）感染性休克：推荐药甲。'
        table = self.merge([[a], [b]])
        self.assertEqual(len(table['rows']), 2)
        self.assertTrue(all(r['status'] == '已核对依据' for r in table['rows']))
        self.assertEqual(table['duplicate_sources'], [])

    def test_different_drug_or_type_and_disjoint_ranges_are_independent(self):
        for other in (row(drug='药乙'), row(kind='超剂量'), row(start=60, end=80)):
            with self.subTest(other=other):
                table = self.merge([[row()], [other]])
                self.assertEqual(len(table['rows']), 2)
                self.assertTrue(all(r['status'] == '已核对依据' for r in table['rows']))

    def test_ambiguous_same_range_retains_rows_and_manual_findings(self):
        table = self.merge([[row('无法定位的推荐甲')], [row('无法定位的推荐乙')]])
        self.assertEqual(len(table['rows']), 2)
        self.assertTrue(all(r['status'] == '需人工' for r in table['rows']))
        self.assertTrue(table['evidence_floor']['needs_manual'])
        self.assertTrue(all(f['verdict'] == '需人工' for f in table['evidence_floor']['findings']))

    def test_unlocated_rows_are_not_guessed(self):
        a, b = row(), row('肝肾综合征：不同表述')
        a['source_spans'] = b['source_spans'] = []
        table = self.merge([[a], [b]])
        self.assertEqual(len(table['rows']), 2)
        self.assertTrue(all(r['status'] == '需人工' for r in table['rows']))

    def test_different_ref_or_snapshot_cannot_establish_duplicate(self):
        for change in ('ref', 'identity'):
            objects, values = fixtures([[row()], [row('肝肾综合征：改写')]])
            if change == 'ref':
                values[1]['result']['table']['rows'][0]['basis'][0]['source_ref'] = 'other'
            else:
                objects[1]['identity']['exact']['active_parse_run_id'] = 'other'
            table = org.merge_results(objects, values)
            self.assertEqual(len(table['rows']), 2)
            self.assertTrue(all(r['status'] == '需人工' for r in table['rows']))

    def test_no_transitive_merge_through_broad_span(self):
        a, broad, b = row(end=30), row(end=90), row(start=70, end=90)
        table = self.merge([[a], [broad, b]])
        self.assertGreaterEqual(len(table['rows']), 2)

    def test_selected_manual_gap_and_partial_section_remain(self):
        owner = row()
        owner.update(status='需人工', review_reasons=['真实依据缺口'])
        objects, values = fixtures([[owner], [row('肝肾综合征：重复')]])
        objects[0]['gaps'] = ['structure_gap']
        table = org.merge_results(objects, values)
        self.assertEqual(len(table['rows']), 1)
        self.assertEqual(table['rows'][0]['status'], '需人工')
        self.assertEqual(table['completion']['status'], 'partial')
        self.assertTrue(table['evidence_floor']['needs_manual'])

    def test_type_wrapper_is_formatting_but_dose_conflict_is_uncertain(self):
        a = row(kind='超适应证（肝肾综合征）')
        b = row('肝肾综合征：另一表述', kind='肝肾综合征')
        self.assertEqual(len(self.merge([[a], [b]])['rows']), 1)
        b['cells']['推荐用法'] = '2mg'
        table = self.merge([[a], [b]])
        self.assertEqual(len(table['rows']), 2)
        self.assertTrue(all(r['status'] == '需人工' for r in table['rows']))

    def test_two_numbered_recommendations_with_shared_heading_stay_manual(self):
        a, b = row(), row('肝肾综合征：另一独立推荐')
        for r in (a, b):
            r['basis'][0]['quote'] = '（1）肝肾综合征：推荐甲。（2）肝肾综合征：推荐乙。'
        table = self.merge([[a], [b]])
        self.assertEqual(len(table['rows']), 2)
        self.assertTrue(all(r['status'] == '需人工' for r in table['rows']))

    def test_dose_heading_and_type_heading_are_source_attested(self):
        for key, value, quote in (
            ('推荐用法', '超剂量：1mg', '超剂量：1mg，推荐药甲。'),
            ('超说明书类型', '肝肾综合征', '（1）肝肾综合征：推荐药甲。'),
        ):
            a, b = row('第一种整理'), row('第二种整理')
            for r in (a, b):
                r['cells'][key] = value
                r['basis'][0]['quote'] = quote
            self.assertEqual(len(self.merge([[a], [b]])['rows']), 1)

    def test_overlap_with_different_entry_starts_stays_uncertain(self):
        table = self.merge([[row()], [row('肝肾综合征：可能另一个条目', start=20)]])
        self.assertEqual(len(table['rows']), 2)
        self.assertTrue(all(r['status'] == '需人工' for r in table['rows']))

    def test_unlocated_row_keeps_section_order(self):
        missing, later = row(drug='药甲'), row(drug='药乙', start=110, end=140)
        missing['source_spans'] = []
        table = self.merge([[missing], [later]])
        self.assertEqual([r['cells']['药名'] for r in table['rows']], ['药甲', '药乙'])
