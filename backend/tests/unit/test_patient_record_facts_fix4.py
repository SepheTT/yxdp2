"""Real-page regression: deterministic projection, publication and exclusion rules."""
# Frozen single-call fixtures test the unchanged gate; fix8 tests grouped orchestration.
from tests.support import test_env  # noqa: F401
import copy
import unittest
from app.services import patient_record_facts as f
from tests.support.patient_record_eval_fixture import load
from tests.unit.test_patient_record_facts import META, snapshot, unit

NURSING_PAGES=[60,62,63,67,69,74,82,85,86,91,108,110]

def offline(task,context,*args):
    if task==f.FACT_MAP_TASK:
        return {'series':[], 'semantic_columns':list(range(len(context['header'])))},META
    return {'facts':[], 'no_fact':[u['ref'] for u in context['units']], 'needs_review':[], 'failed':[]},META

def run(snapshot,reply=offline):
    work=f.build_work(snapshot); cache={}
    results=[f.advance(w,cache,'v',{},reply,_task=f.FACT_EXTRACT_TASK) for w in work]
    return work,results,[x for r in results for x in r['facts']]

class Fix4Tests(unittest.TestCase):
    def test_real_lab_rows_and_source_conservation(self):
        for page,count in [(24,23),(25,17),(26,26),(27,6)]:
            with self.subTest(page=page):
                s=load('s1',[page]); work=f.build_work(s)
                rows=[a for w in work for a in w['atoms'] if a.get('cell_sources') and not a['header_no_fact']]
                self.assertEqual(len(rows),count)
                owned={uid for w in work for a in w['atoms'] for uid in a.get('owned_unit_ids',[a['unit_id']])}
                self.assertEqual(owned,{u['unit_id'] for u in s['units']})

    def test_real_order_one_per_row_with_route_frequency_and_stop(self):
        work,results,facts=run(load('s3',list(range(40,47))))
        orders=[x for x in facts if x['dimension']=='medication_order']
        target=next(x for x in orders if x['source']['page_no']==40 and x['source']['row_no']==11)
        self.assertEqual(target['fields']['name'],'注射用哌拉西林钠他唑巴坦钠')
        self.assertEqual(target['fields']['route'],'iv drip')
        self.assertEqual(target['fields']['frequency'],'q12h')
        self.assertEqual(target['fields']['stop_time'],'01-03 14:10')
        self.assertEqual(target['fields']['combination'],'¬')
        self.assertFalse(any(x['fields']['name'].startswith('¬') for x in orders))
        self.assertTrue(any(x['fields']['name']=='低盐低脂饮食' for x in orders))
        self.assertEqual(len(orders),len({(x['source']['page_no'],x['source']['row_no']) for x in orders}))
        for w,r in zip(work,results):
            atoms={a['atom_id']:a for a in w['atoms']}
            for fact in r['facts']: self.assertEqual(f.revalidate_stored_fact(fact,atoms)['fact_id'],fact['fact_id'])

    def test_nursing_headers_all_measurements_and_no_date_fill(self):
        work,results,facts=run(load('s3',NURSING_PAGES))
        row=[x for x in facts if x['source']['page_no']==60 and x['source']['row_no']==4]
        self.assertEqual({x['fields']['name'] for x in row},{'意识','体温','心率/脉搏','呼吸','血压','入量'})
        self.assertTrue(all(x['fields'].get('time')=='19:00' for x in row))
        self.assertEqual(next(x['fields']['value'] for x in row if x['fields']['name']=='血压'),'10/72')
        self.assertFalse(any(x['source']['page_no']==62 for x in facts))
        missing=[o for r in results for o in r['outcomes'] if o['unit_id']=='62:tables:0']
        self.assertEqual(missing[0]['reason_code'],'SOURCE_UNREADABLE')
        self.assertEqual(missing[0]['status'],'needs_review')
        for w,r in zip(work,results):
            atoms={a['atom_id']:a for a in w['atoms']}
            for fact in r['facts']: f.revalidate_stored_fact(fact,atoms)

    def test_identity_merge_after_individual_revalidation(self):
        entries=[]
        for i,(name,value) in enumerate([('床  号','24'),('床号','24'),('床号','25'),('年龄','74岁'),('年龄','75岁')]):
            u={**unit(f'{name}：{value}'),'unit_id':f'u{i}'}
            a=f.build_work(snapshot([u]))[0]['atoms'][0]
            c={k:a[k] for k in ('atom_id','unit_id','page_no','row_no')}
            c.update(dimension='basic_info',excerpt=a['text'],fields={'name':name,'value':value},field_spans={'name':name,'value':value})
            fact=f.validate_fact(c,a)
            entries.append((str(i),f.revalidate_stored_fact(fact,{a['atom_id']:a})))
        merged=f.merge_identity_facts(entries)
        self.assertEqual(len(merged),4)
        self.assertEqual(len(merged[0][1]['sources']),2)
        self.assertEqual(merged[0][1]['fact_id'],entries[0][1]['fact_id'])
        self.assertEqual(f.merge_identity_facts(entries),merged)
        self.assertEqual(len(entries[0][1]['sources']),1)

    def test_record_time_excluded_without_masking_valid_facts(self):
        def reply(*args):
            return {'facts':[
                {'ref':'u1','dimension':'basic_info','fields':{'name':'首次病程记录时间','value':'2024-01-02 09:40'}},
                {'ref':'u1','dimension':'diagnosis','fields':{'name':'肺炎'}}],
                'no_fact':[],'needs_review':[],'failed':[]},META
        _,results,facts=run(snapshot([unit('首次病程记录时间：2024-01-02 09:40 诊断：肺炎')]),reply)
        self.assertEqual([x['dimension'] for x in facts],['diagnosis'])
        self.assertEqual(results[0]['outcomes'][0]['status'],'extracted')
        def excluded(*args):
            data,meta=reply(); data['facts']=data['facts'][:1]; return data,meta
        _,results,facts=run(snapshot([unit('首次病程记录时间：2024-01-02 09:40')]),excluded)
        self.assertEqual(facts,[])
        self.assertEqual(results[0]['outcomes'][0]['status'],'no_fact')
        self.assertEqual(results[0]['outcomes'][0]['reason_code'],'NOT_COUNTED_BY_RULE')

    def test_dose_split(self):
        fields={'name':'某药','dose':'25mg'}; f.enrich_cells('medication_order',fields)
        self.assertEqual(fields,{'name':'某药','dose':'25','unit':'mg'})

    def test_continuation_sources_and_adjacent_order_are_distinct(self):
        s=load('s3',[40]); u=next(x for x in s['units'] if x['unit_type']=='table')
        original=f.rows_for(u)
        # Reflow an actual row into two OCR rows, keeping exact cell contents.
        data=[[c['text'] for c in row] for row in original[10:12]]
        first,second=data
        continuation=['']*8
        continuation[2],first[2]=first[2],''
        continuation[5],first[5]=first[5],''
        u['table_ref']={'raw_structure':{'rows':[
            ['起始年月日时分','医嘱内容','医嘱内容','医师签名','护士签名','停止年月日时分','医师签名','护士签名'],
            first,continuation,second]}}
        s['units']=[u]
        work,results,facts=run(s)
        self.assertEqual(len(facts),2)
        fact=facts[0]
        self.assertEqual(fact['fields']['name'],'0.9%氯化钠注射液')
        self.assertEqual(fact['fields']['stop_time'],'01-03 14:10')
        self.assertEqual({x['row_no'] for x in fact['sources']},{1,2})
        self.assertEqual(f.coverage(work,results)['uncovered'],0)
        for w,r in zip(work,results):
            for fact in r['facts']: f.revalidate_stored_fact(fact,{a['atom_id']:a for a in w['atoms']})

    def test_repeated_identity_headers_keep_every_source(self):
        us=[{**unit('性别：女'),'unit_id':str(i)} for i in range(2)]
        s=snapshot(us); s['roles']={u['unit_id']:{'role':'page_header'} for u in us}
        self.assertFalse(any(w['kind']=='no_fact' for w in f.build_work(s)))

    def test_real_lab_fields_survive_publication_and_cannot_use_neighbor_slice(self):
        from tests.unit.test_patient_record_facts_fix2 import lab_model
        work,results,facts=run(load('s1',[24,25,26,27]),lab_model)
        self.assertEqual(len([x for x in facts if x['dimension']=='lab_result']),72)
        target=next(x for x in facts if x['fields']['name']=='平均红细胞血红蛋白含量')
        self.assertEqual(target['fields']['result'],'27.20')
        self.assertEqual(target['fields']['unit'],'pg')
        for w,r in zip(work,results):
            atoms={a['atom_id']:a for a in w['atoms']}
            for fact in r['facts']: f.revalidate_stored_fact(fact,atoms)
        atoms={a['atom_id']:a for w in work for a in w['atoms']}
        bad=copy.deepcopy(target)
        bad['field_columns']['result']=[1]  # same block, but name slice
        with self.assertRaises(ValueError): f.revalidate_stored_fact(bad,atoms)

    def test_unknown_cross_column_block_falls_back_without_data_loss(self):
        s=load('s1',[24]); target=next(u for u in s['units'] if u['unit_id']=='24:blocks:40')
        target['full_text']='无法判断 名称 数值 两项'
        work=f.build_work(s)
        self.assertTrue(any(a['unit_id']==target['unit_id'] and a['row_no'] is None
                            for w in work for a in w['atoms']))
        self.assertEqual(target['full_text'],'无法判断 名称 数值 两项')

    def test_scale_items_excluded_but_assessment_orders_count(self):
        def reply(*args):
            return {'facts':[{'ref':'u1','dimension':'basic_info','fields':{'name':'总分','value':'10'}}],
                    'no_fact':[],'needs_review':[],'failed':[]},META
        s=snapshot([unit('总分：10')]); s['documents'][0]['document_type']='跌倒风险评估量表'
        _,results,facts=run(s,reply)
        self.assertFalse(facts)
        self.assertEqual(results[0]['outcomes'][0]['reason_code'],'NOT_COUNTED_BY_RULE')
        self.assertEqual(results[0]['excluded_facts'][0]['status'],'no_fact')
        self.assertFalse(f.not_counted({'dimension':'medication_order','fields':{'name':'疼痛评分'}},{}))
        self.assertFalse(f.not_counted({'dimension':'vital_sign','fields':{'name':'体温','value':'37'}},
                                    {'document_type':'跌倒风险评估量表'}))

    def test_split_order_combination_group_and_boundary_packing(self):
        u=unit(); u.update(unit_type='table',table_ref={'raw_structure':{'rows':[
            ['年月日时分','医嘱内容'],['09:00','A 1g ┐'],['09:00','B 2g ┘']]}})
        _,_,facts=run(snapshot([u]))
        self.assertEqual(len(facts),2)
        self.assertEqual(facts[0]['combination_group'],facts[1]['combination_group'])
        self.assertIsNotNone(facts[0]['combination_group'])
        self.assertFalse(any(x['combination_unclear'] for x in facts))
        rows=[['年月日时分','医嘱内容']]+[['09:00',f'药物{i} 1g'] for i in range(38)]
        rows += [['10:00','某药 1g'],['','¬ q12h iv drip'],['10:00','另一药 1g']]
        u['table_ref']={'raw_structure':{'rows':rows}}
        work,results,facts=run(snapshot([u]))
        self.assertTrue(all(len(w['atoms'])<=f.ROW_WINDOW for w in work))
        self.assertEqual(len(facts),40)
        continued=next(x for x in facts if x['fields']['name']=='某药')
        self.assertEqual(continued['fields']['route'],'iv drip')
        self.assertEqual({s['row_no'] for s in continued['sources']},{39,40})

    def test_model_cannot_silently_borrow_a_date(self):
        def reply(*args):
            return {'facts':[{'ref':'u1','dimension':'vital_sign',
                'fields':{'name':'体温','value':'37.5','time':'2024-01-01 19:00'}}],
                'no_fact':[],'needs_review':[],'failed':[]},META
        _,results,facts=run(snapshot([unit('19:00 体温37.5')]),reply)
        self.assertEqual(len(facts),1)
        self.assertNotIn('time',facts[0]['fields'])
        self.assertEqual(facts[0]['quality'],'needs_review')

    def test_real_nasal_and_mask_oxygen_columns_are_measurements(self):
        _,_,facts=run(load('s3',[74,85,86,110]))
        nasal=[x for x in facts if x['fields']['name']=='鼻导管']
        mask=[x for x in facts if x['fields']['name']=='面罩']
        self.assertEqual(len(nasal),7)
        self.assertEqual(len(mask),1)
        self.assertTrue(all(x['fields']['unit']=='L/min' for x in nasal+mask))

    def test_orphan_combination_suffix_cannot_be_a_new_order(self):
        u=unit(); u.update(unit_type='table',table_ref={'raw_structure':{'rows':[
            ['年月日时分','医嘱内容'],['','¬ q12h iv drip']]}})
        _,results,facts=run(snapshot([u]))
        self.assertEqual(facts,[])
        self.assertEqual(results[0]['outcomes'][-1]['status'],'needs_review')
        self.assertEqual(results[0]['outcomes'][-1]['reason_code'],'TABLE_ROW_UNMAPPED')

    def test_unknown_order_suffix_never_changes_drug_name(self):
        _,_,facts=run(load('s3',[41,43]))
        unknown=next(x for x in facts if x['source']['page_no']==41 and x['source']['row_no']==5)
        self.assertEqual(unknown['fields']['name'],'0.9%氯化钠注射液')
        self.assertEqual(unknown['fields']['dose'],'100')
        self.assertNotIn('route',unknown['fields'])
        self.assertEqual(unknown['quality'],'needs_review')
        self.assertIn('7',unknown['source']['excerpt'])


class VocabularyS3Continuation(unittest.TestCase):
    def test_new_suffix_continues_only_without_new_timestamp_or_name(self):
        from tests.support.vocabulary_s3 import orders, replay
        work, results, facts = replay(orders([
            ['09:00', '甲药 20mg'], ['', '¬ 每日两次 ivgtt'], ['10:00', '护理常规 每日两次']]))
        self.assertEqual(len(facts), 2)
        drug = next(x for x in facts if x['fields']['name'] == '甲药')
        self.assertEqual({s['row_no'] for s in drug['sources']}, {1, 2})
        self.assertEqual(drug['terminology']['frequency']['concept_id'], 'bid')
        self.assertEqual(f.coverage(work, results)['uncovered'], 0)
        self.assertIsNone(drug['combination_group'])
        self.assertTrue(any(x['fields']['name'] == '护理常规' for x in facts))
        _, _, separated = replay(orders([['09:00','甲药 20mg'], ['10:00','每日两次 ivgtt']]))
        self.assertEqual(len(separated), 1)
        self.assertNotIn('frequency', separated[0]['fields'])

    def test_new_token_orphan_cannot_be_medication_name(self):
        from tests.support.vocabulary_s3 import orders, replay
        _, results, facts = replay(orders([['','¬ 每日两次 ivgtt']]))
        self.assertEqual(facts, [])
        self.assertEqual(results[0]['outcomes'][-1]['reason_code'], 'TABLE_ROW_UNMAPPED')

    def test_new_routes_do_not_create_or_join_combination_groups(self):
        from tests.support.vocabulary_s3 import orders, replay
        _, _, facts = replay(orders([['09:00','甲药 1g ivgtt 每日两次'], ['09:00','乙药 1g 静注 每日两次']]))
        self.assertTrue(all(x['combination_group'] is None for x in facts))
        self.assertEqual([x['terminology']['route']['concept_id'] for x in facts], ['iv_drip','iv_injection'])
        _, _, grouped = replay(orders([['09:00','甲药 1g ┐'], ['09:00','乙药 1g ivgtt 每日两次 ┘']]))
        self.assertEqual(grouped[0]['combination_group'], grouped[1]['combination_group'])
        self.assertIsNotNone(grouped[0]['combination_group'])
