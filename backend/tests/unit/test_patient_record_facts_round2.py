"""Physical assembly and strict evidence regressions; fictional source blocks."""
from tests.support import test_env  # noqa: F401
import copy
import unittest
from app.services import patient_record_facts as f
from app.services.patient_record_fact_assembly import column_items
from tests.unit.test_patient_record_facts import META


def atom(text, i, x=10, y=None, right=500):
    y = 10+i*14 if y is None else y
    return dict(atom_id=f'a{i}',unit_id=f'b{i}',page_no=1,row_no=None,start=0,end=len(text),text=text,
                document_id='doc',document_type='病程记录',quality={},method='text_layer',
                coordinates={'bbox':[x,y,right,y+10]},table_id=None)


def result(atoms, answer):
    return f.advance({'kind':'text','work_index':0,'atoms':atoms},{},'v',{},
                     lambda *args:(copy.deepcopy(answer),META),_task=f.FACT_EXTRACT_TASK)


def response(facts=None, no_fact=None):
    return dict(facts=facts or [],no_fact=no_fact or [],needs_review=[],failed=[])


class Round2Tests(unittest.TestCase):
    def test_cross_line_lab_name_has_reversible_spans(self):
        aa=[atom('血常规：白细胞计',0),atom('数：6.2g/L。',1)]
        r=result(aa,response(no_fact=['u1','u2']))
        lab=next(x for x in r['facts'] if x['dimension']=='lab_result')
        self.assertEqual(lab['fields']['name'],'白细胞计数')
        self.assertEqual([x['unit_id'] for x in lab['sources']],['b0','b1'])
        self.assertEqual(lab['fields']['result'],'6.2')
        f.revalidate_stored_fact(lab,{a['atom_id']:a for a in aa})
        bad=copy.deepcopy(lab);bad['sources']=bad['sources'][:1]
        with self.assertRaises(ValueError): f.revalidate_stored_fact(bad,{a['atom_id']:a for a in aa})

    def test_model_complete_field_across_lines_survives_publication(self):
        aa=[atom('已行“测试切除',0),atom('术”。',1)]
        r=result(aa,response([dict(ref='u1',dimension='procedure',fields={'name':'测试切除术'},additional_sources=[{'ref':'u2'}])]))
        fact=next(x for x in r['facts'] if x['fields']['name']=='测试切除术')
        f.revalidate_stored_fact(fact,{a['atom_id']:a for a in aa})
        bad=copy.deepcopy(fact);bad['sources'].reverse()
        with self.assertRaises(ValueError): f.revalidate_stored_fact(bad,{a['atom_id']:a for a in aa})

    def test_intervening_line_cannot_be_deleted_from_composite(self):
        aa=[atom('测试切除',0),atom('另一项',1),atom('术',2)]
        r=result(aa,response([dict(ref='u1',dimension='diagnosis',fields={'name':'测试切除术'},additional_sources=[{'ref':'u3'}])],['u2']))
        self.assertFalse(any(x['fields'].get('name')=='测试切除术' for x in r['facts']))

    def test_different_report_page_or_document_cannot_be_joined(self):
        for change in ({'page_no':2},{'document_id':'other'},{'text':'报告编号：B 数：6.2g/L。'}):
            aa=[atom('报告编号：A 血常规：白细胞计',0),atom('数：6.2g/L。',1)]
            aa[1].update(change)
            r=result(aa,response(no_fact=['u1','u2']))
            self.assertFalse(any(x['dimension']=='lab_result' and x['fields']['name']=='白细胞计数' for x in r['facts']))

    def test_real_value_coverage_conflict_remains_failed(self):
        aa=[atom('血常规：白细胞计',0),atom('数：6.2g/L。',1)]
        r=result(aa,response([dict(ref='u1',dimension='lab_result',fields={'name':'白细胞计数','result':'6.2'},additional_sources=[{'ref':'u2'}])],['u2']))
        self.assertFalse(r['facts'])
        self.assertTrue(any(o['reason_code']=='COVERAGE_INVALID' for o in r['outcomes']))

    def test_primary_heading_can_be_reanchored_only_to_complete_cited_source(self):
        aa=[atom('诊断标题',0),atom('肺炎',1)]
        r=result(aa,response([dict(ref='u1',dimension='diagnosis',fields={'name':'肺炎'},additional_sources=[{'ref':'u2'}])],['u1']))
        self.assertEqual(r['facts'][0]['source']['unit_id'],'b1')
        self.assertEqual(r['outcomes'][0]['status'],'no_fact')

    def test_unknown_and_ambiguous_refs_are_not_reanchored(self):
        aa=[atom('诊断标题',0),atom('肺炎',1),atom('肺炎',2)]
        for extra in ([{'ref':'u9'}],[{'ref':'u2'},{'ref':'u3'}]):
            r=result(aa,response([dict(ref='u1',dimension='diagnosis',fields={'name':'肺炎'},additional_sources=extra)],['u1']))
            self.assertFalse(r['facts'])

    def test_table_header_axis_overrides_invalid_model_mapping(self):
        header=['项目名称','结果','单位','参考范围']
        mapping=f._mapping_valid
        from app.services.patient_record_fact_table_rules import literal_mapping
        m=literal_mapping(header,'检验报告')
        self.assertTrue(mapping(m,header))
        self.assertEqual(m['series'][0]['columns']['result'],1)
        self.assertIsNone(literal_mapping(['项目','项目','结果'],'检验报告'))

    def lab_axes(self):
        # Header and each body value are separate PDF physical blocks. The
        # item name itself occupies two blocks inside the same literal axis.
        texts=[('项目',10,10,50),('结果',160,10,190),('单位',250,10,280),
               ('白细胞',10,24,45),('计数',50,24,75),('6.2',160,24,185),('g/L',250,24,280)]
        return [atom(t,i,x,y,right) for i,(t,x,y,right) in enumerate(texts)]

    def test_multiple_blocks_on_one_lab_axis_rebuild_complete_item(self):
        aa=self.lab_axes();rows=column_items(aa)
        self.assertEqual(len(rows),1)
        r=result(aa,response(no_fact=[f'u{i}' for i in range(1,len(aa)+1)]))
        lab=next(x for x in r['facts'] if x['dimension']=='lab_result')
        self.assertEqual(f.ws(lab['fields']['name']),'白细胞计数')
        self.assertEqual(lab['fields']['result'],'6.2')
        self.assertEqual(lab['field_columns']['result'],[1])
        f.revalidate_stored_fact(lab,{a['atom_id']:a for a in aa})
        bad=copy.deepcopy(lab);bad['field_columns']['result']=[0]
        with self.assertRaises(ValueError): f.revalidate_stored_fact(bad,{a['atom_id']:a for a in aa})

    def test_lab_axis_cannot_borrow_value_from_other_row(self):
        aa=self.lab_axes();aa[-2]['coordinates']['bbox'][1:4:2]=[38,48]
        r=result(aa,response(no_fact=[f'u{i}' for i in range(1,len(aa)+1)]))
        self.assertFalse(any(x['dimension']=='lab_result' for x in r['facts']))

    def test_report_body_is_complete_but_stops_before_new_report(self):
        aa=[atom('2020-01-01 超声：局部见低',0),atom('回声。超声提示：考虑炎症。',1),
            atom('2020-01-02 CT：其他报告内容。',2)]
        r=result(aa,response([dict(ref='u1',dimension='exam_report',fields={'name':'超声','findings':'局部见低'})],['u2','u3']))
        fact=next(x for x in r['facts'] if x['dimension']=='exam_report')
        self.assertEqual(f.ws(fact['fields']['findings']),'局部见低回声。')
        self.assertEqual(fact['fields']['conclusion'],'考虑炎症。')
        self.assertNotIn('其他报告',str(fact['fields']))
        f.revalidate_stored_fact(fact,{a['atom_id']:a for a in aa})

    def test_recovery_keeps_candidate_sources_outside_ten_atom_window(self):
        aa=[atom('无内容',i,y=i*50) for i in range(11)]
        aa[0]['text']='诊断：肺炎';aa[10]['text']='编码：J18'
        calls=[]
        def model(task,context,*args):
            units=context['units'];calls.append([u['text'] for u in units])
            name=next(u['ref'] for u in units if '肺炎' in u['text']) if any('肺炎' in u['text'] for u in units) else None
            code=next(u['ref'] for u in units if 'J18' in u['text']) if any('J18' in u['text'] for u in units) else None
            if not name or not code: return response(no_fact=[u['ref'] for u in units]),META
            data=response([dict(ref=name,dimension='diagnosis',fields={'name':'肺炎','code':'J18'},additional_sources=[{'ref':code}])],
                          [u['ref'] for u in units if u['ref'] not in {name,code}])
            if len(calls)==1:data['no_fact'].append(code)
            return data,META
        r=f.advance({'kind':'text','work_index':0,'atoms':aa},{},'v',{},model,_task=f.FACT_EXTRACT_TASK)
        self.assertTrue(r['facts'])
        self.assertIn('编码：J18',calls[1])
        self.assertEqual(r['facts'][0]['fields']['code'],'J18')

    def test_reanchor_never_launders_different_report_identity(self):
        aa=[atom('报告编号：A',0),atom('报告编号：B 肺炎',1)]
        r=result(aa,response([dict(ref='u1',dimension='diagnosis',fields={'name':'肺炎'},additional_sources=[{'ref':'u2'}])],['u1']))
        self.assertFalse(r['facts'])

    def test_unknown_header_remains_verifiable_semantic_fallback(self):
        from tests.unit.test_patient_record_facts import unit, snapshot
        u=unit();u.update(unit_type='table',table_ref={'raw_structure':{'rows':[
            ['项目','结果','未知轴'],['钠','140','不可解释内容']]}})
        snap=snapshot([u]);snap['documents'][0]['document_type']='其他报告'
        seen=[]
        def model(task,context,*args):
            if task==f.FACT_MAP_TASK:
                return {'series':[{'dimension':'lab_result','columns':{'name':0,'result':1}}]},META
            seen.append(context)
            return response(no_fact=[x['ref'] for x in context['units']]),META
        r=f.advance(f.build_work(snap)[0],{},'v',{},model,_task=f.FACT_EXTRACT_TASK)
        self.assertEqual(r['outcomes'][1]['reason_code'],'TABLE_MAPPING_INVALID')
        self.assertEqual(seen[0]['units'][0]['header'],['项目','结果','未知轴'])
        self.assertFalse(r['facts'])

    def test_new_source_views_require_explicit_diagnostic_replay(self):
        from app.services.patient_record_facts_replay import Recorder,Replay
        from app.services.patient_record_fact_schema import Extraction
        from pathlib import Path
        import tempfile
        original={'units':[{'ref':'u1','text':'原文'}]}
        changed={**original,'source_groups':[{'kind':'consecutive_lines','refs':['u1'],'text':'原文'}]}
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'calls.jsonl'
            Recorder(path,lambda *args:(response(no_fact=['u1']),META))(f.FACT_EXTRACT_TASK,original,Extraction,'v',{})
            with self.assertRaisesRegex(ValueError,'REPLAY_MISSING'):
                Replay(path)(f.FACT_EXTRACT_TASK,changed,Extraction,'v',{})
            reader=Replay(path,recorded_responses=True)
            self.assertEqual(reader(f.FACT_EXTRACT_TASK,changed,Extraction,'v',{})[0]['no_fact'],['u1'])
            self.assertEqual(len(reader.contract_drift),1)

    def test_physical_sources_with_different_ids_fail_even_without_coverage_conflict(self):
        aa=[atom('报告编号：A 项目甲',0),atom('报告编号：B 阴性',1)]
        r=result(aa,response([dict(ref='u1',dimension='lab_result',fields={'name':'项目甲','result':'阴性'},additional_sources=[{'ref':'u2'}])]))
        self.assertFalse(r['facts'])
        self.assertTrue(any(o['reason_code']=='SOURCE_MEMBERSHIP_INVALID' for o in r['outcomes']))

    def test_report_boundary_without_a_date_still_stops_continuation(self):
        from app.services.patient_record_fact_assembly import source_groups
        aa=[atom('超声：局部低回声。',0),atom('CT：另一份报告。',1)]
        self.assertEqual(source_groups({f'u{i+1}':a for i,a in enumerate(aa)}),[])

    def test_split_name_cannot_lose_literal_plan_or_negation(self):
        for marker in ['拟行','未行','拒绝']:
            aa=[atom(marker+'“测试切除',0),atom('术”。',1)]
            r=result(aa,response([dict(ref='u1',dimension='procedure',fields={'name':'测试切除术'},additional_sources=[{'ref':'u2'}])]))
            fact=next(x for x in r['facts'] if x['dimension']=='procedure')
            self.assertEqual(fact['fields'].get('assertion'),marker)
            self.assertEqual(fact['quality'],'needs_review')
            f.revalidate_stored_fact(fact,{a['atom_id']:a for a in aa})
