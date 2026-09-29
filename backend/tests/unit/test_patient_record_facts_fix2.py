"""F1-F9 regression: frozen native blocks and offline model doubles only."""
from tests.support.patient_record_real_fixture import resolve_real_fixture
# Frozen single-call fixtures test the unchanged gate; fix8 tests grouped orchestration.
from tests.support import test_env  # noqa: F401
import copy
import csv
import json
import unittest
from pathlib import Path
from app.services import patient_record_facts as f
from app.services.patient_record_reading import page_reading_view
from tests.unit.test_patient_record_facts import unit, snapshot, META, no_fact

def fixture():
    return resolve_real_fixture('patient_record_facts/s1_lab_pages', required='content_units.csv')

def lab_snapshot():
    raw=[]
    for row in csv.DictReader((fixture()/'content_units.csv').read_text().splitlines()):
        raw.append({k[:-5] if k.endswith('_json') else k:
                    json.loads(v) if k.endswith('_json') else int(v) if k in ('page_no','order_index') else v
                    for k,v in row.items()})
    units=[]
    for page in range(24,28):
        t=json.loads((fixture()/f'p{page}_transcript.json').read_text())
        units.extend(page_reading_view(t,[u for u in raw if u['page_no']==page])['units'])
    return {**snapshot(units),'selected_sources':{str(p):'text_layer' for p in range(24,28)}}

def lab_model(task,context,*args):
    if task!=f.FACT_MAP_TASK: return no_fact(context)
    header=context['header']; columns={}
    for i,h in enumerate(header):
        if h in ('项目','检测项目'): columns['name']=i
        if h in ('结果','检测结果'): columns['result']=i
        if h in ('单位','测量单位'): columns['unit']=i
        if h in ('参考范围','参考区间'): columns['reference_range']=i
    return {'series':[{'dimension':'lab_result','columns':columns}],
            'ignored_columns':[i for i in range(len(header)) if i not in columns.values()]},META

class Fix2Tests(unittest.TestCase):
    def extract(self,text,dimension,fields):
        w=f.build_work(snapshot([unit(text)]))[0]
        return f.advance(w,{},'v',{},lambda *args: ({'facts':[{'ref':'u1','dimension':dimension,
            'fields':fields}],'no_fact':[],'needs_review':[],'failed':[]},META),_task=f.FACT_EXTRACT_TASK)

    def test_placeholders_and_negative_results(self):
        for value in ('','-','/','—','－','...','，；'):
            with self.subTest(value=value):
                r=self.extract('体重：'+value,'basic_info',{'name':'体重','value':value})
                self.assertFalse(r['facts']); self.assertEqual(r['outcomes'][0]['status'],'no_fact')
        # 无 is a real negative answer (过敏史：无), never a blank.
        self.assertEqual(len(self.extract('过敏史：无','basic_info',{'name':'过敏史','value':'无'})['facts']),1)
        # In lab results a lone "-" means negative; only blank or "/" is empty.
        for value in ('阴性(-)','(-)','0','±','+','-'):
            self.assertEqual(len(self.extract('隐血 '+value,'lab_result',{'name':'隐血','result':value})['facts']),1)
        self.assertFalse(self.extract('隐血 /','lab_result',{'name':'隐血','result':'/'})['facts'])

    def test_structural_labels_rejected(self):
        for name in ('手术及操作表头','手术及操作行','手术字段','操作列'):
            self.assertFalse(self.extract('切除术','procedure',{'name':name,'details':'切除术'})['facts'])
        self.assertTrue(self.extract('行走能力：正常','basic_info',{'name':'行走能力','value':'正常'})['facts'])

    def test_order_classification_and_lexical_split(self):
        for raw,expected in [('长期医嘱','长期'),('临时医嘱','临时'),('出院带药医嘱','出院带药'),('其他医嘱','其他'),('完善检查',None)]:
            r=self.extract('肠胃散 2 g 外用 qd','medication_order',{'name':'肠胃散 2 g 外用 qd','order_type':raw})
            fact=r['facts'][0]
            self.assertEqual(fact['fields'].get('order_type'),expected)
            self.assertEqual(fact['fields']['name'],'肠胃散')
            self.assertEqual({k:fact['fields'][k] for k in ('dose','unit','route','frequency')},dict(dose='2',unit='g',route='外用',frequency='qd'))
            self.assertIn('肠胃散 2 g 外用 qd',fact['source']['excerpt'])
            if expected is None: self.assertEqual(fact['quality'],'needs_review')
        fields={'name':'酪酸梭菌活菌散剂（宝乐安） 500 mg po bid'}
        f.enrich_cells('medication_order',fields)
        self.assertEqual(fields,dict(name='酪酸梭菌活菌散剂（宝乐安）',dose='500',unit='mg',route='po',frequency='bid'))
        fields={'name':'不明药 适量 用法待定'}; original=fields.copy()
        f.enrich_cells('medication_order',fields); self.assertEqual(fields,original)

    def test_missing_only_one_followup(self):
        units=[{**unit('第一段'),'unit_id':'a'},{**unit('第二段'),'unit_id':'b'}]
        for finish in (True,False):
            calls=[]
            def reply(task,c,*args):
                calls.append([u['text'] for u in c['units']])
                return {'facts':[],'no_fact':['u1'] if len(calls)==1 or finish else [],'needs_review':[],'failed':[]},META
            r=f.advance(f.build_work(snapshot(units))[0],{},'v',{},reply,_task=f.FACT_EXTRACT_TASK)
            self.assertEqual(calls,[['第一段','第二段'],['第二段']])
            self.assertEqual(r['outcomes'][1]['reason_code'],None if finish else 'COVERAGE_MISSING')

    def test_repeat_furniture_only_and_window_limits(self):
        units=[{**unit('医院标识'),'unit_id':str(i),'page_no':i+1} for i in range(3)]
        s=snapshot(units); s['roles']={'0':{'role':'page_header'},'1':{'role':'page_header'}}
        calls=[]
        def reply(task,c,*args): calls.extend(u['text'] for u in c['units']); return no_fact(c)
        work=f.build_work(s); results=[f.advance(w,{},'v',{},reply,_task=f.FACT_EXTRACT_TASK) for w in work]
        self.assertEqual(len(calls),2)
        outcomes=[o for r in results for o in r['outcomes']]
        self.assertEqual(next(o for o in outcomes if o['unit_id']=='1')['reason_code'],'REPEATED_PAGE_HEADER')
        self.assertEqual(set(f.coverage(work,results)['units']),{'0','1','2'})
        self.assertEqual((f.TEXT_CHARS,f.ROW_WINDOW),(4000,40))

    def test_header_unit_repair_and_placeholder_rule_row(self):
        header=['日期时间','意识','体温 °C','心率/脉搏 次/分','呼吸 次/分','血压 mmHg',
                '血氧饱和度 %','氧疗(L/min) 鼻导管','氧疗(L/min) 面罩','氧疗(L/min) ',
                '入量 名称','入量 ml','出量 名称','出量 ml','出量 颜色性状','','','病情观察及护理措施 ','护士签名 ']
        u=unit(); u.update(unit_type='table',table_ref={'raw_structure':{'rows':[header,
             ['2026-09-27','清醒','36.5','80','20','120/80']+['']*13,
             ['2026-09-27','清醒','—','/','-','/']+['']*13]}})
        calls=[]
        def reply(task,c,schema,*args):
            calls.append(task)
            if task==f.FACT_MAP_TASK:
                data={'series':[{'dimension':'vital_sign','columns':{'time':0,'value':2,'unit':['°C']},
                    'constants':{'name':'体温'}},
                    {'dimension':'vital_sign','columns':{'time':0,'value':3,'unit':'次/分'},
                     'constants':{'name':'心率/脉搏'}}],
                    'ignored_columns':[1]+[i for i in range(4,19) if i!=16],'semantic_columns':[16]}
                return schema.model_validate(data).model_dump(),META
            return no_fact(c)
        from unittest.mock import patch
        with patch('app.services.patient_record_fact_table_rules.literal_mapping',return_value=None):
            r=f.advance(f.build_work(snapshot([u]))[0],{},'v',{},reply,_task=f.FACT_EXTRACT_TASK)
        self.assertEqual(calls,[f.FACT_MAP_TASK]); self.assertEqual(len(r['facts']),2)
        self.assertEqual(r['facts'][0]['fields']['unit'],'°C')
        self.assertEqual(r['facts'][0]['quality'],'confirmed')
        self.assertEqual(r['outcomes'][-1]['status'],'no_fact')

    def test_mapping_repair_never_invents_constants(self):
        from app.services.patient_record_fact_schema import TableMap
        from pydantic import ValidationError
        data={'series':[{'dimension':'vital_sign','columns':{'value':0,'unit':['伪造单位']}}]}
        with self.assertRaises(ValidationError): TableMap.model_validate(f.repair_header_constants(data,['体温 °C']))
        repaired=f.repair_header_constants({'series':[{'dimension':'vital_sign','columns':{'value':0,'unit':'°C'}}]},['体温 °C'])
        self.assertEqual(TableMap.model_validate(repaired).series[0].constants,{'unit':'°C'})

    def test_followup_does_not_repeat_answered_or_failed_units(self):
        units=[{**unit(str(i)),'unit_id':str(i)} for i in range(3)]
        calls=[]
        def reply(task,c,*args):
            calls.append([u['text'] for u in c['units']])
            if len(calls)==1: return {'facts':[],'no_fact':['u1'],'needs_review':[],'failed':['u2']},META
            return {'facts':[{'ref':'u1','dimension':'basic_info','fields':{'name':'编号','value':'2'}}],
                    'no_fact':[],'needs_review':[],'failed':[]},META
        result=f.advance(f.build_work(snapshot(units))[0],{},'v',{},reply,_task=f.FACT_EXTRACT_TASK)
        self.assertEqual(calls,[['0','1','2'],['2']]); self.assertEqual(len(result['facts']),1)
        self.assertEqual([o['status'] for o in result['outcomes']],['no_fact','failed','needs_review'])

class NativeLabTests(unittest.TestCase):
    def test_native_reconstruction_provenance_coverage_and_revalidation(self):
        s=lab_snapshot(); work=f.build_work(s); cache={}
        results=[f.advance(w,cache,'v',{},lab_model,_task=f.FACT_EXTRACT_TASK) for w in work]
        facts=[x for r in results for x in r['facts']]
        self.assertTrue(any(w['kind']=='table' for w in work))
        targets=[(24,'★*白细胞计数','7.86'),(25,'大便颜色','黄绿色'),(25,'隐血试验','弱阳性 ±')]
        original={u['unit_id']:u for u in s['units']}
        for page,name,value in targets:
            fact=next(x for x in facts if x['fields']['name']==name and x['source']['page_no']==page)
            self.assertEqual(fact['fields']['result'],value)
            self.assertGreaterEqual(len(fact['sources']),2)
            for source in fact['sources']:
                raw=original[source['unit_id']]
                self.assertEqual(source['coordinates'],raw['coordinates'])
                for field,span in source['field_spans'].items():
                    self.assertIn(span,raw['full_text']); self.assertIn(fact['fields'][field],span)
            if page==24:
                self.assertEqual(fact['fields']['unit'],'10^9/L')
                self.assertIn('reference_range',fact['fields'])
        cov=f.coverage(work,results)
        self.assertEqual(set(cov['units']),set(original)); self.assertEqual(cov['uncovered'],0)
        for w,r in zip(work,results):
            for fact in r['facts']:
                checked=f.revalidate_stored_fact(fact,{a['atom_id']:a for a in w['atoms']})
                self.assertEqual(checked,fact)
        ordinary={a['unit_id'] for w in work for a in w['atoms'] if a['row_no'] is None}
        self.assertIn('25:blocks:1',ordinary); self.assertIn('24:blocks:151',ordinary)
        self.assertNotIn('24:blocks:40',ordinary)  # fix4 splits this unambiguous native block
        self.assertTrue(any(x['fields']['name']=='平均红细胞血红蛋白含量' and
                            x['fields']['result']=='27.20' for x in facts))
        from collections import Counter
        owned=[uid for w in work for a in w['atoms'] for uid in a.get('owned_unit_ids',[a['unit_id']])]
        self.assertEqual(Counter(owned),Counter(original.keys()))
        for page in (24,25):
            self.assertTrue(any(w['kind']=='table' and any(a['page_no']==page for a in w['atoms']) for w in work))

    def test_ambiguous_layout_stays_text_and_wrong_block_is_rejected(self):
        s=lab_snapshot(); work=f.build_work(s); cache={}
        for w in work:
            r=f.advance(w,cache,'v',{},lab_model,_task=f.FACT_EXTRACT_TASK)
            if r['facts']:
                bad=copy.deepcopy(r['facts'][0]); bad['sources'][0]['unit_id']='not-a-member'; bad['source']=bad['sources'][0]
                with self.assertRaises(ValueError): f.revalidate_stored_fact(bad,{a['atom_id']:a for a in w['atoms']})
                break
        units=[{**unit(t),'unit_id':str(i),'coordinates':{'bbox':b}} for i,(t,b) in enumerate([
            ('项目',[0,0,30,10]),('结果',[100,0,130,10]),('单位',[200,0,230,10]),
            ('一段无法归列的叙述',[0,20,230,30]),('签名',[0,40,230,50])])]
        self.assertTrue(all(w['kind']=='text' for w in f.build_work(snapshot(units))))

    def test_equal_text_from_wrong_column_and_missing_source_fail_publication_gate(self):
        s=lab_snapshot()
        # Make result and reference identical: string membership alone is insufficient.
        target=next(u for u in s['units'] if u['unit_id']=='24:blocks:33')
        target['full_text']='4.8--14.6'
        for w in f.build_work(s):
            result=f.advance(w,{},'v',{},lab_model,_task=f.FACT_EXTRACT_TASK)
            fact=next((x for x in result['facts'] if x['fields']['name']=='★*白细胞计数'),None)
            if fact:
                atoms={a['atom_id']:a for a in w['atoms']}
                other=copy.deepcopy(atoms[fact['atom_id']]); other.update(atom_id='other-row',row_no=999)
                crossed=copy.deepcopy(fact)
                source=next(x for x in crossed['sources'] if 'result' in x['field_spans'])
                source.update(atom_id='other-row',row_no=999)
                with self.assertRaisesRegex(ValueError,'SOURCE_MEMBERSHIP_INVALID'):
                    f.revalidate_stored_fact(crossed,{**atoms,'other-row':other})
                wrong=copy.deepcopy(fact)
                result_source=next(x for x in wrong['sources'] if 'result' in x['field_spans'])
                ref_source=next(x for x in wrong['sources'] if 'reference_range' in x['field_spans'])
                result_source['unit_id']=ref_source['unit_id']
                with self.assertRaisesRegex(ValueError,'SOURCE_MEMBERSHIP_INVALID'):
                    f.revalidate_stored_fact(wrong,atoms)
                missing=copy.deepcopy(fact)
                missing['sources']=[x for x in missing['sources'] if 'result' not in x['field_spans']]
                with self.assertRaisesRegex(ValueError,'FIELD_NOT_IN_EXCERPT'):
                    f.revalidate_stored_fact(missing,atoms)
                return
        self.fail('native WBC fact not reconstructed')

    def test_unselected_native_layer_is_never_reconstructed(self):
        s=lab_snapshot(); s['selected_sources']={str(p):'ocr' for p in range(24,28)}
        self.assertFalse(any('cell_sources' in a for w in f.build_work(s) for a in w['atoms']))

    def test_storage_loader_carries_selected_source_and_m3_roles(self):
        from unittest.mock import patch
        from app.services import patient_record_facts_storage as store
        raw=list(csv.DictReader((fixture()/'content_units.csv').read_text().splitlines()))
        for r in raw:
            r['page_no']=int(r['page_no']); r['order_index']=int(r['order_index'])
        roles={'25:blocks:1':{'role':'page_header','page_no':25}}
        row={'parse_run_id':'run','structure_id':'structure',
             'result_json':json.dumps({'items':lab_snapshot()['documents'],'roles':roles})}
        page={'page_no':25,'artifact_path':str(fixture()/'p25_transcript.json'),'artifact_sha256':'verified'}
        with patch.object(store.structures,'read_artifact',return_value={'failed_pages':[]}), \
             patch.object(store.parsing,'page_rows',return_value=[page]), \
             patch.object(store.parsing,'file_hash',return_value='verified'), \
             patch.object(store,'fetch_all',return_value=[r for r in raw if r['page_no']==25]):
            loaded=store.load_input(None,{'version_id':'v'},row)
        self.assertEqual(loaded['roles'],roles); self.assertEqual(loaded['selected_sources'],{'25':'text_layer'})
        self.assertTrue(any(w['kind']=='table' for w in f.build_work(loaded)))
