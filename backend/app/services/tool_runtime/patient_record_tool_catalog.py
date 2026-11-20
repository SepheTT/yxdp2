"""One Python-owned catalog, projected to deep_agent and future gateway specs.

Gateway projection is contract-only: no profile, grant or pi executor wiring.
"""
import asyncio
import math
import re
import uuid
from copy import deepcopy
from dataclasses import dataclass
from typing import Callable
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from app.core.database import bounded_run_connection, get_conn
from app.services.patient_record_qa_contract import ToolInput, DIMENSIONS
from app.services.patient_record_medication_tool import MedicationInput


class CatalogInput(ToolInput):
    # Model navigation uses a filter-bound cursor; Chat keeps its integer cursor.
    cursor: int | str = 0
    document_type: str | None = None
    document_types: list[str] = Field(default_factory=list, max_length=100)
    record_document_ids: list[str] = Field(default_factory=list, max_length=200)


class OriginalInput(ToolInput):
    # Catalog-only extension. The legacy Chat transport keeps its own shape.
    unit_ids: list[str] = Field(default_factory=list, max_length=20)


class QAInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    question: str | None = Field(None,min_length=1,max_length=4000)
    continuation: str | None = Field(None,max_length=128)
    cursor: int = Field(0,ge=0)
    page_size: int = Field(100,ge=1,le=200)


def redact_args(args):
    # Event/trace projection only; the model still receives the full envelope.
    return {'parameter_names':sorted(args)}


def safe_record_args(args, *, tool_name):
    """Bound single-run observability, never source refs, cursors or question text."""
    result = redact_args(args)
    page = args.get('page_no')
    if tool_name == 'patient_record_read_original':
        if isinstance(page, str) and re.fullmatch(r'[0-9]+', page) and len(page) <= 4300:
            page = int(page)
        elif type(page) is float and math.isfinite(page) and page.is_integer():
            page = int(page)
        if type(page) is int and page > 0:
            result['page_no'] = page
    words = args.get('keywords')
    if tool_name == 'patient_record_search' and isinstance(words, list) and all(isinstance(word, str) for word in words):
        remaining, bounded = 400, []
        for word in words[:20]:
            word = word.strip()[:min(80, remaining)]
            if word:
                bounded.append(word)
                remaining -= len(word)
            if not remaining:
                break
        result['keywords'] = bounded
    return result


def redact_result(result):
    return {k:result[k] for k in ('tool','status','qa_run_id','general_run_id','ok','error','reason') if k in result}


def display(tool, args, result=None):
    return {'display_title':tool.label,'display_summary':(result or {}).get('status') or '读取绑定病历'}


@dataclass(frozen=True)
class PatientRecordTool:
    name: str
    label: str
    description: str
    parameters: dict
    executor: Callable
    required_context: tuple = ('encounter_context',)
    read_effect: str = 'read'
    mints_evidence: bool = False
    redact_args: Callable = redact_args
    redact_result: Callable = redact_result
    display_projection: Callable = display


def execute_general_tool(conn, run_id, name, params):
    from app.services import patient_record_run_context as contexts
    from app.services import patient_record_slim_tools as tools, patient_record_qa_evidence as evidence
    from app.services.patient_record_output_budget import check
    definition=CATALOG[name]
    if set(params)-set(definition.parameters['properties']):
        raise ValueError('PATIENT_RECORD_TOOL_ARGUMENT_INVALID')
    args=(MedicationInput(**params) if name=='patient_record_medication_list' else
          (CatalogInput if name in ('patient_record_search','patient_record_overview') else
           OriginalInput if name == 'patient_record_read_original' else ToolInput)(
              tool=name,binding_revision=1,**params))  # revision is chat transport only.
    if isinstance(args, ToolInput) and (args.source_ref or args.continuation):
        context,version,run=contexts.receipt_context(conn,run_id,args.continuation or args.source_ref)
    else:context,version,run=contexts.new_qa_context(conn,run_id)
    call_id=str(uuid.uuid4())
    if name in ('patient_record_list_records','patient_record_medication_list') and not context.get('generation_id'):
        from app.services.patient_record_output_budget import paginate
        if name == 'patient_record_list_records' and args.category not in DIMENSIONS:
            raise HTTPException(422,'PATIENT_RECORD_CATEGORY_REQUIRED')
        label = '分类清单' if name == 'patient_record_list_records' else '用药清单'
        result = paginate(name, [], dict(status='classification_unavailable', total=None,
            citation_eligible=False, generation_id=None,
            notice=(context.get('facts_availability') or {}).get('notice') or label + '未就绪，请读原文；清单可能不完整，未就绪不代表没有记录。'), args.cursor, args.page_size)
    elif name=='patient_record_medication_list':
        from app.services.patient_record_medication_tool import bounded_list, material_list
        from app.services.material_blocks.assembly import MATERIAL_FETCH
        result=bounded_list(material_list(context),args,material_sources=MATERIAL_FETCH.get())
    else:result=tools.EXECUTORS[name](conn,context,version,run,args,call_id)
    response=check(name,{**result,'tool':name,'qa_run_id':context['qa_run_id'],'tool_call_id':call_id,
            **{k:context[k] for k in ('general_run_id','encounter_id','version_id','parse_run_id')}})
    contexts.revalidate(conn,context,lock=True)
    evidence.mark_returned(conn,context,call_id,response)
    return response


def _execute_read(run_id, name, params):
    with bounded_run_connection(get_conn) as conn:
        result=execute_general_tool(conn,run_id,name,params)
        conn.commit()
        return result


def _execute_qa(run_id, name, params):
    from app.services.patient_record_sourceqa_service import execute_general_run
    args=QAInput(**params)
    if args.continuation:
        from app.services.patient_record_run_context import start_run_context, revalidate
        from app.core.database import fetch_one
        import json
        with bounded_run_connection(get_conn) as conn:
            context,_,_=start_run_context(conn,run_id,args.continuation)
            revalidate(conn,context,lock=True)
            row=fetch_one(conn,'SELECT state_json FROM patient_record_qa_runs WHERE qa_run_id=%s AND general_run_id=%s',
                          (context['qa_run_id'],run_id))
            saved=json.loads(row['state_json'])
            if saved.get('status')=='running':raise ValueError('PATIENT_RECORD_QA_NOT_TERMINAL')
            result=saved['result']
    else:
        if not args.question or not args.question.strip():raise ValueError('PATIENT_RECORD_QUESTION_REQUIRED')
        if args.cursor:raise ValueError('PATIENT_RECORD_QA_CONTINUATION_REQUIRED')
        result=asyncio.run(execute_general_run(run_id,args.question))
    return page_qa(result,args)


def page_qa(result,args):
    from app.services.patient_record_output_budget import paginate, size, BUDGETS, ENVELOPE_RESERVE, check
    name='patient_record_qa'
    if size(result)<BUDGETS[name]-ENVELOPE_RESERVE-250:
        return check(name,{**result,'tool':name,'page':1,'page_count':1,'next_cursor':None,
            'continuation':None,'has_more':False,'paging_notice':'第 1/1 页，没有更多','output_budget':BUDGETS[name]})
    items=[]
    for field,value in result.items():
        if isinstance(value,list) and value:
            items.extend(dict(field=field,index=i,value=part) for i,part in enumerate(value))
        else:items.append(dict(field=field,value=value))
    page=paginate(name,items,{k:result[k] for k in ('qa_run_id','general_run_id','status') if k in result},
                  args.cursor,args.page_size)
    return check(name,{**page,'tool':name,'continuation':result['qa_run_id'] if page['has_more'] else None,
        'notice':'items 按 field/index 重组问答；json_fragment 按 item_index/fragment_index 拼接后解析。翻页复用已保存结果，不再调用模型。'})


def _definition(name, label, description, fields, *, required=(), eligible=False):
    properties=(OriginalInput if name == 'patient_record_read_original' else CatalogInput).model_json_schema()['properties']
    params={'type':'object','additionalProperties':False,
            'properties':{k:deepcopy(properties[k]) for k in fields},'required':list(required)}
    if name not in ('patient_record_search','patient_record_overview') and 'cursor' in params['properties']:
        params['properties']['cursor'] = deepcopy(ToolInput.model_json_schema()['properties']['cursor'])
    if 'category' in params['properties']:
        params['properties']['category']={'type':'string','enum':list(DIMENSIONS)}
    return PatientRecordTool(name,label,description,params,_execute_read,mints_evidence=eligible)


_TOOLS = (
    _definition('patient_record_overview','病历概况','只返回文书目录（类型、标题、页范围、数量）与分类计数。返回有上限、可翻页；PDF按页、院内快照按unit或文书读原文。计数不证明完整。',('cursor','page_size','document_type')),
    _definition('patient_record_list_records','病历分类','默认精简分类行与 fact_id/页号；fields 选择字段，query 匹配指定字段或默认名称（要查多个项目时传数组一次查完，任一匹配即返回，不要逐项分别调用），detail=true 读完整字段。返回有上限、可翻页；PDF按页、院内快照按unit或文书读原文。候选不可引用。',
                ('category','cursor','page_size','fields','query','detail'),required=('category',)),
    _definition('patient_record_search','搜索病历','搜索本版病历；document_types与record_document_ids取交集，未知文书ID报错；返回有上限、可翻页；PDF按页、院内快照按unit或文书读原文。命中只是候选。',
                ('keywords','cursor','page_size','include_other_text','document_types','record_document_ids'),required=('keywords',)),
    _definition('patient_record_read_original','病历原文','同一文书多处命中请合并一次读：可用record_document_id或unit_ids（最多20个，同一冻结版本）；一次批量调用计一次原文读取，总交付预算与单读相同，未读部分用continuation续读。PDF用page_no读整页，院内快照用unit_id或record_document_id读原文。start_unit_id/end_unit_id 读同页（PDF）或同文书（院内快照）内的连续单元范围；PDF原生文本的 unit_id 定位会向后补齐当前折行句。返回有上限、可翻页；优先使用 continuation，每个 source_ref 仅证明已交付区间。',
                ('source_ref','page_no','unit_id','unit_ids','record_document_id','representation','continuation','match_context','cursor','page_size','start_unit_id','end_unit_id'),eligible=True),
    PatientRecordTool('patient_record_qa','病历问答','仅回答绑定病历事实问题；返回有上限、可翻页（continuation+cursor 复用已保存结果）；PDF按页、院内快照按unit或文书读原文。保留增强核验、缺口和手写提示。',
                      QAInput.model_json_schema(),_execute_qa,mints_evidence=True),
    PatientRecordTool('patient_record_medication_list','用药清单',
        '读取宿主固定批次的精简用药清单；默认医嘱与出院带药，其他分区仅摘要。partition 可分页读取参考分区。'
        '返回有上限、可翻页；默认仅关键字段、组、问题、出现次数和页号，detail=true 查看详情。PDF按页、院内快照按unit或文书读原文。条目与出处仅供导航，必须 patient_record_read_original 交付原文后才能引用；partial 不证明完整。',
        MedicationInput.model_json_schema(),_execute_read),
)
CATALOG={tool.name:tool for tool in _TOOLS}
PATIENT_RECORD_TOOL_NAMES=frozenset(CATALOG)


def deep_agent_schema(tool):
    return {'type':'function','function':{'name':tool.name,'description':tool.description,
                                         'parameters':deepcopy(tool.parameters)}}


def gateway_specs():
    return [dict(name=t.name,label=t.label,description=t.description,parameters=deepcopy(t.parameters),
                 owner='python',execution_mode='async_job',timeout_ms=360000 if t.name=='patient_record_qa' else 30000,
                 replay_policy='never',max_effect=t.read_effect) for t in _TOOLS]


def tool_specs(names=PATIENT_RECORD_TOOL_NAMES):
    from app.services.tool_runtime.registry import ToolSpec, Realm
    return [ToolSpec(t.name,Realm.HOST_CONTEXT,t.read_effect,False,t.mints_evidence,
                     required_context=t.required_context) for t in _TOOLS if t.name in names]


def tool_catalog(names=PATIENT_RECORD_TOOL_NAMES, *, bound_observability=False):
    from app.services.tool_runtime.registry import ToolBuilder, ToolDispatchResult
    def builder(tool):
        def build(run_ctx, dispatch_ctx):
            def execute(args):
                # Persisted host binding and live actor, never metadata supplied by the model.
                from app.services.patient_record_run_context import start_run_context
                from app.services.material_blocks.transaction import HOST_CONNECTION, retry_locked
                host = HOST_CONNECTION.get()
                if host is not None and tool.executor is _execute_read:
                    if host is not dispatch_ctx.host_conn:
                        raise HTTPException(404,'PATIENT_RECORD_SCOPE_INVALID')
                    # Planned material batches are synchronous on the owning
                    # thread. Keep the shared version freeze + receipt writes
                    # on that same connection; version writers still wait.
                    # The caller alone owns commit/rollback.
                    def read():
                        context,_,_=start_run_context(host,run_ctx.run_id)
                        if context['user_id']!=run_ctx.user_id:
                            raise HTTPException(404,'PATIENT_RECORD_SCOPE_INVALID')
                        return ToolDispatchResult({'ok':True,**execute_general_tool(host,run_ctx.run_id,tool.name,args)})
                    return retry_locked(host, read)
                with get_conn() as conn:
                    context,_,_=start_run_context(conn,run_ctx.run_id)
                    if context['user_id']!=run_ctx.user_id:
                        raise HTTPException(404,'PATIENT_RECORD_SCOPE_INVALID')
                return ToolDispatchResult({'ok':True,**tool.executor(run_ctx.run_id,tool.name,args)})
            return execute
        return ToolBuilder(deep_agent_schema(tool),build,(lambda args: safe_record_args(args, tool_name=tool.name)) if bound_observability else tool.redact_args,tool.redact_result,
                           lambda args,result=None:tool.display_projection(tool,args,result))
    return {t.name:builder(t) for t in _TOOLS if t.name in names}


def authorized_spec(spec, run_ctx, dispatch_ctx):
    tool=CATALOG.get(spec.name)
    context=run_ctx.encounter_context
    meta=dispatch_ctx.version_meta or {}
    return bool(tool and isinstance(context,dict) and context.get('general_run_id')==run_ctx.run_id
        and context.get('user_id')==run_ctx.user_id and context.get('encounter_id') and context.get('version_id')
        and meta.get('runtime_adapter')=='deep_agent' and meta.get('execution_protocol')=='tool_runtime_v1'
        and dispatch_ctx.host_conn is not None
        and spec==tool_specs({tool.name})[0])
