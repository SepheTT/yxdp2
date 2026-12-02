"""User-owned table review on V2: structure, receipts and persistence only.

No business vocabulary, check list, threshold or model route belongs here.
"""

from app.services.general_run_persistence import execute_run_write as execute

from copy import copy, deepcopy
from collections import Counter
from contextlib import nullcontext
import logging
import json
import math
import time
import re
import threading
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED

from app.core.execution_settings import batch_concurrency, MAX_ITERATION_CONCURRENCY
from fastapi import HTTPException
from app.core.database import dumps_json, loads_json, fetch_one, fetch_all, utc_now_iso
from app.services.general_workflow_v2_executors import NodeFailure, RuntimeValue, NodeResult, WorkflowReceiptRegistry
from app.services.table_review_result_contract import bind_guideline_delivery, TableReviewProtocolError, _normalized

logger = logging.getLogger(__name__)

PROFILE = 'user_table_review/v1'
# The platform-written instruction of the table batch shell that calls one published single-object skill.
FOLLOW_INSTRUCTIONS = '按单对象审核者的已发布版本检查以下对象。'
ITERATION_ID = 'review_objects'
from app.schemas.skill_runs import BATCH_OBJECT_MAX as MAX_ITEMS
MAX_ITEM_ATTEMPTS = 3
ATTEMPTS_EXHAUSTED_REASON = '该对象已尝试 3 次仍未完成，请核对后新建审核'
DEFAULT_RESULT_FORMAT = {'conclusion_label': '总体结论',
                         'verdict_map': {'合理': '合理', '不合理': '不合理', '需人工': '需人工'}}
RESULT_SCHEMA = {'type': 'object', 'properties': {
    'result_json': {'type': 'string'}, 'used_source_refs': {'type': 'array', 'items': {'type': 'string'}}},
    'required': ['result_json']}
RESULT_PROMPT = '''\n【平台结果合同】返回JSON对象，result_json是JSON字符串：{"findings":[{"verdict":"合理/不合理/需人工","reason":"说明","basis":[{"source_ref":"本项真实返回编号","quote":"依据原文"}],"用户字段":"用户要求的值"}]}。
只把用户要求的检查项放入findings，每项可增加用户要求的字段。额外观察放入notes:[{"text":"附注/提示"}]，不参与总体结论派生；范围内检查的缺口不得放入notes。无法完成或拿不准时verdict=需人工；有问题、不合理的判断verdict=不合理，并提供本次本对象工具返回的依据原文。不得把常识或用户输入当作工具依据。没有依据时需人工。每个对象至少返回一项，逐项遵守用户说明。'''


def definition(instructions, scope_refs=(), *, query_template='{{object}}', reviewer=None,
               result_format=None, max_concurrency=None):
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
    if reviewer:
        skill_config = {'skill_id': reviewer['skill_id'],
                        'input_mapping': {reviewer.get('input_key', 'input'): ref('render', 'text')}}
        if reviewer.get('skill_version_id'):
            skill_config['skill_version_id'] = reviewer['skill_version_id']
        body = [node('render', 'template_transform', {'template': instructions + '\n审核对象：{{object}}',
                                                    'inputs': {'object': item('material')}}),
                node('judge', 'skill', skill_config),
                node('result', 'table_review_result', {'mode': PROFILE, 'prescription_ref': item('object'),
                    'result_ref': ref('judge', 'text'), 'review_mode': 'call_skill',
                    'result_format': deepcopy(result_format or DEFAULT_RESULT_FORMAT)})]
    concurrency = max_concurrency if max_concurrency is not None else batch_concurrency()
    return dict(format='general_workflow_v2',schema_version=1,nodes=[
        node('start','start_input',{'fields':[{'key':'file','label':'审核表格','type':'file','required':True},
                                             {'key':'mapping','label':'已确认列对应','type':'text','required':True}]}),
        node('prepare','table_prepare',{'mode':PROFILE,'file_ref':ref('start','file'),'mapping_ref':ref('start','mapping')}),
        node(ITERATION_ID,'iteration',{'items_ref':ref('prepare','items'),'max_concurrency':concurrency,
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
        concurrency = loop['config']['max_concurrency']
        if type(concurrency) is not int or not 1 <= concurrency <= MAX_ITERATION_CONCURRENCY:
            return False
        if judge['type'] == 'skill':
            render = next(n for n in body if n['id'] == 'render')
            result = next(n for n in body if n['id'] == 'result')
            keys = list(judge['config']['input_mapping'])
            if len(keys) != 1 or not isinstance(judge['config']['skill_id'], str) or not judge['config']['skill_id'].strip():
                return False
            fmt = result['config']['result_format']
            validate_result_format(fmt)
            expected = definition('', reviewer={**judge['config'], 'input_key': keys[0]},
                                  result_format=fmt, max_concurrency=concurrency)
            expected['nodes'][2]['config']['body']['nodes'][0]['config']['template'] = render['config']['template']
            return isinstance(render['config']['template'], str) and bool(render['config']['template'].strip()) and compute_execution_definition_hash(graph) == compute_execution_definition_hash(expected)
        retrieval = next((n for n in body if n['id']=='guidelines'), None)
        query = next((n for n in body if n['id']=='query'), None)
        expected = definition('', retrieval['config']['scope_refs'] if retrieval else (),
                              query_template=query['config']['template'] if query else '{{object}}',
                              max_concurrency=concurrency)
        expected_loop = expected['nodes'][2]
        next(n for n in expected_loop['config']['body']['nodes'] if n['id']=='judge')['config']['prompt_template'] = judge['config']['prompt_template']
        return bool(judge['config']['prompt_template'].strip()) and compute_execution_definition_hash(graph)==compute_execution_definition_hash(expected)
    except (KeyError, TypeError, StopIteration, ValueError):
        return False


def validate_result_format(fmt):
    if (not isinstance(fmt, dict) or set(fmt) != {'conclusion_label', 'verdict_map'}
            or not isinstance(fmt['conclusion_label'], str) or not 1 <= len(fmt['conclusion_label'].strip()) <= 80
            or '\n' in fmt['conclusion_label'] or not isinstance(fmt['verdict_map'], dict)
            or not 1 <= len(fmt['verdict_map']) <= 30
            or any(not isinstance(k, str) or not k.strip() or len(k) > 80 or '\n' in k
                   or v not in ('合理', '不合理', '需人工') for k, v in fmt['verdict_map'].items())):
        raise ValueError('user_table_result_format_invalid')


# The full calculation record stays in the frozen input and tool_calls for audit;
# the model only needs the outcome, its reason and how it was derived.
SUPPLY_DAYS_MODEL_KEYS = ('status', 'days', 'reason', 'formula', 'container_rule', 'normalized', 'meaning')
# Measured on the text the model receives, not on the stored object with cell provenance.
MAX_OBJECT_TEXT_CHARS = 60000


def _model_calculations(calculations):
    supply = calculations.get('supply_days')
    if not isinstance(supply, dict):
        return calculations
    return {**calculations, 'supply_days': {k: supply[k] for k in SUPPLY_DAYS_MODEL_KEYS if supply.get(k) not in (None, '', {})}}


def object_text_too_large(obj):
    return len(render_object(obj)) > MAX_OBJECT_TEXT_CHARS


def render_object(obj):
    """Keep all user fields on every row, including repeats in a group."""
    lines = [f"对象：{obj['item_key']}", f"分组键：{obj.get('group_key') or ''}"]
    for row in obj['rows']:
        lines.append(f"原表第 {row['row']} 行：")
        lines.extend(f"{key}：{value}" for key, value in row['fields'].items())
        if row.get('calculations'):
            lines.append('计算结果：' + dumps_json(_model_calculations(row['calculations'])))
    return '\n'.join(lines)


def read_material(conn, inputs, user_id, *, tool_definitions=None, allow_partial=False):
    from app.services.table_review_entry_service import file_path
    from app.services.patient_record_run_context import load_user
    from app.services.table_prescription_material import prepare_table_prescriptions
    mapping = loads_json(inputs['mapping'], {})
    if mapping.get('mapping_version') != 'user-table-coordinates/v1':
        raise ValueError('generic_table_mapping_required')
    actor = load_user(conn, user_id)
    if tool_definitions is None and mapping.get('tool_inputs'):
        # A runtime read has no pinned declaration at hand: check the chosen columns
        # against the platform registry; a missing required input surfaces as a module gap.
        from app.services.check_runner.tools import REGISTRY
        tool_definitions = [dict(tool=name, inputs=[dict(key=key, required=False) for key, _, _ in REGISTRY[name].inputs])
                            for name in mapping['tool_inputs'] if name in REGISTRY]
    return prepare_table_prescriptions(file_path(conn, inputs['file'], user_id, actor.role=='admin'),
        file_id=inputs['file'], sheet=mapping['sheet'], header_rows=mapping['header_rows'],
        data_start_row=mapping['data_start_row'], column_mapping=mapping['column_mapping'],
        mapping_version=mapping['mapping_version'], group_key_field=mapping.get('group_key_field'),supply_days_mapping=mapping.get('supply_days_mapping'),
        group_continuation=mapping.get('group_continuation'), tool_inputs=mapping.get('tool_inputs'),
        tool_definitions=tool_definitions, allow_partial=allow_partial)


def budget_seconds(count, marker):
    """Whole waves of the frozen per-object time, plus the fixed control margin."""
    if marker.get('runtime_limits'):
        return math.ceil(count / marker['concurrency']) * marker['item_seconds'] + 600
    return count * 480 + 600


def prepare(ctx, inputs):
    from app.services.table_review_service import digest
    from app.services.patient_record_publish_service import version_fingerprint
    from app.services import workflow_v2_iteration_store as store
    with ctx.conn_factory() as conn:
        from app.services.fixed_batch_authoring import table_execution_settings, validate_table_grouping
        from app.services.authoring_workspace_table import POLICY_KEY, confirmed_mapping
        original=fetch_one(conn,'SELECT inputs_json,skill_version_snapshot_json FROM general_runs WHERE run_id=%s',(ctx.parent_run_id,))
        snapshot = loads_json((original or {}).get('skill_version_snapshot_json'), {}) or {}
        execution = snapshot.get('batch_execution_settings')
        policy = execution.get(POLICY_KEY) if execution else None
        try:
            mapping = loads_json(inputs.get('mapping'), {})
            if policy:
                mapping = confirmed_mapping(mapping, policy)
                inputs = {**inputs, 'mapping': dumps_json(mapping)}
            validate_table_grouping(snapshot.get('batch_grouping'), mapping)
        except ValueError as exc:
            raise NodeFailure(str(exc), '对象口径与流程不一致：请按流程确认每行一份或同号分组，再预览') from exc
        from app.services.decision_rules_lifecycle import declaration
        for child in ctx.manifest.get('skills', {}).values():
            version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (child['skill_version_id'],))
            if version and declaration(version) is not None:
                raise NodeFailure('decision_table_batch_unsupported', '判断规则技能暂不支持表格批量，请使用单次运行或病历批量入口')
            child_execution = table_execution_settings(version or {}) or {}
            if child_execution.get(POLICY_KEY) != policy:
                raise NodeFailure('workflow_table_policy_mismatch', '整表版本与单组检查要求不一致，请重新确认后试跑。')
        material = read_material(conn, inputs, ctx.user_id, **({'allow_partial': True} if policy else {}))
        if not 1 <= len(material['objects']) <= MAX_ITEMS:
            raise NodeFailure('workflow_iteration_limit_exceeded',f'表格支持1至{MAX_ITEMS}个审核对象')
        expected = ctx.runtime_options.get('table_material_hash')
        if expected and expected != digest(material):
            raise NodeFailure('workflow_table_freeze_drift','表格已变化，请重新预览确认')
        marker = {'kind':PROFILE,'inputs':inputs,'material_hash':digest(material),
                  'version_fingerprint': version_fingerprint(ctx.evidence_version),
                  'started_at': utc_now_iso(),
                  'item_count':len(material['objects']), 'budget_seconds':budget_seconds(len(material['objects']), {}),
                  'sources':[{'doc_id':d} for d in sorted({d for s in ctx.manifest.get('knowledge_scopes',{}).values() for d in s.get('resolved_doc_ids',[])})]}
        if execution:
            marker['batch_execution_settings'] = execution
        from app.services.runtime_limits import freeze_version, derive_budget, freeze_pool
        child_limits = {}
        for node_id, child in (ctx.manifest.get('skills', {}) if loads_json(original['skill_version_snapshot_json'], {}).get('_runtime_limits_enabled') else {}).items():
            child_version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (child['skill_version_id'],))
            if child_version:
                from app.services.patient_record_publish_service import has_encounter_input
                record = has_encounter_input(child_version)
                one = freeze_version(conn, dict(child_version),record=record)
                concurrency = next(n for n in ctx.user_table_definition['nodes'] if n['id']==ITERATION_ID)['config']['max_concurrency']
                child_limits[node_id] = derive_budget({k:one[k] for k in ('S','O','capacity_source')},
                    route='record' if record else 'user_table', checks=one['checks'], objects=len(material['objects']),concurrency=concurrency)
        if child_limits:
            item_seconds = sum(b['item_seconds'] for b in child_limits.values())
            concurrency = next(n for n in ctx.user_table_definition['nodes'] if n['id']==ITERATION_ID)['config']['max_concurrency']
            marker['runtime_limits'] = child_limits
            marker['item_seconds'] = item_seconds
            marker['concurrency'] = concurrency
            marker['budget_seconds'] = budget_seconds(len(material['objects']), marker)
        # Immutable item inputs and the run marker are committed before dispatch.
        prior = store.items(conn,ctx.parent_run_id)
        if prior:
            old_marker = loads_json(original['inputs_json'], {}).get('_table_review') or {}
            if (not ctx.runtime_options.get('_user_table_resume') or old_marker.get('material_hash') != marker['material_hash']
                    or old_marker.get('skills', {}) != ctx.manifest.get('skills', {})
                    or [loads_json(r['frozen_input_json'], {}) for r in prior] != material['objects']):
                raise NodeFailure('workflow_table_freeze_drift','请新建表格审核运行')
        else:
            for index,obj in enumerate(material['objects']):
                store.insert_table(conn,ctx.parent_run_id,index,obj,profile=PROFILE,iteration_node_id=ITERATION_ID)
        if prior:
            for key in ('runtime_limits','item_seconds','concurrency'):
                if key in old_marker: marker[key] = deepcopy(old_marker[key])
                else: marker.pop(key, None)
            # A resume budgets only the unfinished objects from now. Totals stay
            # bounded by the per-object attempt cap and the janitor's resume cap.
            marker['budget_items'] = sum(r['status'] != 'success' for r in prior)
            marker['budget_seconds'] = budget_seconds(marker['budget_items'], marker)
        marker['skills'] = deepcopy(ctx.manifest.get('skills', {}))
        execute(conn,'UPDATE general_runs SET inputs_json=%s WHERE run_id=%s',
                (dumps_json({**loads_json(original['inputs_json'],{}),'_table_review':marker}),ctx.parent_run_id))
        if marker.get('runtime_limits'):
            budgets=list(marker['runtime_limits'].values())
            freeze_pool(conn,ctx.parent_run_id,{**budgets[0], 'T':marker['budget_seconds'],
                'C':sum(b['C'] for b in budgets)})
        conn.commit()
    from app.services.workflow_item_dispatch import remaining_budget
    ctx.user_table_limits = marker.get('runtime_limits', {})
    ctx.user_table_item_seconds = marker.get('item_seconds', 480)
    from app.services.runtime_limits import parent_seconds
    ctx.deadline = time.monotonic() + parent_seconds(remaining_budget(marker['budget_seconds'], marker.get('started_at')),
        loads_json(original.get('skill_version_snapshot_json'), {}))
    return NodeResult(outputs={'items':RuntimeValue([{'object':o,'material':render_object(o),'query':' '.join(dict.fromkeys(k+':'+v for r in o['rows'] for k,v in r['fields'].items() if v))} for o in material['objects']]),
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
                delivered_text=entry['excerpt'],allowed_document_ids=allowed))
        except TableReviewProtocolError:
            continue
    ctx.user_table_deliveries=tuple(deliveries)


def validate_result(obj, result, *, registry, run_id, deliveries, evidence_version=None):
    result = json.loads(result['result_json'])
    if not isinstance(result,dict) or set(result) - {'findings', 'notes'} or not isinstance(result.get('findings'),list) or not result['findings']:
        raise ValueError('user_table_findings_required')
    from app.services.evidence_floor_service import scope_note
    findings=[]
    notes = deepcopy(result.get('notes') or [])
    if not isinstance(notes, list) or any(not isinstance(n, dict) or not isinstance(n.get('text'), str) or not n['text'].strip() for n in notes):
        raise ValueError('user_table_notes_invalid')
    for raw in result['findings']:
        if not isinstance(raw,dict) or not isinstance(raw.get('reason'),str):
            raise ValueError('user_table_finding_invalid')
        if scope_note(raw['reason'], version=evidence_version, label=raw.get('check_label') or ''):
            notes.append({'text': raw['reason']})
            continue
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
        from app.services.table_finding_evidence import record_basis
        from app.services.evidence_floor_service import evidence_config
        source_basis = list(basis)
        basis.extend(record_basis(obj, raw['reason'], rejected=rejected))
        config = evidence_config(evidence_version)
        source_only = any(e['require'] == 'source_text' and (e['item'] in raw['reason']
            or e['item'] == raw.get('check_label')
            or any(b.get('column_name') == e['item'] for b in basis)) for e in config.get('evidence_requirements', []))
        gaps=[]
        if source_only and not source_basis: gaps.append('source_text_required')
        if verdict not in ('合理','不合理','需人工'): gaps.append('verdict_unknown')
        if verdict=='不合理' and not basis: gaps.append('basis_missing')
        if rejected: gaps.append('citation_rejected')
        if obj.get('gaps'): gaps.append('input_gap')
        if gaps: verdict='需人工'
        finding.update(verdict=verdict,basis=basis,gap_reasons=gaps,rejected_citations=rejected)
        findings.append(finding)
    verdict='不合理' if any(f['verdict']=='不合理' for f in findings) else '需人工' if not findings or any(f['verdict']=='需人工' for f in findings) else '合理'
    value = dict(verdict=verdict,findings=findings,item_key=obj['item_key'],pharmacist_review_status='pending')
    if notes:
        value['summary_notes'] = notes
    return value


def capture_child(ctx, conn, *, child_run_id, frozen):
    """Consume the child's sealed delivery receipts, never re-read a KB chunk.

    Parent KB bindings are unrelated to the reviewer's own knowledge scope.
    These receipts stay attached to the child and cannot enter the parent ledger.
    """
    from app.services.chat_artifact_service import validate_knowledge_grounding
    from app.services.knowledge_source_projection_service import verify_persisted_source_receipt_seal
    row = fetch_one(conn, '''SELECT status,parent_run_id,skill_id,skill_version_id,skill_version_snapshot_json,trace_json,output_object_json,inputs_json,output AS output_text
        FROM general_runs WHERE run_id=%s''', (child_run_id,))
    if (not row or row['parent_run_id'] != ctx.parent_run_id or row['skill_id'] != frozen['skill_id']
            or row['skill_version_id'] != frozen['skill_version_id']):
        raise NodeFailure('workflow_skill_source_invalid', '子运行身份无法验证')
    trace = loads_json(row.get('trace_json'), {}) or {}
    agent = trace.get('agent_trace') or {}
    output_object = loads_json(row.get('output_object_json'), None)
    if isinstance(output_object, dict) and output_object.get('decision') is not None:
        raise NodeFailure('decision_table_batch_unsupported', '判断规则技能暂不支持表格批量，请使用单次运行或病历批量入口')
    new_items = isinstance(output_object, dict) and output_object.get('schema_version') == 'check_items/v1'
    runner_items = isinstance(output_object, dict) and output_object.get('schema_version') == 'check_runner/v1'
    # The host-persisted child floor is the finding-level authority. Receipts
    # have already been checked against actual deliveries in that runtime.
    if isinstance(agent, dict) and ('evidence_floor' in agent or new_items or runner_items):
        if (agent.get('result_submission') and ctx.user_table_child.get('run_id')
                and ctx.user_table_child['run_id'] != child_run_id):
            raise NodeFailure('workflow_skill_source_invalid', '子运行对象身份无法验证')
        from app.services.common_result_exit_service import adopt_child_result
        try:
            adopted = adopt_child_result({'output': row.get('output_text') or '',
                'output_object': output_object, 'trace': agent},
                run_id=child_run_id, version_id=str(frozen['skill_version_id']),
                parent_version=getattr(ctx, 'evidence_version', None),original_input=loads_json(row.get('inputs_json'),None),
                check_input=new_items or runner_items)
            agent = deepcopy(adopted['trace'])
            from app.services.common_result_exit_service import adopted_floor
            agent['evidence_floor']=adopted_floor(adopted)
        except ValueError as exc:
            raise NodeFailure('workflow_skill_source_invalid', '子运行提交结果无法验证') from exc
        # Keep the host's delivery inventory for inspection/export. It never
        # participates in the table's finding qualification on this path.
        inventory = [*(trace.get('knowledge_grounding') or {}).get('sources', []),
                     *(agent.get('knowledge_grounding_audit') or {}).get('served_sources', [])]
        sources = {s['source_ref']: deepcopy(s) for s in inventory if isinstance(s, dict)
                   and s.get('source_ref') and s.get('origin_run_id') == child_run_id and s.get('excerpt')}
        ctx.user_table_child.update(status=row['status'],
            **({'check_items_report':deepcopy(adopted['output_object'])} if new_items else {}),
            **({'check_runner_report':deepcopy(adopted['output_object'])} if runner_items else {}),
            evidence_floor=deepcopy(agent['evidence_floor']),
            evidence_version=loads_json(row.get('skill_version_snapshot_json'), {}) or {},
            source_refs=list(sources.values()), rejected_citations=[], tool_calls=agent.get('tool_calls') or [],
            child_notes=[w for w in trace.get('warnings') or []
                         if w in ('tool_runtime_kb_citation_unverified', 'chat_visible_citation_removed')],
            output_text=row.get('output_text') or '')
        ctx.user_table_calls.extend(ctx.user_table_child['tool_calls'])
        return ctx.user_table_child
    grounding = validate_knowledge_grounding(trace.get('knowledge_grounding'))
    sources = []
    rejected = []
    audit = (agent.get('knowledge_grounding_audit') or {}) if isinstance(agent, dict) else {}
    # New table children retain sealed deliveries, including unadopted hits.
    # Historical children can replay their adopted receipts; truncated previews
    # cannot prove additional deliveries.
    served = audit.get('served_sources', [])
    for source in [*(grounding or {}).get('sources', []), *served]:
        # A sealed whole-file handle proves file identity, not a delivered
        # passage. Its contract deliberately has no excerpt or origin run.
        if (source.get('locator_kind') == 'reference_file'
                and source.get('excerpt') is None and source.get('page_no') is None
                and source.get('chunk_id') is None
                and verify_persisted_source_receipt_seal(source)):
            continue
        if (not verify_persisted_source_receipt_seal(source)
                or source.get('origin_run_id') != child_run_id or not source.get('excerpt')):
            rejected.append({'source_ref': source.get('source_ref'), 'reason': 'child_receipt_invalid'})
        elif not any(s['source_ref'] == source['source_ref'] for s in sources):
            sources.append(source)
    if trace.get('knowledge_grounding') and grounding is None:
        rejected.append({'reason': 'child_grounding_invalid'})
    if isinstance(agent, dict):
        audit = agent.get('knowledge_grounding_audit') or {}
        rejected.extend(audit.get('rejected_citations') or [])
    else:
        agent = {}
    warnings = trace.get('warnings') or []
    # A child-level "some citation unverified" warning is an object note, not
    # a rejection of every finding: each finding's own citations are matched
    # against the sealed deliveries, and fabricated ones are rejected there.
    child_notes = [w for w in warnings if w in ('tool_runtime_kb_citation_unverified', 'chat_visible_citation_removed')]
    floor = agent.get('evidence_floor') or {}
    from app.services.evidence_floor_service import merge_evidence_versions
    ctx.user_table_child.update(evidence_version=merge_evidence_versions(ctx.evidence_version,
                                loads_json(row.get('skill_version_snapshot_json'), {}) or {}),
                                status=row['status'], source_refs=sources,
                                rejected_citations=rejected, child_notes=child_notes, tool_calls=agent.get('tool_calls') or [],
                                output_text=floor.get('original_output') or row.get('output_text') or '')
    ctx.user_table_calls.extend(ctx.user_table_child['tool_calls'])
    return ctx.user_table_child


def _map_child_verdict(value, fmt):
    return next((v for k, v in sorted(fmt['verdict_map'].items(), key=lambda kv: -len(kv[0]))
                 if value == k or (value.startswith(k) and value[len(k):len(k)+1] in '（(，,。；;：: ')), None)


def _child_basis(text, sources, child_run_id):
    from app.services.table_finding_evidence import child_basis
    return child_basis(text, sources, child_run_id)


def extract_child_result(obj, text, child, fmt):
    from app.services.table_finding_evidence import record_basis
    validate_result_format(fmt)
    if child.get('check_runner_report') is not None:
        from app.services.check_runner.report import project_for_table
        report = child['check_runner_report']
        refs = report['binding']['table_ref']
        if (refs['row_indices'] != obj['row_indices']
                or any(k in obj and obj[k] != refs[k] for k in ('file_id', 'file_hash', 'sheet'))
                or report['binding']['run_id'] != child.get('run_id')):
            raise ValueError('check_runner_table_projection_identity_invalid')
        return project_for_table(report, {**fmt, 'item_key': obj['item_key']})
    if child.get('check_items_report') is not None:
        return _extract_child_items(obj, child)
    if 'evidence_floor' in child:
        return _extract_child_floor(obj, text, child, fmt)
    sources = child.get('source_refs') or []
    rejected = child.get('rejected_citations') or []
    raw_text = str(text or '')
    clean = re.sub(r'\*\*|__|`', '', raw_text)
    from app.services.evidence_floor_service import _scope_notes
    note_ranges = _scope_notes(clean, child.get('evidence_version'))
    summary_notes = [{'text': section} for _, _, section in note_ranges]
    for start, end, _ in reversed(note_ranges):
        clean = clean[:start] + clean[end:]
    values = re.findall(r'^\s*(?:#{1,6}\s*)?' + re.escape(fmt['conclusion_label']) + r'\s*[:：]\s*(.*?)\s*$', clean, re.M)
    mapped = [_map_child_verdict(value, fmt) for value in values]
    verdict = mapped[0] if mapped and all(v == mapped[0] for v in mapped) else None
    gaps = []
    if verdict is None: gaps.append('conclusion_missing_or_ambiguous')
    if obj.get('gaps'): gaps.append('input_gap')
    if child.get('status') != 'success': gaps.append('child_run_failed')
    # Split only identifiable numbered checks, never bullets inside a reason.
    headings = list(re.finditer(r'^\s*(?:#{1,6}\s*)?\d+[.、)）]\s*([^\n：:]+)[:：]([^\n]*)$', clean, re.M))
    sections = []
    for index, heading in enumerate(headings):
        end = headings[index+1].start() if index+1 < len(headings) else len(clean)
        section = clean[heading.start():end].strip()
        sections.append((section, _map_child_verdict(heading.group(2).strip(), fmt), heading.group(1).strip()))
    if not sections:
        sections = [(raw_text, verdict, None)]
    findings = []
    for section, own_verdict, label in sections:
        basis, local_rejected = _child_basis(section, sources, child['run_id'])
        basis.extend(record_basis(obj, section, rejected=local_rejected))
        from app.services.evidence_floor_service import business_verdict
        visible = '\n'.join(line for line in section.splitlines() if not re.match(
            r'^\s*(?:总体结论|依据|来源|原文|引用)', line))
        finding_verdict = own_verdict or (business_verdict(visible) or '合理' if summary_notes else verdict)
        finding_gaps = list(gaps)
        if finding_verdict == '不合理' and not basis: finding_gaps.append('basis_missing')
        if rejected or local_rejected: finding_gaps.append('citation_rejected')
        from app.services.evidence_floor_service import evidence_config
        config = evidence_config(child.get('evidence_version'))
        if any(e['require'] == 'source_text' and (e['item'] in section or any(b.get('column_name') == e['item'] for b in basis)) for e in config.get('evidence_requirements', [])) and not any(b.get('kind') == 'kb' for b in basis):
            finding_gaps.append('source_text_required')
        finding = dict(verdict='需人工' if finding_gaps else finding_verdict, reason=section, basis=basis,
                       gap_reasons=finding_gaps, rejected_citations=[*rejected, *local_rejected])
        if label: finding['check_label'] = label
        findings.append(finding)
    # Validate citations in the preamble too; a supported check cannot excuse a
    # fabricated citation elsewhere in the child's answer.
    _, all_rejected = _child_basis(clean, sources, child['run_id'])
    if any(f['gap_reasons'] for f in findings) or gaps or rejected or all_rejected or (verdict == '不合理' and not any(f['verdict']=='不合理' for f in findings)):
        verdict = '需人工'
    elif summary_notes:
        verdict = '不合理' if any(f['verdict'] == '不合理' for f in findings) else '需人工' if not findings or any(f['verdict'] == '需人工' for f in findings) else '合理'
    value = dict(verdict=verdict, findings=findings, item_key=obj['item_key'],
                child_run_id=child['run_id'], child_output=raw_text,
                extracted_conclusion=values, pharmacist_review_status='pending')
    if summary_notes:
        value['summary_notes'] = summary_notes
    return value


def _extract_child_floor(obj, text, child, fmt):
    """Project host findings; never re-match a floor's accepted/rejected quotes."""
    from app.services.table_finding_evidence import record_basis
    from app.services.evidence_floor_service import scope_note, _scope_notes
    floor = child['evidence_floor']
    if (not isinstance(floor, dict) or floor.get('schema_version') != 'evidence_floor/v1'
            or not isinstance(floor.get('findings'), list) or not floor['findings']
            or not isinstance(floor.get('needs_manual'), bool)):
        raise ValueError('child_evidence_floor_invalid')
    original = str(text or '')
    if not re.search(re.escape(fmt['conclusion_label']) + r'\s*[:：]', original):
        original = floor.get('original_output') or original
    clean = re.sub(r'\*\*|__|`', '', original)
    clean = re.sub(r'(?m)^(\s*(?:\|\s*)?)【需人工】', r'\1', clean)
    values = re.findall(r'^\s*(?:#{1,6}\s*)?' + re.escape(fmt['conclusion_label'])
                       + r'\s*[:：]\s*(.*?)\s*$', clean, re.M)
    mapped = [_map_child_verdict(value, fmt) for value in values]
    overall = mapped[0] if mapped and all(v == mapped[0] for v in mapped) else None
    object_gaps = []
    if overall is None: object_gaps.append('conclusion_missing_or_ambiguous')
    if obj.get('gaps'): object_gaps.append('input_gap')
    if child.get('status') != 'success': object_gaps.append('child_run_failed')
    findings = []
    summary_notes = deepcopy(floor.get('summary_notes') or [])
    note_ranges = _scope_notes(floor.get('original_output') or original, child.get('evidence_version'))
    summary_notes.extend({'text': section} for _, _, section in note_ranges
                         if not any(n.get('text') == section for n in summary_notes))
    for raw in floor['findings']:
        if (not isinstance(raw, dict) or raw.get('verdict') not in ('已核对依据', '需人工')
                or not isinstance(raw.get('reason'), str) or not isinstance(raw.get('conclusion'), str)
                or any(not isinstance(raw.get(k), list) for k in
                       ('basis', 'gap_reasons', 'review_reasons', 'rejected_citations'))):
            raise ValueError('child_evidence_floor_invalid')
        if raw.get('derived_from') != 'item_judgements' and (scope_note(raw['reason'], version=child.get('evidence_version'),
                label=raw.get('check_label') or raw['conclusion']) or any(raw['reason'].strip() in section for _, _, section in note_ranges)):
            if not any(raw['reason'].strip() in n.get('text', '') for n in summary_notes):
                summary_notes.append({'text': raw['reason']})
            continue
        finding = deepcopy(raw)
        conclusion = re.sub(r'\*\*|__|`', '', raw['conclusion'])
        # Map declared business words, while retaining the floor's separate
        # verification verdict and exact reasons. A quote is never rechecked.
        candidates = [conclusion.strip()]
        candidates.extend(re.split(r'[:：]|\s*[—–]{1,2}\s*', conclusion)[1:])
        candidates.extend(re.findall(r'(?:故判|判定为|判为|结论为|判)([^。；;\n]+)', conclusion))
        own = next((v for c in candidates if (v := _map_child_verdict(c.strip(), fmt))),
                   '合理' if summary_notes and raw['verdict'] == '已核对依据' else overall)
        gaps = list(dict.fromkeys([*raw['gap_reasons'], *object_gaps]))
        finding.update(floor_verdict=raw['verdict'], verdict='需人工' if raw['verdict'] == '需人工' or gaps else own,
                       gap_reasons=gaps)
        # Add original spreadsheet coordinates for display only. This cannot
        # promote a rejected floor finding or change its source requirement.
        for basis in record_basis(obj, raw['reason']):
            if basis not in finding['basis']: finding['basis'].append(basis)
        findings.append(finding)
    active = [f for f in findings if f.get('derived_from') != 'item_judgements']
    # Derive the object verdict from every child finding, including historical
    # floors whose summary predates the host consistency rule.
    from app.services.evidence_floor_service import business_verdict
    verdict = overall
    if object_gaps:
        verdict = '需人工'
    elif any(f['verdict'] == '不合理' for f in findings if f.get('derived_from') != 'item_judgements'):
        verdict = '不合理'
    elif (not summary_notes and (floor['needs_manual'] or business_verdict('\n'.join(line for line in original.splitlines()
            if not re.match(r'^\s*(?:[-*]\s*)?(?:依据|引用|原文)', line))) == '需人工'
            or any(f['verdict'] == '需人工' or business_verdict(f['reason']) == '需人工' for f in findings))
            or summary_notes and (not active or any(f['verdict'] == '需人工' or business_verdict(f['conclusion']) == '需人工' for f in active))):
        verdict = '需人工'
    elif summary_notes:
        verdict = '合理'
    if summary_notes:
        # Historical derived summaries may have counted the extra observations.
        # Item provenance remains authoritative; only the aggregate is rebuilt.
        for f in findings:
            if f.get('derived_from') == 'item_judgements':
                f.update(verdict=verdict, conclusion=fmt['conclusion_label']+'：'+verdict,
                         reason=fmt['conclusion_label']+'：'+verdict,
                         gap_reasons=['item_manual'] if verdict == '需人工' else [],
                         review_reasons=['范围内检查仍需人工。'] if verdict == '需人工' else [])
    value = dict(verdict=verdict, findings=findings, item_key=obj['item_key'],
                child_run_id=child['run_id'], child_output=str(text or ''),
                extracted_conclusion=values, evidence_authority='child_evidence_floor',
                pharmacist_review_status='pending')
    if summary_notes:
        value['summary_notes'] = summary_notes
    return value


def result_node(ctx,node,resolver):
    obj=resolver.resolve(node['config']['prescription_ref'],field_name='prescription_ref').value
    if ctx.user_table_item is None or obj['item_key']!=ctx.user_table_item['item_key']:
        raise NodeFailure('workflow_table_result_invalid','审核对象身份不一致')
    try:
        raw = resolver.resolve(node['config']['result_ref'],field_name='result_ref').value
        if node['config'].get('review_mode') == 'call_skill':
            value = extract_child_result(obj, raw, ctx.user_table_child, node['config']['result_format'])
        else:
            value=validate_result(obj,raw,registry=ctx.registry,run_id=ctx.parent_run_id,deliveries=ctx.user_table_deliveries, evidence_version=ctx.evidence_version)
    except (ValueError,KeyError,TypeError) as exc:
        raise NodeFailure('workflow_table_result_invalid','结构化审核结论不符合平台合同') from exc
    refs = frozenset() if node['config'].get('review_mode') == 'call_skill' else frozenset(b['source_ref'] for f in value['findings'] for b in f['basis'] if b.get('source_ref'))
    return NodeResult(outputs={'object':RuntimeValue(value,refs=refs)},
                      trace={'item_count':1})


def execute_items(ctx, callback, *, control_conn=None, definition=None, iteration_id=ITERATION_ID):
    from app.services import workflow_v2_iteration_store as store
    with ctx.conn_factory() as conn: rows=store.items(conn,ctx.parent_run_id)
    contexts = {}
    resuming = (getattr(ctx, 'runtime_options', None) or {}).get('_user_table_resume') == 'continue'
    def run_row(row, stop):
        if row['status'] == 'success':
            return {'item_index': row['item_index'], 'status': 'success', **loads_json(row['result_json'], {})}
        frozen = loads_json(row.get('frozen_input_json'), {})
        resume_child = store.TableOneShotCheckpoint.resumable_child(row) if resuming else None
        # A local cell gap limits the affected checks, not the first execution.
        # An unassigned row has no confirmed object to execute, even on its first attempt.
        blocked = table_retry_block_reason(row) if frozen.get('group_unknown') or row['attempt'] and not resume_child else None
        if blocked:
            code = 'table_group_unknown' if frozen.get('group_unknown') else row.get('error_code')
            if row['status'] != 'failed':
                with ctx.conn_factory() as conn:
                    store.update_table(conn, row, status='failed', error_code=code, safe_reason=blocked)
            return {'item_index': row['item_index'], 'status': 'failed', 'error_code': code,
                    'safe_reason': blocked, **loads_json(row.get('result_json'), {})}
        if not resume_child and row['attempt'] >= MAX_ITEM_ATTEMPTS:
            if row['status'] != 'failed':
                # Persist the end state; otherwise the object reads as queued forever.
                with ctx.conn_factory() as conn:
                    row = store.update_table(conn, row, status='failed', error_code='workflow_table_attempts_exhausted',
                                             safe_reason=ATTEMPTS_EXHAUSTED_REASON)
            return {'item_index': row['item_index'], 'status': 'failed', 'error_code': 'workflow_table_attempts_exhausted',
                    'safe_reason': ATTEMPTS_EXHAUSTED_REASON}
        ctx.check_budget()
        item_ctx=copy(ctx)
        # A registry per object prevents cross-object receipt reuse, even within a run.
        item_ctx.registry=WorkflowReceiptRegistry(run_id=ctx.parent_run_id,request_id=f"table:{row['item_key']}")
        item_ctx.user_table_item=row
        item_ctx.user_table_started_at=time.monotonic()
        item_ctx.table_item_deadline=min(getattr(ctx, 'deadline', float('inf')), time.monotonic()+getattr(ctx, 'user_table_item_seconds', 480))
        item_ctx.user_table_passages=()
        item_ctx.user_table_deliveries=()
        item_ctx.user_table_child={}
        item_ctx.user_table_resume_child = resume_child
        item_ctx.user_table_stop=stop
        contexts[row["item_index"]] = item_ctx
        def check_item():
            ctx.check_budget()
            if item_ctx.user_table_stop.is_set() or time.monotonic() >= item_ctx.table_item_deadline:
                raise NodeFailure('workflow_node_timeout', '对象审核超过允许的执行时间')
        item_ctx.check_budget = check_item
        parent_probe = ctx.cancel_probe
        item_ctx.cancel_probe = lambda: item_ctx.user_table_stop.is_set() or time.monotonic() >= item_ctx.table_item_deadline or bool(parent_probe and parent_probe())
        item_ctx.user_table_calls=[]
        try:
            with ctx.conn_factory() as conn: row=store.update_table(conn,row,status='running',retry=not resume_child)
            item_ctx.user_table_item=row
            if ctx.llm_invoke_factory:
                item_ctx.llm_invoke=ctx.llm_invoke_factory(item_ctx)
            item_ctx.user_table_calls=[{'tool':'compute_supply_days','row':r['row'],'result':r['calculations']} for r in loads_json(row['frozen_input_json'],{}).get('rows',[]) if r.get('calculations')]
            # Document sections carry page pointers, not rows; only table objects render to review text.
            if (len(row['frozen_input_json']) > MAX_OBJECT_TEXT_CHARS if item_ctx.document_section_definition is not None
                    else object_text_too_large(loads_json(row['frozen_input_json'],{}))):
                raise NodeFailure('workflow_table_input_too_large','对象审核文字过长，请缩小分组')
            _, value, refs, failure=callback(row['item_index'],item_ctx)
            if failure: raise NodeFailure(failure.get('error_code','workflow_table_item_failed'),failure.get('error_message') or '对象审核失败')
            if not isinstance(value,dict) or value.get('item_key')!=row['item_key']: raise NodeFailure('workflow_table_result_invalid')
            saved={'result':value,'tool_calls':item_ctx.user_table_calls,
                   'deliveries':[d.__dict__ for d in item_ctx.user_table_deliveries],
                   'child_run':item_ctx.user_table_child}
            status,error_code,safe_reason='success',None,None
            if value.get('check_runner_report', {}).get('completion', {}).get('technical_incomplete'):
                status,error_code,safe_reason='failed','check_runner_incomplete','部分检查未完成，可重跑'

            if item_ctx.document_section_definition is not None:
                from app.services.document_section_organize import section_outcome
                status,error_code,safe_reason=section_outcome(value.get('table',{}))
            cost=item_ctx.user_table_child.get('cost') if item_ctx.document_section_definition is not None else None
            with ctx.conn_factory() as conn: store.update_table(conn,row,status=status,result=saved,cost=cost,error_code=error_code,safe_reason=safe_reason)
            return {'item_index':row['item_index'],'status':status,**saved}
        except Exception as exc:
            if item_ctx.document_section_definition is not None:
                from app.llm.provider_quota import find_quota_error, ProviderQuotaExhausted, CODE
                if find_quota_error(exc):
                    with ctx.conn_factory() as conn:
                        store.update_table(conn,row,status='pending',quota_pause=True,error_code=CODE,
                            result={'child_run':deepcopy(item_ctx.user_table_child)})
                        parent=fetch_one(conn,'SELECT inputs_json FROM general_runs WHERE run_id=%s FOR UPDATE',(ctx.parent_run_id,))
                        inputs=loads_json(parent['inputs_json'],{})
                        inputs['_document_sections'].setdefault('quota_paused_at',utc_now_iso())
                        execute(conn,'UPDATE general_runs SET inputs_json=%s WHERE run_id=%s',(dumps_json(inputs),ctx.parent_run_id))
                        conn.commit()
                    raise ProviderQuotaExhausted() from exc
            # A persistence failure stops dispatch. Never return an unsaved success.
            partial_result = None
            child = item_ctx.user_table_child or {}
            if child.get('check_runner_report') is not None:
                try:
                    result_config = next(n['config'] for n in (definition or ctx.user_table_definition)['nodes']
                        if n['id'] == iteration_id)['body']['nodes']
                    fmt = next(n['config']['result_format'] for n in result_config if n['type'] == 'table_review_result')
                    partial_result = extract_child_result(loads_json(row['frozen_input_json'], {}), '', child, fmt)
                except (ValueError, KeyError, TypeError, StopIteration):
                    # An invalid child stays a failure; its report cannot become the saved result.
                    partial_result = None
            reason = str(exc)[:500] if isinstance(exc, NodeFailure) else f'{type(exc).__name__}: {str(exc)[:400]}'
            logger.warning('table object %s failed: %s', row['item_index'], reason)
            with ctx.conn_factory() as conn:
                child = item_ctx.user_table_child or {}
                live = fetch_one(conn, 'SELECT status FROM general_runs WHERE run_id=%s', (child['run_id'],)) if child.get('run_id') else None
                unfinished = live and live['status'] in ('queued', 'running')
                store.update_table(conn,row,status='pending' if unfinished else 'failed',retry=row['status'] != 'running',
                                   cost=child.get('cost') if item_ctx.document_section_definition is not None else None,
                                   safe_reason=reason, error_code=getattr(exc,'code','workflow_table_item_failed'),
                                   result={**({'result':partial_result} if partial_result is not None else {}),
                                           'tool_calls':item_ctx.user_table_calls,'deliveries':[d.__dict__ for d in item_ctx.user_table_deliveries],
                                           'child_run':deepcopy(item_ctx.user_table_child),'safe_reason':reason})
            # Execution failures belong to this object; persistence exceptions
            # from the UPDATE above still stop the table rather than fake success.
            from app.services.general_workflow_v2_executors import RunCancelled
            if isinstance(exc, RunCancelled): raise
            # A managed step that lost its grant or source stops the whole run, never one row.
            if ((item_ctx.document_section_definition is not None or getattr(item_ctx, 'workspace_binding', None) is not None)
                    and getattr(exc,'code',None) in ('workflow_skill_source_invalid','document_section_identity_drift','workflow_skill_unavailable')):
                raise
            return {'item_index':row['item_index'],'status':'pending' if unfinished else 'failed',
                    **({'result':partial_result} if partial_result is not None else {}),
                    'error_code':getattr(exc,'code','workflow_table_item_failed'),'safe_reason':reason}
        finally:
            item_ctx.user_table_stop.set()
    loop = next(n for n in (definition or ctx.user_table_definition)['nodes'] if n['id'] == iteration_id)
    concurrency = loop['config']['max_concurrency']
    values = []
    from app.services.workflow_item_dispatch import ItemTask, dispatch_items
    from app.services.general_workflow_v2_executors import RunCancelled
    last_heartbeat = 0.0
    def check():
        ctx.check_budget()
        if ctx.cancel_probe and ctx.cancel_probe():
            raise RunCancelled()

    def start(row, pool):
        # Durable successes never enter an executor or consume another attempt.
        if row['status'] == 'success':
            values.append({'item_index': row['item_index'], 'status': 'success', **loads_json(row['result_json'], {})})
            return None
        stop = threading.Event()
        return ItemTask(row['item_index'], stop, pool.submit(run_row, row, stop))

    def observe(task, stopping=False):
        if not task.future.done():
            return False
        values.append(task.future.result())
        return True

    def cancel(task, timed_out):
        task.data.set()
        item_ctx = contexts.get(task.key)
        child = (item_ctx.user_table_child or {}) if item_ctx else {}
        if child.get('run_id'):
            from app.services.batch_check_service import request_child_cancel
            with ctx.conn_factory() as conn:
                request_child_cancel(conn, child['run_id'])

    def tick():
        nonlocal last_heartbeat
        if ctx.table_journal_drain is not None:
            ctx.table_journal_drain()
        if time.monotonic() - last_heartbeat >= 5:
            from app.services.batch_check_service import heartbeat
            with nullcontext(control_conn) if control_conn is not None else ctx.conn_factory() as conn:
                heartbeat(conn, ctx.parent_run_id)
            last_heartbeat = time.monotonic()

    dispatch_items(rows, concurrency=concurrency, start=start, observe=observe, cancel=cancel,
                   check=check, tick=tick, timeout_seconds=getattr(ctx, 'user_table_item_seconds', 480))
    # A child ignoring cancellation remains live in its durable ledger. Include
    # its unfinished range instead of dropping it from the parent projection.
    represented = {v["item_index"] for v in values}
    if len(represented) < len(rows):
        with ctx.conn_factory() as conn:
            for row in store.items(conn,ctx.parent_run_id):
                if row["item_index"] not in represented:
                    values.append({"item_index":row["item_index"], "status":row["status"],
                                   **loads_json(row["result_json"],{})})
    return sorted(values, key=lambda value: value['item_index'])


def table_retry_block_reason(item):
    from app.services.runtime_limits import retry_block_reason
    saved = loads_json(item.get('result_json'), {}) or {}
    result = saved.get('result') or item.get('result') or {}
    frozen = loads_json(item.get('frozen_input_json'), {}) or {}
    if item.get('error_code') == 'table_group_unknown' or item.get('group_unknown') or frozen.get('group_unknown'):
        return '原表行的归属需要核对，请确认编号再运行。'
    if any(gap.get('coordinate') for gap in item.get('gaps') or frozen.get('gaps', [])):
        return '公式值未核对，请核对原表或上传已核实的值。'
    return retry_block_reason(result.get('check_items_report') or result.get('check_runner_report'), item.get('error_code'))


def unfinished_saved_item(item):
    """Manual retry of a saved check, using the same completion rules as its UI."""
    from app.services.runtime_limit_visibility import safe_table_item_completion as table_item_completion
    saved = loads_json(item.get('result_json'), {}) or {}
    child = saved.get('child_run') or item.get('child_run') or {}
    result = saved.get('result') or item.get('result') or {}
    if table_retry_block_reason(item):
        return False
    if not (result.get('check_items_report') or result.get('check_runner_report')):
        return False
    completion = table_item_completion(dict(item, result=result), error_target=item, trace=child.get('trace'))
    return (completion or {}).get('state') == 'incomplete'


def summary(conn,run_id,*,user_id,projection=False):
    from app.services.table_review_service import authorize, read_access
    from app.services import workflow_v2_iteration_store as store
    row,marker=authorize(conn,run_id,user_id)
    _,error=read_access(conn,run_id,user_id,projection=projection)
    if error: raise HTTPException(403,error)
    withheld = set()
    from app.services import workspace_material_binding as bindings
    if projection and bindings.requires_result_readback(row):
        # Only the workspace's own projection reads a run with unverified groups (raw exits are refused at
        # the read gate). Those groups are withheld before anything is counted, summarised or explained.
        from app.services.workspace_workflow_result import TABLE_UNAVAILABLE, unverified_item_keys
        withheld = unverified_item_keys(conn, run_id, user_id=user_id)
    items=[]; counts=Counter()
    for r in store.items(conn,run_id):
        obj=loads_json(r['frozen_input_json'],{}); saved=loads_json(r['result_json'],{}) or {}
        if r['item_key'] in withheld:
            counts['total']+=1; counts['unavailable']+=1
            items.append(dict(item_index=r['item_index'],item_key=r['item_key'],group_key=None,gaps=[],
                              row_indices=obj['row_indices'],status='unavailable',execution_status='unavailable',
                              attempt=r['attempt'],result=None,error_code=None,safe_reason=TABLE_UNAVAILABLE,
                              result_unavailable=True))
            continue
        if row['status']=='failed' and r['status'] in ('pending','running'):
            # A failed run executes nothing further; its unfinished objects must not read as queued or in progress.
            r={**r,'status':'failed','error_code':r['error_code'] or 'workflow_table_run_interrupted',
               'safe_reason':r.get('safe_reason') or '批次已中断，本组未审核，可点“重跑未完成对象”继续'}
        result=saved.get('result'); status='technical_failures' if r['status']=='failed' else result['verdict'] if r['status']=='success' and result else 'pending'
        counts['total']+=1; counts[status]+=1
        items.append(dict(item_index=r['item_index'],item_key=r['item_key'],group_key=obj.get('group_key'),
                          gaps=obj.get('gaps',[]), cell_refs=obj.get('cell_refs',{}),
                          row_indices=obj['row_indices'],rows=obj.get('rows',[]),status=status,execution_status=r['status'],attempt=r['attempt'],
                          result=result,tool_calls=saved.get('tool_calls',[]),deliveries=saved.get('deliveries',[]),
                          child_run=saved.get('child_run'),error_code=r['error_code'],safe_reason=r.get('safe_reason'),
                          **({'group_unknown': obj['group_unknown'], 'unreadable_cells': obj['unreadable_cells']}
                             if 'unreadable_cells' in obj else {})))
    projection = dict(kind=PROFILE,run_id=run_id,status=row['status'],counts=dict(counts),items=items,
                unfinished=any(i['execution_status'] in ('pending','running') for i in items))
    # Display eligibility only; the locked rerun path rechecks executor and material state.
    child_ids = [i['child_run']['run_id'] for i in items if (i.get('child_run') or {}).get('run_id')]
    child_statuses = {c['run_id']: c['status'] for c in fetch_all(conn,
        'SELECT run_id,status FROM general_runs WHERE run_id=ANY(%s)', (child_ids,))} if child_ids else {}
    live_children = any(child_statuses.get(i['child_run']['run_id']) in ('queued', 'running', 'cancel_requested')
        or (i['child_run']['run_id'] not in child_statuses and i['execution_status'] == 'running')
        for i in items if (i.get('child_run') or {}).get('run_id'))
    terminal = row['status'] in ('success', 'partial_failed', 'failed', 'blocked', 'cancelled')
    projection['can_continue'] = not row.get('process_cleared_at') and terminal and not live_children and any(
        not table_retry_block_reason(i) and (i['execution_status'] != 'success' or unfinished_saved_item(i)) for i in items)
    for item in items:
        item['retry_block_reason'] = ('过程明细已按保留期清理，请整次重跑。' if row.get('process_cleared_at') else table_retry_block_reason(item))
        item['retry_available'] = projection['can_continue'] and not item['retry_block_reason'] and (
            item['execution_status'] != 'success' or unfinished_saved_item(item))
    from app.services.check_runner.contract import declaration
    from app.services.check_runner.report import table_summary, basis_gap_details
    declarations = []
    for child in marker.get('skills', {}).values():
        version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (child['skill_version_id'],))
        if version and (declared := declaration(dict(version))) is not None:
            declarations.append((version, declared))
    if declarations or any((i.get('result') or {}).get('check_runner_report') for i in items):
        projection['check_runner_checks'] = [c for _, d in declarations for c in d['checks']]
        projection['check_runner_summary'] = table_summary(projection)
        trial = None
        if declarations:
            from app.api.v1.skill_test import _project_check_runner_trial_status
            version = declarations[0][0]
            owner = fetch_one(conn, 'SELECT owner_user_id,updated_by FROM skills WHERE skill_id=%s', (version['skill_id'],))
            if owner and (actor := owner.get('owner_user_id') or owner.get('updated_by')):
                trial = _project_check_runner_trial_status(conn, version['skill_id'], version['skill_version_id'], user_id=actor)
                # The table reader sees the status, never the author's sample input.
                trial = {k: trial[k] for k in ('status', 'label')}
        projection['check_runner_summary']['trial_status'] = trial if trial and trial['status'] else None
        for item in items:
            value = (item.get('result') or {}).get('check_runner_report')
            if value:
                item['result'] = deepcopy(item['result'])
                item['result']['check_runner_report']['basis_gap_details'] = basis_gap_details(value)
    from app.services.runtime_limits import table_completion
    projection['completion']=table_completion(projection,marker)
    if withheld:
        projection['coverage_notice'] = '部分组的检查结果已隐去，这批结果的统计暂不显示。'
    elif marker.get('batch_execution_settings') and terminal and not live_children:
        from app.services.check_items_batch_report import table_summary
        from app.services.skill_result_view_service import ResultViewError
        try:
            facts = table_summary(conn, run_id, user_id=user_id)
        except ResultViewError as exc:
            if exc.status != 409:
                raise
            projection['coverage_notice'] = '这批结果的统计凭证暂时无法核对。'
        else:
            projection['ledger_counts'] = dict(facts.counts)
            from app.services.result_display import status_labels
            projection['ledger_labels'] = status_labels(facts.labels)
            for item, flags in zip(items, facts.object_flags or ()):
                item['coverage_flags'] = flags
    from app.services.runtime_limit_visibility import safe_table_projection as table_projection
    return table_projection(projection)


def continue_table(conn, run_id, *, user_id, janitor_claimed=False):
    """janitor_claimed: the janitor proved the executor gone (free lock, silent
    heartbeat) and refreshed the heartbeat as its claim; only the lock is rechecked."""
    return _requeue(conn, run_id, user_id=user_id, janitor_claimed=janitor_claimed)


def rerun_failed(conn, run_id, *, user_id):
    """Re-review only the failed objects of an ended table run, in the same run.

    Each failed object gets a fresh attempt budget; successes keep their saved
    results and never execute again, so the run ends with one combined report."""
    return _requeue(conn, run_id, user_id=user_id, failed_only=True)


def _requeue(conn, run_id, *, user_id, janitor_claimed=False, failed_only=False):
    from app.services.table_review_service import authorize, execution_access
    from app.services import workflow_v2_iteration_store as store, general_task_service as tasks
    tasks._ensure_skill_runs_create_accept()
    row, marker = authorize(conn, run_id, user_id)
    conn.commit()
    from app.services.batch_check_service import recently_active
    with store.executor_lock(conn, run_id) as free:
        row, marker = authorize(conn, run_id, user_id)
        from app.services.run_process_retention import require_process_input
        try: require_process_input(row)
        except ValueError as exc: raise HTTPException(409, str(exc)) from exc
        # The executor holds this session lock for the whole run, so a free lock
        # plus a silent heartbeat means the process that owned it is gone.
        live = row['status'] == 'queued' or (row['status'] == 'running' and recently_active(row))
        if failed_only and (not free or row['status'] in ('queued', 'running')):
            # Only an ended run may reopen its failures; a stranded one is continued first.
            raise HTTPException(409, 'TABLE_REVIEW_STILL_RUNNING')
        if not free or (live and not janitor_claimed):
            return {'run_id': run_id, 'status': row['status'], 'executor_active': True}
        _, error = execution_access(conn, run_id, user_id)
        if error: raise HTTPException(403, error)
        rows = store.items(conn, run_id)
        failed = [r for r in rows if r['status'] == 'failed' and not table_retry_block_reason(r)]
        incomplete = [r for r in rows if r['status'] == 'success' and unfinished_saved_item(r)] if not janitor_claimed else []
        # An ended run shows its interrupted objects as failed too; they still have
        # attempts and simply continue, so only an all-success run has nothing to redo.
        if failed_only and not failed and not incomplete and not any(r['status'] in ('pending','running') and not table_retry_block_reason(r) for r in rows):
            raise HTTPException(409, 'TABLE_REVIEW_NO_FAILED_ITEMS')
        # A stranded run may have lost only its summary; it is finished again.
        if not failed_only and row['status'] != 'running' and not incomplete and not any(
            store.TableOneShotCheckpoint.resumable_child(r) or
            (r['status'] != 'success' and r['attempt'] < MAX_ITEM_ATTEMPTS and not table_retry_block_reason(r))
            for r in rows
        ):
            raise HTTPException(409, 'TABLE_REVIEW_NO_RETRYABLE_ITEMS')
        # Do not overlap a timed-out child that has not settled yet.
        for item in rows:
            child = (loads_json(item['result_json'], {}) or {}).get('child_run') or {}
            if child.get('run_id'):
                current = fetch_one(conn, 'SELECT status FROM general_runs WHERE run_id=%s', (child['run_id'],))
                if (current and current['status'] in ('queued', 'running')) or (not current and item['status'] == 'running'):
                    raise HTTPException(409, 'TABLE_REVIEW_CHILD_STILL_RUNNING')
        if failed_only:
            for item in failed:
                store.reset_failed_table(conn, item, by_user_id=user_id)
        for item in incomplete:
            store.reset_failed_table(conn, item, by_user_id=user_id, allow_incomplete=True)
        version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (row['skill_version_id'],))
        payload = {'skill_id': row['skill_id'], 'input_text': row['input_text'],
                   'input_files': loads_json(row['input_files_json'], []),
                   'options': {**loads_json(row['options_json'], {}), '_workflow_inputs': marker['inputs'],
                               '_user_table_resume': True if failed_only else 'continue'}}
        options = loads_json(row['options_json'], {}) or {}
        if not janitor_claimed and options.get('_workflow_runtime_limits'):
            # A user's rerun of unfinished objects gets a fresh workflow clock, matching the
            # table marker that prepare() restarts; the frozen first start would leave a
            # rerun after a long pause with no time at all. Janitor resumes keep the clock.
            options['_workflow_runtime_limits'] = {**options['_workflow_runtime_limits'], 'started_at': utc_now_iso()}
            execute(conn, 'UPDATE general_runs SET options_json=%s WHERE run_id=%s', (dumps_json(options), run_id))
        if not failed_only:
            resumed_children = [child for item in rows if (child := store.TableOneShotCheckpoint.resumable_child(item))]
            if resumed_children:
                # Clear prior stop intent before the resumed parent can accept a new one.
                execute(conn, '''UPDATE general_runs SET cancel_requested_at=NULL
                    WHERE run_id=ANY(%s) AND parent_run_id=%s AND cancel_requested_at IS NOT NULL''',
                    (resumed_children, run_id))
        # started_at restarts the queued age clock (see continue_batch).
        execute(conn, "UPDATE general_runs SET status='queued',cancel_requested_at=NULL,ended_at=NULL,error_text=NULL,error_stage=NULL,started_at=%s WHERE run_id=%s", (utc_now_iso(), run_id))
        conn.commit()
    try:
        tasks._EXECUTOR.submit(tasks._run_task, run_id, payload, dict(version))
    except Exception:
        execute(conn, "UPDATE general_runs SET status='failed',error_text='executor submit failed' WHERE run_id=%s AND status='queued'", (run_id,))
        conn.commit()
        raise
    return {'run_id': run_id, 'status': 'queued', 'executor_active': False}


def batch_floor(reports):
    """Each item was qualified by its own executor; the batch only projects those decisions.

    Without this floor the common exit would quote-match the whole batch again
    against the parent run, which never received any item's sources.
    """
    findings = [deepcopy(f) for r in reports for f in ((r.get('result') or {}).get('findings') or [])]
    return dict(schema_version='evidence_floor/v1', findings=findings,
                needs_manual=any(f.get('gap_reasons') for f in findings) or any(r.get('status') != 'success' for r in reports))


def _extract_child_items(obj, child):
    from app.services.check_items_contract import TABLE_MARKER, validate_saved, table_item_verdict
    report = deepcopy(child['check_items_report'])
    validate_saved(report)
    if (report.get('table_review_contract') != TABLE_MARKER
            or report['table_ref']['item_key'] != obj['item_key']
            or report['table_ref']['row_indices'] != obj['row_indices']):
        raise ValueError('check_items_table_projection_identity_invalid')
    items = report['items']
    # A pure compatibility projection: no prose extraction or evidence recheck.
    findings=[]
    for item, floor in zip(items,report['evidence_floor']['findings']):
        finding=deepcopy(floor)
        finding.update(check_label=item['check_label'],check_id=item['check_id'],
            conclusion=item['conclusion'],recommendation=item['recommendation'],
            verdict=table_item_verdict([item]),floor_verdict=item['evidence_floor_verdict'],
            basis_status=deepcopy(item['basis_status']))
        findings.append(finding)
    wrapper = child.get('evidence_floor') or {}
    manual = child.get('status') != 'success' or bool(obj.get('gaps')) or any(
        f.get('derived_from')=='parent_explicit_requirements' for f in wrapper.get('findings', []))
    verdict = table_item_verdict(items)
    if manual and verdict != '不合理':
        verdict='需人工'
    return dict(verdict=verdict,findings=findings,item_key=obj['item_key'],child_run_id=child['run_id'],
        check_items_report=report,check_items=deepcopy(items),completion=deepcopy(report['completion']),
        evidence_authority='sealed_check_items',pharmacist_review_status='pending',
        composition_gaps=['input_gap' if obj.get('gaps') else 'child_run_failed'] if manual else [])
