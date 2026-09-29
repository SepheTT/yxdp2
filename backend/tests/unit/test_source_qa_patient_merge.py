"""Offline cross-branch contracts; no SQL server or model execution."""
import copy
import json
import re
import unittest
from unittest.mock import MagicMock, patch
from app.retrieval import pg_fts
from app.services import source_qa_service as qa
from app.services import patient_record_sourceqa_reading as patient
from app.services import document_retrieval_gateway as gateway
from app.services.source_qa_contract import validate_frozen
from backend.tests.unit.test_source_qa_supplement_input_capacity import frozen, unit
from backend.tests.unit.test_patient_record_sourceqa_enhanced_fix3 import source


class MergeContracts(unittest.TestCase):
    def test_patient_sql_placeholder_and_exact_scope_all_query_shapes(self):
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value = []
        with patch.object(pg_fts, 'pg_available', return_value=True), patch.object(pg_fts, '_table_name', return_value='retrieval_chunks'):
            for query in ('secret', '药物剂量', 'x', ''):
                for facet in (False, True):
                    with self.subTest(query=query, facet=facet):
                        pg_fts.search_retrieval_chunks_fts(query, source_scope='patient_record',
                            doc_projection_triples=[('d','r','p')], conn=conn, query_facet_ranking=facet)
                        sql, args = cur.execute.call_args.args
                        self.assertEqual(len(re.findall(r'(?<!%)%s', sql)), len(args))
                        for clause in ('source_scope = %s','doc_id = %s','run_id = %s','projection_id = %s','is_searchable = TRUE'):
                            self.assertIn(clause, sql)
                        self.assertIn('patient_record', args)
                        if 'content_floor' in sql:
                            self.assertIn('0::real AS content_floor', sql)
                            self.assertNotIn('OR normalized.chunk_lower', sql)

    def test_patient_retrieve_bypasses_phase_and_keeps_budget_identity(self):
        f = frozen(); f['patient_record_context'] = {'document_id':'d'}
        budget = object(); check = object(); progress = object()
        with patch.object(patient, 'retrieve', return_value=([], {'patient':True})) as retrieve, patch.object(qa, '_retrieve', side_effect=AssertionError('KB path')):
            for supplement in (False, True):
                self.assertEqual(qa.retrieve(f,'q',budget,999,check,['read'],progress,supplement=supplement), ([],{'patient':True}))
                self.assertEqual(retrieve.call_args.args, (f,'q',budget,999,check,['read'],progress))

    def test_patient_gateway_keeps_override_before_kb_deadline(self):
        auth = gateway.AuthorizationContext(kind='patient_record')
        scope = gateway.RequestedScope(requested_doc_ids=('d',))
        with patch('app.services.patient_record_sourceqa_index.search', return_value='patient') as search, patch.object(gateway, '_deadline_connection', side_effect=AssertionError('KB deadline')):
            self.assertEqual(gateway.search(None,query='q',authorization_context=auth,requested_scope=scope,deadline_monotonic=123456), 'patient')
            self.assertEqual(search.call_args.kwargs['deadline_monotonic'],123456)

    def test_patient_freeze_preserves_v2_and_valid_hash(self):
        c={'document_id':'d','parse_run_id':'r','user_id':'u','session_id':'s'}
        with patch.object(patient.index,'projection',return_value='p'), patch.dict('os.environ',{},clear=True):
            f=patient.freeze_context(c,'问题',[])
        self.assertEqual(f['retrieval_policy'],'source-qa-retrieval/v2')
        self.assertNotIn('caption_navigation_policy',f)
        validate_frozen(f)

    def test_compaction_preserves_patient_text_headers_annotations_and_answerability(self):
        f=frozen(); sources={'S1':source(1,large=True)}
        sources['S1']['text']='原文［手写内容未识别］' * 200
        sources['S1']['system_annotations']=[{'kind':'handwriting_inline','offset':2}]
        sources['S1']['evidence_recognition']={'method':'ocr','scan_origin':True}
        saved=copy.deepcopy(sources)
        original=qa.model_sources(sources,f['version'])[0]
        answerability={'status':'partial','missing':['无法确认手写否定']}
        messages,size=qa.generation_messages(f,sources,[],None,False,answerability=answerability)
        payload=json.loads(messages[1]['content']);view=payload['sources'][0]
        for key in ('text','table_header_context','system_annotations','citation','reading_status'):
            self.assertEqual(view.get(key),original.get(key))
        self.assertEqual(view['evidence_recognition']['method'],'ocr')
        self.assertTrue(view['evidence_recognition']['scan_origin'])
        self.assertEqual(payload['answerability'],answerability)
        self.assertEqual(size,len(json.dumps(messages,ensure_ascii=False).encode()))
        self.assertEqual(sources,saved)

    def test_supplement_counts_answerability_without_truncating_sources(self):
        f=frozen(); sources={};qa.admit_units(f,sources,[unit(1,'原文')])
        answerability={'reason':'缺口'*1000}
        f['max_input_bytes']=qa.generation_messages(f,sources,[],{},False,answerability=answerability)[1]
        self.assertEqual(qa.admit_supplement(f,sources,[unit(2,'新增')],[],{},answerability=answerability),0)
        self.assertEqual(list(sources),['S1'])
        f['max_input_bytes']=10
        with self.assertRaisesRegex(ValueError,'source_qa_input_capacity_exceeded'):
            qa.admit_supplement(f,sources,[],[],{},answerability=answerability)

    def test_figure_text_review_keeps_partial_gate_and_local_notice(self):
        from backend.tests.unit.test_source_qa_figure_text import FigureTextSafetyTests
        from backend.tests.unit.test_partial_publication import PublicationPolicy
        from app.services import document_source_limited_explanation_service as limited
        fixture=FigureTextSafetyTests();fixture.setUp();row=fixture.hydrate()[0]
        view=limited.model_evidence_unit_view({'unit_ref':'S1','source_type':'figure_text',
            'text':row['text'],'structural_ref':row['structural_ref'],
            'evidence_recognition':row['evidence_recognition']})
        self.assertTrue(view['figure_text']['text_only'])
        self.assertNotIn('table_semantics',view)
        review=PublicationPolicy().review(support_assessment='partial')
        review['segment_reviews'].append({'segment_id':'segment-2','verdict':'unknown','evidence_unit_refs':[]})
        self.assertEqual(limited.review_publication_outcome(review),'published_with_notice')
        issues=limited.publication_issues(review)
        body=limited._publication_body_segments([
            {'segment_id':'segment-1','text':view['text']},
            {'segment_id':'segment-2','text':'未获支持的图中文字解释'}],issues)
        self.assertIn(view['text'],body)
        self.assertIn('未获支持的图中文字解释\n\n【未经核实',body)
        review['support_assessment']='conflict'
        self.assertEqual(limited.review_publication_outcome(review),'withheld')
