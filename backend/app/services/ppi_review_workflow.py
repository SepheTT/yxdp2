"""Versioned fixed PPI V2 asset. No installed/published skill or model policy change."""
from copy import deepcopy
import json
from app.services.ppi_review_content import load_content
from app.services.table_review_result_contract import RESULT_SCHEMA

PROFILE = 'ppi_table_review/v1'
MAX_ITEMS = 60
ITERATION_ID = 'review_prescriptions'
# The ordinary object schema remains depth <=4. A bounded JSON string carries
# the existing S2 nested checks; the deterministic binding decodes and checks it.


def ref(node_id, key, path=None):
    return {'scope': 'node', 'node_id': node_id, 'output_key': key, 'path': path or []}


def item(path=None):
    return {'scope': 'iteration', 'output_key': 'item', 'path': path or []}


def fixed_definition(doc_ids):
    if not isinstance(doc_ids, list) or not doc_ids or len(doc_ids) > 20 or any(not isinstance(d, str) or not d for d in doc_ids):
        raise ValueError('ppi_guidelines_required')
    def node(identity, kind, config):
        return {'id': identity, 'type': kind, 'node_version': 1, 'config': config,
                'error_policy': {'mode': 'stop', 'max_attempts': 1}}
    def edge(source, target):
        return {'id': source + '_' + target, 'source': source, 'target': target,
                'source_port': 'default', 'target_port': 'control'}
    content = load_content()
    prompt = ('按本处方字段、全部药品、本处方供药天数和本次交付指南逐维度作模型初评。'
              '诊断含糊或事实/依据不足需人工；不得凭关键词缺失判无指征。'
              '2020指导原则优先；指南冲突必须列出并需人工。溶媒按同处方药品检查。'
              '不合理逐问题必须绑定本项交付source_ref及原文quote，未核实写依据未核实。'
              'checks_json是JSON数组字符串，每项字段为check_key,issue_type(同check_key),'
              'assessability(checked/missing/not_applicable/not_checked),verdict(合理/不合理/需人工),'
              'reason,recommendation,medication_ids(数组),fact_refs([{ref_id,quote}，quote为该单元格值的原文子串]),'
              'basis([{source_ref,quote}]),gap_reason,conflict(布尔)。必须覆盖这些检查：'
              + ','.join(c['check_key'] for c in content['checks'])
              + '\n处方：{{prescription}}\n指南：{{guidelines}}')
    body = [
        node('query', 'template_transform', {'template': '{{query}}', 'inputs': {'query': item(['query'])}}),
        node('guidelines', 'knowledge_retrieval', {'query_ref': ref('query', 'text'),
              'scope_refs': [{'kind': 'document', 'id': d} for d in sorted(set(doc_ids))]}),
        node('judge', 'llm', {'inputs': {'prescription': item(['judgement']), 'guidelines': ref('guidelines', 'text')},
              'prompt_template': prompt, 'output': {'mode': 'object', 'json_schema': deepcopy(RESULT_SCHEMA)},
              'generation': {'temperature': 0, 'max_tokens': 16384}}),
        node('result', 'table_review_result', {'prescription_ref': item(['prescription']),
              'result_ref': ref('judge', 'object')})]
    return {'format': 'general_workflow_v2', 'schema_version': 1, 'nodes': [
        node('start', 'start_input', {'fields': [
              {'key': 'file', 'label': '处方表', 'type': 'file', 'required': True},
              {'key': 'mapping', 'label': '已确认列对应', 'type': 'text', 'required': True}]}),
        node('prepare', 'table_prepare', {'file_ref': ref('start', 'file'), 'mapping_ref': ref('start', 'mapping')}),
        node(ITERATION_ID, 'iteration', {'items_ref': ref('prepare', 'items'), 'max_concurrency': 1,
              'body': {'nodes': body, 'edges': [edge('query', 'guidelines'), edge('guidelines', 'judge'), edge('judge', 'result')],
                       'output_ref': ref('result', 'object')}}),
        node('output', 'output', {'fields': [{'key': 'reports', 'label': '逐处方结果',
              'value_ref': ref(ITERATION_ID, 'items'), 'primary': True, 'nullable': False}]})],
        'edges': [edge('start', 'prepare'), edge('prepare', ITERATION_ID), edge(ITERATION_ID, 'output')]}


def qualified_definition(definition):
    """Exact execution structure/content, not a caller profile or node id."""
    from app.services.general_workflow_v2_service import compute_execution_definition_hash
    try:
        iteration = next(n for n in definition['nodes'] if n['id'] == ITERATION_ID)
        retrieval = next(n for n in iteration['config']['body']['nodes'] if n['id'] == 'guidelines')
        expected = fixed_definition([r['id'] for r in retrieval['config']['scope_refs'] if r['kind'] == 'document'])
        return compute_execution_definition_hash(definition) == compute_execution_definition_hash(expected)
    except (KeyError, TypeError, StopIteration, ValueError):
        return False


def clinical_item(prescription):
    from app.services.table_review_result_contract import build_judgement_material, compact_judgement_material
    safe = build_judgement_material(prescription)
    safe.update(status=prescription['status'], gaps=deepcopy(prescription['gaps']))
    names = list(dict.fromkeys(m['drug_identity'].get('canonical_name') or m['fields'].get('raw_name', '')
                              for m in safe['medications'] if m['medication_id'] in safe['ppi_medication_ids']))
    query = ' '.join([safe['fields'].get('diagnoses', '')] + names + ['PPI 适应证 用法用量 疗程'])
    return {'item_key': safe['item_key'], 'prescription': safe,
            'judgement': json.dumps(compact_judgement_material(safe), ensure_ascii=False), 'query': query}


def diagnosis_query(prescription):
    """Diagnosis recall only, never changes the clinical diagnosis/uncertainty."""
    diagnosis = prescription.get('fields', {}).get('diagnoses', '').strip()
    if not diagnosis:
        return ''
    synonyms = ' 咽喉反流 喉咽反流 咽喉反流性疾病' if any(
        term in diagnosis for term in ('咽喉反流', '喉咽反流')) else ''
    return diagnosis + synonyms + ' 诊断 治疗 共识'


def supplementary_queries(prescription):
    """Separate co-medication safety and dispensing limits from clinical recall.

    Only query construction changes; every drug remains in judgement material,
    and all searches use the same host-frozen readable document scope.
    """
    safe = clinical_item(prescription)['prescription']
    names = list(dict.fromkeys(m['drug_identity'].get('canonical_name') or m['fields'].get('raw_name', '')
                              for m in safe['medications']))
    return [' '.join(names + ['PPI 相互作用 重复用药 溶媒 配伍 特殊人群']),
            '处方一般不得超过七日用量 急诊处方一般不得超过三日用量']


def retrieval_query_groups(prescription, core_query):
    """Reserve diagnosis consensus passages within the existing twelve slots."""
    safety, dispensing = supplementary_queries(prescription)
    diagnosis = diagnosis_query(prescription)
    if diagnosis:
        return [(diagnosis, 2), (core_query, 3), (safety, 4), (dispensing, 3)]
    return [(core_query, 5), (safety, 4), (dispensing, 3)]


def compile_fixed_ppi(conn, *, parent_skill, doc_ids, user_id):
    """Standard V2 compiler/binding owner; installation/publishing remain separate."""
    from app.services.patient_record_run_context import load_user
    from app.services.general_workflow_v2_service import compile_workflow_v2_for_version
    actor = load_user(conn, user_id)
    if actor.role not in ('admin', 'dev'):
        raise ValueError('ppi_table_trial_admin_dev_required')
    return compile_workflow_v2_for_version(conn, parent_skill=parent_skill,
        workflow_definition=fixed_definition(doc_ids), user_id=user_id,
        is_admin=actor.role == 'admin', freeze_dependencies=True)
