"""Table domain on the existing item contract. Synthetic inputs/models only."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from io import BytesIO
import json
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch, MagicMock
from openpyxl import load_workbook
from app.services.check_items_contract import (
    LABELS, TABLE_MARKER, COLUMNS, declaration, bind_table_input, table_host_input, ItemIdentityError, validate_saved)
from app.services.structured_table_result_service import TableRowAccumulator
from app.services.tool_loop_budget import ToolLoopBudget
from tests.support.retired_check_items_fixture import table_check_declaration
from app.services.common_result_exit_service import submit_result, verify_submission, adopt_child_result
from app.services import user_table_review as table
from app.services.table_review_export_service import workbook_bytes


def version(k=3):
    return dict(skill_version_id='sv',skill_config=dict(table_review_contract=TABLE_MARKER),
        output_schema=dict(result_contract=table_check_declaration([dict(check_id=f'c{i}',
            label=f'检查{i}',instruction='按用户写明的检查要求审核') for i in range(k)])))


def obj(key='one'):
    return dict(file_id='file',file_hash='hash',sheet='原表',source_type='spreadsheet',
        item_key=key,row_indices=[2,3],group_key=key,gaps=[],
        rows=[dict(row=2,fields={'药品':'合成药A','剂量':'10mg'}),dict(row=3,fields={'药品':'合成药B','剂量':'20mg'})])


class TableItems(unittest.TestCase):
    def setUp(self, strict=False):
        self.version=version()
        if strict: self.version['output_schema']['result_contract']['checks'][0]['no_concern_basis_roles']=['object_original','reference_original']
        self.obj=obj();self.budget=ToolLoopBudget(SimpleNamespace());self.steps=[]
        self.acc=TableRowAccumulator(run_id='run',item_contract=declaration(self.version))
        self.message=bind_table_input(self.acc,self.obj,conn=None,user_id='actor',budget=self.budget,
            steps=self.steps,version_id='sv',revalidate=lambda:self.obj)
        self.registry=self.acc.registry
        self.refs=list(self.registry.delivery_windows)
        self.budget.input_sent([self.message])

    def claim(self,ref=None):
        ref=ref or self.refs[0]
        return dict(source_ref=ref,quote=self.registry.delivery_windows[ref]['text'])

    def row(self,check='c0',code='no_concern',basis=None,**kw):
        return dict(cells=dict(object_id='one',check_id=check,conclusion_code=code,
            conclusion='未发现重复',reason='【'+LABELS[code]+'】按用户要点核对本对象',recommendation='请药师核对') | kw,
            basis=[self.claim()] if basis is None else basis)

    def append(self,rows):
        return self.acc.append(dict(start_row=len(self.acc.item_rows),columns=COLUMNS,rows=rows))

    def finish(self,reason=None):
        return submit_result(dict(status='success',output='{"complete":true}'),version=self.version,
            original_input={'input':'host'},run_id='run',item_accumulator=self.acc,item_stop_reason=reason)

    def test_missing_reference_library_qualifies_table_and_batch_counts(self):
        from app.services.tool_runtime.reference_data_tools import interactions
        from app.services.runtime_limits import table_completion
        from app.services.check_items_contract import bind_table_input
        check = self.version['output_schema']['result_contract']['checks'][0]
        check['no_concern_requires_tools'] = ['check_drug_interactions']
        self.acc = TableRowAccumulator(run_id='run', item_contract=declaration(self.version))
        message = bind_table_input(self.acc, self.obj, conn=None, user_id='actor', budget=self.budget,
            steps=self.steps, version_id='sv', revalidate=lambda: self.obj)
        self.registry = self.acc.registry
        self.refs = list(self.registry.delivery_windows)
        self.budget.input_sent([message])
        with patch.dict(os.environ, {'CHECK_RUNNER_DDI_PACKAGE': ''}):
            payload = interactions(dict(drugs=['泮托拉唑', '利匹韦林']), self.registry)
        self.acc.returned('check_drug_interactions', payload)
        self.append([self.row(), self.row('c1'), self.row('c2')])
        sealed = self.finish()
        report = sealed['output_object']
        validate_saved(report)
        self.assertEqual(report['overall_verdict'], '需人工')
        self.assertEqual(report['completion']['counts']['manual_required'], 1)
        self.assertEqual(report['completion']['resolved_pairs'], 2)
        summary = table_completion(dict(items=[dict(result=dict(check_items_report=report))]), {})
        self.assertEqual((summary['expected'], summary['submitted'], summary['resolved']), (3, 3, 2))
        self.assertEqual([i['status'] for i in summary['items']], ['manual_required', 'done', 'done'])
        value = table.extract_child_result(self.obj, '', dict(run_id='run', status='success',
            check_items_report=report, evidence_floor=sealed['trace']['evidence_floor']), table.DEFAULT_RESULT_FORMAT)
        self.assertEqual(value['verdict'], '需人工')

    def test_enum_no_concern_and_scope_object_only_issue_needs_reference(self):
        self.append([self.row(),self.row('c1','not_applicable'),self.row('c2','issue')])
        report=self.finish()['output_object'];items=report['items']
        self.assertEqual([i['conclusion_code'] for i in items],['no_concern','not_applicable','manual_required'])
        self.assertEqual(items[0]['basis_status']['reference_original'],'not_required')
        self.assertIn('reference_original_basis_missing',items[2]['gap_reasons'])
        self.assertEqual(report['overall_verdict'],'需人工')
        self.assertEqual(report['completion']['resolved_pairs'],2)

    def test_first_formula_run_persists_independent_check_and_local_gap(self):
        from contextlib import nullcontext
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from app.core.database import dumps_json, loads_json
        from app.services import workflow_v2_iteration_store as store
        from app.services.table_prescription_material import prepare_table_prescriptions

        with TemporaryDirectory() as directory:
            path = Path(directory, 'two-fields.csv')
            path.write_text('数量,计算值\n2,=1+1\n', encoding='utf-8')
            frozen, = prepare_table_prescriptions(path, file_id='file', sheet='CSV', header_rows=[1],
                data_start_row=2, column_mapping={'数量': 'A', '计算值': 'B'},
                mapping_version='user-table-coordinates/v1', allow_partial=True)['objects']
        frozen['check_fields'] = {'c0': ['数量'], 'c1': ['计算值']}
        self.version = version(2)
        self.acc = TableRowAccumulator(run_id='run', item_contract=declaration(self.version))
        self.budget = ToolLoopBudget(SimpleNamespace())
        bound = bind_table_input(self.acc, frozen, conn=None, user_id='actor', budget=self.budget,
            steps=[], version_id='sv', revalidate=lambda: frozen)
        self.budget.input_sent([bound])
        self.registry = self.acc.registry
        self.refs = list(self.registry.delivery_windows)
        persisted = dict(item_index=0, item_key=frozen['item_key'], status='pending', attempt=0,
                         result_json=None, frozen_input_json=dumps_json(frozen))
        transitions = []

        def update(_conn, row, *, status, result=None, retry=False, **fields):
            persisted.update(status=status, attempt=row['attempt'] + int(retry),
                             result_json=dumps_json(result) if result else None, **fields)
            transitions.append((status, persisted['attempt']))
            return dict(persisted)

        def callback(index, _ctx):
            ledger_rows = [self.row(check, object_id=frozen['item_key']) for check in ('c0', 'c1')]
            self.append(ledger_rows)
            sealed = self.finish()
            return index, dict(item_key=frozen['item_key'], check_items_report=sealed['output_object']), frozenset(), {}

        ctx = SimpleNamespace(parent_run_id='batch', conn_factory=lambda: nullcontext(None), cancel_probe=None,
            check_budget=lambda: None, llm_invoke_factory=None, table_journal_drain=None, document_section_definition=None,
            user_table_definition={'nodes': [{'id': table.ITERATION_ID, 'config': {'max_concurrency': 1}}]})
        with patch.object(store, 'items', side_effect=lambda *_: [dict(persisted)]), \
                patch.object(store, 'update_table', side_effect=update), patch('app.services.batch_check_service.heartbeat'):
            result, = table.execute_items(ctx, callback)
        self.assertEqual(transitions, [('running', 1), ('success', 1)])
        self.assertEqual(result['status'], persisted['status'])
        items = loads_json(persisted['result_json'], {})['result']['check_items_report']['items']
        self.assertEqual([item['conclusion_code'] for item in items], ['no_concern', 'manual_required'])
        self.assertNotIn('input_gap', items[0]['gap_reasons'])
        self.assertIn('input_gap', items[1]['gap_reasons'])
        self.assertIn('公式值未核对', table.table_retry_block_reason(persisted))

    def test_keyword_independence_and_missing_pairs(self):
        self.append([self.row(conclusion='ABCDE')]);r=self.finish()['output_object']
        self.assertEqual(r['items'][0]['conclusion_code'],'no_concern')
        self.assertEqual([i['origin'] for i in r['items']],['model','host_missing','host_missing'])
        self.assertEqual(r['completion']['host_missing_pairs'],2)
        self.assertTrue(all(i['reason'] for i in r['items']))

    def test_forged_quote_and_foreign_object_are_local(self):
        for bad in ([dict(source_ref='fake',quote='伪造')],[dict(source_ref=self.refs[0],quote='剂量：100mg')]):
            self.setUp();self.append([self.row(basis=bad),self.row('c1')])
            items=self.finish()['output_object']['items']
            self.assertEqual(items[0]['conclusion_code'],'manual_required')
            self.assertEqual(items[1]['conclusion_code'],'no_concern')
        self.setUp()
        ref='other';source=deepcopy(self.registry.delivery_windows[self.refs[0]]['source'])
        source.update(source_ref=ref,unit_id=ref,object_id='two',table_ref=dict(source['table_ref'],item_key='two'))
        self.registry.prepare_window(ref,start=0,end=4,text='外来原文',source=source)
        self.registry.return_window(ref);self.registry.send_window(ref,0,'外来原文')
        self.append([self.row(basis=[self.claim(ref)])])
        self.assertIn('citation_rejected',self.finish()['output_object']['items'][0]['gap_reasons'])

    def test_prepared_and_returned_are_not_actual_delivery(self):
        self.setUp();w=self.registry.delivery_windows[self.refs[0]];w['sent_ranges']=[];w['actually_sent']=False
        self.append([self.row()]);i=self.finish()['output_object']['items'][0]
        self.assertEqual(i['conclusion_code'],'manual_required');self.assertIn('citation_rejected',i['gap_reasons'])

    def reference_submission(self, code):
        self.setUp(strict=code=='no_concern')
        ref='guide';text='合成指南重复用药的规范原文'
        self.registry.prepare_window(ref,start=0,end=len(text),text=text,source=dict(
            source_ref=ref,source_role='reference',source_kind='reference',origin_run_id='run',
            runtime_owner='tool_runtime',document_id='doc',document_name='指南',page_no=1))
        payload=dict(ok=True,results=[dict(source_ref=ref,content=text,page_no=1,doc_title='指南')])
        self.acc.returned('search_skill_kb',payload)
        self.budget.input_sent([dict(role='tool',content=json.dumps(payload))])
        from app.services.check_items_contract import authorize_source as real_authorize
        def auth(source,*args,**kwargs):
            return None if source['source_kind']=='reference' else real_authorize(source,*args,**kwargs)
        with patch('app.services.check_items_contract.authorize_source',side_effect=auth):
            self.append([self.row(code=code,basis=[self.claim(),self.claim(ref)])])
            r=self.finish()['output_object'];self.assertEqual(r['items'][0]['conclusion_code'],code)
            self.assertEqual(r['overall_verdict'],'不合理' if code=='issue' else '需人工')

    def test_reference_is_shared_registry_and_actual_transport(self):self.reference_submission('issue')
    def test_strict_no_concern_passes_with_actually_delivered_reference(self):self.reference_submission('no_concern')

    def test_frozen_identity_drift_is_fatal(self):
        self.append([self.row()]);self.obj['rows'][0]['fields']['剂量']='999mg'
        with self.assertRaisesRegex(ItemIdentityError,'input_changed'):self.finish()

    def test_replay_conflict_and_budget_keep_sealed_denominator(self):
        row=self.row();receipt=self.append([row]);self.assertEqual(receipt['saved_rows'],1)
        self.append([row]);self.assertEqual(len(self.acc.item_rows),1)
        self.append([self.row(conclusion='冲突')]);r=self.finish('max_steps')['output_object']
        self.assertEqual(r['items'][0]['conclusion_code'],'manual_required')
        self.assertEqual(r['completion']['expected_pairs'],3)
        self.assertEqual(r['completion']['host_missing_pairs'],2)

    def test_domain_and_marker_cannot_weaken_record_contract(self):
        from tests.unit.test_check_items_contract import version as record
        old=dict(skill_version_id='sv',output_schema=dict(result_contract=dict(kind='text')))
        self.assertIsNone(declaration(old))
        for bad in (dict(self.version,skill_config={}),dict(self.version,skill_config=dict(record_reading_contract='bound_document_items_v1'))):
            with self.assertRaises(ValueError):declaration(bad)
        clinical=record();clinical['output_schema']['result_contract']['checks'][0]['no_concern_basis_roles']=['object_original']
        with self.assertRaises(ValueError):declaration(clinical)
        clinical=record();clinical['output_schema']['result_contract']['checks'][0]['assessed_basis_roles']=['object_original']
        with self.assertRaises(ValueError):declaration(clinical)

    def test_batch_and_excel_project_items_without_any_text_matcher(self):
        self.append([self.row(),self.row('c1','not_applicable')]);sealed=self.finish()
        child=dict(run_id='run',status='success',check_items_report=sealed['output_object'],evidence_floor=sealed['trace']['evidence_floor'])
        with patch.object(table,'_extract_child_floor',side_effect=AssertionError('no text branch')), \
             patch('app.services.table_finding_evidence.record_basis',side_effect=AssertionError('no second matcher')):
            value=table.extract_child_result(self.obj,'总体结论：合理\ncontradictory prose',child,table.DEFAULT_RESULT_FORMAT)
        self.assertEqual(value['verdict'],'需人工');self.assertEqual(value['check_items'],sealed['output_object']['items'])
        report=sealed['output_object'];single=load_workbook(BytesIO(workbook_bytes(report)))
        batch=load_workbook(BytesIO(workbook_bytes(dict(kind=table.PROFILE,counts={'total':1,'需人工':1},items=[dict(
            item_index=0,item_key='one',group_key='one',row_indices=[2,3],rows=self.obj['rows'],status='需人工',result=value,
            child_run={},tool_calls=[],error_code=None)]))))
        self.assertEqual(single['逐项明细'].max_row,batch['点评结果'].max_row)
        for a,b in zip(list(single['逐项明细'].values)[1:],list(batch['点评结果'].values)[1:]):
            self.assertEqual(a[3:6],b[3:6])
            self.assertEqual(a[7:9],b[6:8])
            self.assertEqual(a[11],b[8])
            self.assertEqual(a[12:14],b[9:11])
        self.assertNotIn('结论明细',batch.sheetnames)
        self.assertTrue(verify_submission(sealed,run_id='run',version_id='sv',original_input={'input':'host'},check_input=True))
        adopted=adopt_child_result(sealed,run_id='run',version_id='sv',original_input={'input':'host'},check_input=True)
        self.assertEqual(adopted['output_object'],report)
        tampered=deepcopy(sealed);tampered['output_object']['items'][0]['conclusion']='tampered'
        with self.assertRaises(ValueError):adopt_child_result(tampered,run_id='run',version_id='sv')

    def test_schema_and_saved_configuration_accept_checks(self):
        from app.schemas.general_authoring import ResultContract
        from app.services.general_authoring_service import _draft_skill_config
        raw=self.version['output_schema']['result_contract'];self.assertEqual(ResultContract.model_validate(raw).model_dump()['checks'],raw['checks'])
        cfg=_draft_skill_config(dict(skill_spec=dict(runtime_mode='deep_agent',execution_protocol='tool_runtime_v1',
            input_schema=dict(fields=[dict(key='input',type='text',required=True)]),output_schema=self.version['output_schema'])))
        self.assertEqual(cfg['table_review_contract'],TABLE_MARKER)
        self.assertNotIn('record_reading_contract',cfg)

    def test_existing_authoring_tool_schema_transports_item_declaration(self):
        from jsonschema import validate
        from app.services.general_authoring_agent_service import _SKILL_TOOL_SCHEMAS
        args=dict(runtime_mode='deep_agent',execution_protocol='tool_runtime_v1',evidence_required=True,
            input_schema=dict(fields=[dict(key='input',label='对象',type='text',required=True)]),
            output_schema=dict(result_contract=self.version['output_schema']['result_contract']),system_prompt='审核')
        validate(args,_SKILL_TOOL_SCHEMAS['set_skill_spec'])

    def test_direct_input_has_honest_text_coordinates(self):
        frozen=table_host_input(None,'run','药名：合成药；剂量：10mg')
        self.assertEqual(frozen['source_type'],'entered_text');self.assertEqual(frozen['row_indices'],[1])
        self.assertTrue(frozen['file_id'].startswith('input:'))

    def test_input_gap_degrades_items_before_any_consumer_projection(self):
        original=obj();original['gaps']=[dict(reason='group_key_missing',row=2)]
        acc=TableRowAccumulator(run_id='run',item_contract=declaration(self.version))
        message=bind_table_input(acc,original,conn=None,user_id='actor',budget=ToolLoopBudget(SimpleNamespace()),
            steps=[],version_id='sv')
        acc.item_input.delivery.input_sent([message])
        self.acc=acc;self.registry=acc.registry;self.refs=list(acc.registry.delivery_windows)
        self.append([self.row(),self.row('c1'),self.row('c2')]);report=self.finish()['output_object']
        self.assertEqual(report['overall_verdict'],'需人工')
        self.assertTrue(all(i['conclusion_code']=='manual_required' and 'input_gap' in i['gap_reasons'] for i in report['items']))

    def test_table_snapshot_and_overall_cannot_be_tampered(self):
        self.append([self.row()]);r=self.finish()['output_object'];validate_saved(r)
        r['overall_verdict']='合理'
        with self.assertRaises(ValueError):validate_saved(r)

    def test_fixed_table_checks_do_not_force_a_decision_after_two_reads(self):
        self.acc.reads_since_submit = 2
        self.assertIsNone(self.acc.before_read('search_skill_kb', {}))
        self.acc.bind_budget(self.budget, self.steps)
        messages = []
        self.acc.compact_history(messages, [{'function': {'name': 'search_skill_kb'}}], {})
        self.assertFalse(any('续读暂停' in m['content'] or '连续两次读取' in m['content'] for m in messages))
        from app.services.tool_runtime.table_rows_tool import builder
        schema = builder(self.acc.item_contract).schema
        self.assertNotIn('每读一节立即保存', schema['function']['description'])
        self.assertNotIn('未见可疑还须规范原文', schema['function']['parameters']['properties']['rows']['items']['properties']['basis']['description'])

    def test_completed_table_checks_prompt_ack_without_resubmission(self):
        self.append([self.row(), self.row('c1'), self.row('c2')])
        self.acc.reads_since_submit = 2
        self.acc.bind_budget(self.budget, self.steps)
        messages = []
        self.acc.compact_history(messages, [{'function': {'name': 'append_table_rows'}}], {})
        reminders = [m['content'] for m in messages]
        self.assertTrue(any('无需额外确认' in m for m in reminders), reminders)
        self.assertFalse(any('提交已读资料中整理出的行' in m for m in reminders))

from tests.unit import test_user_table_review as pg_fixture


class TableItemsRuntimePG(unittest.TestCase):
    setUpClass=classmethod(pg_fixture.GenericTablePG.setUpClass.__func__)
    tearDownClass=classmethod(pg_fixture.GenericTablePG.tearDownClass.__func__)
    connection=pg_fixture.GenericTablePG.connection
    setUp=pg_fixture.GenericTablePG.setUp

    def run_items(self, *, batch=False, omit=False, saved_input=None, check_history=False, finalize=False, strict=False, label_mode=None, basis_correction=False, reference_tools=False, length_kind=None):
        from dataclasses import replace
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import uuid
        from app.core.config import get_settings
        from app.services import deep_agent_tool_runtime_service as runtime, workflow_v2_iteration_store as store
        from app.services.tool_runtime.run_tool_context import RunToolContext
        from app.services.trace_view_service import build_general_run_trace_payload
        from app.core.database import dumps_json, loads_json
        v=version(2);v.update(skill_id=self.sid,skill_version_id=self.sid,
            tool_runtime_tools_json=json.dumps(dict(enabled_tools=['search_skill_kb','read_skill_kb_section'])))
        if reference_tools:
            from app.services.tool_runtime.tool_authority import normalize_tool_runtime_tools
            v['tool_runtime_tools_json']=json.dumps(normalize_tool_runtime_tools(['check_drug_interactions','read_drug_label'],
                runtime_mode='deep_agent',execution_protocol='tool_runtime_v1'))
        if strict:
            v['output_schema']['result_contract']['checks'][0]['no_concern_basis_roles']=['object_original','reference_original']
        if batch:
            table.prepare(self.ctx,self.inputs)
            with self.connection() as conn: entries=store.items(conn,self.run_id)
        else: entries=[None]
        results=[]
        for entry in entries:
            child_id=uuid.uuid4().hex
            binding=dict(parent_run_id=self.run_id,item_key=entry['item_key']) if batch else None
            child_ctx=SimpleNamespace(parent_run_id=self.run_id,user_table_child=dict(run_id=child_id),
                user_table_calls=[],evidence_version=None)
            with self.connection() as conn,TemporaryDirectory() as tmp:
                conn.execute('''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,parent_run_id,input_text,
                    status,inputs_json,created_at) VALUES(%s,%s,%s,%s,%s,'合成输入','running',%s,'test')''',
                    (child_id,self.sid,self.sid,self.user,self.run_id if batch else None,dumps_json(saved_input or {})))
                if entry:entry=store.update_table(conn,entry,status='running',retry=True,result={'child_run':{'run_id':child_id}})
                conn.commit()
                calls=[]
                submitted=[]
                advertised_basis = []
                def model(messages,tools,**kwargs):
                    calls.append(deepcopy(messages))
                    if length_kind and len(calls)==2:
                        # Complete identities and evidence must survive a text-JSON length stop.
                        self.assertEqual([t['function']['name'] for t in tools],['append_table_rows'])
                        return dict(tool_calls=[dict(id='rest',type='function',function=dict(name='append_table_rows',
                            arguments=json.dumps(dict(start_row=1,columns=COLUMNS,rows=submitted[1:]))))])
                    if any(m['role']=='tool' for m in messages):
                        receipt=next(json.loads(m['content']) for m in reversed(messages) if m['role']=='tool')
                        # Deliberately ack first in normal loop: host must reuse submit-only closing.
                        if (label_mode=='correct' or basis_correction) and (finalize or len(calls)>2) and receipt.get('correction_rows'):
                            fixed=deepcopy(submitted[0]);fixed['cells']['reason']='【未见可疑】纠正后的逐项理由'
                            if basis_correction:
                                packet=next(json.loads(m['content']) for m in calls[0] if 'table_originals' in m.get('content',''))
                                original=packet['table_originals'][0]
                                fixed['basis']=[dict(source_ref=original['source']['source_ref'],quote=original['text'])]
                            return dict(tool_calls=[dict(id='correct',type='function',function=dict(name='append_table_rows',
                                arguments=json.dumps(dict(start_row=receipt['next_start_row'],columns=COLUMNS,rows=[fixed]))))])
                        return dict(content='{"complete":true}')
                    packet=next(json.loads(m['content']) for m in messages if 'table_originals' in m.get('content',''))
                    append_tool = next(t['function'] for t in tools if t['function']['name'] == 'append_table_rows')
                    advertised_basis.append((
                        packet['cell_refs'],
                        append_tool['parameters']['properties']['rows']['items']['properties']['basis'],
                        messages[0]['content'],
                    ))
                    if reference_tools:
                        self.assertLessEqual({'check_drug_interactions','read_drug_label'},{t['function']['name'] for t in tools})
                    original=packet['table_originals'][0];object_id=packet['coverage_snapshot']['object_ids'][0]
                    rows=[dict(cells=dict(object_id=object_id,check_id=f'c{i}',conclusion_code='no_concern',
                        conclusion='未发现重复',reason='【未见可疑】已按用户要点逐项检查',recommendation=''),
                        basis=[dict(source_ref=original['source']['source_ref'],quote=original['text'])]) for i in range(1 if omit else 2)]
                    if label_mode:
                        rows[0]['cells']['reason']='【问题提示】与代码不一致' if label_mode!='missing' else '缺少标签'
                    if basis_correction: rows[0]['basis']=[]
                    submitted.extend(deepcopy(rows))
                    if length_kind:
                        first=json.dumps(dict(start_row=0,columns=COLUMNS,rows=rows[:1]),ensure_ascii=False)
                        if length_kind=='partial':
                            first=first[:-2]+', {"cells":'  # one whole row, then a torn row
                        return dict(content=first,finish_reason='length',usage=dict(completion_tokens=8192))
                    return dict(tool_calls=[dict(id='append',type='function',function=dict(name='append_table_rows',
                        arguments=json.dumps(dict(start_row=0,columns=COLUMNS,rows=rows))))])
                cfg=replace(get_settings(),storage_root=Path(tmp),sandbox_staged_dir=Path(tmp))
                from contextlib import nullcontext
                closing = patch.object(ToolLoopBudget, 'stop_reason', return_value='input_cap') if finalize else nullcontext()
                with closing, patch.object(runtime,'get_settings',return_value=cfg),patch.object(runtime,'stage_input_files',return_value=Path(tmp)), \
                     patch.object(runtime,'cleanup_staged_dir'),patch('app.services.sandbox_backend_adapter.resolve_effective_backend',return_value='none'), \
                     patch('app.services.sandbox_backend_adapter.create_sandbox_session',side_effect=AssertionError('no sandbox')), \
                     patch('app.services.sandbox_build_service.get_active_packages_for_prompt',return_value={'python':[],'npm':[]}), \
                     patch('app.services.general_task_service._call_llm_with_tools',side_effect=model), \
                     patch('app.services.general_agent_runtime_service._get_artifacts_dir',return_value=Path(tmp)/'artifacts'):
                    result=runtime.run_tool_runtime_agent(run_id=child_id,system_prompt='合成检查要求',user_input='合成药：10mg',
                        evidence_input='input: 合成药：10mg' if saved_input is not None else {},
                        bound_files=[],agent_policy=dict(allow_code_execution=False,max_steps=4),version_meta=v,host_conn=conn,
                        table_object_binding=binding,run_tool_context=RunToolContext.from_run(run_id=child_id,user_id=self.user,is_admin=False))
                self.assertEqual(result['status'],'success',result)
                self.assertTrue(advertised_basis, '首次提交工具未送达测试模型')
                cell_refs, basis_schema, system_prompt = advertised_basis[0]
                self.assertEqual(bool(cell_refs), batch)
                if batch:
                    self.assertIn('cell_ref', basis_schema['items']['properties'])
                    self.assertIn('cell_ref', system_prompt)
                else:
                    self.assertNotIn('cell_ref', json.dumps(basis_schema))
                    self.assertCountEqual(basis_schema['items']['required'], ['source_ref', 'quote'])
                    self.assertNotIn('cell_ref', system_prompt)
                self.assertTrue(verify_submission(result,run_id=child_id,version_id=self.sid,original_input=saved_input or {},check_input=True))
                self.assertEqual(submit_result(result,version=v,original_input=saved_input or {},run_id=child_id),result)
                r=result['output_object'];degraded=strict or label_mode in ('missing','mismatch')
                self.assertEqual(r['overall_verdict'],'需人工' if omit or degraded else '合理')
                self.assertEqual(r['completion']['expected_pairs'],2)
                self.assertEqual(r['items'][0]['conclusion_code'],'manual_required' if degraded else 'no_concern')
                if strict: self.assertIn('reference_original_basis_missing',r['items'][0]['gap_reasons'])
                if label_mode in ('missing','mismatch'): self.assertIn('conclusion_reason_inconsistent',r['items'][0]['gap_reasons'])
                if label_mode=='correct': self.assertEqual(r['items'][0]['reason_correction']['attempts'],1)
                self.assertTrue(result['artifacts'])
                expected_calls = ((4 if label_mode=='correct' or basis_correction else 3)
                                  if (label_mode or strict or basis_correction) and not finalize
                                  else 2 if omit or finalize else 1)
                if length_kind:
                    expected_calls=2
                    hits=[h for step in result['trace']['steps'] for h in step.get('limit_hits',[]) if h['code']=='output_cap']
                    self.assertTrue(hits)
                    self.assertTrue(all(h['effect']=='continued' for h in hits))
                self.assertEqual(len(calls), expected_calls)
                if expected_calls == 1:
                    self.assertTrue(any(s.get('tool') == 'table_items_host_finish' for s in result['trace']['steps']))
                if basis_correction:
                    self.assertEqual(r['completion']['correction_counts']['object_original_basis_missing'],dict(offered=1,attempts=1,successes=1))
                    self.assertTrue(any(s.get('tool')=='check_item_correction' and s.get('success') for s in result['trace']['steps']))
                if check_history:
                    previous = next(call for message in calls[1] for call in message.get('tool_calls', [])
                                    if call['function']['name'] == 'append_table_rows')
                    args = json.loads(previous['function']['arguments'])
                    self.assertEqual(set(args), {'start_row', 'columns', 'rows'})
                    self.assertEqual(len(args['rows']), 1 if omit else 2)
                    self.assertEqual(args['rows'][0]['cells']['check_id'], 'c0')
                    packet = next(json.loads(m['content']) for m in calls[0]
                                  if 'table_originals' in m.get('content', ''))
                    self.assertEqual(args['rows'][0]['basis'][0]['quote'], packet['table_originals'][0]['text'])
                    from jsonschema import validate
                    from app.services.tool_runtime.table_rows_tool import builder
                    validate(args, builder(declaration(v)).schema['function']['parameters'])
                conn.execute('UPDATE general_runs SET status=\'success\',output=%s,output_object_json=%s,trace_json=%s WHERE run_id=%s',
                    (result['output'],dumps_json(r),dumps_json(build_general_run_trace_payload(runtime_mode='deep_agent',agent_trace=result['trace'])),child_id))
                conn.commit()
                from app.services.skill_run_router_service import get_skill_run_detail
                with patch('app.services.skill_run_router_service.get_settings',return_value=replace(cfg,feature_general_engine=True)):
                    detail=get_skill_run_detail(conn,child_id,user_id=self.user,role='member',department=None,is_department_head=False)
                self.assertEqual(detail['analysis_result']['output_object'],r)
                from app.services.general_task_service import _validate_general_authoring_result_contract
                _validate_general_authoring_result_contract(v,result)
                invalid=deepcopy(result);invalid['output_object']['items'][0]['conclusion']='伪造保存值'
                with self.assertRaises(ValueError):_validate_general_authoring_result_contract(v,invalid)
                if batch:
                    with patch.object(table,'_extract_child_floor',side_effect=AssertionError('legacy branch forbidden')):
                        captured=table.capture_child(child_ctx,conn,child_run_id=child_id,frozen=dict(skill_id=self.sid,skill_version_id=self.sid))
                        value=table.extract_child_result(loads_json(entry['frozen_input_json'],{}),'wrong prose',captured,table.DEFAULT_RESULT_FORMAT)
                    self.assertEqual(value['check_items'],r['items'])
                    store.update_table(conn,entry,status='success',result={'result':value,'child_run':captured})
                results.append(r)
        return results

    def test_strict_no_concern_without_reference_seals_manual(self):self.run_items(strict=True)
    def test_length_after_complete_batch_continues_from_next_row(self):self.run_items(length_kind='complete')
    def test_length_inside_json_keeps_only_whole_rows_then_continues(self):self.run_items(length_kind='partial')
    def test_items_run_exposes_enabled_reference_tools(self):
        # This test exercises declared-tool exposure with available libraries.
        # Host package absence is covered by test_reference_tool_availability.
        with patch('app.services.tool_runtime.reference_data_tools.unavailable_reference_tools', return_value={}):
            self.run_items(reference_tools=True)
    def test_reason_missing_and_mismatch_seal_manual(self):
        for mode in ('missing','mismatch'):
            with self.subTest(mode=mode): self.run_items(label_mode=mode)
    def test_reason_correction_reuses_submission_only_closing(self):self.run_items(label_mode='correct')
    def test_reason_correction_passes_in_budget_closing(self):self.run_items(label_mode='correct',finalize=True)
    def test_basis_correction_reuses_submission_only_closing(self):self.run_items(basis_correction=True)
    def test_basis_correction_passes_in_budget_closing(self):self.run_items(basis_correction=True,finalize=True)

    def test_single_real_tool_loop_seals_without_judgement_words(self):self.run_items()
    def test_single_seals_persisted_inputs_before_outer_submission(self):
        self.run_items(saved_input={'input_text':'input: 合成药：10mg','input_files':[], 'options':{}})
    def test_single_omitted_check_is_host_missing(self):self.run_items(omit=True)
    def test_successful_item_submission_history_keeps_valid_rows(self):
        self.run_items(check_history=True, omit=True)
    def test_submit_only_item_history_keeps_valid_rows(self):
        self.run_items(check_history=True, finalize=True)
    def test_batch_frozen_objects_actual_tool_loop_capture_and_projection(self):
        reports=self.run_items(batch=True)
        self.assertEqual(len(reports),2)
        self.assertEqual(len({r['table_ref']['item_key'] for r in reports}),2)
        with self.connection() as conn:summary=table.summary(conn,self.run_id,user_id=self.user)
        self.assertEqual(summary['counts']['合理'],2)
        for item in summary['items']:self.assertEqual(item['result']['completion']['resolved_pairs'],2)
        book=load_workbook(BytesIO(workbook_bytes(summary)))
        self.assertEqual(book['点评结果'].max_row,5)
        self.assertEqual(book['逐对象汇总'].max_row,3)
        self.assertEqual(len({r[1] for r in book['点评结果'].iter_rows(min_row=2,values_only=True)}),2)

from tests.unit import test_authoring_gaps_batch1 as creation_fixture


class TableItemsAuthoringPG(unittest.TestCase):
    setUpClass=classmethod(creation_fixture.AuthoringGapsPG.setUpClass.__func__)
    tearDownClass=classmethod(creation_fixture.AuthoringGapsPG.tearDownClass.__func__)
    connection=creation_fixture.AuthoringGapsPG.connection
    setUp=creation_fixture.AuthoringGapsPG.setUp

    # Without the checker opt-in, conversational table authoring produces the item ledger.
    def test_one_line_two_semantic_checks_review_edit_confirm_and_save(self):
        import uuid
        from app.services import general_authoring_session_service as sessions
        raw='检查同类重复用药和剂量。判同类重复未发现问题时也须引用资料原文。\nExcel保留处方号、诊断、原文。'
        with self.connection() as conn:
            session=sessions.create_session(conn,payload=dict(request_id=uuid.uuid4().hex,object_type='skill',operation='create',
                description=raw,brief_choices=dict(object='table',source='runtime',result='json',multiple_steps=False)),
                user_id=self.user,is_admin=True,store=self.store)
            self.model.call_structured_exact.return_value=(dict(turn_type='checks',checks=[
                dict(label='同类重复用药',instruction='检查同类重复用药',source_quote='检查同类重复用药和剂量。判同类重复未发现问题时也须引用资料原文。',no_concern_basis_roles=['object_original','reference_original']),
                dict(label='剂量',instruction='检查剂量',source_quote='检查同类重复用药和剂量。')],
                shared_source_quotes=['Excel保留处方号、诊断、原文。']),{})
            def confirm(s):
                return sessions.confirm_brief(conn,session_id=s['session_id'],payload=dict(expected_revision=s['revision'],
                    expected_brief_revision=s['brief']['revision'],content_hash=s['brief']['content_hash'],turn_id=uuid.uuid4().hex),
                    user_id=self.user,is_admin=True,store=self.store,llm_client=self.model)
            before=conn.execute('SELECT count(*) AS n FROM skills').fetchone()['n']
            reviewed=confirm(session)
            self.assertEqual(reviewed['revision'],0);self.assertEqual(reviewed['brief_phase'],'review')
            self.assertEqual(len(reviewed['brief']['table_checks']),2)
            self.assertTrue(all(c['supplemental_source_quotes'] == ['Excel保留处方号、诊断、原文。']
                                for c in reviewed['brief']['table_checks']))
            self.assertEqual(reviewed['brief']['table_checks'][0]['no_concern_basis_roles'],['object_original','reference_original'])
            self.assertEqual(reviewed['brief']['table_checks'][1]['no_concern_basis_roles'],['object_original'])
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM skills').fetchone()['n'],before)
            self.assertIsNone(reviewed['brief']['confirmation'])
            checks=deepcopy(reviewed['brief']['table_checks']);checks[1]['instruction']='按用户修改后的剂量口径检查'
            checks[1]['no_concern_basis_roles']=['object_original','reference_original']
            edited=sessions.edit_brief(conn,session_id=reviewed['session_id'],payload=dict(expected_revision=0,
                expected_brief_revision=reviewed['brief']['revision'],raw_text=raw,choices=reviewed['brief']['choices'],table_checks=checks),
                user_id=self.user,is_admin=True,store=self.store)
            self.assertNotEqual(edited['brief']['content_hash'],reviewed['brief']['content_hash'])
            generated=confirm(edited)
            self.assertEqual(generated['revision'],1,generated.get('turn_validation'))
            contract = self.store.get_session(user_id=self.user,session_id=session['session_id'])['current_valid_snapshot']['skill_spec']['output_schema']['result_contract']
            self.assertEqual((contract['kind'], contract['schema_version']), ('table_review_report', 'check_items/v1'))
            self.assertEqual([c['no_concern_basis_roles'] for c in contract['checks']],
                             [['object_original', 'reference_original']] * 2)
            self.model.call_structured_exact.assert_called_once()
            applied=sessions.apply_session(conn,session_id=session['session_id'],expected_revision=1,
                apply_request_id=uuid.uuid4().hex,brief_review_hash=generated['coverage']['candidate_hash'],
                user_id=self.user,is_admin=True,store=self.store)
            saved=conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(applied['apply_result']['skill_version_id'],)).fetchone()
            cfg=json.loads(saved['skill_config_json']);self.assertEqual(cfg['table_review_contract'], 'frozen_table_items_v1')
            self.assertEqual(json.loads(saved['output_schema_json'])['result_contract']['kind'], 'table_review_report')
            self.assertFalse(saved['is_published'])

    def test_creation_invented_requirement_quote_is_rejected_before_card_write(self):
        from app.services import general_authoring_session_service as sessions
        client=MagicMock();client.call_structured_exact.return_value=(dict(turn_type='checks',checks=[dict(label='凭空检查',instruction='新增标准',source_quote='用户没有写过')]),{})
        with patch.object(sessions,'_assert_route_stable',return_value=self.route):
            with self.assertRaises(ValueError):
                sessions._organize_table_checks(None,dict(session_id='session',brief=dict(raw_text='只查重复')),user_id=self.user,llm_client=client)


class TableItemsFrontend(unittest.TestCase):
    def test_table_projection_checklist_edit_and_record_regression_dom(self):
        import os
        from pathlib import Path
        import subprocess
        frontend=Path(__file__).resolve().parents[3]/'frontend'
        deps=Path(os.environ.get('FRONTEND_TEST_NODE_MODULES') or frontend/'node_modules')
        env=dict(os.environ,NODE_PATH=str(deps))
        for script in ('skill-run/PatientRecordReport.items.dom.test.tsx',
                       'skill-run/UserTableReview.dom.test.tsx'):
            with self.subTest(script=script):
                result=subprocess.run(['node','--import','tsx','src/components/'+script],cwd=frontend,env=env,
                    capture_output=True,text=True,timeout=30)
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)
