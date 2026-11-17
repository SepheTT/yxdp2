"""One catalog, two projections and unchanged shared read algorithms."""
import json
import unittest
from contextlib import ExitStack
from unittest.mock import patch
from app.services.tool_runtime import patient_record_tool_catalog as catalog
from app.services import patient_record_run_context as contexts, patient_record_tools as tools
from app.services import patient_record_qa_evidence as evidence


class CatalogFixture(unittest.TestCase):
    """Shared patched catalog context; holds no tests so subclasses do not rerun them."""
    def setUp(self):
        self.ctx=dict(general_run_id='run',qa_run_id='qa',user_id='owner',encounter_id='e',version_id='v',
            parse_run_id='p',document_id='d',generation_id='g',directory={'items':[]})
        self.receipts={}
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(contexts,'new_qa_context',return_value=(self.ctx,{}, {'parse_run_id':'p'})))
        self.stack.enter_context(patch.object(contexts,'receipt_context',return_value=(self.ctx,{}, {'parse_run_id':'p'})))
        self.check=self.stack.enter_context(patch.object(contexts,'revalidate',return_value=(self.ctx,{},{})))
        self.stack.enter_context(patch.object(evidence,'execute',side_effect=self.write))
        self.stack.enter_context(patch.object(evidence,'fetch_one',side_effect=self.fetch))

    def write(self,conn,sql,params):
        if 'INSERT' in sql:self.receipts[params[0]]=json.loads(params[2])
        else:
            qa_id,refs,call_id,user_id=params
            for ref in [refs] if isinstance(refs,str) else refs:
                row=self.receipts.get(ref)
                if row and row['qa_run_id']==qa_id and row['tool_call_id']==call_id and row['returned_to']==user_id:
                    row['returned']=True

    def fetch(self,conn,sql,params):
        row=self.receipts.get(params[0])
        return {'payload_json':json.dumps(row)} if row and row['qa_run_id']==params[1] else None


class CatalogTests(CatalogFixture):
    def test_both_projections_are_identical_and_identity_free(self):
        gateway={s['name']:s for s in catalog.gateway_specs()}
        builders=catalog.tool_catalog()
        self.assertEqual(len(gateway),6)
        forbidden={'user_id','is_admin','encounter_id','version_id','qa_run_id','binding_revision','scope','endpoint','session_id'}
        for spec in catalog.tool_specs():
            schema=builders[spec.name].schema['function'];projected=gateway[spec.name]
            self.assertEqual(schema['parameters'],projected['parameters'])
            self.assertEqual(schema['description'],projected['description'])
            self.assertFalse(forbidden & set(schema['parameters']['properties']))
            self.assertIs(schema['parameters']['additionalProperties'],False)
            self.assertEqual(spec.required_context,('encounter_context',))
            self.assertEqual(spec.access,projected['max_effect'])
            self.assertFalse(spec.side_effect)
            self.assertEqual(spec.mints_evidence,spec.name in {'patient_record_read_original','patient_record_qa'})
            self.assertIsNotNone(builders[spec.name].redact_args)
            self.assertIsNotNone(builders[spec.name].redact_result)

    def test_model_cannot_supply_identity_or_another_tools_parameters(self):
        for params in ({'version_id':'foreign'},{'user_id':'admin'},{'qa_run_id':'foreign'},
                       {'category':'diagnosis'},{'binding_revision':1}):
            with self.subTest(params=params),self.assertRaises(ValueError):
                catalog.execute_general_tool(None,'run','patient_record_overview',params)

    def test_original_continuation_reassembles_and_only_delivered_sources_activate(self):
        text='病历中文原文💊\n'*2000
        page={'page':{'status':'success','quality_grade':'较可靠'},
              'units':[{'unit_id':'unit','full_text':text,'page_no':1}]}
        pieces=[];params={'page_no':1}
        with patch.object(tools.access,'page_content',return_value=page):
            while True:
                result=catalog.execute_general_tool(None,'run','patient_record_read_original',params)
                pieces.extend(x['text'] for x in result['items'])
                self.assertIs(result['citation_eligible'],True)
                for item in result['items']:
                    ref=item['source']['source_ref']
                    # The model view states call identity once; receipts keep it server-side.
                    self.assertFalse({'tool_call_id','qa_run_id','general_run_id','returned_to'}&set(item['source']))
                    receipt=self.receipts[ref]
                    self.assertTrue(receipt['returned']);self.assertTrue(receipt['citation_eligible'])
                    self.assertTrue(evidence.valid_subset(receipt,{'source_ref':ref},
                        qa_run_id='qa',user_id='owner',general_run_id='run'))
                if not result['continuation']:break
                params={'continuation':result['continuation']}
        self.assertEqual(''.join(pieces),text)
        self.assertGreater(self.check.call_count,1)

    def test_publication_recheck_failure_does_not_activate_staged_receipts(self):
        self.check.side_effect=ValueError('changed')
        page={'page':{'status':'success','quality_grade':'较可靠'},
              'units':[{'unit_id':'unit','full_text':'事实','page_no':1}]}
        with patch.object(tools.access,'page_content',return_value=page):
            with self.assertRaises(ValueError):catalog.execute_general_tool(None,'run','patient_record_read_original',{'page_no':1})
        self.assertTrue(self.receipts)
        self.assertTrue(all(not s['returned'] for s in self.receipts.values()))

    def test_classification_and_search_candidates_never_become_citable(self):
        raw=dict(version_id='v',parse_run_id='p',unit_id='unit',page_no=1,excerpt='事实')
        fact=dict(quality='较可靠',occurrence_id='o',sources=[raw])
        with patch.object(tools,'metadata',return_value={}), \
             patch.object(tools.facts,'list_facts',return_value={'items':[fact],'total':1}), \
             patch.object(tools,'annotate_fact_sources'):
            classified=catalog.execute_general_tool(None,'run','patient_record_list_records',{'category':'diagnosis'})
        match=dict(unit_id='unit',page_no=1,representation='full_text',match_start=0,match_end=2,
                   snippet={'before':'','match':'事实','after':''},quality_grade='较可靠',keyword='事实')
        with patch.object(tools.processing,'page_rows',return_value=[]), \
             patch.object(tools.access,'scan_search',return_value={'items':[match],'match_count':1,'unsearched_pages':[]}):
            searched=catalog.execute_general_tool(None,'run','patient_record_search',{'keywords':['事实']})
        self.assertTrue(classified['items']);self.assertTrue(searched['items'])
        self.assertTrue(all(s['returned'] and not s['citation_eligible'] for s in self.receipts.values()))
        for source in self.receipts.values():
            self.assertFalse(evidence.valid_subset(source,{},qa_run_id='qa',user_id='owner',general_run_id='run'))

    def test_host_view_restores_compact_source_identity_and_defaults(self):
        from app.services.patient_record_slim_tools import full_source
        text='长期医嘱'*900
        page={'page':{'status':'success','quality_grade':'较可靠'},
              'units':[{'unit_id':'short','full_text':'奥美拉唑','page_no':1},{'unit_id':'long','full_text':text,'page_no':1}]}
        with patch.object(tools.access,'page_content',return_value=page):
            result=catalog.execute_general_tool(None,'run','patient_record_read_original',{'page_no':1})
        whole,part=(full_source(result,item['source']) for item in result['items'][:2])
        for source in (whole,part):
            self.assertEqual({k:source[k] for k in ('encounter_id','version_id','parse_run_id','page_no','citation_eligible','representation')},
                             dict(encounter_id='e',version_id='v',parse_run_id='p',page_no=1,citation_eligible=True,representation='full_text'))
        self.assertEqual(whole['unit_length'],4)
        self.assertEqual((part['start'],part['unit_length']),(0,len(text)))
        self.assertLess(part['end'],len(text))
        # Other tools' sources are never widened with read_original identity.
        self.assertEqual(full_source({**result,'tool':'patient_record_search'},{'source_ref':'x'}),{'source_ref':'x'})

    def test_redaction_does_not_publish_patient_text(self):
        self.assertNotIn('question',catalog.redact_args({'question':'private'}))
        self.assertNotIn('answer_body',catalog.redact_result({'answer_body':'private','status':'partial'}))

    def test_only_same_consumer_receipts_are_marked(self):
        source=dict(source_ref='x',tool_call_id='call',qa_run_id='qa',general_run_id='foreign',returned_to='owner')
        with patch.object(evidence,'execute') as write:
            evidence.mark_returned(None,self.ctx,'call',{'citations':[source]})
        write.assert_not_called();self.assertNotIn('returned',source)

class SafePageProjectionTests(unittest.TestCase):
    def test_normalizes_only_positive_integer_pages_in_bound_original_tool(self):
        for raw in [28, '28', '0028', 28.0]:
            with self.subTest(raw=raw):
                args={'page_no':raw,'cursor':'private','source_ref':'private'}
                got=catalog.safe_record_args(args, tool_name='patient_record_read_original')
                self.assertEqual(got, {'parameter_names':['cursor','page_no','source_ref'],'page_no':28})
                self.assertIs(type(got['page_no']),int)
                self.assertNotIn('page_no',catalog.safe_record_args(args,tool_name='patient_record_search'))
                self.assertEqual(catalog.redact_args(args),{'parameter_names':['cursor','page_no','source_ref']})

    def test_drops_bool_fraction_nonfinite_sign_space_and_nondecimal_strings(self):
        for raw in [True,False,None,0,-1,0.0,-2.0,2.5,float('inf'),float('-inf'),float('nan'),
                    '', '0','-2','+2',' 2','2 ','2.0','2e1','２８','28页',{},[]]:
            with self.subTest(raw=raw):
                self.assertNotIn('page_no',catalog.safe_record_args({'page_no':raw},tool_name='patient_record_read_original'))
