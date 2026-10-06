"""User-owned table review on V2: structure, receipts and persistence only.

No business vocabulary, check list, threshold or model route belongs here.
"""
from copy import copy, deepcopy
from collections import Counter
import json
import time

from fastapi import HTTPException
from app.core.database import dumps_json, loads_json, execute, fetch_one
from app.services.general_workflow_v2_executors import NodeFailure, RuntimeValue, NodeResult, WorkflowReceiptRegistry
from app.services.table_review_result_contract import bind_guideline_delivery, TableReviewProtocolError, _normalized

PROFILE = 'user_table_review/v1'
ITERATION_ID = 'review_objects'
MAX_ITEMS = 60
RESULT_SCHEMA = {'type': 'object', 'properties': {
    'result_json': {'type': 'string'}, 'used_source_refs': {'type': 'array', 'items': {'type': 'string'}}},
    'required': ['result_json']}
RESULT_PROMPT = '''\n【平台结果合同】返回JSON对象，result_json是JSON字符串：{"findings":[{"verdict":"合理/不合理/需人工","reason":"说明","basis":[{"source_ref":"本项真实返回编号","quote":"依据原文"}],"用户字段":"用户要求的值"}]}。
全部结构化结论放入findings，每项可增加用户要求的字段。无法完成或拿不准时verdict=需人工；有问题、不合理的判断verdict=不合理，并提供本次本对象工具返回的依据原文。不得把常识或用户输入当作工具依据。没有依据时需人工。每个对象至少返回一项，逐项遵守用户说明。'''


def definition(instructions, scope_refs=(), *, query_template='{{object}}'):
    def ref(n, k): return dict(scope='node', node_id=n, output_key=k, path=[])
    def item(k): return dict(scope='iteration', output_key='item', path=[k])
    def node(i, t, c): return dict(id=i, type=t, node_version=1, config=c, error_policy={'mode':'stop','max_attempts':1})
    def edges(ids): return [dict(id=a+'_'+b,source=a,target=b,source_port='default',target_port='control') for a,b in zip(ids,ids[1:])]
    body = []
    inputs = {'object': item('material')}
    prompt = instructions + '\n审核对象：{{object}}'
    if scope_refs:
        body += [node('query','template_transform',{'template':query_template,'inputs':{'object':item('query')}}),
                 node('guidelines','knowledge_retrieval',{'query_ref':ref('query','text'),'scope_refs':list(scope_refs)})]
        inputs['guidelines'] = ref('guidelines','text')
        prompt += '\n本项工具返回资料：{{guidelines}}'
    body += [node('judge','llm',{'inputs':inputs,'prompt_template':prompt,
              'output':{'mode':'object','json_schema':deepcopy(RESULT_SCHEMA)},
              'generation':{'temperature':0,'max_tokens':8192}}),
             node('result','table_review_result',{'mode':PROFILE,'prescription_ref':item('object'),'result_ref':ref('judge','object')})]
    return dict(format='general_workflow_v2',schema_version=1,nodes=[
        node('start','start_input',{'fields':[{'key':'file','label':'审核表格','type':'file','required':True},
                                             {'key':'mapping','label':'已确认列对应','type':'text','required':True}]}),
        node('prepare','table_prepare',{'mode':PROFILE,'file_ref':ref('start','file'),'mapping_ref':ref('start','mapping')}),
        node(ITERATION_ID,'iteration',{'items_ref':ref('prepare','items'),'max_concurrency':1,
              'body':{'nodes':body,'edges':edges([n['id'] for n in body]),'output_ref':ref('result','object')}}),
        node('output','output',{'fields':[{'key':'reports','label':'逐对象审核结果','value_ref':ref(ITERATION_ID,'items'),'primary':True,'nullable':False}]})],
        edges=edges(['start','prepare',ITERATION_ID,'output']))


def qualified_definition(graph):
    """Admit the bounded generic loop, with editable user prompt/query/scopes.

    A mode flag alone never grants the table route or bypasses the result gate.
    """
    from app.services.general_workflow_v2_service import compute_execution_definition_hash
    try:
        loop = next(n for n in graph['nodes'] if n['id'] == ITERATION_ID)
        body = loop['config']['body']['nodes']
        judge = next(n for n in body if n['id']=='judge')
        retrieval = next((n for n in body if n['id']=='guidelines'), None)
        query = next((n for n in body if n['id']=='query'), None)
        expected = definition('', retrieval['config']['scope_refs'] if retrieval else (),
                              query_template=query['config']['template'] if query else '{{object}}')
        expected_loop = expected['nodes'][2]
        next(n for n in expected_loop['config']['body']['nodes'] if n['id']=='judge')['config']['prompt_template'] = judge['config']['prompt_template']
        return bool(judge['config']['prompt_template'].strip()) and compute_execution_definition_hash(graph)==compute_execution_definition_hash(expected)
    except (KeyError, TypeError, StopIteration, ValueError):
        return False


def read_material(conn, inputs, user_id):
    from app.services.table_review_entry_service import file_path
    from app.services.patient_record_run_context import load_user
    from app.services.table_prescription_material import prepare_table_prescriptions
    mapping = loads_json(inputs['mapping'], {})
    if mapping.get('mapping_version') != 'user-table-coordinates/v1':
        raise ValueError('generic_table_mapping_required')
    actor = load_user(conn, user_id)
    return prepare_table_prescriptions(file_path(conn, inputs['file'], user_id, actor.role=='admin'),
        file_id=inputs['file'], sheet=mapping['sheet'], header_rows=mapping['header_rows'],
        data_start_row=mapping['data_start_row'], column_mapping=mapping['column_mapping'],
        mapping_version=mapping['mapping_version'], generic=True, group_key_field=mapping.get('group_key_field'),supply_days_mapping=mapping.get('supply_days_mapping'))


def prepare(ctx, inputs):
    from app.services.table_review_service import digest
    from app.services import workflow_v2_iteration_store as store
    with ctx.conn_factory() as conn:
        material = read_material(conn, inputs, ctx.user_id)
        if not 1 <= len(material['objects']) <= MAX_ITEMS:
            raise NodeFailure('workflow_iteration_limit_exceeded','表格支持1至60个审核对象')
        expected = ctx.runtime_options.get('table_material_hash')
        if expected and expected != digest(material):
            raise NodeFailure('workflow_table_freeze_drift','表格已变化，请重新预览确认')
        marker = {'kind':PROFILE,'inputs':inputs,'material_hash':digest(material),
                  'item_count':len(material['objects']), 'budget_seconds':len(material['objects'])*480+600,
                  'sources':[{'doc_id':d} for d in sorted({d for s in ctx.manifest.get('knowledge_scopes',{}).values() for d in s.get('resolved_doc_ids',[])})]}
        # Immutable item inputs and the run marker are committed before dispatch.
        if store.items(conn,ctx.parent_run_id):
            raise NodeFailure('workflow_table_freeze_drift','请新建表格审核运行')
        for index,obj in enumerate(material['objects']):
            store.insert_table(conn,ctx.parent_run_id,index,obj,profile=PROFILE,iteration_node_id=ITERATION_ID)
        original=fetch_one(conn,'SELECT inputs_json FROM general_runs WHERE run_id=%s',(ctx.parent_run_id,))
        execute(conn,'UPDATE general_runs SET inputs_json=%s WHERE run_id=%s',
                (dumps_json({**loads_json(original['inputs_json'],{}),'_table_review':marker}),ctx.parent_run_id))
        conn.commit()
    ctx.deadline = time.monotonic()+marker['budget_seconds']
    return NodeResult(outputs={'items':RuntimeValue([{'object':o,'material':dumps_json(o),'query':' '.join(dict.fromkeys(k+':'+v for r in o['rows'] for k,v in r['fields'].items() if v))} for o in material['objects']]),
                               'preview':RuntimeValue(material['structure_preview'])},trace={'item_count':len(material['objects'])})


def bind_deliveries(ctx, prompt, refs):
    """Only exact passages actually included in this object's judge prompt."""
    allowed = frozenset(d for s in ctx.manifest.get('knowledge_scopes',{}).values() for d in s.get('resolved_doc_ids',[]))
    deliveries=[]
    for entry in ctx.user_table_passages:
        if entry['source_ref'] not in refs or dumps_json(entry) not in prompt:
            continue
        try:
            deliveries.append(bind_guideline_delivery(registry=ctx.registry,run_id=ctx.parent_run_id,
                item_key=ctx.user_table_item['item_key'],source_ref=entry['source_ref'],
                delivered_text=entry['excerpt'],allowed_document_ids=allowed,generic=True))
        except TableReviewProtocolError:
            continue
    ctx.user_table_deliveries=tuple(deliveries)


def validate_result(obj, result, *, registry, run_id, deliveries):
    result = json.loads(result['result_json'])
    if not isinstance(result,dict) or set(result) != {'findings'} or not isinstance(result['findings'],list) or not result['findings']:
        raise ValueError('user_table_findings_required')
    findings=[]
    for raw in result['findings']:
        if not isinstance(raw,dict) or not isinstance(raw.get('reason'),str):
            raise ValueError('user_table_finding_invalid')
        finding=deepcopy(raw); verdict=raw.get('verdict'); basis=[]; rejected=[]
        if not isinstance(raw.get('basis',[]),list): raise ValueError('user_table_basis_invalid')
        for b in raw.get('basis',[]):
            if not isinstance(b,dict): raise ValueError('user_table_basis_invalid')
            source,quote=b.get('source_ref'),b.get('quote')
            delivery=next((d for d in deliveries if d.source_ref==source and d.run_id==run_id
                and d.item_key==obj['item_key'] and d.registry_id==registry.registry_id),None)
            receipt=registry.get(source) if isinstance(source,str) else None
            if (delivery is None or receipt is None or registry.run_id!=run_id or receipt.origin_run_id!=run_id
                    or receipt.registry_id!=registry.registry_id or not isinstance(quote,str)
                    or not quote.strip() or _normalized(quote) not in _normalized(delivery.text)):
                rejected.append({'source_ref':source,'reason':'quote_not_delivered'})
                continue
            basis.append(dict(source_ref=source,quote=quote,document_id=receipt.document_id,
                              document_name=receipt.document_name,page_no=receipt.page_no))
        gaps=[]
        if verdict not in ('合理','不合理','需人工'): gaps.append('verdict_unknown')
        if verdict=='不合理' and not basis: gaps.append('basis_missing')
        if rejected: gaps.append('citation_rejected')
        if obj.get('gaps'): gaps.append('input_gap')
        if gaps: verdict='需人工'
        finding.update(verdict=verdict,basis=basis,gap_reasons=gaps,rejected_citations=rejected)
        findings.append(finding)
    verdict='不合理' if any(f['verdict']=='不合理' for f in findings) else '需人工' if any(f['verdict']=='需人工' for f in findings) else '合理'
    return dict(verdict=verdict,findings=findings,item_key=obj['item_key'],pharmacist_review_status='pending')


def result_node(ctx,node,resolver):
    obj=resolver.resolve(node['config']['prescription_ref'],field_name='prescription_ref').value
    if ctx.user_table_item is None or obj['item_key']!=ctx.user_table_item['item_key']:
        raise NodeFailure('workflow_table_result_invalid','审核对象身份不一致')
    try:
        value=validate_result(obj,resolver.resolve(node['config']['result_ref'],field_name='result_ref').value,
                              registry=ctx.registry,run_id=ctx.parent_run_id,deliveries=ctx.user_table_deliveries)
    except (ValueError,KeyError,TypeError) as exc:
        raise NodeFailure('workflow_table_result_invalid','结构化审核结论不符合平台合同') from exc
    return NodeResult(outputs={'object':RuntimeValue(value,refs=frozenset(b['source_ref'] for f in value['findings'] for b in f['basis']))},
                      trace={'item_count':1})


def execute_items(ctx, callback):
    from app.services import workflow_v2_iteration_store as store
    values=[]
    with ctx.conn_factory() as conn: rows=store.items(conn,ctx.parent_run_id)
    for row in rows:
        ctx.check_budget()
        with ctx.conn_factory() as conn: row=store.update_table(conn,row,status='running',retry=True)
        item_ctx=copy(ctx)
        # A registry per object prevents cross-object receipt reuse, even within a run.
        item_ctx.registry=WorkflowReceiptRegistry(run_id=ctx.parent_run_id,request_id=f"table:{row['item_key']}")
        item_ctx.user_table_item=row
        item_ctx.user_table_started_at=time.monotonic()
        item_ctx.table_item_deadline=time.monotonic()+480
        item_ctx.user_table_passages=()
        item_ctx.user_table_deliveries=()
        if ctx.llm_invoke_factory:
            item_ctx.llm_invoke=ctx.llm_invoke_factory(item_ctx)
        item_ctx.user_table_calls=[{'tool':'compute_supply_days','row':r['row'],'result':r['calculations']} for r in loads_json(row['frozen_input_json'],{}).get('rows',[]) if r.get('calculations')]
        try:
            if len(row['frozen_input_json'])>60000:
                raise NodeFailure('workflow_table_input_too_large','对象输入过大，请缩小分组')
            _, value, refs, failure=callback(row['item_index'],item_ctx)
            if failure: raise NodeFailure(failure.get('error_code','workflow_table_item_failed'),'对象审核失败')
            if not isinstance(value,dict) or value.get('item_key')!=row['item_key']: raise NodeFailure('workflow_table_result_invalid')
            saved={'result':value,'tool_calls':item_ctx.user_table_calls,
                   'deliveries':[d.__dict__ for d in item_ctx.user_table_deliveries]}
            with ctx.conn_factory() as conn: store.update_table(conn,row,status='success',result=saved)
            values.append({'item_index':row['item_index'],'status':'success',**saved})
        except Exception as exc:
            # A persistence failure stops dispatch. Never return an unsaved success.
            with ctx.conn_factory() as conn:
                store.update_table(conn,row,status='failed',error_code=getattr(exc,'code','workflow_table_item_failed'),
                                   result={'tool_calls':item_ctx.user_table_calls,'deliveries':[d.__dict__ for d in item_ctx.user_table_deliveries]})
            values.append({'item_index':row['item_index'],'status':'failed','error_code':getattr(exc,'code','workflow_table_item_failed')})
            if not isinstance(exc,NodeFailure): raise
    return values


def summary(conn,run_id,*,user_id):
    from app.services.table_review_service import authorize, read_access
    from app.services import workflow_v2_iteration_store as store
    row,marker=authorize(conn,run_id,user_id)
    _,error=read_access(conn,run_id,user_id)
    if error: raise HTTPException(403,error)
    items=[]; counts=Counter()
    for r in store.items(conn,run_id):
        obj=loads_json(r['frozen_input_json'],{}); saved=loads_json(r['result_json'],{}) or {}
        result=saved.get('result'); status=result['verdict'] if result else 'technical_failures' if r['status']=='failed' else 'pending'
        counts['total']+=1; counts[status]+=1
        items.append(dict(item_index=r['item_index'],item_key=r['item_key'],group_key=obj.get('group_key'),
                          row_indices=obj['row_indices'],status=status,execution_status=r['status'],attempt=r['attempt'],
                          result=result,tool_calls=saved.get('tool_calls',[]),deliveries=saved.get('deliveries',[]),error_code=r['error_code']))
    return dict(kind=PROFILE,run_id=run_id,status=row['status'],counts=dict(counts),items=items,
                unfinished=any(i['execution_status'] in ('pending','running') for i in items))
