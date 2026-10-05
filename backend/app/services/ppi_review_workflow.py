"""Versioned fixed PPI V2 asset. No installed/published skill or model policy change."""
from app.services.ppi_review_content import content_at_least, CONTENT_VERSIONS
from copy import deepcopy
import json
import re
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


def fixed_definition(doc_ids, *, content_version='v2', max_concurrency=None):
    if not isinstance(doc_ids, list) or not doc_ids or len(doc_ids) > 20 or any(not isinstance(d, str) or not d for d in doc_ids):
        raise ValueError('ppi_guidelines_required')
    def node(identity, kind, config):
        return {'id': identity, 'type': kind, 'node_version': 1, 'config': config,
                'error_policy': {'mode': 'stop', 'max_attempts': 1}}
    def edge(source, target):
        return {'id': source + '_' + target, 'source': source, 'target': target,
                'source_port': 'default', 'target_port': 'control'}
    content = load_content(content_version)
    concurrency = (6 if content_at_least(content_version, 7) else 1) if max_concurrency is None else max_concurrency
    if type(concurrency) is not int or not 1 <= concurrency <= (MAX_ITEMS if content_at_least(content_version, 7) else 1):
        raise ValueError('ppi_concurrency_invalid')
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
    if content_at_least(content_version, 3):
        prompt = ('按宿主诊断、全部药品行、年龄、供药天数及本次交付指南逐维度点评。'
                  '宿主确定性事实与规则以宿主为准；模型可以补理由，冲突只记录。'
                  '不合理必须有本次本处方交付指南的出处和原文。'
                  '直接返回checks数组，每项check_key、verdict、reason，可补recommendation、basis。'
                  '无需返回事实编号。必须检查：' + ','.join(c['check_key'] for c in content['checks'])
                  + '\n处方：{{prescription}}\n指南：{{guidelines}}')
    if content.get('institution_policy'):
        options = {'separators': (',', ':')} if content_at_least(content_version, 5) else {}
        policy = content['institution_policy']
        if content_at_least(content_version, 6):
            # Retrieval navigation belongs to the host, not the clinical prompt.
            policy = {k: policy[k] for k in ('version', 'source', 'rules', 'evidence_instruction', 'gastritis_policy')}
        if content_at_least(content_version, 8):
            policy = {**policy, 'reflux_dose_policy': content['institution_policy']['reflux_dose_policy']}
        if content_at_least(content_version, 10):
            policy = {**policy, 'lprd_policy': content['institution_policy']['lprd_policy']}
        prompt += '\n[版本冻结机构点评口径]\n' + json.dumps(policy, ensure_ascii=False, sort_keys=True, **options)
    if content.get('terminology_matcher_version'):
        prompt += '\n[版本冻结术语匹配] ' + content['terminology_matcher_version']
    if content_at_least(content_version, 7):
        prompt += '\n' + content['institution_policy']['review_scope'] + '\n症状不等于功能性消化不良诊断；drug_choice只评价PPI品种选择。'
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
        node(ITERATION_ID, 'iteration', {'items_ref': ref('prepare', 'items'), 'max_concurrency': concurrency,
              'body': {'nodes': body, 'edges': [edge('query', 'guidelines'), edge('guidelines', 'judge'), edge('judge', 'result')],
                       'output_ref': ref('result', 'object')}}),
        node('output', 'output', {'fields': [{'key': 'reports', 'label': '逐处方结果',
              'value_ref': ref(ITERATION_ID, 'items'), 'primary': True, 'nullable': False}]})],
        'edges': [edge('start', 'prepare'), edge('prepare', ITERATION_ID), edge(ITERATION_ID, 'output')]}


def qualified_definition(definition):
    """Exact execution structure/content, not a caller profile or node id."""
    return definition_content_version(definition) is not None


def definition_content_version(definition):
    """Recognize both immutable legacy and newly imported definitions exactly."""
    from app.services.general_workflow_v2_service import compute_execution_definition_hash
    try:
        iteration = next(n for n in definition['nodes'] if n['id'] == ITERATION_ID)
        retrieval = next(n for n in iteration['config']['body']['nodes'] if n['id'] == 'guidelines')
        for version in CONTENT_VERSIONS:
            expected = fixed_definition([r['id'] for r in retrieval['config']['scope_refs'] if r['kind'] == 'document'],
                                        content_version=version, max_concurrency=iteration['config']['max_concurrency'] if content_at_least(version, 7) else None)
            if compute_execution_definition_hash(definition) == compute_execution_definition_hash(expected):
                return version
    except (KeyError, TypeError, StopIteration, ValueError):
        pass
    return None


def clinical_item(prescription, *, content_version='v1'):
    from app.services.table_review_result_contract import build_judgement_material, compact_judgement_material
    safe = build_judgement_material(prescription)
    safe.update(status=prescription['status'], gaps=deepcopy(prescription['gaps']))
    names = list(dict.fromkeys(m['drug_identity'].get('canonical_name') or m['fields'].get('raw_name', '')
                              for m in safe['medications'] if m['medication_id'] in safe['ppi_medication_ids']))
    query = ' '.join([safe['fields'].get('diagnoses', '')] + names + ['PPI 适应证 用法用量 疗程'])
    judgement = compact_judgement_material(safe)
    if content_at_least(content_version, 3):
        from app.services.ppi_io_control import host_fact_display
        judgement = host_fact_display(prescription)
    from app.services.ppi_review_content import clinical_policy_facts
    policy_facts = clinical_policy_facts(prescription, content_version)
    if policy_facts:
        # The compact prompt uses item-local aliases, never unresolvable host IDs.
        aliases = {r['ref_id']: f'[F{i}]' for i, r in enumerate(safe['cell_refs'].values(), 1)}
        for supply in policy_facts['duration_policy']['ppi_supplies']:
            if content_at_least(content_version, 3):
                supply.pop('input_refs', None)
            else:
                supply['input_refs'] = [aliases[r] for r in supply['input_refs']]
        policy_facts['duration_policy'].pop('emergency_source_refs', None)
        judgement['institution_policy_facts'] = policy_facts
    return {'item_key': safe['item_key'], 'prescription': safe,
            'judgement': json.dumps(judgement, ensure_ascii=False), 'query': query}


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


def retrieval_query_groups(prescription, core_query, *, content_version='v1'):
    """Versioned diagnosis/drug recall; v6 keeps each diagnosis independent."""
    if content_at_least(content_version, 6):
        return focused_query_groups(prescription, content_version=content_version)
    safety, dispensing = supplementary_queries(prescription)
    diagnosis = diagnosis_query(prescription)
    policy = load_content(content_version).get('institution_policy')
    if policy:
        # Four reserved list slots are independent of patient wording. Preserve
        # diagnosis, safety, and article-19 recall within the same 12 passages.
        lists = [(q['query'], q['slots']) for q in policy['retrieval_queries']]
        from app.services.ppi_review_content import clinical_policy_facts
        courses = clinical_policy_facts(prescription, content_version)['duration_policy']['guideline_courses']
        if courses:
            return lists + ([(diagnosis, 1)] if diagnosis else []) + [
                (core_query, 2 if diagnosis else 3), (safety, 2), (dispensing, 2),
                (policy['course_retrieval']['query'], 1)]
        return lists + ([(diagnosis, 2)] if diagnosis else []) + [
            (core_query, 2 if diagnosis else 4), (safety, 2), (dispensing, 2)]
    if diagnosis:
        return [(diagnosis, 2), (core_query, 3), (safety, 4), (dispensing, 3)]
    return [(core_query, 5), (safety, 4), (dispensing, 3)]


def focused_query_groups(prescription, *, content_version='v6'):
    """Each certain diagnosis and each drug pair has its own short query."""
    from app.services.ppi_review_content import clinical_policy_facts, host_not_applicable_checks
    facts = clinical_policy_facts(prescription, content_version)
    policy = load_content(content_version)['institution_policy']
    groups = [(q['query'], q['slots']) for q in policy['retrieval_queries']]
    for diagnosis in facts['certain_diagnoses']:
        groups.extend([(diagnosis + ' 用药指征', 1), (diagnosis + ' PPI', 1)])
    ppis, partners = [], []
    for drug in prescription['medications']:
        name = drug['drug_identity'].get('canonical_name') or drug['fields'].get('raw_name', '')
        (ppis if drug['medication_id'] in prescription['ppi_medication_ids'] else partners).append(name)
    for ppi in dict.fromkeys(ppis):
        groups.extend([(ppi + ' 剂量', 1), (ppi + ' 服用时间', 1)])
        for partner in dict.fromkeys(partners):
            groups.append((ppi + ' ' + partner + ' 相互作用', 1))
        if 'diluent_admin' not in host_not_applicable_checks(prescription, content_version=content_version):
            groups.append((ppi + ' 溶媒配伍', 1))
    if 'pediatric_special' not in host_not_applicable_checks(prescription, content_version=content_version):
        groups.append(('PPI 儿童', 1))
    if prescription.get('ppi_medication_ids') and len(ppis) > 1:
        groups.append((' '.join(dict.fromkeys(ppis)) + ' 重复用药', 1))
    groups.append(('第十九条', 2))
    if facts['duration_policy']['guideline_courses']:
        groups.append((policy['course_retrieval']['query'], 1))
    return list(dict.fromkeys(groups))


def low_value_review_passage(hit):
    """Deprioritize obvious bibliography/abstracts only in PPI v6 delivery."""
    if not isinstance(hit, dict):
        return True
    text = str(hit.get('content') or hit.get('text') or '').strip()
    return bool(re.match(r'(?:\[\d+\]\s*[^\n]+(?:\[J\]|\[M\]|doi:)|(?:\[?摘要\]?|Abstract\b|ABSTRACT\b))', text))


def select_policy_retrieval_hits(payloads, query_groups, *, registry, content_version):
    """Prefer the requested list/article among current tool-returned receipts.

    Navigation only ranks returned candidates. It cannot manufacture evidence,
    read a stored paragraph, widen ACL, or override the downstream delivery gate.
    """
    content = load_content(content_version)
    policy = content.get('institution_policy')
    returned = []
    for payload, (query, limit) in zip(payloads, query_groups):
        hits = payload.get('results') or []
        if content_at_least(content_version, 6):
            hits = sorted(hits, key=low_value_review_passage)
        if policy:
            entry = next((q for q in policy['retrieval_queries'] + [policy['course_retrieval']]
                          if q['query'] == query), None)
            if '处方一般不得超过' in query or query == '第十九条':
                entry = dict(navigation_document_id=content['prescription_quantity_basis']['navigation']['document_id'],
                             navigation_page=8, passage_pattern='第十九条')
            if entry:
                def preferred(hit):
                    receipt = registry.get(hit.get('source_ref', '')) if isinstance(hit, dict) else None
                    return bool(receipt and receipt.document_id == entry['navigation_document_id']
                        and receipt.page_no == entry['navigation_page'] and re.search(
                            entry['passage_pattern'], str(hit.get('content') or hit.get('text') or ''), re.I))
                hits = sorted(hits, key=lambda hit: not preferred(hit))
        returned.append(hits[:limit])
    return returned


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
