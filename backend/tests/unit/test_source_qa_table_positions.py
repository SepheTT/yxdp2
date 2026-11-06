"""Real OCR regressions through hydration → reader → Source QA (no DB/LLM)."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from app.services import document_retrieval_gateway as gateway
from app.services import document_source_reading_service as reading
from app.services import source_qa_contract as contract, source_qa_model_view as view, source_qa_service as qa
from app.services.document_retrieval_projection_service import build_table_row_context, render_table_row
from app.services.document_version_scope_service import CanonicalDocumentScope
from app.services.source_qa_table_view import table_view
from backend.tests.unit.test_document_source_reading_service import _medical_context

FIXTURE = Path(__file__).parents[1] / 'fixtures/source_qa_table_positions_real_ir.json'


def fixture_sources(case, *, whole=True):
    ir = json.loads(FIXTURE.read_text())[case]
    exact = CanonicalDocumentScope(ir['source_document_id'], ir['parse_run_id'], 'projection')
    tables = {t['table_id']: t for t in ir['tables']}
    cells = {c['cell_id']: c for c in ir['table_cells']}
    raw = []
    for row in ir['table_rows']:
        table = tables[row['table_id']]
        text = render_table_row(table, row, cells)
        raw.append(dict(kb_chunk_id=row['row_id'], doc_id=exact.doc_id, parse_run_id=exact.active_parse_run_id,
            projection_id=exact.active_projection_id,
            source_unit_id=row['row_id'], source_unit_type='table_row', page_no=table['page_no'],
            paragraph_id=f"table:{row['table_id']}:row:{row['row_id']}", evidence_text=text,
            evidence_text_hash=reading._text_hash(text), structural_ref=dict(unit_kind='table_row',
                table_id=row['table_id'], row_id=row['row_id'], cell_ids=row['cell_ids'],
                paired_structure_hash=table['structure_html_hash'])))
    with patch.object(gateway, 'load_document_ir_view', return_value={'source_document_id':exact.doc_id, 'document_ir':ir}):
        gateway._hydrate_structural_refs(object(), raw)
    gateway._freeze_public_structural_refs(raw)
    units = [reading._candidate_from_row(context=_medical_context(), exact=exact, row=r, unit_ref='') for r in raw]
    for unit in units:
        unit['_whole_document_view'] = whole
    frozen = contract.freeze(question='读取表格各列', actor='u', session_id='s', history=[], scope={},
        context={'documents':[{'source_document_id':exact.doc_id}]})
    sources = {}
    qa.admit_units(frozen, sources, units)
    return ir, frozen, sources


def payload(frozen, sources):
    return json.loads(qa.generation_messages(frozen, sources, [], None, False)[0][1]['content'])


def find_row(shown, text):
    return next(s for s in shown['sources'] if any(v == text for _, v in s.get('row', {}).get('cells', [])))


class RealTablePositionTests(unittest.TestCase):
    def test_original_model_inputs_reproduce_the_loss_of_blank_column(self):
        fixtures = json.loads(FIXTURE.read_text())
        for case, expected in [('F07',3),('F04',5),('F13',4),('F14',6)]:
            old = fixtures[case]['original_model_view']
            ids = old['source']['row']['unlabelled_cells']
            self.assertEqual(len(ids), expected)
            self.assertTrue(all(old['table']['columns'][i-1] for i in ids))
        old = fixtures['F07']['original_model_view']
        self.assertEqual([old['table']['columns'][i-1] for i in old['source']['row']['unlabelled_cells']][:2],
                         ['心脏疾病','心动过速,心悸'])

    def test_f07_physical_columns_and_unknown_continuation(self):
        _, frozen, sources = fixture_sources('F07')
        shown = payload(frozen, sources)
        heart = find_row(shown, '心脏疾病')
        self.assertEqual(heart['row']['cells'], [[1,'心脏疾病'], [2,'空'], [3,'心动过速,心悸'],
            [4,'心律失常(例如心房颤动、室上性心动过速、期外收缩)。心肌缺血']])
        self.assertEqual(heart['row']['blank_columns'], [2])
        # Positional reconstruction under the first fragment's candidate C3.
        # It is NOT evidence that the independent continuation shares headers.
        values = [v for s in shown['sources'] for c,v in s['row']['cells']
                  if c == 3 and v not in {'空', '常见'}]
        self.assertEqual(values, ['低血钾症','心动过速,心悸','肌肉痉挛'])
        first, second = shown['tables']
        self.assertEqual(dict(first['column_paths'])[3], ['常见'])
        self.assertEqual(dict(first['column_paths'])[4], ['未知(不能从已有数据中计算得出)*'])
        self.assertNotEqual(second['column_paths'], first['column_paths'])
        self.assertEqual(second['continuation'], 'unconfirmed_do_not_borrow_headers')
        self.assertIn('列归属不确定', second['header_notice'])

    def test_f04_b_row_maps_r3_r4_without_shift(self):
        _, frozen, sources = fixture_sources('F04')
        shown = payload(frozen, sources); row = find_row(shown, '七叶皂苷钠B')
        columns = dict(shown['tables'][row['table']-1]['column_paths'])
        values = dict(row['row']['cells'])
        self.assertEqual((columns[4],values[4]), (['$R_3$'],'$-COCH_3$'))
        self.assertEqual((columns[5],values[5]), (['$R_4$'],'-H'))
        self.assertEqual(shown['tables'][0]['header_rows'][0]['cells'][0], [1,'空'])
        self.assertEqual(shown['tables'][0]['header_status'], 'first_rows_candidate')

    def test_f13_grouped_subvalues_and_full_candidate_path_are_preserved(self):
        _, frozen, sources = fixture_sources('F13')
        shown = payload(frozen, sources); table = shown['tables'][0]
        self.assertEqual(dict(table['column_paths'])[3], ['服药时间','胆结石','晚'])
        self.assertEqual(dict(table['column_paths'])[4], ['服药时间','胆汁淤积性肝病','早 中 晚'])
        self.assertEqual(find_row(shown,'60kg')['row']['cells'], [[1,'60kg'],[2,'2粒'],[3,'2'],[4,'1 - 1']])
        self.assertEqual(find_row(shown,'100kg')['row']['cells'][-1], [4,'1 1 2'])
        self.assertEqual(len(table['header_rows']), 3)

    def test_f14_individual_subcolumns_are_explicit(self):
        _, frozen, sources = fixture_sources('F14')
        shown = payload(frozen, sources); paths = dict(shown['tables'][0]['column_paths'])
        self.assertEqual([paths[c] for c in (4,5,6)],
            [['服药时间','胆汁淤积性肝病',t] for t in ('早','中','晚')])
        self.assertEqual(find_row(shown,'100kg')['row']['cells'], [[1,'100kg'],[2,'4粒'],[3,'4'],[4,'1'],[5,'1'],[6,'2']])
        self.assertEqual(find_row(shown,'60kg')['row']['cells'][-3:], [[4,'1'],[5,'-'],[6,'1']])

    def test_top_k_single_row_gets_same_table_header_context_as_whole_read(self):
        _, frozen, sources = fixture_sources('F14', whole=False)
        selected = {'S1': next(u for u in sources.values() if '100kg' in u['text'])}
        shown = payload(frozen, selected)
        self.assertEqual(len(shown['sources']), 1)
        self.assertEqual(shown['sources'][0]['row']['cells'][-3:], [[4,'1'],[5,'1'],[6,'2']])
        self.assertEqual(dict(shown['tables'][0]['column_paths'])[6], ['服药时间','胆汁淤积性肝病','晚'])
        self.assertFalse(shown['tables'][0]['header_context_citable'])

    def test_authority_and_legacy_views_are_unchanged(self):
        for case in ('F04','F07','F13','F14'):
            with self.subTest(case=case):
                ir, frozen, sources = fixture_sources(case)
                saved = copy.deepcopy(sources)
                for authority in sources.values():
                    ref = authority['structural_ref']; row_id = ref['row_id']
                    table = next(t for t in ir['tables'] if t['table_id'] == ref['table_id'])
                    rows = [r for r in ir['table_rows'] if r['table_id'] == table['table_id']]
                    row = next(r for r in rows if r['row_id'] == row_id)
                    ctx = build_table_row_context(table,row,rows,{c['cell_id']:c for c in ir['table_cells']})
                    self.assertEqual(authority['text'], ctx['rendered_text'])
                    self.assertEqual(authority['evidence_text_hash'], ctx['rendered_text_hash'])
                    baseline = ir['baseline_authority_hashes'][row_id]
                    self.assertEqual(authority['evidence_text_hash'], baseline['composite'])
                    self.assertEqual(authority['projection_evidence_text_hash'], baseline['projection'])
                    self.assertEqual(authority['projection_evidence_text_hash'], reading._text_hash(authority['projection_evidence_text']))
                    self.assertEqual(ref['table_context_binding']['display'], ctx['display'])
                payload(frozen, sources)
                old = {**frozen, 'model_view_policy':view.VERSION_V4}
                old_view = payload(old, sources)
                stripped = copy.deepcopy(sources)
                for authority in stripped.values():
                    authority.pop('_table_model_view')
                self.assertEqual(old_view, payload(old, stripped))
                self.assertEqual(sources, saved)


def simple_table():
    table = {'table_id':'t','column_count':3,'header_rows_json':[1]}
    rows = [dict(table_id='t',row_id=f'r{i}',row_index=i,cell_ids=[f'c{i}{j}' for j in (1,2,3)]) for i in (1,2,3)]
    cells = {f'c{i}{j}':dict(table_id='t',row_id=f'r{i}',cell_id=f'c{i}{j}',row_index=i,
        column_index=j,rowspan=1,colspan=1,text=value)
        for i,values in enumerate([['组','项目','结果'],['A','','是'],['B','空','否']],1)
        for j,value in enumerate(values,1)}
    return table,rows,cells


class GenericTablePositionTests(unittest.TestCase):
    def build(self, table, rows, cells, row_index=1):
        row = rows[row_index]
        return table_view(table,row,rows,cells,build_table_row_context(table,row,rows,cells))

    def test_blank_has_column_and_literal_empty_marker_is_distinguishable(self):
        t,rs,cs = simple_table(); result = self.build(t,rs,cs)
        self.assertEqual(result['display']['target_row']['cells'], [[1,'A'],[2,'空'],[3,'是']])
        self.assertEqual(result['display']['target_row']['blank_columns'], [2])
        literal = self.build(t,rs,cs,2)['display']['target_row']
        self.assertEqual(literal['cells'][1], [2,'空']); self.assertNotIn('blank_columns',literal)

    def test_missing_slot_is_not_misrepresented_as_source_blank(self):
        t,rs,cs = simple_table(); del cs['c22']
        row = self.build(t,rs,cs)['display']['target_row']
        self.assertEqual(row['cells'][1], [2,'未识别']); self.assertNotIn('blank_columns',row)

    def test_unrecognized_empty_cell_is_not_a_source_blank(self):
        t,rs,cs = simple_table(); cs['c22']['cell_value_state']='parse_unknown'
        row = self.build(t,rs,cs)['display']['target_row']
        self.assertEqual(row['cells'][1], [2,'未识别']); self.assertNotIn('blank_columns',row)

    def test_empty_display_does_not_remove_authority_raw_row_fallback(self):
        t,rs,cs = simple_table()
        for j in (1,2,3): cs[f'c2{j}']['text']=''
        rs[1]['text']='识别行的原文回退'
        context = build_table_row_context(t,rs[1],rs,cs)
        model = table_view(t,rs[1],rs,cs,context)
        source = dict(citation='S1',text=context['rendered_text'],source_type='table_row',
            table_semantics=context,_table_model_view=model,_model_table_key=('d','p','v','t'))
        shown = view.compact_payload({'sources':[source],'reading_scope':[]},version=view.VERSION)
        self.assertIn('识别行的原文回退',shown['sources'][0]['text'])
        self.assertEqual(shown['sources'][0]['row']['cells'],[[1,'空'],[2,'空'],[3,'空']])

    def test_headerless_table_exposes_first_row_as_candidate_only(self):
        t,rs,cs = simple_table(); t['header_rows_json'] = []
        columns = self.build(t,rs,cs)['columns']
        self.assertEqual(columns['header_status'],'first_rows_candidate')
        self.assertEqual(dict(columns['column_paths'])[2], ['项目'])
        self.assertIn('列名未知',columns['header_notice'])
        self.assertIn('不得借用其他表头',columns['header_notice'])

    def test_bound_header_path_keeps_all_levels_and_excludes_row_axis(self):
        t,rs,cs = simple_table()
        cs['c23']['header_path_json'] = [dict(text='层1',axis='column'),dict(text='层2',axis='column'),dict(text='A',axis='row')]
        columns = self.build(t,rs,cs)['columns']
        self.assertEqual(dict(columns['column_paths'])[3],['层1','层2'])
        self.assertEqual(columns['header_status'],'bound_headers')

    def test_partial_header_cell_path_does_not_hide_deeper_data_path(self):
        t,rs,cs = simple_table()
        cs['c13']['header_path_json'] = [dict(text='层1',axis='column')]
        cs['c23']['header_path_json'] = [dict(text='层1',axis='column'),dict(text='层2',axis='column')]
        self.assertEqual(dict(self.build(t,rs,cs)['columns']['column_paths'])[3],['层1','层2'])

    def test_partial_binding_does_not_promote_other_first_row_values(self):
        t,rs,cs = simple_table(); t['header_rows_json']=[]
        cs['c23']['header_path_json'] = [dict(text='已绑定',axis='column')]
        columns = self.build(t,rs,cs)['columns']
        self.assertEqual(columns['column_paths'],[[1,[]],[2,[]],[3,['已绑定']]])
        self.assertIn('列名未知',columns['header_notice'])

    def test_row_header_flags_are_not_promoted_to_column_names(self):
        t,rs,cs = simple_table(); t['header_rows_json']=[]
        cs['c21']['is_header']=True
        columns = self.build(t,rs,cs)['columns']
        self.assertEqual(columns['header_status'],'first_rows_candidate')
        self.assertEqual(dict(columns['column_paths'])[1],['组'])

    def test_incomplete_geometry_falls_back_instead_of_breaking_retrieval(self):
        t,rs,cs = simple_table()
        ctx = build_table_row_context(t,rs[1],rs,cs)
        no_row_index = [dict(r) for r in rs]; no_row_index[0].pop('row_index')
        self.assertIsNone(table_view(t,rs[1],no_row_index,cs,ctx))
        bad_cell = copy.deepcopy(cs); bad_cell['c22']['column_index'] = None
        self.assertIsNone(table_view(t,rs[1],rs,bad_cell,ctx))
        self.assertIsNotNone(table_view(t,rs[1],rs,cs,ctx))

    def test_spans_restore_origin_and_inherited_values_in_context_rows(self):
        t,rs,cs = simple_table(); cs['c21'].update(rowspan=2,colspan=2)
        for cid in ('c22','c31','c32'): del cs[cid]
        # Force a positional context row to exercise the same renderer.
        ctx = build_table_row_context(t,rs[2],rs,cs)
        ctx['display']['context_rows'] = [dict(row_id='r2',cells=[],relationship='position_only')]
        result = table_view(t,rs[2],rs,cs,ctx)['display']
        self.assertEqual(result['target_row']['cells'][:2],[[1,'A'],[2,'A']])
        self.assertEqual(result['target_row']['spans'],[[1,2,1,2,2],[2,2,1,2,2]])
        self.assertEqual(result['context_rows'][0]['spans'],[[1,2,1,2,2],[2,2,1,2,2]])
        self.assertEqual(result['context_rows'][0]['relationship'],'position_only')

    def test_only_existing_projection_continuation_binding_is_acknowledged(self):
        t,rs,cs = simple_table(); t['_continuation_source_table_id']='prior'
        self.assertEqual(self.build(t,rs,cs)['columns']['continuation'],'projection_bound')

    def test_fused_sequence_suppression_still_applies(self):
        _, frozen, sources = fixture_sources('F04')
        sources = {'S1':sources['S1']}
        sources['S1']['structural_ref']['table_context_binding']['relation_status']='row_key_conflict'
        shown = payload(frozen,sources)
        self.assertNotIn('tables',shown)
        self.assertIn('不能确认对象与条件', shown['sources'][0]['text'])
        self.assertNotIn('七叶皂苷', json.dumps(shown,ensure_ascii=False))
