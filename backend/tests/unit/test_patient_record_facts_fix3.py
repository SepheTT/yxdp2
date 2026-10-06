"""M4 fix3: offline source classification and explicit failure receipts."""
# Frozen single-call fixtures test the unchanged gate; fix8 tests grouped orchestration.
from tests.support import test_env  # noqa: F401
import unittest

from app.services import patient_record_facts as f
from tests.unit.test_patient_record_facts import META, snapshot, unit


def bill_snapshot(units):
    data = snapshot(units)
    data['documents'][0]['document_type'] = '住院费用清单'
    return data


class Fix3Tests(unittest.TestCase):
    def test_billing_table_row_has_verbatim_fields_and_no_medication(self):
        header = ['日期', '项目名称', '编码', '数量', '单位', '单价', '金额']
        row = ['2026-09-27', '注射用青霉素', 'Y001', '2', '支', '3.50', '7.00']
        u = unit(); u.update(unit_type='table', table_ref={'raw_structure':{'rows':[header,row]}})
        calls=[]
        def reply(task, context, *args):
            calls.append(task)
            return {'series':[{'dimension':'billing','columns':{
                'date':0,'name':1,'code':2,'quantity':3,'unit':4,'unit_price':5,'amount':6}}]}, META
        result=f.advance(f.build_work(bill_snapshot([u]))[0],{},'v',{},reply,_task=f.FACT_EXTRACT_TASK)
        self.assertEqual(calls,[f.FACT_MAP_TASK])
        self.assertEqual(result['status'],'complete',result['outcomes'])
        self.assertEqual([x['dimension'] for x in result['facts']],['billing'])
        self.assertEqual(result['facts'][0]['fields'],dict(zip(
            ['date','name','code','quantity','unit','unit_price','amount'],row)))
        self.assertEqual(result['facts'][0]['source']['document_type'],'住院费用清单')

    def test_wrong_medication_with_charge_fields_is_reclassified(self):
        text='注射用青霉素 数量 2 金额 7.00'
        work=f.build_work(bill_snapshot([unit(text)]))[0]
        reply=lambda *args: ({'facts':[{'ref':'u1','dimension':'medication_order',
            'fields':{'name':'注射用青霉素','quantity':'2','amount':'7.00'}}],
            'no_fact':[],'needs_review':[],'failed':[]},META)
        result=f.advance(work,{},'v',{},reply,_task=f.FACT_EXTRACT_TASK)
        self.assertEqual(result['status'],'complete',result['outcomes'])
        self.assertEqual([x['dimension'] for x in result['facts']],['billing'])
        self.assertEqual(result['facts'][0]['fields']['amount'],'7.00')

    def test_wrong_table_mapping_uses_only_explicit_quantity_header(self):
        u=unit(); u.update(unit_type='table',table_ref={'raw_structure':{'rows':[
            ['项目名称','数量'],['注射用青霉素','2']]}})
        work=f.build_work(bill_snapshot([u]))[0]
        reply=lambda *args: ({'series':[{'dimension':'medication_order',
            'columns':{'name':0,'dose':1}}]},META)
        result=f.advance(work,{},'v',{},reply,_task=f.FACT_EXTRACT_TASK)
        self.assertEqual(result['status'],'complete',result['outcomes'])
        self.assertEqual([x['dimension'] for x in result['facts']],['billing'])
        self.assertEqual(result['facts'][0]['fields'],{'name':'注射用青霉素','quantity':'2'})
        self.assertEqual(result['facts'][0]['field_columns']['quantity'],[1])

    def test_unconvertible_charge_is_visible_wrong_dimension(self):
        for dimension in ('medication_order','procedure'):
            with self.subTest(dimension=dimension):
                work=f.build_work(bill_snapshot([unit('注射用青霉素')]))[0]
                reply=lambda *args: ({'facts':[{'ref':'u1','dimension':dimension,
                    'fields':{'name':'注射用青霉素'}}],
                    'no_fact':[],'needs_review':[],'failed':[]},META)
                result=f.advance(work,{},'v',{},reply,_task=f.FACT_EXTRACT_TASK)
                self.assertEqual(result['facts'],[])
                self.assertEqual(result['outcomes'][0]['status'],'needs_review')
                self.assertEqual(result['outcomes'][0]['reason_code'],'WRONG_DIMENSION')

    def test_numeric_nursing_measurements_leave_basic_info(self):
        for name,value in [('入量','200ml'),('出量','150ml'),('体温','37.2℃')]:
            with self.subTest(name=name):
                text=f'{name}：{value}'
                work=f.build_work(snapshot([unit(text)]))[0]
                reply=lambda *args: ({'facts':[{'ref':'u1','dimension':'basic_info',
                    'fields':{'name':name,'value':value}}],
                    'no_fact':[],'needs_review':[],'failed':[]},META)
                result=f.advance(work,{},'v',{},reply,_task=f.FACT_EXTRACT_TASK)
                self.assertEqual(result['facts'][0]['dimension'],'vital_sign')
                self.assertEqual(result['facts'][0]['fields']['value'],value)

    def test_model_declared_unreadable_differs_from_exception(self):
        work=f.build_work(snapshot([unit('模糊原文')]))[0]
        declared=f.advance(work,{},'v',{},lambda *args: ({'facts':[],
            'no_fact':[],'needs_review':[],'failed':['u1']},META),_task=f.FACT_EXTRACT_TASK)
        self.assertEqual(declared['outcomes'][0]['reason_code'],'MODEL_DECLARED_UNREADABLE')
        self.assertEqual(f.REASONS['MODEL_DECLARED_UNREADABLE'],'原文难以辨认，请查看原页')
        broken=f.advance(work,{},'v',{},lambda *args: (_ for _ in ()).throw(RuntimeError('boom')),_task=f.FACT_EXTRACT_TASK)
        self.assertEqual(broken['outcomes'][0]['reason_code'],'FACT_STEP_FAILED')
        self.assertNotEqual(declared['outcomes'][0]['reason_code'],broken['outcomes'][0]['reason_code'])

    def test_billing_placeholders_do_not_satisfy_core_fields(self):
        text='项目 护理费 数量 - 金额 /'
        work=f.build_work(bill_snapshot([unit(text)]))[0]
        reply=lambda *args: ({'facts':[{'ref':'u1','dimension':'billing',
            'fields':{'name':'护理费','quantity':'-','amount':'/'}}],
            'no_fact':[],'needs_review':[],'failed':[]},META)
        result=f.advance(work,{},'v',{},reply,_task=f.FACT_EXTRACT_TASK)
        self.assertEqual(result['facts'],[])
        self.assertEqual(result['outcomes'][0]['reason_code'],'FACT_SCHEMA_INVALID')

    def test_ruleset_and_dimensions(self):
        from app.services.patient_record_fact_schema import DIMENSIONS
        self.assertEqual(f.RULESET,'patient_record_facts/33')
        self.assertEqual(len(DIMENSIONS),8)
        self.assertIn('billing',DIMENSIONS)
