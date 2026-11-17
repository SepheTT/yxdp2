"""PDF source-only contracts. Offline; no OCR, model or patient database."""
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from app.services.patient_record_table_rows import physical_rows
from app.services.patient_record_pdf_table_headers import bind_headers, row_fields
from app.services.patient_record_pdf_source_rows import enumerate_source_rows, load_material
from app.services.patient_record_search import physical_text


def mapping(typ='医嘱单（长期）'):
    return dict(version='fixture/1', document_types=[typ], header_labels=['医生', '护士', '签名', '起始', '停止', '日期', '时间'],
                field_bindings=dict(order_text=[['医嘱内容'], ['长期医嘱'], ['临时医嘱']],
                    start_date=[['起始', '日期']], stop_date=[['停止', '日期']]))


def unit(html, uid='u', page=1):
    return dict(unit_id=uid, page_no=page, order_index=0, unit_type='table', full_text='unrelated full_text',
                table_ref=dict(raw_structure=dict(html=html)), structure_defect=False,
                recognition='ocr', table_recognition='ocr', content={}, source=dict(method='ocr'))


HEADER = ('<tr><td colspan="2">起始</td><td rowspan="2">长期医嘱</td>'
          '<td colspan="2">停止</td></tr><tr><td>日期</td><td>时间</td><td>日期</td><td>时间</td></tr>')
DATA = '<tr><td>2026.01.01</td><td>10:00</td><td>未知品名40mg😀</td><td></td><td></td></tr>'


def material(*units):
    units = list(units or [unit('<table>'+HEADER+DATA+'</table>')])
    pages = sorted({u['page_no'] for u in units})
    return dict(version_id='v', parse_run_id='p', file_sha256='f', structure_id='s', structure_sha256='h',
        source_kind='pdf', status='active', original_verified=True, directory_complete=True,
        pages=[dict(page_no=p, status='success', artifact_sha256='page'+str(p), selected_source='ocr') for p in pages],
        documents=[dict(document_id='s:d', document_type='医嘱单（长期）', start_page=min(pages),
                        end_page=max(pages), unit_ids=[u['unit_id'] for u in units])], units=units)


class PhysicalRowsTests(unittest.TestCase):
    def test_reader_spans_unicode_and_multi_line_cell_equal_canonical_tool(self):
        from app.services.patient_record_tools import physical_table_rows
        u = unit('<table>'+HEADER+DATA.replace('40mg', '40mg\n第二行')+DATA+'</table>')
        table = physical_rows(u)
        text = physical_text(u, 'table_text')
        canonical = physical_table_rows(u, text, 'table_text', 0, len(text), '')
        self.assertEqual([(r['row_no'], r['char_start'], r['char_end']) for r in table['rows']],
                         [(r['row_no'], r['start'], r['end']) for r in canonical])
        for row in table['rows']:
            for cell in row['anchors']:
                self.assertEqual(text[cell['char_start']:cell['char_end']], cell['text'])
        self.assertNotEqual(text, u['full_text'])

    def test_complete_native_and_html_not_500_row_ui_projection(self):
        for native in (False, True):
            u = unit('<table>'+'<tr><td>x</td></tr>'*505+'</table>')
            if native:
                u['table_ref']['raw_structure'] = {'rows':[['x']]*505}
            self.assertEqual(len(physical_rows(u)['rows']), 505)

    def test_partial_continuation_is_not_a_complete_physical_row(self):
        from app.services.patient_record_tools import physical_table_rows
        u=unit('<table><tr><td>'+('甲😀'*3000)+'</td></tr></table>')
        text=physical_text(u,'table_text')
        self.assertEqual(physical_table_rows(u,text,'table_text',0,2000,''),[])
        row=physical_rows(u)['rows'][0]
        full=physical_table_rows(u,text,'table_text',0,len(text),'')
        self.assertEqual((row['char_start'],row['char_end']),(full[0]['start'],full[0]['end']))

    def test_legacy_wrapper_preserves_native_priority_and_existing_projection(self):
        from app.services.patient_record_medication_projection import order_rows_from_transcription
        s=material()
        u=s['units'][0]
        u['table_ref']['raw_structure']['rows']=[['日期','时间','医嘱内容','医师','执行','护士'],
                                                   ['2026-01-01','10:00','旧入口','医','执行时刻','护']]
        rows,_=order_rows_from_transcription(s)
        self.assertEqual(rows[0]['name_raw'],'旧入口')
        # New adapter follows physical_text's HTML representation instead.
        self.assertEqual(physical_rows(u)['rows'][-1]['cells'][2],'未知品名40mg😀')

    def test_exact_native_geometry_proves_spans_without_fill_down(self):
        u = unit('')
        u['table_ref']['raw_structure'] = dict(rows=[['起始', None, '停止'], ['日期', '时间', '日期'],
            ['2026-01-01', '10:00', '']], row_count=3, col_count=3,
            cells=[[0,0,2,1],[2,0,3,1]]+[[c,r,c+1,r+1] for r in (1,2) for c in range(3)])
        t = physical_rows(u)
        h = bind_headers(t, mapping())
        self.assertTrue(t['native_geometry_verified'])
        self.assertEqual(h['fields']['start_date']['column'], 0)
        self.assertEqual(h['fields']['stop_date']['column'], 2)
        self.assertEqual(row_fields(t['rows'][2], h)[2]['stop_date'], 'empty_cell')

    def test_explicit_rowspan_keeps_original_cell_anchor(self):
        t = physical_rows(unit('<table><tr><td rowspan="2">shared</td><td>a</td></tr>'
                               '<tr><td>b</td></tr></table>'))
        self.assertEqual(t['rows'][1]['slots'][0]['row_no'], 0)
        self.assertEqual(t['rows'][1]['cells'], ['b'])
        self.assertIs(t['rows'][0]['slots'][0], t['rows'][1]['slots'][0])

    def test_invalid_topology_has_explicit_gap(self):
        s = material(unit('<table><tr><td rowspan="9">x</td></tr></table>'))
        result = enumerate_source_rows(s, [mapping()])
        self.assertFalse(result['complete'])
        self.assertEqual(len(result['all_rows']), 1)
        self.assertFalse(result['all_rows'][0]['verified'])

    def test_invalid_span_and_cellless_html_row_cannot_silently_complete(self):
        for html in ('<tr><td colspan="0">x</td></tr>', '<tr><td rowspan="999">x</td></tr>',
                     '<tr></tr><tr><td>x</td></tr>'):
            result=enumerate_source_rows(material(unit('<table>'+html+'</table>')),[mapping()])
            self.assertFalse(result['complete'])
            self.assertEqual(len(result['objects']),1)

    def test_native_declared_missing_row_is_a_coverage_gap(self):
        u=unit('');u['table_ref']['raw_structure']=dict(rows=[['x']],row_count=2,col_count=1)
        result=enumerate_source_rows(material(u),[mapping()])
        self.assertFalse(result['complete'])
        self.assertEqual(len(result['all_rows']),1)


class HeaderTests(unittest.TestCase):
    def test_multilevel_start_stop_execution_are_not_interchangeable(self):
        html = ('<tr><td colspan="2">起始</td><td rowspan="2">临时医嘱</td>'
                '<td colspan="2">执行</td></tr><tr><td>日期</td><td>时间</td><td>时间</td><td>签名</td></tr>')
        m = mapping()
        m['field_bindings']['execution'] = [['执行', '时间']]
        h = bind_headers(physical_rows(unit('<table>'+html+'</table>')), m)
        self.assertEqual({f:b['column'] for f,b in h['fields'].items()}, dict(order_text=2,start_date=0,execution=3))
        self.assertEqual(h['unresolved']['stop_date'], 'header_not_found')

    def test_page_title_does_not_bind_order_column(self):
        t = physical_rows(unit('<table><tr><td colspan="4">长期医嘱</td></tr>'+DATA+'</table>'))
        h = bind_headers(t, mapping())
        self.assertNotIn('order_text', h['fields'])
        self.assertNotIn(0, h['header_rows'])

    def test_ambiguous_dates_and_unknown_template_retain_rows(self):
        m = mapping()
        m['field_bindings']['date'] = [['日期']]
        result = enumerate_source_rows(material(), [m])
        self.assertIn('date', result['all_rows'][0]['verification']['unresolved_fields'])
        unknown = enumerate_source_rows(material(unit('<table><tr><td>怪表头</td><td>甲</td></tr></table>')), [m])
        self.assertEqual(len(unknown['objects']), 1)
        self.assertEqual(unknown['decisions'][0]['status'], 'unknown')

    def test_flat_native_header_binds_without_borrowing_a_parent_from_another_page(self):
        m=mapping()
        m['header_labels'].append('执行者签名')
        m['field_bindings'].update(start_date=[['起始','日期'],['日期']],
                                   execution=[['执行','时间'],['执行时间']])
        t=physical_rows(unit('<table><tr><td>日期</td><td>时间</td><td>医嘱内容</td><td>执行时间</td>'
                            '<td>执行者签名</td></tr></table>'))
        h=bind_headers(t,m)
        self.assertEqual(h['fields']['start_date']['column'],0)
        self.assertEqual(h['fields']['execution']['column'],3)
        self.assertNotIn('stop_date',h['fields'])

    def test_spec_is_not_dose(self):
        m = dict(version='1',document_types=['费用清单'],field_bindings=dict(spec=[['规格']],dose=[['单次剂量']]))
        t = physical_rows(unit('<table><tr><td>项目</td><td>规格</td></tr><tr><td>甲</td><td>40mg</td></tr></table>'))
        m['header_labels'] = ['项目']
        h = bind_headers(t, m)
        values, _, gaps = row_fields(t['rows'][1], h)
        self.assertEqual(values, dict(spec='40mg'))
        self.assertEqual(gaps['dose'], 'header_not_found')


class SourceRowsTests(unittest.TestCase):
    def test_unknown_names_blank_dates_and_real_duplicates_never_disappear(self):
        s = material(unit('<table>'+HEADER+DATA+DATA.replace('2026.01.01','')+DATA+'</table>'))
        result = enumerate_source_rows(s, [mapping()])
        self.assertTrue(result['complete'])
        self.assertEqual(len(result['objects']), 3)
        self.assertEqual(len({r['row_id'] for r in result['all_rows']}), 3)
        self.assertEqual(result['counts']['PDF_TABLE_ROW']['excluded'], 2)  # just headers
        self.assertTrue(all(d['status']=='unknown' for d in result['decisions'][2:]))
        self.assertEqual(result['all_rows'][0]['raw_fields']['order_text'], '未知品名40mg😀')
        self.assertNotIn('dose', result['all_rows'][0]['raw_fields'])
        self.assertTrue(result['all_rows'][0]['verified'])
        self.assertEqual(result['all_rows'][0]['verification']['field_alignment']['start_date'],'source_aligned')
        self.assertIn('stop_date',result['all_rows'][0]['verification']['unresolved_fields'])

    def test_no_cross_page_group_merge_or_value_inheritance(self):
        s = material(unit('<table>'+HEADER+DATA.replace('40mg😀','40mg┓')+'</table>'),
                     unit('<table>'+HEADER+DATA.replace('40mg😀','40mg┛')+'</table>', uid='u2', page=2))
        result = enumerate_source_rows(s, [mapping()])
        self.assertEqual(result['rows_before_merge'], 2)
        self.assertEqual(result['objects_after_merge'], 2)
        self.assertTrue(all('group_id' not in r for r in result['all_rows']))

    def test_every_physical_row_gets_a_decision_with_locator(self):
        s = material(unit('<table>'+HEADER+DATA+'<tr><td></td><td></td><td></td><td></td><td></td></tr></table>'))
        result = enumerate_source_rows(s, [mapping()])
        self.assertEqual(len(result['decisions']), 4)
        self.assertEqual(result['decisions'][-1]['reason'], 'empty_physical_row')
        self.assertTrue(all(d['source']['representation']=='table_text' for d in result['decisions']))
        self.assertTrue(all(not d['source']['citation_eligible'] for d in result['decisions']))

    def test_replay_and_identity_drift_parse_page_mapping_directory_and_source(self):
        s, m = material(), [mapping()]
        frozen = enumerate_source_rows(s, m)
        self.assertEqual(frozen, enumerate_source_rows(deepcopy(s), deepcopy(m), expected_identity=frozen['identity']))
        for key in ('file_sha256', 'parse_run_id', 'structure_id', 'structure_sha256'):
            altered = deepcopy(s); altered[key] += 'changed'
            with self.assertRaisesRegex(ValueError, 'identity_changed'):
                enumerate_source_rows(altered,m,expected_identity=frozen['identity'])
        for mutate in (lambda s:s['pages'][0].update(artifact_sha256='new'),
                       lambda s:s['pages'][0].update(selected_source='text_layer'),
                       lambda s:s['documents'][0].update(document_id='other'),
                       lambda s:s['units'][0]['table_ref']['raw_structure'].update(html='<table></table>')):
            altered=deepcopy(s); mutate(altered)
            with self.assertRaisesRegex(ValueError, 'identity_changed'):
                enumerate_source_rows(altered,m,expected_identity=frozen['identity'])
        changed = deepcopy(m); changed[0]['version']='2'
        with self.assertRaisesRegex(ValueError, 'identity_changed'):
            enumerate_source_rows(s,changed,expected_identity=frozen['identity'])

    def test_row_identity_is_independent_of_mapping_and_object_name(self):
        s = material()
        first = enumerate_source_rows(s, [mapping()])
        changed = mapping(); changed['field_bindings'] = dict(other=[['长期医嘱']])
        second = enumerate_source_rows(s, [changed])
        self.assertEqual(next(r['row_id'] for r in first['all_rows'] if r['sources'][0]['row_no']==2),
                         next(r['row_id'] for r in second['all_rows'] if r['sources'][0]['row_no']==2))

    def test_missing_page_or_table_cannot_be_empty_success(self):
        for change in ('no_table', 'missing_page', 'failed_page'):
            s = material()
            if change=='no_table': s['units']=[]
            if change=='missing_page': s['pages']=[]
            if change=='failed_page': s['pages'][0]['status']='failed'
            result = enumerate_source_rows(s, [mapping()])
            self.assertFalse(result['complete'])
            self.assertTrue(result['coverage_gaps'])

    def test_revoke_status_cannot_replay_as_success(self):
        s = material();s['status']='voided'
        result=enumerate_source_rows(s,[mapping()])
        self.assertFalse(result['complete'])
        self.assertFalse(result['all_rows'][0]['verified'])
        # Authorization itself belongs to run_context.revalidate in stage 2.

    def test_unselected_source_or_reference_only_values_are_not_verified(self):
        for mode in ('unselected','reference_only'):
            s=material()
            if mode=='unselected':s['units'][0]['source']['method']='text_layer'
            else:
                raw=s['units'][0]['table_ref'].pop('raw_structure')
                s['units'][0]['table_ref']['ocr_structure_reference']=dict(raw_structure=raw,values_authoritative=False)
            result=enumerate_source_rows(s,[mapping()])
            self.assertFalse(result['all_rows'][0]['verified'])
            self.assertTrue(result['all_rows'][0]['verification']['quality_flags'])

    def test_wrong_page_is_an_explicit_gap_and_cannot_verify_fields(self):
        s=material();s['units'][0]['page_no']=99
        result=enumerate_source_rows(s,[mapping()])
        self.assertFalse(result['complete'])
        self.assertFalse(result['all_rows'][0]['verified'])

    def test_model_free_reading_projection_replaces_linked_block_and_ignores_other_source(self):
        from app.services.patient_record_reading import page_reading_view
        table=unit('<table>'+HEADER+DATA+'</table>')
        table.update(quality={},usage_restrictions=[],coordinates={})
        table['source'].update(collection='tables',page_no=1,raw_response_page_no=1)
        table['content']=dict(table_id='t')
        block=deepcopy(table);block.update(unit_id='block',unit_type='text');block['source']['collection']='blocks'
        block['content']=dict(block_id='t')
        other=deepcopy(block);other['unit_id']='other';other['source']['method']='text_layer'
        view=page_reading_view(dict(page_no=1,selected_source='ocr',raw_response_page_no=1),[block,table,other])
        self.assertEqual([u['unit_id'] for u in view['units']],['u'])
        result=enumerate_source_rows(material(*view['units']),[mapping()])
        self.assertEqual(len(result['objects']),1)

    def test_field_sources_follow_explicit_rowspan_but_not_blank_cells(self):
        s=material(unit('<table><tr><th>名称</th><th>数值</th></tr>'
                        '<tr><td rowspan="2">项目甲</td><td>1</td></tr><tr><td>2</td></tr>'
                        '<tr><td></td><td>3</td></tr></table>'))
        m=dict(version='1',document_types=['医嘱单（长期）'],field_bindings=dict(name=[['名称']],value=[['数值']]))
        r=enumerate_source_rows(s,[m])['all_rows']
        self.assertEqual(r[1]['field_sources']['name'][0]['row_no'],1)
        self.assertEqual(r[1]['raw_fields']['name'],'项目甲')
        self.assertNotIn('name',r[2]['raw_fields'])
        self.assertEqual(r[2]['verification']['unresolved_fields']['name'],'empty_cell')

    def test_load_rejects_voided_or_changed_live_parse_before_any_material_read(self):
        version=dict(version_id='v',parse_run_id='old',file_id='f',document_id='d',file_sha256='h')
        live=dict(version,parse_run_id='new',source_kind='pdf',status='active')
        with patch('app.core.database.fetch_one',return_value=live):
            with self.assertRaisesRegex(ValueError,'identity_changed'):
                load_material(object(),version,[mapping()])
        live['status']='voided'
        with patch('app.core.database.fetch_one',return_value=live):
            with self.assertRaisesRegex(ValueError,'version_unavailable'):
                load_material(object(),version,[mapping()])

    def test_same_generic_envelope_for_three_objects(self):
        for typ, header, value in [('医嘱单（长期）','医嘱内容','未知对象'),
                                   ('费用清单','项目名称','护理费'),('检验报告','检验项目','钾')]:
            s = material(unit(f'<table><tr><th>{header}</th><th>数值</th></tr>'
                              f'<tr><td>{value}</td><td>4.0</td></tr></table>'))
            s['documents'][0]['document_type']=typ
            m=dict(version='1',document_types=[typ],field_bindings=dict(name=[[header]],missing=[['没有这个字段']]))
            result=enumerate_source_rows(s,[m])
            self.assertTrue(result['complete'])
            self.assertEqual(len(result['objects']),1)
            r=result['all_rows'][0]
            self.assertEqual(r['data_type'],'PDF_TABLE_ROW')
            self.assertEqual(r['raw_fields']['name'],value)
            self.assertIn('missing',r['verification']['unresolved_fields'])
            self.assertNotIn('drug_name',r['raw_fields'])

    def test_real_deidentified_charge_and_lab_fragments_and_missing_fields(self):
        fixture=json.loads((Path(__file__).parents[1]/'fixtures/pdf_source_rows/deidentified_table_fragments.json').read_text())
        for kind,typ,bindings in [('charge','费用清单',dict(name=[['项目名称']],quantity=[['数量']],amount=[['金额（元）']])),
                                  ('lab','检验报告',dict(name=[['名称']],value=[['结果']],unit=[['单位']]))]:
            rows=fixture[kind]['rows']
            for negative in (False,True):
                u=unit('');u['table_ref']['raw_structure']=dict(rows=rows)
                s=material(u);s['documents'][0]['document_type']=typ
                # Lab fragment came from unselected reference OCR, not the authoritative
                # reading projection. This test establishes binding, not lab readiness.
                if kind=='lab':s['original_verified']=False
                m=dict(version='fragment/1',document_types=[typ],header_labels=rows[0],field_bindings=deepcopy(bindings))
                if negative:m['field_bindings']['absent']=[['不存在的字段']]
                result=enumerate_source_rows(s,[m])
                self.assertEqual(len(result['all_rows']),1)
                r=result['all_rows'][0]
                if negative:self.assertIn('absent',r['verification']['unresolved_fields'])
                if kind=='charge':self.assertEqual(r['raw_fields']['name'],rows[1][0])
                else:
                    self.assertEqual(r['verification']['unresolved_fields']['name'],'ambiguous_header')
                    self.assertFalse(r['verified'])
        # A single real panel fragment binds with the same core; the full
        # two-panel physical row above must remain ambiguous, never split by guess.
        u=unit('');u['table_ref']['raw_structure']=dict(rows=[r[:4] for r in fixture['lab']['rows']])
        t=physical_rows(u)
        m=dict(field_bindings=dict(name=[['名称']],value=[['结果']],unit=[['单位']]),header_labels=['参考范围'])
        values,_,unknown=row_fields(t['rows'][1],bind_headers(t,m))
        self.assertEqual(values['name'],fixture['lab']['rows'][1][0])
        self.assertEqual(values['value'],fixture['lab']['rows'][1][1])
        self.assertFalse(unknown)

    def test_input_not_mutated_and_duplicate_owner_cannot_double_count(self):
        s=material();s['documents'].append({**s['documents'][0],'document_id':'s:other'})
        original=deepcopy(s)
        result=enumerate_source_rows(s,[mapping()])
        self.assertEqual(s,original)
        self.assertFalse(result['complete'])
        self.assertEqual(len(result['all_rows']),1)
        self.assertEqual(result['coverage_gaps'][-1]['code'],'table_multiple_document_owners')


if __name__ == '__main__':
    unittest.main()
