"""Native PDF text/cell objects and protected originals; offline, no model."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from app.services import patient_record_pdf_source_rows as pdf
from app.services import packet_v2_input as inputs
from app.services import packet_v2_required_sources as required
from app.services.packet_fact_preparation import SourceRows
from app.services.record_source_raw_entries import parent_rows
from tests.support import packet_v2 as sample


def declaration(document_type='出院记录', **policy):
    selector = dict(data_types=['PDF_TEXT_ENTRY'], data_sources=[document_type], fields=[],
        typed_body=False, headings=['入院诊断', '出院诊断'], **policy)
    return dict(selections=[dict(data_types=['PDF_TEXT_ENTRY'], name_field='entry_text',
        source_locator=sample.LOC, raw_projection=dict(schema_version='raw-entry-projection/v1',
            split_version='explicit-source-boundaries/v2', description_sha256='a'*64,
            selectors=[selector]))])


def material(texts, document_type='出院记录'):
    units = [dict(unit_id='u'+str(n), page_no=3, order_index=n, unit_type='paragraph',
        full_text=text, source=dict(method='text_layer'), quality={}, usage_restrictions=[])
        for n, text in enumerate(texts)]
    return dict(version_id='v', parse_run_id='p', file_sha256='f', structure_id='s',
        structure_sha256='h', source_kind='pdf', status='active', original_verified=True,
        directory_complete=True, pages=[dict(page_no=3,status='success',artifact_sha256='page',
            selected_source='text_layer')], documents=[dict(document_id='pdf-doc',
            document_type=document_type,start_page=3,end_page=3,unit_ids=[u['unit_id'] for u in units])],
        units=units)


def catalog_declaration():
    from app.services.patient_record_snapshots import authoring_bridge_sources
    source=next(s for s in authoring_bridge_sources(None,user_id=None,is_admin=False)['sources']
        if s['id']=='pdf_diagnosis_entries')
    return dict(selections=[dict(data_types=source['data_types'], name_field=source['name_field'],
        source_locator=sample.LOC, raw_projection=source['raw_projection'])])


class NativePdfTextObjects(unittest.TestCase):
    def test_missing_selection_is_not_a_pdf_opt_in(self):
        for absent in (None, {}, {'pdf_tables': None}, {'selections': []}):
            with self.subTest(declaration=absent):
                self.assertFalse(pdf.supported(absent))
                with self.assertRaises(ValidationError):
                    SourceRows.model_validate(absent)
        for invalid in ({'selections': None}, {'selections': [{'data_types': ['PDF_TEXT_ENTRY']}]}):
            with self.subTest(declaration=invalid), self.assertRaises(ValidationError):
                pdf.supported(invalid)

    def test_old_declaration_adds_no_new_bytes_and_pdf_text_is_explicit(self):
        old = dict(selections=[dict(data_types=['SYNTHETIC'],source_locator=sample.LOC)])
        self.assertEqual(SourceRows.model_validate(old).model_dump(),dict(selections=[dict(
            data_types=['SYNTHETIC'],field_value_sets={},source_locator=sample.LOC)]))
        self.assertTrue(pdf.supported(declaration()))
        self.assertFalse(pdf.supported(old))

    def test_in_unit_headings_keep_literals_qualifiers_and_native_identity(self):
        value = material(['背景说明', '入院诊断：1. 不排除合成甲；2. 既往合成乙', '出院诊断：合成丙'])
        before = deepcopy(value)
        result = pdf.enumerate_declared_source_rows(value,declaration())
        self.assertEqual(value,before)
        self.assertEqual([r['raw_fields']['entry_text'] for r in result['target_rows']],
            ['不排除合成甲','既往合成乙','合成丙'])
        self.assertEqual(len(result['all_rows']),1)
        self.assertTrue(result['complete'])
        coverage_ids={s['row_id'] for c in result['raw_projection_coverage'] for s in c['segments']
            if s['state']!='structural_fragment'}
        self.assertEqual(coverage_ids,{r['row_id'] for r in result['target_rows']})
        self.assertTrue(all(r['source_scope_ids'] for r in result['target_rows']))
        for row in result['target_rows']:
            self.assertEqual(row['raw_identity']['schema_version'],'pdf-raw-source-identity/v1')
            self.assertEqual(row['parent_row_id'],result['all_rows'][0]['row_id'])
            self.assertNotIn('manifest_sha256',row['raw_identity'])
            self.assertIsNone(row['recorded_time_raw'])
            self.assertTrue(all(s['representation']=='full_text' for s in row['sources']))
            self.assertTrue(all(s['source_hash'] for s in row['sources']))
        self.assertEqual(result,pdf.enumerate_declared_source_rows(deepcopy(value),declaration(),
            expected_identity=result['identity']))

    def test_isolated_heading_retains_whole_document_unknown_and_parent_background(self):
        value=material(['病历正文','初步诊断：','合成甲','后续正文'],'入院记录')
        spec=declaration('入院记录',empty_heading_document_unknown=True)
        spec['selections'][0]['raw_projection']['selectors'][0]['headings']=['初步诊断']
        result=pdf.enumerate_declared_source_rows(value,spec)
        self.assertEqual(len(result['objects']),1)
        child=result['target_rows'][0]
        self.assertEqual(child['projection_state'],'unresolved_block')
        self.assertEqual(next(iter(result['objects'].values()))['source_status'],'unknown')
        self.assertEqual({s['unit_id'] for s in child['sources']},{u['unit_id'] for u in value['units']})
        snapshot=dict(objects=[dict(object_id=k,**v) for k,v in result['objects'].items()])
        parents=parent_rows(snapshot,result['all_rows'])
        needed=required.select(snapshot,{},parent_rows=parents)
        self.assertEqual(needed['by_object'][child['row_id']]['reasons'][child['parent_row_id']],['raw_parent_context'])

    def test_clean_numbered_unit_end_does_not_close_the_field(self):
        value=material(['出院诊断：1. 合成甲', '2. 合成乙', '3. 合成丙\n出院情况：恢复',
            '4. 范围外正文'])
        result=pdf.enumerate_declared_source_rows(value,catalog_declaration())
        self.assertEqual([(r['raw_fields']['entry_text'],r['projection_state']) for r in result['target_rows']],
            [('合成甲','candidate_entry'),('合成乙','candidate_entry'),('合成丙','candidate_entry')])
        scopes=[s for s in result['raw_projection_coverage'] if s['declared_object_scope']]
        self.assertEqual(len(scopes),1)
        self.assertEqual([s['unit_id'] for s in scopes[0]['source_fragments']],['u0','u1','u2'])
        self.assertEqual(scopes[0]['source_fragments'][-1]['char_end'],len('3. 合成丙\n'))
        self.assertTrue(all(s['row_id'] in result['objects'] for s in scopes[0]['segments']
            if s['state']!='structural_fragment'))

    def test_cut_off_tail_is_in_the_same_unresolved_object_with_exact_native_offsets(self):
        value=material(['入院诊断：1. 合成', '甲 2. 合成乙', '诊疗经过：范围外'])
        result=pdf.enumerate_declared_source_rows(value,catalog_declaration())
        first,second=result['target_rows']
        self.assertEqual(first['projection_state'],'unresolved_block')
        self.assertEqual(first['raw_fields']['entry_text'],'合成甲')
        self.assertEqual([(s['unit_id'],s['char_start'],s['char_end']) for s in first['sources']],
            [('u0',len('入院诊断：1. '),len('入院诊断：1. 合成')),('u1',0,1)])
        self.assertEqual(second['raw_fields']['entry_text'],'合成乙')
        self.assertEqual(second['projection_state'],'candidate_entry')
        parent=result['all_rows'][0]
        snapshot=dict(objects=[dict(object_id=k,**v) for k,v in result['objects'].items()])
        self.assertEqual(set(parent_rows(snapshot,[parent])),{parent['row_id']})
        units={u['unit_id']:u['full_text'] for u in value['units']}
        intervals={uid:[] for uid in units}
        for scope in result['raw_projection_coverage']:
            literal=''.join(units[s['unit_id']][s['char_start']:s['char_end']]
                for s in scope['source_fragments'])
            self.assertEqual(len(literal),scope['covered_chars'])
            for part in scope['segments']:
                fragments=part['source_fragments']
                self.assertEqual(literal[part['start']:part['end']],''.join(
                    units[s['unit_id']][s['char_start']:s['char_end']] for s in fragments))
                for s in fragments:
                    intervals[s['unit_id']].extend(range(s['char_start'],s['char_end']))
        self.assertEqual({uid:sorted(chars) for uid,chars in intervals.items()},
            {uid:list(range(len(text))) for uid,text in units.items()})

    def test_isolated_heading_and_nested_numbers_preserve_parent_and_each_child(self):
        for body in (
            ['合成甲','（1）合成乙','（2）合成丙'],
            ['1. 合成甲（1）合成乙','（2）合成丙'],
        ):
            with self.subTest(body=body):
                value=material(['前文','初步诊断：',*body,'医师签名：范围外'],'入院记录')
                result=pdf.enumerate_declared_source_rows(value,catalog_declaration())
                self.assertEqual([(r['raw_fields']['entry_text'],r['projection_state'])
                    for r in result['target_rows']],[
                        ('合成甲','candidate_entry'),('合成乙','candidate_entry'),('合成丙','candidate_entry')])

    def test_unproved_continuation_keeps_the_whole_unresolved_scope(self):
        value=material(['出院诊断：1. 合成甲','3. 合成乙','出院医嘱：范围外'])
        result=pdf.enumerate_declared_source_rows(value,catalog_declaration())
        self.assertEqual([(r['raw_fields']['entry_text'],r['projection_state']) for r in result['target_rows']],
            [('1. 合成甲3. 合成乙','unresolved_block')])

    def test_missing_unit_does_not_stitch_unrelated_sources(self):
        value=material(['出院诊断：1. 合成甲','2. 合成乙'])
        value['documents'][0]['unit_ids'].insert(1,'missing')
        result=pdf.enumerate_declared_source_rows(value,catalog_declaration())
        self.assertFalse(result['complete'])
        self.assertEqual([r['raw_fields']['entry_text'] for r in result['target_rows']],['合成甲'])

    def test_keeps_declared_pathology_value_and_treatment_literal(self):
        for value,expected in [
            (material(['病理诊断：合成甲','相邻字段内容'],'病案首页'),'合成甲'),
            (material(['出院诊断：冲击治疗（甲泼尼龙）','出院情况：范围外']),'冲击治疗（甲泼尼龙）'),
        ]:
            with self.subTest(expected=expected):
                result=pdf.enumerate_declared_source_rows(value,catalog_declaration())
                self.assertEqual([r['raw_fields']['entry_text'] for r in result['target_rows']],[expected])

    def test_repeated_native_table_headers_bind_all_physical_value_cells(self):
        value=material([],'病案首页')
        # Existing physical_rows owns table geometry and exact table_text spans.
        rows=[['出院诊断','编码','情况','出院诊断','编码','情况'],
              ['主要诊断：合成甲','','1','合成乙','','2'],
              ['其他诊断：合成丙','','1','合成丁','','2'],
              ['合成戊','','1','','','']]
        unit=dict(unit_id='table',page_no=3,order_index=1,unit_type='table',full_text='非权威备用摘要',
            table_ref=dict(raw_structure=dict(rows=rows,row_count=4,col_count=6,
                cells=[[c,r,c+1,r+1] for r in range(4) for c in range(6)]),
                ocr_structure_reference=dict(values_authoritative=False)),source=dict(method='text_layer'),
            quality={},usage_restrictions=[])
        value['units']=[unit];value['documents'][0]['unit_ids']=['table']
        spec=declaration('病案首页',table_headers=[['出院诊断']],table_header_labels=['编码','情况'])
        spec['selections'][0]['raw_projection']['selectors'][0]['headings']=['主要诊断','其他诊断']
        result=pdf.enumerate_declared_source_rows(value,spec)
        self.assertEqual([r['raw_fields']['entry_text'] for r in result['target_rows']],
            ['合成甲','合成乙','合成丙','合成丁','合成戊'])
        self.assertTrue(all(r['verified'] for r in result['target_rows']))
        self.assertTrue(all(s['representation']=='table_text' for r in result['target_rows'] for s in r['sources']))
        self.assertTrue(all(s['column'] in (0,3) for r in result['target_rows'] for s in r['sources']))

    def test_undeclared_label_inside_scope_cannot_drop_tail_in_three_domains(self):
        from app.services.record_source_raw_entries import partition_text_scopes
        for heading in ('用药条目','收费条目','检验条目'):
            text=heading+'：合成甲\n未经声明的新标签：后续原文'
            scopes=partition_text_scopes(text,dict(headings=[heading]))
            entries=[p for s in scopes for p in s['segments'] if p['state']!='structural_fragment']
            self.assertEqual(len(entries),1)
            self.assertEqual(entries[0]['state'],'unresolved_block')
            self.assertEqual(text[entries[0]['start']:entries[0]['end']],text[len(heading)+1:])

    def test_missing_or_changed_selected_material_never_replays_as_success(self):
        value=material(['出院诊断：合成甲'])
        baseline=pdf.enumerate_declared_source_rows(value,declaration())
        for mutate in (lambda v:v['pages'][0].update(selected_source='ocr'),
                       lambda v:v['units'][0].update(full_text='出院诊断：合成乙'),
                       lambda v:v['documents'][0].update(document_id='other'),
                       lambda v:v['pages'][0].update(artifact_sha256='changed')):
            altered=deepcopy(value);mutate(altered)
            with self.assertRaisesRegex(ValueError,'identity_changed'):
                pdf.enumerate_declared_source_rows(altered,declaration(),expected_identity=baseline['identity'])
        value['units']=[]
        result=pdf.enumerate_declared_source_rows(value,declaration())
        self.assertFalse(result['complete'])
        self.assertTrue(result['coverage_gaps'])

    def test_parent_validation_rejects_native_fragment_and_ownership_tampering(self):
        result=pdf.enumerate_declared_source_rows(material(['出院诊断：合成甲']),declaration())
        snapshot=dict(objects=[dict(object_id=k,**v) for k,v in result['objects'].items()])
        self.assertTrue(parent_rows(snapshot,result['all_rows']))
        for mutate in (lambda m:m['sources'][0].update(source_hash='changed'),
                       lambda m:m['sources'][0].update(char_end=999),
                       lambda m:m['raw_identity'].update(record_document_id='foreign')):
            changed=deepcopy(snapshot);mutate(changed['objects'][0]['members'][0])
            with self.assertRaises(ValueError):parent_rows(changed,result['all_rows'])

    def test_real_reader_and_request_deliver_target_parent_and_receipts(self):
        value=material(['背景原文','出院诊断：合成甲'])
        result=pdf.enumerate_declared_source_rows(value,declaration())
        rows=result['target_rows'];parent=result['all_rows'][0]
        units={u['unit_id']:u for u in value['units']}
        registry=SimpleNamespace(delivery_windows={})
        def dispatch(_tool,args):
            text=units[args['unit_id']]['full_text']
            source=dict(source_ref='ref-'+args['unit_id'],unit_id=args['unit_id'],page_no=3,
                record_document_id='pdf-doc',representation='full_text',start=0,end=len(text),
                source_kind='pdf',citation_eligible=True)
            registry.delivery_windows[source['source_ref']]=dict(source=deepcopy(source))
            return SimpleNamespace(payload=dict(ok=True,complete=True,items=[dict(text=text,source=source)]))
        reader=SimpleNamespace(context=dict(source_kind='pdf'),registry=registry,dispatch=dispatch,returned=lambda *a:None)
        materials,gaps=inputs.read_source_rows(reader,[parent,*rows],lambda:None)
        self.assertEqual(gaps,[])
        frozen=sample.frozen(sample.version(1));snapshot=sample.snapshot(rows,sample.version(1))
        prepared=dict(materials=inputs.deduplicate_materials(materials),scope={},host_pairs={},
            coverage=dict(preparation_complete=True,gaps=[]),
            required_sources=required.select(snapshot,{},parent_rows=parent_rows(snapshot,[parent])))
        request=inputs.request(frozen,snapshot,prepared,[[rows[0]['row_id'],'c1']])
        body=json.loads(request['messages'][1]['content'])
        self.assertEqual(body['target_materials'][0]['text'],'合成甲')
        self.assertTrue(any('背景原文' in m['text'] for m in body['background_do_not_answer']))
        self.assertEqual(inputs.validate_manifest(request['manifest']),request['messages'])
        units['u1']['full_text']='出院诊断：合成乙'
        with self.assertRaisesRegex(ValueError,'packet_source_content_mismatch'):
            inputs.read_source_rows(reader,[parent,*rows],lambda:None)

    def test_native_table_cell_reaches_real_reader_and_request(self):
        from tests.unit.test_pdf_packet_integration import BoundTableReader
        from app.services.patient_record_search import physical_text
        value=material([],'病案首页')
        unit=dict(unit_id='u',page_no=3,order_index=0,unit_type='table',full_text='备用摘要',
            table_ref=dict(raw_structure=dict(html='<table><tr><th>出院诊断</th><th>编码</th></tr>'
                '<tr><td>主要诊断：合成甲</td><td>A01</td></tr></table>')),source=dict(method='text_layer'))
        value['units']=[unit];value['documents'][0]['unit_ids']=['u']
        spec=declaration('病案首页',table_headers=[['出院诊断']],table_header_labels=['编码'])
        spec['selections'][0]['raw_projection']['selectors'][0]['headings']=['主要诊断']
        result=pdf.enumerate_declared_source_rows(value,spec)
        rows=result['target_rows'];parent=result['all_rows'][0]
        reader=BoundTableReader(physical_text(unit,'table_text'))
        materials,gaps=inputs.read_source_rows(reader,[parent,*rows],lambda:None)
        self.assertEqual(gaps,[])
        frozen=sample.frozen(sample.version(1));snapshot=sample.snapshot(rows,sample.version(1))
        prepared=dict(materials=inputs.deduplicate_materials(materials),scope={},host_pairs={},
            coverage=dict(preparation_complete=True,gaps=[]),
            required_sources=required.select(snapshot,{},parent_rows=parent_rows(snapshot,[parent])))
        request=inputs.request(frozen,snapshot,prepared,[[rows[0]['row_id'],'c1']])
        body=json.loads(request['messages'][1]['content'])
        self.assertEqual(body['target_materials'][0]['text'],'合成甲')
        self.assertEqual(inputs.validate_manifest(request['manifest']),request['messages'])

    def test_inspected_surgery_group_retains_entire_cover_and_excludes_admission(self):
        from app.services import patient_record_snapshots as snapshots
        from tests.unit.test_record_source_raw_entries import material as his_material
        groups=snapshots.authoring_bridge_sources(None,user_id=None,is_admin=False)['sources']
        surgery=next(s for s in groups if s['id']=='raw_surgery_entries')
        selected=dict(data_types=surgery['data_types'],name_field='entry_text',
            source_locator=sample.LOC,raw_projection=surgery['raw_projection'])
        original='普通首页背景\n栏目与文字 手术及操作名称\n术名与日期混排原文'
        snap,directory=his_material(original,data_type='BASIC_INFO')
        snap['payload'].data[0]['data_source']='CASE_COVER'
        result=snapshots.enumerate_source_rows(snap,directory,dict(selections=[selected]))
        self.assertEqual(len(result['objects']),1)
        self.assertEqual(result['target_rows'][0]['raw_fields']['entry_text'],original)
        self.assertEqual(result['target_rows'][0]['projection_state'],'unresolved_block')
        snap['payload'].data[0]['data_source']='ADMISSION_RECORD'
        result=snapshots.enumerate_source_rows(snap,directory,dict(selections=[selected]))
        self.assertTrue(result['complete'])
        self.assertFalse(result['objects'])
        self.assertTrue(result['raw_projection_coverage'][0]['exclude_reason'])

    def test_native_launch_scope_and_bound_replay_share_the_same_identity(self):
        from app.services import patient_record_run_context as contexts
        from app.services import patient_record_snapshots as snapshots
        version=sample.version(1)
        spec=declaration()
        version['output_schema']['result_contract']['source_rows']=spec
        scope=contexts.source_rows_scope(version)
        self.assertEqual(scope['pdf_source_rows'], spec)
        self.assertIsNone(contexts.source_block(None,scope,[dict(source_kind='pdf')],None,refreshable=False))
        value=material(['出院诊断：合成甲'])
        result=pdf.enumerate_declared_source_rows(value,spec)
        context=dict(parse_run_id='p',structure_id='s',source_rows_identity=result['identity'])
        with patch.object(contexts,'revalidate',return_value=(None,dict(source_kind='pdf'),None)), \
                patch.object(pdf,'load_declared_material',return_value=value) as load:
            actual,_=snapshots.bound_source_rows(None,context,spec)
            self.assertEqual(actual,result)
            self.assertEqual(load.call_args.args[2],SourceRows.model_validate(spec).model_dump())
            value['units'][0]['full_text']='出院诊断：合成乙'
            with self.assertRaisesRegex(ValueError,'identity_changed'):
                snapshots.bound_source_rows(None,context,spec)


if __name__=='__main__':unittest.main()
