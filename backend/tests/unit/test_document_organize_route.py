"""#14-shaped offline creation/read/rows/Excel regression on isolated PostgreSQL."""
from tests.support import test_env  # noqa: F401
import copy
import json
import uuid
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from openpyxl import load_workbook
from app.services import general_authoring_session_service as authoring
from app.services import deep_agent_tool_runtime_service as runtime
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext
from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger
from app.services.tool_runtime import read_skill_kb_section_tool as reader
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
from tests.unit import test_authoring_gaps_batch1 as authoring_fixture
from tests.unit.test_deep_agent_runtime import _tool_call

REQUIREMENT = '从《临床重症与药学超说明书用药专家共识（2025版）》中整理儿科相关的超说明书用药：药名、超说明书内容、推荐用法、证据等级/推荐强度、原文页码；输出 Excel。'
TITLE = '合成临床重症与药学超说明书用药共识（2025版）.pdf'
COLUMNS = ['药名', '超说明书内容', '推荐用法', '证据等级/推荐强度', '原文页码']
TEXTS = ['儿科相关用药：合成药甲，年龄超说明书，推荐用法见甲段，证据等级A。',
         '儿科相关用药：合成药乙，途径超说明书，推荐用法见乙段，推荐强度B。',
         '其他章节：合成成人用药，不在儿科章节。']


def canonical_pages(conn, fid, did, *, user_id, texts, page_start):
    parse, projection = [uuid.uuid4().hex for _ in range(2)]
    source_sha = conn.execute('SELECT file_sha256 FROM files WHERE file_id=%s', (fid,)).fetchone()['file_sha256']
    conn.execute('''INSERT INTO document_parse_runs(parse_run_id,source_document_id,source_file_id,
        source_file_sha256,document_ir_hash,parse_strategy,parse_status,created_by,created_at,updated_at)
        VALUES(%s,%s,%s,%s,'synthetic','fast','success',%s,'test','test')''', (parse,did,fid,source_sha,user_id))
    conn.execute('''INSERT INTO document_structure_annotations(annotation_id,source_document_id,parse_run_id,
        document_ir_hash,schema_version,ruleset_version,annotation_identity_hash,status,created_at,updated_at)
        VALUES(%s,%s,%s,'synthetic','v3','synthetic',%s,'verified','test','test')''', (projection,did,parse,projection))
    conn.execute('''INSERT INTO document_retrieval_projections(projection_id,source_document_id,parse_run_id,
        structure_annotation_id,schema_version,projection_identity_hash,status,write_token,created_at,updated_at)
        VALUES(%s,%s,%s,%s,'v3','synthetic','active','synthetic','test','test')''', (projection,did,parse,projection))
    conn.execute("UPDATE kb_documents SET active_parse_run_id=%s,active_retrieval_projection_id=%s,retrieval_tier='canonical' WHERE doc_id=%s", (parse,projection,did))
    ids = []
    # Hash/id and chunk-order deliberately disagree with IR order.
    for i, text in enumerate(texts):
        bid, chunk = uuid.uuid4().hex, uuid.uuid4().hex
        ids.append(chunk)
        ref = json.dumps({'unit_kind':'block','block_id':bid},ensure_ascii=False)
        conn.execute('''INSERT INTO document_blocks(document_block_id,parse_run_id,block_id,page_no,
            order_index,block_kind,text_hash,block_hash) VALUES(%s,%s,%s,%s,%s,'paragraph','synthetic','synthetic')''',
            (bid,parse,bid,i+page_start,i+1))
        conn.execute('''INSERT INTO kb_chunks(kb_chunk_id,doc_id,chunk_order,page_no,paragraph_id,chunk_text,
            evidence_text,created_at,parse_run_id,projection_id,source_ref_json,section_path_json,retrieval_tier)
            VALUES(%s,%s,%s,%s,%s,%s,%s,'test',%s,%s,%s,%s,'canonical')''',
            (chunk,did,10-i,i+page_start,bid,text,text,parse,projection,ref,json.dumps(['儿科'] if i<2 else ['其他'])))
        conn.execute('''INSERT INTO retrieval_chunks(chunk_id,source_scope,doc_id,doc_title,file_id,page_no,
            chunk_text,chunk_tsv,created_at,updated_at,source_ref_json) VALUES(%s,'kb',%s,%s,%s,%s,%s,to_tsvector('simple','synthetic'),now(),now(),%s)''',
            (chunk,did,TITLE,fid,i+page_start,text,ref))
    return ids

class DocumentOrganizePG(unittest.TestCase):
    setUpClass = classmethod(authoring_fixture.AuthoringGapsPG.setUpClass.__func__)
    tearDownClass = classmethod(authoring_fixture.AuthoringGapsPG.tearDownClass.__func__)
    connection = authoring_fixture.AuthoringGapsPG.connection
    setUp = authoring_fixture.AuthoringGapsPG.setUp
    guide = authoring_fixture.AuthoringGapsPG.guide

    def draft(self, conn, *, is_admin=True):
        fid, did = self.guide(conn, name=TITLE)
        session = authoring.create_session(conn, payload=dict(request_id=uuid.uuid4().hex,
            object_type='skill', operation='create', description=REQUIREMENT,
            brief_choices=dict(object='document', source='bound', result='file', multiple_steps=False),
            resources=[{'file_id':fid, 'role':'reference'}]), user_id=self.user, is_admin=is_admin, store=self.store)
        self.assertEqual(session['brief']['platform_gaps'], [])
        generated = authoring.confirm_brief(conn, session_id=session['session_id'], payload=dict(expected_revision=0,
            expected_brief_revision=1, content_hash=session['brief']['content_hash'], turn_id=uuid.uuid4().hex),
            user_id=self.user, is_admin=is_admin, store=self.store, llm_client=self.model)
        self.assertEqual(generated['revision'], 1, generated.get('turn_validation'))
        # Seed the version that could have been saved before retirement. All
        # run, readback, continuation and export tests use the real consumers.
        with patch('app.services.document_section_organize.require_legacy_creation_slot'):
            applied = authoring.apply_session(conn, session_id=session['session_id'], expected_revision=1,
                apply_request_id=uuid.uuid4().hex, brief_review_hash=generated['coverage']['candidate_hash'],
                user_id=self.user, is_admin=is_admin, store=self.store)
        self.assertEqual(applied['bound_resources'], [{'doc_id':did, 'display_name':TITLE}])
        result = applied['apply_result']
        wrapper=conn.execute('SELECT compiled_dsl_json FROM skill_versions WHERE skill_version_id=%s',(result['skill_version_id'],)).fetchone()
        graph=json.loads(wrapper['compiled_dsl_json'])
        child=graph['nodes'][2]['config']['body']['nodes'][0]['config']
        version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (child['skill_version_id'],)).fetchone()
        # This suite preserves the historical whole-document read/export path;
        # the new section composition has its own end-to-end regression.
        meta=json.loads(version['authoring_meta_json']);meta.pop('document_batch_intent',None)
        version['authoring_meta_json']=json.dumps(meta)
        version['system_prompt'] = (Path(version['bundle_root_path']) / 'SKILL.md').read_text()
        self.assertIn(REQUIREMENT, version['system_prompt'])
        self.assertEqual(version['execution_protocol'], 'tool_runtime_v1')
        self.assertFalse(json.loads(version['input_schema_json'])['fields'][0]['required'])
        self.assertEqual(json.loads(version['output_schema_json'])['result_contract']['export_formats'], ['xlsx'])
        self.model.chat_tools_exact.assert_not_called()
        return fid, did, version

    def assets(self, conn, fid, did, version, *, texts=TEXTS, page_start=5):
        ids = canonical_pages(conn, fid, did, user_id=self.user, texts=texts, page_start=page_start)
        run = uuid.uuid4().hex
        conn.execute('''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,
            status,options_json,created_at,run_purpose) VALUES(%s,%s,%s,%s,'','running',%s,'test','studio_eval')''',
            (run,version['skill_id'],version['skill_version_id'],self.user,json.dumps({'kb_scope':{'doc_ids':[did]}})))
        conn.commit()
        return run, ids

    def context(self, conn, version, run):
        registry = HostReceiptRegistry(request_id=run, scope=SCOPE_SKILL_KB, run_id=run)
        dispatch = SandboxDispatchContext(None,[],[],lambda *_a,**_kw:None,{},version,host_conn=conn,
            knowledge_receipt_registry=registry, evidence_ledger=EvidenceTokenLedger(run_id=run))
        ctx = RunToolContext.from_run(run_id=run,user_id=self.user,is_admin=True)
        tool = reader.build_read_skill_kb_section_tool(conn,receipt_minter=runtime._build_generic_kb_receipt_minter(registry))
        return tool.build_executor(ctx,dispatch),registry

    def test_create_apply_read_multirow_export_without_sandbox_or_model(self):
        with self.connection() as conn, TemporaryDirectory() as tmp:
            fid,did,version = self.draft(conn)
            run,ids = self.assets(conn,fid,did,version)
            seen = []
            def model(messages,tools,**kwargs):
                seen.append(copy.deepcopy(messages))
                self.assertEqual({s['function']['name'] for s in tools}, {'search_skill_kb','read_skill_kb_section','append_table_rows'})
                if len(seen)==1:
                    return {'tool_calls':[_tool_call('read_skill_kb_section',{'source_chunk_id':ids[1]})]}
                payload = json.loads([m['content'] for m in messages if m['role']=='tool'][-1])
                self.assertTrue(payload['ok'],payload)
                self.assertEqual([r['content'] for r in payload['results']],TEXTS[:2])
                rows = [dict(cells=dict(zip(COLUMNS,[f'合成药{idx}','超说明书内容','推荐用法','A',f'《{TITLE}》第{r["page_no"]}页'])),
                    basis=[dict(source_ref=r['source_ref'],quote=r['content'],page_no=r['page_no'])]) for idx,r in enumerate(payload['results'])]
                # The third row reuses a real ref but forges its page.
                rows.append(copy.deepcopy(rows[0]));rows[-1]['basis'][0]['page_no']=999
                return {'content':json.dumps(dict(columns=COLUMNS,rows=rows),ensure_ascii=False),'tool_calls':[]}
            cfg=replace(self.settings,storage_root=Path(tmp),sandbox_staged_dir=Path(tmp),tool_runtime_evidence_tokens_enabled=True)
            with patch.object(runtime,'get_settings',return_value=cfg), patch.object(runtime,'stage_input_files',return_value=Path(tmp)), \
                 patch.object(runtime,'cleanup_staged_dir'), patch('app.services.sandbox_backend_adapter.resolve_effective_backend',return_value='none'), \
                 patch('app.services.sandbox_backend_adapter.create_sandbox_session',side_effect=AssertionError('sandbox must not start')), \
                 patch('app.services.sandbox_build_service.get_active_packages_for_prompt',return_value={'python':[],'npm':[]}), \
                 patch('app.services.general_task_service._call_llm_with_tools',side_effect=model), \
                 patch('app.services.general_agent_runtime_service._get_artifacts_dir',return_value=Path(tmp)/'artifacts'):
                result=runtime.run_tool_runtime_agent(run_id=run,system_prompt=version['system_prompt'],user_input='按要求整理',
                    bound_files=[],agent_policy={'max_steps':5},version_meta=version,
                    run_tool_context=RunToolContext.from_run(run_id=run,user_id=self.user,is_admin=True),host_conn=conn)
            self.assertEqual(result['status'],'success',result.get('error'))
            table=result['output_object']
            self.assertEqual([r['status'] for r in table['rows']],['已核对依据','已核对依据','需人工'])
            self.assertEqual(len(result['artifacts']),1)
            book=load_workbook(result['artifacts'][0]['stored_path'])
            self.assertEqual(list(book.active.values)[0],tuple(COLUMNS+['依据','依据核对','需人工原因']))
            self.assertIn(f'《{TITLE}》第5页：'+TEXTS[0],book.active.cell(2,6).value)
            self.assertEqual(book.active.cell(4,7).value,'需人工')
            self.assertEqual(len(result['knowledge_grounding']['sources']),2)
            self.assertNotIn('write_file',seen[0][0]['content'])

    def test_continuation_partial_delivery_null_doc_id_and_revocation(self):
        with self.connection() as conn:
            fid,did,version=self.draft(conn);run,ids=self.assets(conn,fid,did,version)
            # A document_source slice owns a file, not a KB doc id.
            conn.execute("UPDATE retrieval_chunks SET source_scope='document_source',doc_id=NULL WHERE chunk_id=%s",(ids[1],));conn.commit()
            call,registry=self.context(conn,version,run)
            first=call({'source_chunk_id':ids[1],'max_chars':7}).payload
            self.assertTrue(first['ok'],first)
            self.assertEqual(first['results'][0]['content'],TEXTS[0][:7])
            self.assertEqual(registry.receipts[0].excerpt,TEXTS[0][:7])
            continuation=first['continuation'];contents=first['results'][0]['content']
            while continuation:
                p=call({'continuation':continuation,'max_chars':9}).payload
                self.assertTrue(p['ok'],p);contents+=''.join(r['content'] for r in p['results']);continuation=p['continuation']
            self.assertEqual(contents,''.join(TEXTS[:2]))
            self.assertFalse(call({'continuation':first['continuation']}).payload['ok'])
            pending=call({'document_name':TITLE,'section_path':['儿科'],'max_chars':1}).payload
            conn.execute('UPDATE skill_kb_bindings SET enabled=false WHERE skill_id=%s',(version['skill_id'],));conn.commit()
            before=len(registry.receipts)
            self.assertFalse(call({'continuation':pending['continuation']}).payload['ok'])
            self.assertEqual(len(registry.receipts),before)

    def test_ir_order_interleaves_blocks_tables_and_rejects_unbound_anchor(self):
        from app.services.document_version_scope_service import CanonicalDocumentScope
        with self.connection() as conn:
            fid,did,version=self.draft(conn);run,ids=self.assets(conn,fid,did,version)
            doc=conn.execute('SELECT active_parse_run_id,active_retrieval_projection_id FROM kb_documents WHERE doc_id=%s',(did,)).fetchone()
            exact=CanonicalDocumentScope(did,doc['active_parse_run_id'],doc['active_retrieval_projection_id'])
            tid=uuid.uuid4().hex
            conn.execute('''INSERT INTO document_tables(document_table_id,parse_run_id,table_id,page_no,page_numbers_json,
                order_index,caption_json,footnote_json,structure_status,parser_backend,table_asset_hash,source_block_ids_json)
                VALUES(%s,%s,%s,6,'[6]',2,'[]','[]','verified','synthetic','hash','[]')''',(tid,exact.active_parse_run_id,tid))
            conn.execute('UPDATE document_blocks SET order_index=order_index*2-1 WHERE parse_run_id=%s',(exact.active_parse_run_id,))
            conn.execute('''INSERT INTO kb_chunks(kb_chunk_id,doc_id,chunk_order,page_no,chunk_text,evidence_text,created_at,
                parse_run_id,projection_id,source_ref_json,section_path_json) VALUES(%s,%s,99,6,'table','table','test',%s,%s,%s,'[]')''',
                (tid,did,exact.active_parse_run_id,exact.active_projection_id,json.dumps({'table_id':tid})))
            self.assertEqual([u['kb_chunk_id'] for u in reader.ordered_children(conn,exact)],[ids[0],tid,ids[1],ids[2]])
            call,registry=self.context(conn,version,run)
            self.assertFalse(call({'source_chunk_id':'unbound'}).payload['ok'])
            self.assertEqual(len(registry.receipts),0)
            content = call({'source_chunk_id':ids[1]}).payload
            self.assertTrue(content['ok'], content)
            self.assertEqual([r['content'] for r in content['results']], [TEXTS[0], 'table', TEXTS[1]])
            self.assertTrue(content['complete'])
            self.assertEqual([r.excerpt for r in registry.receipts], [TEXTS[0], 'table', TEXTS[1]])

    def test_empty_launch_uses_exact_optional_schema_and_preserves_required_input_gate(self):
        from app.schemas.skill_runs import SkillRunCreateRequest
        from app.services import skill_run_router_service as router
        with self.connection() as conn:
            _, _, version = self.draft(conn)
            conn.execute("UPDATE skills SET status='published' WHERE skill_id=%s", (version['skill_id'],))
            conn.execute("UPDATE skill_versions SET is_published=1,runtime_status='ready',bundle_status='ready' WHERE skill_version_id=%s", (version['skill_version_id'],))
            from app.services.skill_runtime_policy import resolve_runtime_policy
            policy = resolve_runtime_policy(conn, version['skill_id'], user_id=self.user, is_admin=True,
                explicit_version_id=version['skill_version_id'])
            self.assertTrue(policy['can_run'], policy['reason'])
            payload = SkillRunCreateRequest(skill_id=version['skill_id'], skill_version_id=version['skill_version_id'])
            with patch.object(router, '_ensure_general_engine_enabled'), patch.object(router, 'create_general_task',
                    return_value=dict(run_id='mock-run', status='queued')) as create:
                result = router._create_general_skill_run(conn, payload, user_id=self.user, is_admin=True)
                self.assertEqual(result['runner_scope'], 'general')
                self.assertEqual(create.call_args.kwargs['skill_version_id'], version['skill_version_id'])
                self.assertEqual(create.call_args.args[1]['input_files'], [])
                self.assertEqual(create.call_args.args[1]['input_text'], '按已确认要求处理绑定资料。')
                required = json.loads(version['input_schema_json'])
                required['fields'][0]['required'] = True
                conn.execute('UPDATE skill_versions SET input_schema_json=%s WHERE skill_version_id=%s',
                    (json.dumps(required), version['skill_version_id']))
                with self.assertRaises(router.SkillRunRouteError):
                    router._create_general_skill_run(conn, payload, user_id=self.user, is_admin=True)
                self.assertEqual(create.call_count, 1)


class TableEvidenceAndExportTests(unittest.TestCase):
    def test_section_only_skill_keeps_shared_source_marker_instructions(self):
        dispatch = SimpleNamespace(knowledge_receipt_registry=object())
        prompt = runtime._append_generic_kb_marker_prompt('用户自定义要求', version_meta={},
            dispatch_ctx=dispatch, tool_schemas=[reader.SCHEMA])
        self.assertIn('[[source:<source_ref>]]', prompt)
        self.assertIn(reader.NAME, prompt)
        self.assertEqual(runtime._append_generic_kb_marker_prompt('用户自定义要求', version_meta={},
            dispatch_ctx=dispatch, tool_schemas=[]), '用户自定义要求')
        table_version = {'output_schema': {'result_contract': {'kind':'json', 'export_formats':['xlsx']}}}
        table_prompt = runtime._append_generic_kb_marker_prompt('JSON rows/basis', version_meta=table_version,
            dispatch_ctx=dispatch, tool_schemas=[reader.SCHEMA])
        self.assertIn('逐字', table_prompt)
        self.assertNotIn('[[source:', table_prompt)

    def test_export_contract_requires_existing_evidence_tool_runtime(self):
        from app.schemas.general_authoring import ResultContract
        from app.services.runtime_capability_catalog_service import normalize_runtime_declarations
        contract = ResultContract(kind='json', description='表格', required_keys=['columns', 'rows'], export_formats=['xlsx'])
        args = dict(input_schema={'fields':[{'key':'notes','type':'textarea','required':False}]},
            output_schema={'fields':[], 'result_contract':contract.model_dump()}, runtime_mode='deep_agent',
            execution_protocol='tool_runtime_v1', tools=['search_skill_kb', reader.NAME], evidence_required=True)
        self.assertEqual(set(normalize_runtime_declarations(**args)['enabled_tools']), {'search_skill_kb',reader.NAME})
        for change in ({'runtime_mode':'default'}, {'execution_protocol':None}, {'evidence_required':False}):
            with self.assertRaisesRegex(ValueError, 'structured_table_export_requires_evidence_tool_runtime'):
                normalize_runtime_declarations(**{**args, **change})
        self.assertNotIn('export_formats', ResultContract(kind='text', description='原合同').model_dump())

    def test_each_row_requires_delivered_quote_and_cell_pages(self):
        from app.services.structured_table_result_service import qualify_table
        source=dict(source_ref='s',document_id='d',document_name=TITLE,page_no=5,excerpt=TEXTS[0])
        base=dict(cells={'药名':'合成药甲'},basis=[dict(source_ref='s',quote=TEXTS[0])])
        rows=[copy.deepcopy(base) for _ in range(5)]
        rows[1]['basis']=[]
        rows[2]['basis'][0]['quote']='未交付的疗程999天'
        rows[3]['basis'][0]['source_ref']='forged'
        rows[4]['cells']['药名']=f'合成药甲《{TITLE}》第999页'
        safe,floor=qualify_table(dict(columns=['药名'],rows=rows),sources=[source])
        self.assertEqual([r['status'] for r in safe['rows']],['已核对依据']+['需人工']*4)
        self.assertTrue(floor['needs_manual'])

    def test_export_soft_truncation_and_formula_escape(self):
        from app.services.table_review_export_service import workbook_bytes
        from app.services.batch_export_presentation import TRUNCATED_NOTE
        table=dict(columns=['药名','说明'],rows=[dict(cells={'药名':'=1+1','说明':'长'*40000},basis=[],status='需人工',review_reasons=['无依据'])])
        book=load_workbook(BytesIO(workbook_bytes(table)))
        self.assertEqual(book.active.cell(2,1).data_type,'s')
        self.assertTrue(book.active.cell(2,2).value.endswith(TRUNCATED_NOTE))
        self.assertLessEqual(len(book.active.cell(2,2).value),32767)
