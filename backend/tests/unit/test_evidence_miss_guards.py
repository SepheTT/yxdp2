"""Synthetic delivery/advisory regressions; no live patient inputs or model."""
from copy import deepcopy
from contextlib import contextmanager
import importlib.util
import json
from types import SimpleNamespace
from pathlib import Path
import unittest
from unittest.mock import patch

from app.services import general_workflow_v2_executors as ex
from app.services.material_blocks.label_coverage import summarize
from tests.unit import test_ppi_clinical_policy as policy_fixtures
from tests.unit import test_pharmacist_review_packet as packets


class EvidenceMissTests(unittest.TestCase):
    def setUp(self):
        self.policy = policy_fixtures.ClinicalPolicyTests()
        self.policy.setUp()
        self.addCleanup(self.policy.doCleanups)
        self.p = self.policy.f.prescription
        self.policy.diagnosis('慢性胃炎')










    def record(self,serial,verdict='合理',dose='合理'):
        p=deepcopy(self.p); p['item_key']='synthetic-'+str(serial); p['fields']['serial']=str(serial)
        return p, dict(item_key=p['item_key'],verdict=verdict,checks=[dict(check_key='dose',verdict=dose)])





    def test_result_executor_persists_advisory_after_original_contract(self):
        f=self.policy.f
        definition=__import__('app.services.ppi_review_workflow',fromlist=['fixed_definition']).fixed_definition(list(f.allowed),content_version='v6')
        node=definition['nodes'][2]['config']['body']['nodes'][3]
        ctx=SimpleNamespace(parent_run_id='synthetic-run',table_definition=definition,
            registry=f.registry,table_deliveries=(f.delivery,),manifest={'knowledge_scopes':{'guidelines':{'resolved_doc_ids':list(f.allowed)}}})
        resolver=ex.ValueResolver({'judge':{'object':ex.RuntimeValue(f.model)}},
            iteration_vars={'item':ex.RuntimeValue({'prescription':self.p})})
        output=ex.exec_table_review_result(ctx,node,resolver)
        self.assertIn('key_basis_coverage',output.trace)
        self.assertTrue(output.outputs['object'].value['key_basis_missing'])


    def test_real_replay_script_uses_current_executor_delivery_and_safe_output(self):
        script=Path(__file__).resolve().parents[3]/'scripts/probe_ppi_evidence_miss_guards.py'
        spec=importlib.util.spec_from_file_location('evidence_miss_probe',script)
        probe=importlib.util.module_from_spec(spec); spec.loader.exec_module(probe)
        passages=self.passages()
        for passage in passages:
            if passage['document_id']=='d11fb7ad-f11f-446b-a295-f939817dfc5d':
                passage['text'] += '；GERD'  # Public table lists must also satisfy production selection.
        docs=list({p['document_id'] for p in passages})
        marker=json.dumps({'_table_review':{'sources':[{'doc_id':d} for d in docs]}})
        class Connection:
            def execute(inner,sql,args):
                if 'SELECT user_id' in sql:
                    return SimpleNamespace(fetchone=lambda:dict(user_id='synthetic',skill_id='synthetic',inputs_json=marker,
                        caller_is_admin=1,run_purpose='production_review'))
                prescriptions=[]
                for serial in range(1,61):
                    p=deepcopy(self.p);p['fields']['serial']=str(serial);p['item_key']='synthetic-'+str(serial)
                    prescriptions.append(dict(frozen_input_json=json.dumps(p)))
                return SimpleNamespace(fetchall=lambda:prescriptions)
        def tools(conn,skill,**kwargs):
            registry=kwargs['receipt_registry']
            hits=[]
            for n,p in enumerate(passages):
                receipt=registry.mint(document_id=p['document_id'],document_name='合成依据',usage='formal_evidence',
                    runtime_owner='workflow',chunk_id=str(n),page_no=p['page_no'],parse_run_id='synthetic',
                    projection_id='synthetic',excerpt=p['text'])
                hits.append(dict(source_ref=receipt.source_ref,content=p['text'],page_no=p['page_no'],doc_title='合成依据'))
            return [],{'search_skill_kb':lambda *a,**k:json.dumps(dict(results=hits,retrieval_status='complete',
                retrieval_trace={'semantic_attempted':True}))},[]
        from app.services import general_task_service
        from app.services.tool_runtime import search_skill_kb_tool
        # Authorization is tested separately against the real gateway below.
        scope=SimpleNamespace(doc_ids=docs,canonical_scopes=[])
        for version in ('v6','v7','v8','v9'):
            with self.subTest(content_version=version), patch.object(general_task_service,'_build_skill_runtime_tools',side_effect=tools), \
                 patch.object(search_skill_kb_tool,'_resolve_bound_doc_ids',return_value=docs), \
                 patch('app.services.document_retrieval_gateway.resolve_retrieval_scope',return_value=scope):
                report=probe.replay(Connection(),'synthetic-run',content_version=version)
                self.assertEqual(report['content_version'],version)
                self.assertEqual(report['summary']['prescriptions'],60)
                self.assertEqual(report['summary']['replay_errors'],0)
                self.assertEqual(report['summary']['semantic_attempted_queries'],report['summary']['query_count'])
                self.assertEqual(report['summary']['delivered'],240)
                self.assertEqual(report['summary']['expected'],240)
                self.assertEqual(report['summary']['missing_items'],0)
                self.assertNotIn('诊断',json.dumps(report,ensure_ascii=False))
                self.assertNotIn('excerpt',json.dumps(report))
                self.assertNotIn('content',json.dumps(report).replace('content_version',''))

        # A returned authorization error must not become 60 false misses.
        def denied_tools(*args,**kwargs):
            return [],{'search_skill_kb':lambda *a,**k:json.dumps({'error':'检索失败: published_skill_version_required'})},[]
        with patch.object(general_task_service,'_build_skill_runtime_tools',side_effect=denied_tools):
            connection=Connection()
            baseline=(connection.execute('SELECT user_id',()).fetchone(),docs,
                      connection.execute('items',()).fetchall())
            report=probe.replay(connection,'synthetic-run',baseline=baseline)
        self.assertEqual(report['replay_status'],'unavailable')
        self.assertEqual(report['summary']['expected'],240)
        self.assertIsNone(report['summary']['delivered'])
        self.assertIsNone(report['summary']['missing_items'])
        self.assertIsNone(report['summary']['coverage_rate'])
        self.assertEqual(report['query_error_counts']['published_skill_version_required'],report['summary']['query_count'])
        self.assertTrue(all(i['status']=='unavailable' and i['key_basis_missing'] is None for i in report['items']))
        self.assertTrue(all(r['delivered'] is None for i in report['items'] for r in i['rows']))
        self.assertEqual(probe.report_status([report]),'unavailable')

    def test_probe_preflight_preserves_authority_and_checks_frozen_identity(self):
        script=Path(__file__).resolve().parents[3]/'scripts/probe_ppi_evidence_miss_guards.py'
        spec=importlib.util.spec_from_file_location('probe_preflight',script)
        probe=importlib.util.module_from_spec(spec);spec.loader.exec_module(probe)
        from app.services import document_retrieval_gateway as gateway
        from app.services.tool_runtime import search_skill_kb_tool as search
        rows=[]
        for serial in range(1,61):
            p=deepcopy(self.p);p['fields']['serial']=str(serial)
            rows.append({'frozen_input_json':json.dumps(p)})
        source={'doc_id':'synthetic-doc','active_parse_run_id':'frozen-parse','active_retrieval_projection_id':'frozen-projection'}
        run=dict(user_id='synthetic-user',skill_id='synthetic-skill',caller_is_admin=1,run_purpose='production_review',
                 inputs_json=json.dumps({'_table_review':{'sources':[source]}}))
        class Connection:
            def execute(inner,sql,args):
                return SimpleNamespace(fetchone=lambda:run,fetchall=lambda:rows)
        conn=Connection()
        scope=SimpleNamespace(doc_ids=['synthetic-doc'],canonical_scopes=[SimpleNamespace(doc_id='synthetic-doc',
            active_parse_run_id='frozen-parse',active_projection_id='frozen-projection')])
        with patch.object(search,'_resolve_bound_doc_ids',return_value=['synthetic-doc']) as bound, \
             patch.object(gateway,'resolve_retrieval_scope',return_value=scope) as resolve:
            baseline=probe.load_frozen_replay(conn,'synthetic-run')
            self.assertEqual(baseline[0]['run_purpose'],'production_review')
            self.assertTrue(bound.call_args.kwargs['is_admin'])
            self.assertEqual(resolve.call_args.args[1].persisted_run_id,'synthetic-run')
            self.assertEqual(resolve.call_args.args[1].kind,'skill_run')
            for field in ('active_parse_run_id','active_projection_id'):
                old=getattr(scope.canonical_scopes[0],field)
                setattr(scope.canonical_scopes[0],field,'replaced')
                with self.assertRaisesRegex(probe.ReplayUnavailable,'frozen_document_identity_changed'):
                    probe.load_frozen_replay(conn,'synthetic-run')
                setattr(scope.canonical_scopes[0],field,old)
            bound.return_value=[]
            with self.assertRaisesRegex(probe.ReplayUnavailable,'frozen_scope_no_longer_readable_or_bound'):
                probe.load_frozen_replay(conn,'synthetic-run')
            bound.return_value=['synthetic-doc']
            resolve.side_effect=gateway.DocumentRetrievalGatewayError('published_skill_version_required')
            with patch.object(probe,'observe_queries') as observer:
                report=probe.replay(conn,'synthetic-run')
                observer.assert_not_called()
            self.assertEqual(report['replay_status'],'unreplayable')
            self.assertEqual(report['reason'],'不可重放')
            self.assertEqual(report['error_code'],'published_skill_version_required')
            self.assertEqual(report['summary']['query_count'],0)
            self.assertIsNone(report['summary']['missing_items'])
            self.assertEqual(probe.report_status([report]),'unavailable')

    def test_probe_error_codes_never_export_arbitrary_error_text(self):
        script=Path(__file__).resolve().parents[3]/'scripts/probe_ppi_evidence_miss_guards.py'
        spec=importlib.util.spec_from_file_location('probe_errors',script)
        probe=importlib.util.module_from_spec(spec);spec.loader.exec_module(probe)
        self.assertEqual(probe.safe_error_code('检索失败: published_skill_version_required'),'published_skill_version_required')
        self.assertEqual(probe.safe_error_code('synthetic patient text / query content'),'query_unavailable')

    def test_probe_main_keeps_unreplayable_run_separate_from_healthy_coverage(self):
        from contextlib import redirect_stdout
        from io import StringIO
        import sys
        import logging
        import os
        from tempfile import TemporaryDirectory
        from unittest.mock import MagicMock
        script=Path(__file__).resolve().parents[3]/'scripts/probe_ppi_evidence_miss_guards.py'
        spec=importlib.util.spec_from_file_location('probe_main',script)
        probe=importlib.util.module_from_spec(spec);spec.loader.exec_module(probe)
        # CLI intentionally mutes logs; importing/calling it in a test must not
        # leak that process-wide switch into later assertLogs regressions.
        self.addCleanup(logging.disable, logging.root.manager.disable)
        baseline=(object(),['synthetic-doc'],[])
        def load(conn,run_id):
            if run_id=='synthetic-denied':
                raise probe.ReplayUnavailable('published_skill_version_required')
            return baseline
        covered=dict(run_id='synthetic-healthy',replay_status='completed',summary=dict(replay_errors=0,
            degraded_queries=0,semantic_unknown_queries=0,missing_items=0,expected=1,delivered=1))
        settings=SimpleNamespace(pg_dsn='synthetic',llm_mock_mode=False,vector_backend='qdrant',
            qdrant_url='http://synthetic',embedding_timeout_seconds=1)
        scratch=script.parents[1]/'.codex-out'
        scratch.mkdir(exist_ok=True)
        with TemporaryDirectory(dir=scratch) as tmp, \
             patch.dict(os.environ), \
             patch('app.core.config.get_settings',return_value=settings), \
             patch('psycopg.connect',return_value=MagicMock()), \
             patch.object(probe,'load_frozen_replay',side_effect=load), \
             patch.object(probe,'readonly_snapshot_factory',return_value=object()), \
             patch.object(probe,'replay',return_value=covered) as replay, \
             patch('app.llm.embedding.embed_texts_with_status',return_value=([[0.1]],'remote_ok')) as embed, \
             patch('app.retrieval.vector_qdrant._qdrant_request',return_value=(200,{})) as qdrant:
            output=Path(tmp)/'report.json'
            for ids in (['synthetic-denied'],['synthetic-denied','synthetic-healthy']):
                with patch.object(sys,'argv',['probe','--content-version','v9','--run-ids',*ids,'--output',str(output)]), \
                     redirect_stdout(StringIO()):
                    self.assertEqual(probe.main(),2)
                result=json.loads(output.read_text())
                self.assertEqual(len(result['runs']),len(ids))
                self.assertEqual(result['runs'][0]['replay_status'],'unreplayable')
                self.assertIsNone(result['runs'][0]['summary']['delivered'])
                if len(ids)==1:
                    embed.assert_not_called();qdrant.assert_not_called();replay.assert_not_called()
                else:
                    self.assertEqual(result['runs'][1]['summary']['delivered'],1)
                    self.assertEqual(replay.call_args.args[1],'synthetic-healthy')
                    self.assertEqual(replay.call_args.kwargs['content_version'],'v9')


    def test_probe_concurrent_readers_share_snapshot_but_not_connections(self):
        import os
        import psycopg
        from psycopg.rows import dict_row
        from concurrent.futures import ThreadPoolExecutor
        script=Path(__file__).resolve().parents[3]/'scripts/probe_ppi_evidence_miss_guards.py'
        spec=importlib.util.spec_from_file_location('probe_snapshot',script)
        probe=importlib.util.module_from_spec(spec);spec.loader.exec_module(probe)
        dsn=os.environ['TEST_PG_DSN']
        with psycopg.connect(dsn) as setup:
            setup.execute('CREATE TABLE probe_evguard_snapshot (n integer)')
        try:
            with psycopg.connect(dsn,options='-c default_transaction_read_only=on',row_factory=dict_row) as parent:
                parent.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                factory=probe.readonly_snapshot_factory(parent,dsn)
                with psycopg.connect(dsn) as writer:
                    writer.execute('INSERT INTO probe_evguard_snapshot VALUES (1)')
                def read(_):
                    with factory() as reader:
                        row=reader.execute("SELECT pg_backend_pid() AS pid, count(*) AS n, "
                            "current_setting('transaction_read_only') AS readonly, "
                            "current_setting('transaction_isolation') AS isolation FROM probe_evguard_snapshot").fetchone()
                        with self.assertRaises(psycopg.errors.ReadOnlySqlTransaction):
                            reader.execute('INSERT INTO probe_evguard_snapshot VALUES (2)')
                        reader.rollback()
                        return row
                with ThreadPoolExecutor(max_workers=2) as pool:
                    rows=list(pool.map(read,range(2)))
                self.assertEqual(len({r['pid'] for r in rows}),2)
                self.assertTrue(all(r['n']==0 and r['readonly']=='on' and r['isolation']=='repeatable read' for r in rows))
            with psycopg.connect(dsn) as check:
                self.assertEqual(check.execute('SELECT count(*) FROM probe_evguard_snapshot').fetchone()[0],1)
        finally:
            with psycopg.connect(dsn) as cleanup:
                cleanup.execute('DROP TABLE probe_evguard_snapshot')




    def test_probe_measures_linearrag_nested_calls_without_changing_results(self):
        script=Path(__file__).resolve().parents[3]/'scripts/probe_ppi_evidence_miss_guards.py'
        spec=importlib.util.spec_from_file_location('probe_observer',script)
        probe=importlib.util.module_from_spec(spec);spec.loader.exec_module(probe)
        from app.services import general_task_service as service
        from app.retrieval import pg_qdrant_stack as stack, vector_qdrant as vector
        from app.llm import embedding
        payload=json.dumps(dict(results=[],retrieval_status='complete',
            retrieval_trace=dict(semantic_attempted=None,provider={'provider':'linearrag'})))
        def hybrid(**kwargs):
            kwargs['retrieval_trace']['semantic_attempted']=kwargs['semantic_enabled']
            if kwargs['semantic_enabled']:
                embedding.embed_texts(['synthetic'])
                vector._qdrant_request('POST','synthetic',{})
            return []
        def search(*args,**kwargs):
            stack.search_kb_hybrid(semantic_enabled=False)
            stack.search_kb_hybrid(semantic_enabled=True)
            return payload
        health=[]
        with patch.object(service,'_build_skill_runtime_tools',return_value=([],{'search_skill_kb':search},[])), \
             patch.object(stack,'search_kb_hybrid',side_effect=hybrid), \
             patch.object(embedding,'embed_texts',return_value=[[0.2,0.3]]), \
             patch.object(vector,'_qdrant_request',return_value=(200,{'result':[]})):
            with probe.observe_queries(health):
                _,tools,_=service._build_skill_runtime_tools()
                self.assertEqual(tools['search_skill_kb'](),payload)
        self.assertEqual(len(health),1)
        self.assertTrue(health[0]['semantic_attempted'])
        self.assertTrue(health[0]['qdrant_attempted'])
        self.assertFalse(health[0]['semantic_degraded'])

    def test_probe_observes_nested_semantic_and_preserves_unknown_and_degradation(self):
        script=Path(__file__).resolve().parents[3]/'scripts/probe_ppi_evidence_miss_guards.py'
        spec=importlib.util.spec_from_file_location('probe_health',script)
        probe=importlib.util.module_from_spec(spec);spec.loader.exec_module(probe)
        payload=dict(retrieval_status='complete',retrieval_trace=dict(semantic_attempted=None,provider={'provider':'linearrag'}))
        observed=dict(hybrid_traces=[],embedding_statuses=[],qdrant_calls=0,qdrant_errors=0)
        self.assertIsNone(probe.query_health(payload,observed)['semantic_attempted'])
        observed['hybrid_traces']=[{'semantic_attempted':False},{'semantic_attempted':True}]
        self.assertTrue(probe.query_health(payload,observed)['semantic_attempted'])
        observed['embedding_statuses']=['placeholder']
        self.assertTrue(probe.query_health(payload,observed)['semantic_degraded'])
        observed['embedding_statuses']=[];observed['qdrant_errors']=1
        self.assertTrue(probe.query_health(payload,observed)['semantic_degraded'])
        summary=dict(replay_errors=0,degraded_queries=0,semantic_unknown_queries=1,missing_items=0)
        self.assertEqual(probe.report_status([{'summary':summary}]),'unavailable')
        summary.update(semantic_unknown_queries=0,missing_items=1)
        self.assertEqual(probe.report_status([{'summary':summary}]),'missing')


class LabelCoverageTests(unittest.TestCase):
    def test_counts_actual_dose_partial_budget_missing_and_no_label(self):
        def packet(ids,docs=(),hits=(),reasons=(),error=None):
            return dict(entry_ids=ids,matched_doc_ids=list(docs),reason_codes=list(reasons),
                payload=dict(results=list(hits),error_code=error))
        dose=dict(doc_id='label',section_name='用法用量',content='合成剂量',section_complete=False,truncated=True)
        candidates=[packet(['a','b'],['label'],[dose]),packet(['c'],['label'],[dose]),
            packet(['d'],reasons=['label_not_found']),packet(['e'],error='lookup_budget_exceeded')]
        sent=[packet(['a','b'],['label'],[dose]),packet(['c'],['label'],[])]
        summary=summarize(dict.fromkeys('abcde'),candidates,sent,[dict(entry_ids=['c'],reason='input_budget')])
        self.assertEqual([summary[k] for k in ('drug_total','matched_label','dosage_delivered','no_label','budget_not_delivered','lookup_unknown','dosage_partial')],[5,3,2,1,2,1,2])
        self.assertIn('因预算未交付',packets.packet.label_coverage_html({'label_coverage_summary':summary}))

    def test_general_guideline_not_dose_and_admission_not_delivery(self):
        p=dict(entry_ids=['a'],matched_doc_ids=['label'],payload=dict(results=[dict(doc_id='guideline',section_name='用法用量',content='指南')]))
        self.assertEqual(summarize({'a':{}},[p],[p],[])['dosage_delivered'],0)
        self.assertEqual(summarize({'a':{}},[p],[],[])['dosage_delivered'],0)
        self.assertIn('未检查',packets.packet.label_coverage_html({}))

    def test_runtime_trace_and_output_summary_survive_packet(self):
        from tests.unit.test_l7_rule_review import LocalReviewTests
        f=LocalReviewTests(); f.setUp(); self.addCleanup(f.doCleanups)
        result,steps=f.run_draft()
        summary=next(s for s in steps if s['step']=='material_label_coverage')
        self.assertEqual(summary['drug_total'],1)
        self.assertEqual(result['output_object']['label_coverage_summary']['drug_total'],1)
        self.assertEqual(result['status'],'success')
