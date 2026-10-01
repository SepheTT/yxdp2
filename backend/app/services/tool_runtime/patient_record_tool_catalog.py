"""One Python-owned catalog, projected to deep_agent and future gateway specs.

Gateway projection is contract-only: no profile, grant or pi executor wiring.
"""
import asyncio
import uuid
from copy import deepcopy
from dataclasses import dataclass
from typing import Callable
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from app.core.database import get_conn
from app.services.patient_record_qa_contract import ToolInput, DIMENSIONS
from app.services.patient_record_medication_tool import MedicationInput


class QAInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    question: str = Field(min_length=1,max_length=4000)


def redact_args(args):
    # Event/trace projection only; the model still receives the full envelope.
    return {'parameter_names':sorted(args)}


def redact_result(result):
    return {k:result[k] for k in ('tool','status','qa_run_id','general_run_id','ok','error') if k in result}


def display(tool, args, result=None):
    return {'title':tool.label,'summary':(result or {}).get('status') or '读取绑定病历'}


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
    from app.services import patient_record_tools as tools, patient_record_qa_evidence as evidence
    definition=CATALOG[name]
    if set(params)-set(definition.parameters['properties']):
        raise ValueError('PATIENT_RECORD_TOOL_ARGUMENT_INVALID')
    args=(MedicationInput(**params) if name=='patient_record_medication_list' else
          ToolInput(tool=name,binding_revision=1,**params))  # revision is chat transport only.
    if isinstance(args, ToolInput) and (args.source_ref or args.continuation):
        context,version,run=contexts.receipt_context(conn,run_id,args.continuation or args.source_ref)
    else:context,version,run=contexts.new_qa_context(conn,run_id)
    call_id=str(uuid.uuid4())
    if name=='patient_record_medication_list':
        from app.services.patient_record_medication_tool import execute
        result=execute(context,args)
    else:result=tools.execute_context_tool(conn,context,version,run,args,call_id)
    contexts.revalidate(conn,context,lock=True)
    evidence.mark_returned(conn,context,call_id,result)
    return {**result,'tool':name,'qa_run_id':context['qa_run_id'],'tool_call_id':call_id,
            **{k:context[k] for k in ('general_run_id','encounter_id','version_id','parse_run_id')},
            'request':params}


def _execute_read(run_id, name, params):
    with get_conn() as conn:
        result=execute_general_tool(conn,run_id,name,params)
        conn.commit()
        return result


def _execute_qa(run_id, name, params):
    from app.services.patient_record_sourceqa_service import execute_general_run
    args=QAInput(**params)
    if not args.question.strip():raise ValueError('PATIENT_RECORD_QUESTION_REQUIRED')
    return {**asyncio.run(execute_general_run(run_id,args.question)),'tool':name}


def _definition(name, label, description, fields, *, required=(), eligible=False):
    properties=ToolInput.model_json_schema()['properties']
    params={'type':'object','additionalProperties':False,
            'properties':{k:deepcopy(properties[k]) for k in fields},'required':list(required)}
    if 'category' in params['properties']:
        params['properties']['category']={'type':'string','enum':list(DIMENSIONS)}
    return PatientRecordTool(name,label,description,params,_execute_read,mints_evidence=eligible)


_TOOLS = (
    _definition('patient_record_overview','病历概况','读取宿主绑定版本的概况；计数不证明完整。',()),
    _definition('patient_record_list_records','病历分类','读取固定分类批次；候选不可引用，须回读原文。',
                ('category','cursor','page_size'),required=('category',)),
    _definition('patient_record_search','搜索病历','搜索本版病历；命中只是候选，须回读原文。',
                ('keywords','cursor','page_size','include_other_text'),required=('keywords',)),
    _definition('patient_record_read_original','病历原文','读取原文及 continuation；成功交付的原文可引用。',
                ('source_ref','page_no','unit_id','representation','continuation','match_context'),eligible=True),
    PatientRecordTool('patient_record_qa','病历问答','仅回答绑定病历的事实问题；保留增强核验、缺口和手写提示。',
                      QAInput.model_json_schema(),_execute_qa,mints_evidence=True),
    PatientRecordTool('patient_record_medication_list','用药清单',
        '读取宿主固定批次的精简用药清单；默认医嘱与出院带药，其他分区仅摘要。partition 可分页读取参考分区。'
        '条目与出处仅供导航，必须 patient_record_read_original 交付原文后才能引用；partial 不证明完整。',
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


def tool_catalog(names=PATIENT_RECORD_TOOL_NAMES):
    from app.services.tool_runtime.registry import ToolBuilder, ToolDispatchResult
    def builder(tool):
        def build(run_ctx, dispatch_ctx):
            def execute(args):
                # Persisted host binding and live actor, never metadata supplied by the model.
                from app.services.patient_record_run_context import start_run_context
                with get_conn() as conn:
                    context,_,_=start_run_context(conn,run_ctx.run_id)
                    if context['user_id']!=run_ctx.user_id:
                        raise HTTPException(404,'PATIENT_RECORD_SCOPE_INVALID')
                return ToolDispatchResult({'ok':True,**tool.executor(run_ctx.run_id,tool.name,args)})
            return execute
        return ToolBuilder(deep_agent_schema(tool),build,tool.redact_args,tool.redact_result,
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
