"""Encounter-only prefetch/judgement loop; generic Agent and Chat stay unchanged."""
import hashlib
import json
import re
from copy import deepcopy
import httpx
from app.services.tool_call_protocol import ToolCallProtocolError
from app.services.tool_loop_budget import ToolLoopBudgetExceeded
from app.services.material_blocks.assembly import DeliverySet, Preparation, prepare_materials, prune_originals, operational_failure, compact_medication, model_medication, drop_satisfied_required_gaps
from app.services.material_blocks.run_budget import RunBudget, BudgetExceeded, budget_scope, CAL3_ESTIMATE, LEGACY_ESTIMATE
from app.services.patient_record_output_budget import encoded, size
from app.services import patient_record_result_contract as gate
from app.services.material_blocks import report_json
from app.services.material_blocks import medication_lookup
from app.services.material_blocks.transaction import material_connection_scope, validate_report

SUPPLEMENT_TOOLS = frozenset(('patient_record_read_original', 'patient_record_qa', 'search_skill_kb'))
# Supplement limits that still leave room for one tool-free final report.
FINAL_REPORT_REASONS = frozenset(('supplement_round_cap', 'supplement_call_cap', 'qa_call_cap',
                                  'kb_query_cap', 'supplement_time_cap'))
EVIDENCE_REPAIR = ('上一稿有引用不在本次交付的材料里。只引用材料中真实存在的事实编号和依据编号；'
    '找不到依据就删掉该依据并写依据未核实，不要编造。改正后输出完整的最终宿主报告JSON。')
EVIDENCE_HINTS = {'basis_not_returned_this_run': '依据编号不在本次检索结果里',
    'basis_not_delivered_to_model': '依据内容没有交给模型',
    'ref_not_delivered_to_model': '病历原文引用不在交给模型的材料里',
    'ref_not_delivered': '病历原文引用不在交给模型的材料里',
    'record_evidence_missing': '事实缺少病历原文引用', 'issue_fact_not_verified': '引用的病历事实未通过核对',
    'issue_invalid_placeholder_or_text': '引用写法不对', 'invalid_basis_ref': '引用写法不对',
    'supplement_ref_invalid': '引用写法不对'}
# Planned encounter checks (material_plan present): no tools at all. One short
# call names the guideline topics to look up, the host searches them, then one
# call writes the report. L7 showed tool rounds were the main failure cause.
KB_FIELDS = ('source_ref', 'doc_title', 'title', 'document_name', 'page_no', 'page', 'content', 'truncated', 'original_chars', 'delivered_start', 'delivered_end')
TOPICS_INSTRUCTION = ('第一步：先看材料，列出写报告需要查的指南或说明书主题，最多{n}个，每个写成“问题主题 + 关键概念”的短句'
    '（如“头孢噻肟 儿童 剂量”），不放患者信息。只输出JSON：{{"kb_queries":["…"]}}；不需要查就输出{{"kb_queries":[]}}。')
TOPICS_DONE = ('指南已经查好，就在上面的looked_up_guidelines里，不能再查。现在只输出最终宿主报告JSON'
    '（encounter_ref/facts/issues/notes/ledger/gaps），不要再输出kb_queries。')
# After a broken report the model tended to answer with its topic list again.
FORMAT_REPAIR = ('上一稿未通过宿主格式校验。errors 给出具体 path 和 rule，逐项修正字段、维度或枚举，保留已有结论。'
    '指南已经查好，不能再查，不要输出kb_queries。现在重新输出完整的最终宿主报告JSON（紧凑、不缩进）。')
REPORT_INSTRUCTION = ('第二步：根据上面的材料和查到的指南片段，直接输出最终宿主报告JSON（encounter_ref/facts/issues/notes/ledger/gaps）；'
    '各检查维度独立给结论，查不到依据仅将该维度写not_checked并标basis_not_found，保留其他已查结论；部分检查的药写partial_checked。')
FINAL_INSTRUCTION = ('补充次数已用完。只根据上面已交付的材料，直接输出最终宿主报告JSON'
    '（encounter_ref/facts/issues/notes/ledger/gaps），不要再请求补充；保留各维度已查结论，未查维度说明原因，部分检查的药写partial_checked。')


def strip_code_fence(content):
    """One Markdown fence around the whole answer (```json ... ```) is a common
    model habit, not a different answer: remove only that outer fence."""
    match = re.fullmatch(r'\s*```[A-Za-z]*[ \t]*\n(.*?)\n?```\s*', content or '', re.S)
    return match.group(1) if match else content


def judgement_prompt(prompt, planned=False, phase='topics'):
    steps = ('\n[有界病历检查] 现在是报告步骤，材料和指南已交付，不能调用工具或再列检索主题。'
             '只输出最终宿主报告JSON；未检查项目必须写not_checked。') if planned and phase == 'report' else (
        '\n[有界病历检查] 系统已准备好材料，不能调用工具。先按系统要求列出需要查的指南主题，'
             '系统查好后再一次交最终宿主报告。未检查项目必须写not_checked。') if planned else (
        '\n[有界病历检查] 系统已准备材料。第一轮必须返回候选报告，可同时请求补充：'
        '{"draft_report":<上述宿主报告>,"supplement_requests":[{"tool":"工具名","args":{}}]}。'
        '也可直接返回宿主报告。最多两轮，每轮两次补充，共四次；QA最多一次，KB全程三次。'
        '不要请求目录或分类导航。未检查项目必须写not_checked。')
    return prompt + steps + ('等级、分类照抄原文。'
        '输出紧凑JSON（不缩进、不换行）；facts每项只写fact_id、dimension、record_refs，'
        '不写raw_fields和assertion（系统会补原文）；台账只写有结论的维度，省略的维度宿主补not_checked／模型未判断；'
        '系统词典未确定类别关系的药行独立填写drug_classification（known及明确类别、是否属于该药行requirement的in_requirement=yes/no；或unknown及空类别）；'
        '药级不适用／需人工确认由宿主决定。词典缺项不表示你不认识该药；范围内须正常检查。'
        '无目标药、无法检查及范围解释写notes:[{text,fact_ids?}]；issues仅写真实用药问题，有指征却漏用仍写issues。'
        'issues 正文只写结论、触发、解释和建议，不粘贴原文表格、摘录或内部引用标记，出处仅放 fact_ids/basis_refs。'
        '已知缺口保留原因和basis_not_found，不为缩短输出丢弃已形成的结论。')


def item_names(material):
    """Basics labels only (年龄/性别/体重/过敏...), never values and never drug,
    diagnosis or test names: shows which basic items one run actually delivered."""
    if material.get('block_id') != 'record.basics':
        return None
    return [str((it.get('fields') or {}).get('name') or '')[:12] for it in material.get('items', [])][:20]


def first_messages(prompt, user_input, materials, control=None):
    messages = [{'role':'system', 'content':prompt}, {'role':'user', 'content':user_input}]
    if materials:
        # Patient content remains a data message, never elevated to instructions.
        messages.append({'role':'user','content':encoded({'prepared_materials':materials})})
    if control: messages.append({'role':'user','content':encoded(control)})
    return messages


def select_materials(materials, prompt, user_input, schemas, budget, extra=(), gap_code='first_input_budget', reserve_tokens=0, required_only=False, facts_first=False, view=None):
    """Fit one request under the per-call cap; `extra` is the rest of that round and
    `reserve_tokens` keeps room for content that a later round will add."""
    selected = deepcopy(materials)
    def request():
        # `view` is the model-side message view; size what is actually sent.
        messages = first_messages(prompt,user_input,selected) + list(extra)
        return budget.payload(view(messages) if view else messages, schemas)
    for material in selected:
        if material['block_id'] == 'record.medications':
            material['items'] = [model_medication(row) for row in material['items']]
    # Declaration order breaks ties only within optional/required classes.
    # One occurrence of each requested basic field and author-priority labs
    # survive optional expansions; medication originals share that priority.
    attached = lambda m: m['block_id'].startswith('supplementation.')
    order = [m for m in reversed(selected) if not attached(m)] + [m for m in reversed(selected) if attached(m)]
    def required_indices(material):
        if material['block_id'] == 'record.basics' or (facts_first and material['block_id'] in ('record.diagnoses','record.procedures')):
            first = {}
            for n, item in enumerate(material['items']):
                first.setdefault(encoded(item.get('fields') or item.get('fact_id')) if facts_first else str((item.get('fields') or {}).get('name') or item.get('fact_id')), n)
            return set(first.values())
        return {n for n, item in enumerate(material['items'])
                if item.get('fact_id') in material.get('required_fact_ids', [])}

    while required_only or budget.estimate_tokens(request()) > budget.limits['max_prompt_tokens'] - 512 - reserve_tokens:
        last = next((m for m in order if m['block_id'] != 'record.medications'
                     and any(n not in required_indices(m) for n in range(len(m['items'])))), None)
        removing_required = False
        if last is None:
            if required_only:
                break
            # Optional medication metadata cannot displace linked required facts.
            for medication in (m for m in order if m['block_id'] == 'record.medications'):
                for n, item in enumerate(medication['items']):
                    minimum = {**compact_medication(item), **{k:item[k] for k in ('fact_id','dimension','record_refs','computed') if k in item}}
                    if item != minimum:
                        medication['items'][n] = minimum
            last = next((m for m in order if m['items'] and m['block_id'] != 'record.medications'), None)
            removing_required = last is not None
            # Metadata shedding may already have brought the packet below cap.
            if budget.estimate_tokens(request()) <= budget.limits['max_prompt_tokens'] - 512 - reserve_tokens:
                break
        if last is None:
            # Keep every medication row. Only after the existing non-medication
            # order is exhausted, remove one entry's originals, last entry first.
            # Shared originals survive while another entry still links to them.
            medication = next((m for m in order if m['block_id'] == 'record.medications'
                               and any(i.get('record_refs') for i in m['items'])), None)
            if medication is not None:
                item = next(i for i in reversed(medication['items']) if i.get('record_refs'))
                for key in ('fact_id', 'dimension', 'record_refs'):
                    item.pop(key, None)
                prune_originals(medication)
                medication['source_refs'] = list(dict.fromkeys(o['source']['source_ref']
                    for o in medication['originals']))[:30]
                medication.update(status='partial', has_more=True)
                medication['gaps'].append(dict(code='record_evidence_missing', item_id=item['entry_id'], detail=gap_code))
                continue
            # Once all originals are gone, shed optional enrichment one row at
            # a time too. Plain ledger fields remain the mandatory minimum.
            medication = next((m for m in order if m['block_id'] == 'record.medications'
                               and any(i != compact_medication(i) for i in m['items'])), None)
            if medication is not None:
                index = next(n for n in reversed(range(len(medication['items'])))
                             if medication['items'][n] != compact_medication(medication['items'][n]))
                medication['items'][index] = compact_medication(medication['items'][index])
                medication.update(status='partial', has_more=True)
                continue
            required = budget.estimate_tokens(request())
            # Actual admission remains authoritative. If even the compact minimum
            # cannot fit, no transport occurs; keep the required/limit numbers.
            for m in selected:
                if m['block_id'] == 'record.medications':
                    m['gaps'].append(dict(code='medication_compact_input_budget', required_tokens=required,
                        available_tokens=budget.limits['max_prompt_tokens'] - 512 - reserve_tokens))
            break
        indices = list(range(len(last['items']))) if removing_required else [n for n in range(len(last['items'])) if n not in required_indices(last)]
        removed = last['items'].pop(indices[-1])
        if removing_required:
            last['gaps'].append(dict(code='required_fact_not_delivered', fact_id=removed.get('fact_id'),
                field=(removed.get('fields') or {}).get('name'), detail=gap_code))
            drop_satisfied_required_gaps(last)
        prune_originals(last)
        if last['coverage']['delivered_count']:
            last['coverage']['delivered_count'] -= 1
            if last['coverage']['pending_count'] is not None:
                last['coverage']['pending_count'] += 1
        last.update(status='partial', has_more=True, source_refs=[])
        # Keep the block's own gaps (e.g. attachment medications outside the ledger).
        last['gaps'] = [g for g in last['gaps'] if g.get('code') != gap_code] + [
            {'code':gap_code, 'count':last['coverage']['pending_count']}]
    # Hash the final packets, not discarded private candidates.
    for material in selected:
        material['delivery']['payload_hash'] = '0'*64
        material['delivery']['chars'] = 0
        material['delivery']['payload_hash'] = hashlib.sha256(encoded(material).encode()).hexdigest()
        material['delivery']['chars'] = size(material)
    return selected


def select_medication_materials(materials, packets, prompt, user_input, schemas, budget,
                                control=None, response_format=None, reserve_tokens=0):
    """Fit known dose evidence alongside required facts, before optional expansions."""
    instruction = [{'role':'user','content':encoded(control)}] if control else []
    def base(selected):
        return dict(messages=first_messages(prompt,user_input,selected) + instruction,
                    tools=schemas, **({'response_format':response_format} if response_format else {}))
    required = select_materials(materials, prompt, user_input, schemas, budget,
                               extra=instruction, reserve_tokens=reserve_tokens, required_only=True)
    primary = [{**p, 'payload':{**p['payload'], 'results':[
        h for h in p['payload']['results'] if h.get('section_name') in medication_lookup.PRIMARY]}}
        for p in packets]
    priority, _ = medication_lookup.fit(primary, base(required), budget)
    extra = [{'role':'user','content':encoded({'looked_up_guidelines':priority})}] + instruction
    selected = select_materials(materials, prompt, user_input, schemas, budget,
                               extra=extra, gap_code='round_input_budget', reserve_tokens=reserve_tokens)
    guidelines, omitted = medication_lookup.fit(packets, base(selected), budget, admitted=priority)
    return selected, guidelines, omitted


def no_judgement(context, delivery):
    entries = {e['entry_id']:e for page in delivery.medications for e in page.get('items', [])
        if e.get('classification') == 'drug' and e.get('source_role') in ('order','discharge_medication')}
    facts = list(delivery.facts.values())
    used = {(ref['source_ref'],ref.get('subrange',{}).get('start'),ref.get('subrange',{}).get('end'))
            for fact in facts for ref in fact['record_refs']}
    for ref,ranges in delivery.ranges.items():
        if ref in delivery.supplement_receipts:
            continue
        for start,end in set(ranges):
            if (ref,start,end) not in used:
                facts.append(dict(fact_id='r_'+hashlib.sha256(encoded([ref,start,end]).encode()).hexdigest()[:20],
                    dimension='other',record_refs=[dict(source_ref=ref,subrange=dict(start=start,end=end))]))
    return dict(encounter_ref={k:context[k] for k in ('encounter_id','version_id')},
        facts=facts, issues=[], ledger=[dict(entry_id=key,verdict='not_checked',
        reason='未形成检查结论') for key in entries], gaps=[dict(code='coverage_incomplete',fact_ids=[])])


def annotate_report(result, delivery, materials, budget, *, bounded=False):
    """Host annotations only. Never manufacture a professional judgement."""
    if result['status'] == 'failed': return result
    report = result['output_object']
    judged = bool(report['issues'] or any(r['verdict'] in ('no_concern', 'partial_checked', 'class_confirmation_required') or r['verdict'].startswith('issue:') for r in report['ledger'])
                  or (report['ledger'] and all(r['verdict'] == 'not_applicable' for r in report['ledger'])))
    rows = {r['entry_id']:r for r in report['ledger']}
    delivered_ids = {e['entry_id'] for p in delivery.medications for e in p.get('items', [])
        if e.get('classification')=='drug' and e.get('source_role') in ('order','discharge_medication')}
    universe = {**{e['entry_id']:e for e in report['ledger_missing_entries']}, **delivery.expected}
    for key,entry in universe.items():
        if key not in rows:
            from app.services.material_blocks.scope import exemption
            rows[key] = dict(entry_id=key, name=entry.get('name') or entry.get('name_raw') or key,
                source_role=entry.get('source_role'), verdict='not_checked',
                reason='未检查：材料未交付' if key not in delivered_ids else '未检查：未完成判断')
            rows[key].update(exemption({}, entry) or {})
    report['ledger'] = list(rows.values())
    report['ledger_missing_entries'] = []
    from app.services.material_blocks.scope import summarize
    summarize(report, delivery)
    judged = judged or bool(report.get('scope_summary'))
    material_gaps = [dict(block_id=m['block_id'], coverage=m['coverage'], gaps=m['gaps'])
                     for m in materials if m['gaps'] or m['coverage']['pending_count']]
    for material in material_gaps:
        for missing in material['gaps']:
            if missing.get('code') == 'required_fact_not_delivered':
                report['gaps'].append(dict(code='record_evidence_missing', fact_ids=[],
                    detail='必需事实未交付：' + str(missing.get('field') or missing.get('fact_id'))))
    incomplete = bool((bounded and (not report.get('scope_summary') or budget.reason in ('cancelled', 'time_cap')))
                      or (material_gaps and not report.get('scope_summary')) or any(gate.ledger_incomplete(r) for r in rows.values()))
    report['analysis_completion'] = 'not_completed' if not judged else 'partial' if incomplete else 'completed'
    if rows: report['ledger_status'] = 'partial' if any(gate.ledger_incomplete(r) for r in rows.values()) else report['ledger_status']
    report['material_coverage'] = dict(expected_count=len(universe), delivered_count=len(delivered_ids),
                                      pending_count=len(set(universe)-delivered_ids), expected_complete=delivery.expected_complete,
                                      blocks=material_gaps)
    report['deterministic_checks'] = [deepcopy(f) for m in materials for f in m.get('computed_facts', [])
        if f.get('fact_ids') and all(identity in delivery.facts for identity in f['fact_ids'])]
    report['scope_screening'] = [{k:i[k] for k in ('entry_id','scope_screen')}
        for page in delivery.medications for i in page.get('items',[]) if i.get('scope_screen')]
    if incomplete or not judged:
        report['gaps'].append(dict(code='coverage_incomplete',fact_ids=[],
            detail=('报告阶段重复返回检索主题，未完成报告。' if budget.reason == 'topics_after_lookup' else '') +
                (('未形成治疗用药检查结论' if any(r['verdict']=='not_applicable' for r in rows.values()) else '未形成检查结论；全部未检查') if not judged else '存在未检查项目或维度；原因见逐药台账和材料缺口'),
            budget_reason=budget.reason))
        report['record_evidence_status'] = 'partial' if report['facts'] else 'not_found'
    result['audit'].update(analysis_completion=report['analysis_completion'],
        record_evidence_status=report['record_evidence_status'], ledger=report['ledger'], ledger_status=report['ledger_status'],
        ledger_missing_entries=[], material_coverage=report['material_coverage'])
    result['audit'].update(issues=report['issues'], summary_notes=report.get('summary_notes', []),
        basis_status=report.get('basis_status', 'not_found'), unreferenced_issue_count=report['unreferenced_issue_count'])
    if report.get('scope_summary'):
        result['audit']['scope_summary'] = report['scope_summary']
    result['output'] = gate.render_report(report)
    return result


def salvage_report(conn, run_id, raw, failed, registry, delivery, steps):
    """Drop only local evidence failures, then reapply the unchanged report gate."""
    issue_reasons = {'issue_fact_not_verified', 'issue_invalid_placeholder_or_text',
        'basis_not_returned_this_run', 'basis_not_delivered_to_model', 'invalid_basis_ref',
        'supplement_ref_invalid', 'supplement_ref_not_delivered', 'supplement_range_not_delivered'}
    fact_reasons = {'ref_not_delivered', 'ref_not_delivered_to_model',
        'PATIENT_RECORD_SOURCE_INVALID', 'record_evidence_missing',
        'supplement_ref_not_delivered', 'supplement_range_not_delivered'}
    rejections = failed['audit']['rejections']
    if not isinstance(raw, dict) or not rejections:
        return None
    # Use the same single-wrapper interpretation as validate_report.
    # Unknown top-level keys stay: the gate drops, flags and audits them once.
    raw, _ = gate.unwrap_report(raw)
    removed_issues, removed_facts = set(), set()
    for rejection in rejections:
        path, reason = rejection['path'], rejection['reason']
        issue = re.fullmatch(r'issues\[(\d+)\](?:\.basis_refs)?', path)
        fact = re.fullmatch(r'facts\[(\d+)\]', path)
        if issue and reason in issue_reasons:
            removed_issues.add(int(issue[1]))
        elif fact and reason in fact_reasons:
            removed_facts.add(int(fact[1]))
        else:
            return None  # Report, identity and shape failures stay fatal.
    # Missing evidence alone is not proof of an undelivered/foreign reference.
    for index in removed_facts:
        if not any(r['path'] == f'facts[{index}]' and r['reason'] != 'record_evidence_missing'
                   for r in rejections):
            return None
    removed_ids = {raw['facts'][i]['fact_id'] for i in removed_facts}
    for index, issue in enumerate(raw['issues']):
        placeholder_ids = {ref for field in gate.ISSUE_FIELDS
                           for kind, ref in gate.TOKEN.findall(issue[field] if isinstance(issue[field], str) else '')
                           if kind == 'fact'}
        if removed_ids.intersection(set(issue['fact_ids']) | placeholder_ids):
            removed_issues.add(index)
    # The gate reports issue_blocked in the ledger for an issue being removed.
    # Other ledger errors must not be hidden by remapping.
    for error in failed['audit'].get('ledger_errors', []):
        if error['reason'] != 'issue_blocked':
            return None
    reduced = deepcopy(raw)
    reduced['facts'] = [f for i, f in enumerate(reduced['facts']) if i not in removed_facts]
    numbering = {}
    kept = []
    for index, issue in enumerate(reduced['issues']):
        if index in removed_issues:
            continue
        numbering[f'issue:I{index+1}'] = f'issue:I{len(kept)+1}'
        if 'issue_id' in issue:
            issue['issue_id'] = f'I{len(kept)+1}'
        kept.append(issue)
    reduced['issues'] = kept
    removed_verdicts = {f'issue:I{i+1}' for i in removed_issues}
    for row in reduced.get('ledger', []):
        for dimension in row.get('dimensions', {}).values():
            if dimension['verdict'] in removed_verdicts:
                dimension.update(verdict='not_checked', reason='相关问题因引用无法核实已删除')
            elif dimension['verdict'] in numbering:
                dimension['verdict'] = numbering[dimension['verdict']]
        if row['verdict'] in removed_verdicts:
            row.update(verdict='not_checked', reason='相关问题因引用无法核实已删除')
        elif row['verdict'] in numbering:
            row['verdict'] = numbering[row['verdict']]
    # The report gate normalises model gaps against the remaining facts.
    checked = validate_report(conn, run_id, reduced, registry,
        medication_deliveries=delivery.medications, model_delivery=delivery)
    reasons = sorted({r['reason'] for r in rejections})
    count = len(removed_issues)
    steps.append(dict(step='material_salvage', removed_issue_count=count,
        removed_fact_count=len(removed_facts), reason_codes=reasons))
    if checked['status'] != 'success':
        return None
    report = checked['output_object']
    report['removed_issue_count'] = count
    report['gaps'].append(dict(code='coverage_incomplete', fact_ids=[],
        detail=f'已删除 {count} 条无法核实引用的问题；原因：' + '、'.join(dict.fromkeys(
            EVIDENCE_HINTS.get(reason, '引用无法核实') for reason in reasons))))
    checked['audit'].update(removed_issue_count=count)
    return checked


def run_record_agent(*, conn, run_id, context, version_meta, prompt, user_input, tool_set,
                     registry, call_model, llm_kwargs, source_context, cancelled=lambda:False,
                     progress=None, clock=None, started_at=None, _prepared=None, _draft_round_offset=0):
    config = version_meta.get('skill_config_json') or {}
    config = json.loads(config) if isinstance(config,str) else config
    input_schema = version_meta.get('input_schema_json') or {}
    input_schema = json.loads(input_schema) if isinstance(input_schema,str) else input_schema
    from app.services.material_blocks.templates import normalize_material_config, JUDGEMENT, TOPICS_JUDGEMENT
    config = normalize_material_config(config, input_schema,
        runtime_mode=version_meta.get('runtime_mode') or 'deep_agent',
        execution_protocol=version_meta.get('execution_protocol') or 'tool_runtime_v1')
    from app.services.result_display import display_from_version, display_instruction
    prompt += display_instruction(display_from_version(version_meta))
    agent_prompt = prompt
    report_base_prompt = prompt
    if config.get('template'):
        prompt += '\n' + '\n'.join(JUDGEMENT)
        report_base_prompt += '\n' + '\n'.join(note for note in JUDGEMENT if note != TOPICS_JUDGEMENT)
    plan = config.get('material_plan')
    per_medication = bool(plan and plan.get('medication_kb_lookup'))
    frozen_limits = version_meta.get('_runtime_limits')
    policy = (frozen_limits or {}).get('estimate_policy', LEGACY_ESTIMATE)
    from app.core.config import get_settings
    from app.llm.request_options import tool_chat_payload
    settings = get_settings()
    def payload_builder(messages, tools, options):
        effective = {**llm_kwargs, **options}
        payload = tool_chat_payload(messages, tools, model_name=frozen_limits['model_name'],
            thinking_mode='disabled', settings=settings, temperature=effective.get('temperature'),
            max_tokens=effective.get('max_tokens'), response_format=effective.get('response_format'))
        if frozen_limits['O']:
            payload['max_tokens'] = min(payload['max_tokens'] or frozen_limits['O'], frozen_limits['O'])
        return payload
    budget = RunBudget(plan['limits'] if plan else None, started=started_at,
        estimate_policy=policy, payload_builder=payload_builder if policy == CAL3_ESTIMATE else None,
        **({'clock':clock} if clock else {}))
    if frozen_limits:
        budget.limits.update(max_prompt_tokens=frozen_limits['S'], max_total_prompt_tokens=frozen_limits['C'],
            max_run_seconds=frozen_limits['item_seconds'], stop_supplement_seconds=max(0,frozen_limits['item_seconds']-120))
    # Initialise BEFORE prefetch. The delivery set is never reset after assembly.
    delivery = DeliverySet(context)
    delivery.ledger_mode = plan['ledger_mode'] if plan else None
    if _prepared is not None:
        _, delivery, budget, _, _ = _prepared
    from app.services.tool_runtime.patient_record_tool_catalog import PATIENT_RECORD_TOOL_NAMES
    allowed_tools = SUPPLEMENT_TOOLS if plan else PATIENT_RECORD_TOOL_NAMES | {'search_skill_kb'}
    # The planned path never offers tools, so their schemas take no input budget.
    schemas = [] if plan else [s for s in tool_set.schemas if s['function']['name'] in allowed_tools]
    preparation = Preparation(tool_set.dispatch, budget, delivery, (plan or {}).get('profiles'), set(tool_set.executors), cancelled)
    inputs = version_meta.get('material_inputs') or {}
    planned = bool(plan)
    from app.llm.request_options import patient_record_schema_enabled, response_format_rejected
    model_name = (version_meta.get('_runtime_limits') or {}).get('model_name') or llm_kwargs.get('model')
    schema_enabled = planned and patient_record_schema_enabled(get_settings(), model_name)
    report_format = dict(type='json_schema', json_schema=dict(
        name='patient_record_report', strict=True, schema=gate.report_json_schema())) if schema_enabled else None
    if report_format and per_medication:
        report_format['json_schema']['schema']['properties']['facts']['items']['required'] = ['fact_id']
    topics_format = dict(type='json_schema', json_schema=dict(name='patient_record_topics', strict=True,
        schema=dict(type='object', properties={'kb_queries': dict(type='array', items={'type': 'string'})},
                    required=['kb_queries'], additionalProperties=False))) if schema_enabled else None
    # Reserve only the extra request size, using the existing material keep order.
    schema_tokens = max((budget.estimate_tokens({'response_format': fmt}) - budget.estimate_tokens({}) for fmt in
                        (report_format, topics_format) if fmt), default=0)
    report_prompt = judgement_prompt(report_base_prompt, planned=True, phase='report') if planned else None
    prompt = judgement_prompt(prompt, planned=planned)
    from app.services.material_blocks.scope import requirements, scope_classes
    if not scope_classes(requirements(version_meta)):
        # The new class assessment is only needed for a class-limited check.
        # Other material-block templates retain their report input budget.
        prompt = prompt.replace(gate.classification_prompt(), '')
        if report_prompt is not None:
            report_prompt = report_prompt.replace(gate.classification_prompt(), '')
    if plan:
        from app.services.material_blocks.registry import BLOCKS
        notes = ''.join(dict.fromkeys(BLOCKS[d['block']].model_note for d in plan['blocks'] if BLOCKS[d['block']].model_note))
        prompt += notes
        report_prompt += notes
    if per_medication:
        report_prompt += ('宿主已完成依据检索，不列检索主题。facts可用仅含fact_id的对象；issues.fact_ids引用的'
            '已交付事实可由宿主补入facts，再执行原文核验。只使用材料中带record_refs的fact_id；导航entry_id不是证据。'
            '不得为没有record_refs的药编造m_事实或原文范围。')
        report_prompt += ('格式、编号、占位标点及台账小错由宿主修复并保留具体诊断；不因格式重写整份报告。'
            '病历出处只须在本次交付原文中可定位，错ref或范围由宿主重新定位；不能定位的事实及依赖问题仅单项未完成。'
            '问题以本次交付病历事实为基础；缺指南依据仍保留问题并标依据未核实，需药师确认；只移除无法在交付材料定位的病历内容所依赖的问题。')
    materials = []; supplemental = []; legacy_history = []; last_draft = None; last_verified = None; final = None
    bounded = False; cancelled_run = False; steps = []; model_saw_materials = False; final_only = False
    evidence_failure = None; failing_draft = None
    report_topics_attempts = 0
    kb_candidates = []; kb_omissions = []; actual_kb = []; actual_kb_omissions = []
    repaired_rounds = []
    with material_connection_scope(conn if planned else None, cancelled), budget_scope(budget):
        if progress: progress('preparing', {'block_count':len(plan['blocks']) if plan else 0})
        from app.services.material_blocks import supplements
        from app.services.material_blocks import medication_batches
        large = False
        if _prepared is not None:
            materials, _, _, computed_texts, prepared_kb = _prepared
        else:
            if plan and plan['ledger_mode'] == 'medication_entries' and not cancelled():
                medication_batches.enumerate_medications(preparation)
                # Two original locations per medication can consume the 128
                # response window before one full ledger is prepared. Keep
                # existing small packets (including 40-row regressions) intact.
                large = (len(preparation.delivery.expected) > medication_batches.ENTRY_TARGET and
                    2*len(preparation.delivery.expected)+budget.responses > budget.limits['max_prefetch_responses'])
                if large:
                    # Shared background gets its own preparation window; the
                    # encounter wall deadline never resets.
                    preparation.defer_medication_evidence = True
                    preparation.budget = medication_batches.batch_budget(budget)
            if plan and not cancelled(): materials = prepare_materials(plan, inputs, preparation)
            if not cancelled():
                for packet in supplements.prepare(conn, run_id, preparation.budget):
                    delivery.supplements.prepare(packet)
                    materials.append(supplements.model_packet(packet))
            from app.services.material_blocks.consistency import prepare_checks
            prepare_checks(materials, plan, version_meta)
            for m in materials:
                if m['block_id'] == 'record.medications':
                    for item in m['items']:
                        if item.get('scope_screen') and item['entry_id'] in delivery.expected:
                            delivery.expected[item['entry_id']]['scope_screen'] = deepcopy(item['scope_screen'])
            computed_texts = list(preparation.computed_texts)
            prepared_kb = None
            if per_medication and not large and len(preparation.delivery.expected) > 1:
                fitted = select_materials(materials, report_prompt, user_input, [], budget,
                    reserve_tokens=schema_tokens)
                visible = {i['entry_id']:i for m in fitted if m['block_id']=='record.medications' for i in m['items']}
                large = any(i.get('record_refs') and not visible.get(i['entry_id'], {}).get('record_refs')
                    for m in materials if m['block_id']=='record.medications' for i in m['items'])
        topics_left = (budget.limits['max_kb_queries_total'] - budget.kb_queries) if 'search_skill_kb' in tool_set.executors else 0
        # Unknown future KB payloads do not consume a guessed reservation.
        # Re-fit actual report packets below, keeping required facts ahead of
        # optional material in every round.
        if not per_medication and not large:
            materials = select_materials(materials, prompt, user_input, schemas, budget,
                                         reserve_tokens=schema_tokens)
        if per_medication:
            if conn is not None and _prepared is None:
                from app.services.material_blocks.label_catalog import freeze
                from app.services.material_blocks.transaction import bounded_lock_wait
                with bounded_lock_wait(conn):
                    freeze(conn, run_id, context['user_id'], list(delivery.expected.values()))
            if prepared_kb is not None:
                kb_candidates = prepared_kb
            elif not large and (conn is not None or 'search_skill_kb' in tool_set.executors):
                from app.services.material_blocks.label_sections import LabelReader
                reader = LabelReader(conn,run_id,context['user_id'],registry,checkpoint=budget.remaining) if conn is not None and registry is not None else None
                kb_candidates = medication_lookup.lookup(materials, tool_set, budget, cancelled, label_reader=reader)
            elif not large:
                kb_candidates = [dict(tool='search_skill_kb', entry_ids=[i['entry_id']],
                    payload=dict(ok=False, error_code='lookup_unavailable', results=[]), elapsed_seconds=0)
                    for m in materials if m['block_id']=='record.medications' for i in m['items'] if i.get('classification')=='drug']
            steps.append(dict(step='material_medication_lookup', host_calls=budget.host_kb_queries,
                elapsed_seconds=sum(p['elapsed_seconds'] for p in kb_candidates),
                drugs=[dict(entry_ids=p['entry_ids'], returned_count=len(p['payload']['results']),
                            selection=p.get('selection',{}), error_code=p['payload'].get('error_code'), matched_doc_ids=p.get('matched_doc_ids',[]), reason_codes=p.get('reason_codes',[]),
                            sections=list(dict.fromkeys(h['section_name'] for h in p['payload']['results'] if h.get('section_name')))) for p in kb_candidates]))
        initial_tokens = budget.estimate_tokens(budget.payload(first_messages(prompt,user_input,materials), schemas))
        steps.append(dict(step='material_prefetch', first_input_tokens_estimate=initial_tokens,
            expected_entry_ids=list(delivery.expected), expected_complete=delivery.expected_complete,
            resource_snapshot={k:context[k] for k in ('encounter_id','version_id','parse_run_id')},
            declaration_hash=hashlib.sha256(encoded(plan).encode()).hexdigest(),
            input_hash=hashlib.sha256(encoded(inputs).encode()).hexdigest(),
            blocks=[dict(block_id=m['block_id'], block_version=m['block_version'],
                         material_id=m['delivery']['material_id'], chars=size(m), payload_hash=m['delivery']['payload_hash'],
                         coverage=m['coverage'], item_names=item_names(m)) for m in materials],
            basics_outcomes=preparation.diagnostics, basics_windows=preparation.window_diagnostics))
        if progress: progress('prepared',{'first_input_tokens_estimate':initial_tokens})
        if large:
            return medication_batches.run_batches(
                materials=materials, preparation=preparation, budget=budget, steps=steps,
                report_prompt=report_prompt, report_format=report_format if schema_enabled else None,
                per_medication=per_medication, inputs=inputs, plan=plan,
                agent_args=dict(conn=conn, run_id=run_id, context=context, version_meta=version_meta,
                    prompt=agent_prompt,
                    user_input=user_input, tool_set=tool_set, registry=registry, call_model=call_model,
                    llm_kwargs=llm_kwargs, source_context=source_context, cancelled=cancelled,
                    progress=progress, clock=clock, started_at=budget.started))
        control = None
        has_supplements = bool(supplements.frozen_inputs(conn, run_id))
        phase = 'report'
        if planned:
            phase = 'topics' if topics_left > 0 and not per_medication else 'report'
            control = {'instruction': TOPICS_INSTRUCTION.format(n=topics_left) if phase == 'topics' else REPORT_INSTRUCTION}
        for _ in range(budget.limits['max_outer_model_attempts']):
            if cancelled(): cancelled_run = True; bounded = True; break
            if has_supplements:
                for frozen in supplements.frozen_inputs(conn, run_id):
                    supplements.revalidate(conn, frozen, supplements.host_user(conn, run_id))
            extra = list(legacy_history)
            if supplemental and plan:
                # On the planned path these are the guidelines the model asked for, so
                # label them as finished lookups rather than open supplements.
                key = 'looked_up_guidelines' if planned else 'supplemental_materials'
                extra.append({'role':'user','content':encoded({key:supplemental})})
            # The round's instruction goes last, after the materials it refers to.
            if control: extra.append({'role':'user','content':encoded(control)})
            tools_now = [] if final_only or planned else schemas
            call_kwargs = dict(llm_kwargs)
            if planned:
                call_kwargs.pop('response_format', None)
                if schema_enabled:
                    call_kwargs['response_format'] = topics_format if phase == 'topics' else report_format
            # The report has its own system instruction, not the finished topics
            # phase's instruction. Guideline packets/receipts stay data messages.
            round_prompt = report_prompt if planned and phase == 'report' else prompt
            round_materials = materials
            if per_medication:
                round_materials, supplemental, kb_omissions = select_medication_materials(
                    materials, kb_candidates, round_prompt, user_input, tools_now, budget,
                    control=control, response_format=report_format if schema_enabled else None,
                    reserve_tokens=schema_tokens if schema_enabled else 0)
                extra = [{'role':'user','content':encoded({'looked_up_guidelines':supplemental})}]
                if control: extra.append({'role':'user','content':encoded(control)})
            if model_saw_materials and not per_medication:
                # Each later round is re-assembled under the same per-call cap:
                # declared blocks shrink (last first) to make room for the new
                # supplements. Refs already shown to the model stay citable.
                round_materials = select_materials(materials, round_prompt, user_input, tools_now, budget,
                                                   extra=extra, gap_code='round_input_budget',
                                                   reserve_tokens=schema_tokens if schema_enabled else 0)
            messages = first_messages(round_prompt,user_input,round_materials) + extra
            try:
                if progress: progress('judging',{'round':budget.outer_attempts+1})
                def invoke(options):
                    payload = budget.payload(messages, tools_now, options)
                    admitted = budget.admit(payload, outer=True)
                    before = budget.attempts
                    reserved = None
                    transport_admitted = True
                    try:
                        answer = call_model(messages, tools_now, source_context=source_context, **options)
                    except (BudgetExceeded, ToolLoopBudgetExceeded):
                        transport_admitted = False
                        raise
                    finally:
                        if budget.attempts == before and transport_admitted:
                            reserved = budget.reserve_admitted(admitted, outer=True)
                    if reserved is not None:
                        budget.reconcile(reserved, answer.get('usage'))
                    return answer
                try:
                    response = invoke(call_kwargs)
                except httpx.HTTPStatusError as exc:
                    if not (schema_enabled and response_format_rejected(exc)):
                        raise
                    # Disable for the rest of this run; never retry another 4xx
                    # here, and never save the provider's body (it may echo PHI).
                    schema_enabled = False
                    steps.append(dict(step='material_json_schema_fallback', status_code=exc.response.status_code,
                                      reason='response_format_rejected'))
                    call_kwargs.pop('response_format', None)
                    response = invoke(call_kwargs)
                if planned:
                    steps.append(dict(step='material_json_format', phase=phase,
                                      response_format='json_schema' if call_kwargs.get('response_format') else 'unconstrained'))
                # A response confirms this request was delivered. Admission
                # alone cannot mint citations: the actual HTTP boundary may
                # still refuse a larger final payload or fail before sending.
                if not model_saw_materials:
                    delivery.activate(round_materials); model_saw_materials = True
                else:
                    # Later packets may differ under the input budget. Only
                    # actual transmitted ranges become citable.
                    delivery.activate(round_materials)
                if per_medication:
                    actual_kb = deepcopy(supplemental)
                    actual_kb_omissions = deepcopy(kb_omissions)
                for packet in supplemental:
                    delivery.receive(packet['tool'], packet['payload'])
                steps.append(dict(step='material_model_delivery',
                    medication_entry_ids=sorted({e['entry_id'] for p in delivery.medications for e in p.get('items',[]) if e.get('classification')=='drug'}),
                    record_ranges=[dict(source_ref=ref,start=a,end=b) for ref,ranges in delivery.ranges.items() for a,b in set(ranges) if ref not in delivery.supplement_receipts],
                    supplement_source_ids=list(delivery.supplement_receipts),
                    basis_refs=list(delivery.kb_content),
                    fact_ids=sorted(delivery.facts),
                    fact_bindings=[dict(fact_id=f['fact_id'],record_refs=f['record_refs']) for f in delivery.facts.values()],
                    round_blocks=[dict(block_id=m['block_id'], delivered=m['coverage']['delivered_count']) for m in round_materials]))
                from app.services.material_blocks import drafts
                saved_draft = conn is not None and per_medication and phase == 'report'
                if saved_draft:
                    drafts.persist(run_id,_draft_round_offset+budget.outer_attempts,response.get('content') or '',conn=conn)
                if cancelled():
                    if saved_draft:
                        drafts.persist(run_id,_draft_round_offset+budget.outer_attempts,conn=conn,status='cancelled_before_review')
                    cancelled_run = True; bounded = True; break
                content = strip_code_fence(response.get('content') or '')
                requests = []
                raw = None
                json_repaired = False
                if content:
                    try:
                        raw = report_json.parse(content) if planned else json.loads(content, object_pairs_hook=report_json.unique_pairs)
                        if isinstance(raw,dict) and set(raw)=={'draft_report','supplement_requests'}:
                            requests = raw['supplement_requests']; raw = raw['draft_report']
                    except json.JSONDecodeError as exc:
                        if planned:
                            steps.append(dict(step='material_json_parse_error', **report_json.diagnostics(content, exc)))
                        raw = report_json.repair(content) if planned else None
                        json_repaired = raw is not None
                        if json_repaired:
                            repaired_rounds.append(budget.outer_attempts)
                            steps.append(dict(step='material_json_repair', json_repaired=True))
                        else:
                            raw = content
                    except (ValueError,TypeError):
                        raw = content
                if planned and phase == 'topics':
                    phase = 'report'
                    if isinstance(raw, dict) and set(raw) == {'kb_queries'}:
                        queries = [q.strip()[:300] for q in raw['kb_queries'] if isinstance(q, str) and q.strip()] \
                            if isinstance(raw['kb_queries'], list) else []
                        supplemental = []
                        for query in list(dict.fromkeys(queries))[:topics_left]:
                            budget.kb(); budget.remaining()
                            budget.outer = False
                            try:
                                payload = tool_set.dispatch('search_skill_kb', {'query': query, 'top_k': 3}).payload
                            finally:
                                budget.outer = True
                            if budget.reason: raise BudgetExceeded(budget.reason)
                            if payload.get('ok') is False:
                                if not operational_failure(payload):
                                    raise ValueError('MATERIAL_SUPPLEMENT_REJECTED:search_skill_kb:%s' % str(
                                        payload.get('error_code') or payload.get('error') or 'invalid')[:200])
                                payload = {k: payload[k] for k in ('ok', 'error', 'error_code') if k in payload}
                            else:
                                # Only what the report can cite; retrieval scores, ids and
                                # traces cost ~4k chars per query and evicted materials.
                                payload = dict(ok=True, query=query, results=[{k: hit[k] for k in KB_FIELDS if k in hit}
                                                                              for hit in payload.get('results', []) if isinstance(hit, dict)])
                            supplemental.append(dict(tool='search_skill_kb', payload=payload))
                        steps.append(dict(step='material_kb_plan', queries=[q[:60] for q in queries[:topics_left]],
                            failed=[p['payload'].get('error_code') for p in supplemental if p['payload'].get('ok') is False]))
                        control = {'instruction': REPORT_INSTRUCTION}
                        continue
                    # A full report straight away (or anything else) is judged as a draft.
                elif planned and isinstance(raw, dict) and set(raw) == {'kb_queries'}:
                    # One correction chance; a second topics answer cannot spend
                    # the remaining report budget repeating the same request.
                    bounded = True
                    report_topics_attempts += 1
                    if saved_draft:
                        drafts.persist(run_id,_draft_round_offset+budget.outer_attempts,conn=conn,status='failed',audit=dict(rejections=[dict(path='report',reason='topics_after_lookup')]))
                    steps.append(dict(step='material_draft_check', round=budget.outer_attempts, final_only=False,
                        status='failed', content_chars=len(content), rejections=[dict(path='report', reason='topics_after_lookup')]))
                    if report_topics_attempts >= 2:
                        budget.reason = 'topics_after_lookup'
                        break
                    control = {'instruction': TOPICS_DONE}
                    continue
                if planned:
                    requests = []   # no tools and no supplement rounds on the planned path
                if saved_draft and raw is None:
                    drafts.persist(run_id,_draft_round_offset+budget.outer_attempts,conn=conn,status='failed',audit=dict(rejections=[dict(path='report',reason='empty_model_report')]))
                if raw is not None:
                    if per_medication:
                        raw = medication_lookup.guard_label_dimensions(raw, kb_candidates, actual_kb)
                        raw = medication_lookup.bind_delivered_facts(raw, delivery)
                        last_draft = raw
                    checked = validate_report(conn,run_id,raw,registry,
                        medication_deliveries=delivery.medications, model_delivery=delivery if plan or has_supplements else None,
                        local_review=per_medication)
                    if json_repaired:
                        checked['audit']['json_repaired'] = True
                    if saved_draft:
                        drafts.persist(run_id,_draft_round_offset+budget.outer_attempts,conn=conn,status=checked['status'],audit=checked['audit'])
                    # Reasons only, never the model text: why each draft passed or not.
                    steps.append(dict(step='material_draft_check', round=budget.outer_attempts, final_only=final_only,
                        status=checked['status'], content_chars=len(content), json_repaired=json_repaired,
                        rejections=[dict(path=r['path'], reason=str(r['reason'])[:120],
                            **({'source_ref': r['source_ref']} if 'source_ref' in r else {})) for r in checked['audit']['rejections']],
                        ledger_diagnostics=checked['audit'].get('ledger_shape_diagnostics', []),
                        repairs=checked['audit'].get('repairs', []),
                        local_rejections=checked['audit'].get('local_rejections', []),
                        removed_issue_count=checked['audit'].get('removed_issue_count', 0),
                        removed_fact_count=checked['audit'].get('removed_fact_count', 0),
                        **medication_lookup.binding_summary(raw, delivery)))
                    if checked['status']=='success' and checked['audit'].get('ledger_shape_diagnostics') and not per_medication:
                        # Semantically invalid enum rows already degrade safely
                        # in the gate; give the model a precise correction chance.
                        last_draft = deepcopy(raw); last_verified = checked['output_object']
                        evidence_failure = None; failing_draft = None
                        control = {'instruction':FORMAT_REPAIR, 'errors':checked['audit']['ledger_shape_diagnostics']}
                        bounded = True
                        continue
                    if checked['status']=='success':
                        last_draft = deepcopy(raw)
                        last_verified = checked['output_object']
                        evidence_failure = None
                        failing_draft = None
                        if per_medication:
                            final = annotate_report(checked,delivery,materials,budget,
                                bounded=bool(checked['audit'].get('removed_issue_count') or checked['audit'].get('removed_fact_count')))
                            break
                    else:
                        # Shape repair may preserve an earlier valid draft.
                        # Always give the model its repair chances before host salvage.
                        if any(r['path'] != 'report' or r['reason'] not in ('report_shape_invalid','duplicate_json_key','report_arrays_required',
                            'fact_shape_invalid','issue_shape_invalid','gap_shape_invalid','ledger_shape_invalid')
                            and not r['reason'].startswith(('Expecting','Extra data','Unterminated','Invalid control','Invalid ')) for r in checked['audit']['rejections']):
                            evidence_failure = checked; bounded = True
                            # Keep the latest evidence-repair draft paired with its
                            # failure; topics and shape-only failures cannot replace it.
                            if planned: failing_draft = deepcopy(raw)
                            control = {'instruction':('现在是报告步骤，指南已经查好，不能再查，不要输出kb_queries。' if planned else '') + EVIDENCE_REPAIR, 'errors':[
                                f"{r['path']}：{EVIDENCE_HINTS.get(r['reason'], r['reason'])}" for r in checked['audit']['rejections']],
                                'delivered_fact_ids':sorted(delivery.facts),
                                'ledger_errors':checked['audit'].get('ledger_shape_diagnostics', [])}
                            continue
                        control = {'instruction':FORMAT_REPAIR if planned else '格式无效，请交严格宿主报告JSON。',
                            'errors':checked['audit'].get('ledger_shape_diagnostics') or checked['audit']['rejections']}
                        bounded = True
                        if last_draft is not None: break
                        continue
                calls = response.get('tool_calls') or []
                if not isinstance(requests,list): raise ValueError('MATERIAL_SUPPLEMENT_INVALID')
                for call in calls:
                    function = call.get('function', {})
                    args = function.get('arguments') or '{}'
                    requests.append(dict(tool=function.get('name'),args=json.loads(args) if isinstance(args,str) else args))
                if not requests:
                    if last_draft is None: bounded = True; budget.reason = 'no_valid_judgement'
                    break
                if final_only:
                    # The tool-free final request gets no further supplements.
                    break
                if not isinstance(requests,list) or any(not isinstance(r,dict) or set(r)!={'tool','args'}
                        or r['tool'] not in allowed_tools or not isinstance(r['args'],dict) for r in requests):
                    raise ValueError('MATERIAL_SUPPLEMENT_NOT_AUTHORIZED')
                if any(r['tool'] not in tool_set.executors for r in requests):
                    raise ValueError('MATERIAL_SUPPLEMENT_NOT_AUTHORIZED')
                try:
                    budget.supplement([r['tool'] for r in requests])
                except BudgetExceeded:
                    if budget.reason not in FINAL_REPORT_REASONS: raise
                    # Supplements are used up but the run still has room: stop all
                    # tools and ask once for the final report from what was delivered.
                    final_only = True; bounded = True
                    control = {'last_verified_draft':last_verified, 'instruction':FINAL_INSTRUCTION}
                    continue
                supplemental = []
                if not plan and calls:
                    legacy_history.append({'role':'assistant','content':content,'tool_calls':calls})
                for index,request in enumerate(requests):
                    budget.remaining()
                    budget.outer = False
                    try:
                        payload = tool_set.dispatch(request['tool'],request['args']).payload
                    finally:
                        budget.outer = True
                    if budget.reason: raise BudgetExceeded(budget.reason)
                    if payload.get('ok') is False:
                        if not operational_failure(payload):
                            raise ValueError('MATERIAL_SUPPLEMENT_REJECTED:%s:%s' % (request['tool'],
                                str(payload.get('error_code') or payload.get('error') or 'invalid')[:200]))
                        # A timed-out or exhausted search is told to the model, not fatal.
                        payload = {k: payload[k] for k in ('ok', 'error', 'error_code') if k in payload}
                    supplemental.append(dict(tool=request['tool'],payload=payload))
                    if not plan:
                        legacy_history.append({'role':'tool','tool_call_id':calls[index]['id'],'content':encoded(payload)})
                    steps.append(dict(step='material_supplement',tool=request['tool'],chars=size(payload),
                                      **({'failed':payload['error_code']} if payload.get('ok') is False else {})))
                # Rebuild stable material + verified draft + current supplements,
                # without any assistant/tool protocol pairs or old navigation.
                control = {'last_verified_draft':last_verified, 'instruction':'用新材料完成检查，或列出未检查项。'}
            except ToolCallProtocolError:
                bounded = True
                budget.reason = 'model_format_failed'
                if last_draft is not None: break
                control = {'instruction':FORMAT_REPAIR if planned else '模型响应格式无效，请交严格宿主报告JSON。'}
                continue
            except BudgetExceeded:
                bounded = True; break
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code < 500: raise
                bounded = True; budget.reason = 'model_transport_failed'; break
            except (httpx.TimeoutException,httpx.ConnectError,httpx.RemoteProtocolError,httpx.ReadError):
                bounded = True; budget.reason = 'model_transport_failed'; break
        else:
            bounded = True; budget.reason = 'outer_attempt_cap'
        if final is None and evidence_failure is not None:
            salvaged = salvage_report(conn,run_id,failing_draft,evidence_failure,registry,delivery,steps) if planned else None
            final = annotate_report(salvaged,delivery,materials,budget,bounded=True) if salvaged else evidence_failure
        if final is None:
            final = validate_report(conn,run_id,last_draft if last_draft is not None else no_judgement(context,delivery),
                registry, medication_deliveries=delivery.medications, model_delivery=delivery if plan or has_supplements else None,
                local_review=per_medication)
            if plan or has_supplements or bounded or last_draft is None:
                final = annotate_report(final,delivery,materials,budget,bounded=bounded or bool(budget.reason))
    if cancelled_run: final['status'] = 'cancelled'
    if per_medication:
        for step in steps:
            if step['step'] != 'material_medication_lookup':
                continue
            for drug in step['drugs']:
                packets = [p for p in actual_kb if p['entry_ids'] == drug['entry_ids']]
                drug['delivered_count'] = sum(len(p['payload']['results']) for p in packets)
                drug['delivered_sections'] = [dict(doc_id=h['doc_id'],page_no=h.get('page_no'),section_name=h['section_name'],complete=h.get('section_complete',False))
                    for p in packets for h in p['payload']['results'] if h.get('section_name')]
                drug['undelivered_reason_codes'] = list(dict.fromkeys([m['reason'] for m in actual_kb_omissions if m['entry_ids']==drug['entry_ids']] +
                    ([] if packets else ['model_not_delivered'])))
        supplemental = actual_kb
        kb_omissions = actual_kb_omissions
        steps.append(dict(step='material_medication_kb_delivery', omitted=kb_omissions,
            delivered=[dict(entry_ids=p['entry_ids'], count=len(p['payload']['results']),
                sections=[dict(doc_id=h['doc_id'],page_no=h.get('page_no'),section_name=h['section_name'],complete=h.get('section_complete',False)) for h in p['payload']['results'] if h.get('section_name')]) for p in supplemental]))
        from app.services.material_blocks.label_coverage import summarize
        try:
            label_summary = summarize(delivery.expected, kb_candidates, actual_kb,
                                      actual_kb_omissions, delivery.expected_complete)
        except Exception:
            label_summary = dict(status='unavailable', warning='label_coverage_check_unavailable', advisory_only=True)
        steps.append(dict(step='material_label_coverage', **label_summary))
        if final['status'] == 'success':
            report = final['output_object']
            report['label_coverage_summary'] = label_summary
            for row in report['ledger']:
                if row['verdict'] == 'not_checked' and 'dimensions' not in row:
                    row['dimensions'] = {key:dict(verdict='not_checked', reason='模型未判断') for key in gate.MEDICATION_CHECKS}
            report['medication_kb_delivery'] = dict(omitted=kb_omissions,
                delivered=[dict(entry_ids=p['entry_ids'], count=len(p['payload']['results']),
                sections=[dict(doc_id=h['doc_id'],page_no=h.get('page_no'),section_name=h['section_name'],complete=h.get('section_complete',False)) for h in p['payload']['results'] if h.get('section_name')]) for p in supplemental])
            for packet in kb_candidates:
                for code in packet.get('reason_codes', []):
                    from app.services.material_blocks.label_catalog import REASONS
                    report['gaps'].append(dict(code='basis_not_found', fact_ids=[], entry_ids=packet['entry_ids'],
                        detail='精确产品说明书缺口：' + REASONS.get(code, code), reason=code))
            for missing in kb_omissions:
                names = '、'.join(r['name'] for r in report['ledger'] if r['entry_id'] in missing['entry_ids'])
                report['gaps'].append(dict(code='basis_not_found', fact_ids=[], entry_ids=missing['entry_ids'],
                    detail='按药依据未完整交付：' + names + '；' + missing['reason'], reason=missing['reason'],
                    delivered_count=missing['delivered_count'], pending_count=missing['pending_count']))
            final['output'] = gate.render_report(report)
    if repaired_rounds:
        final['audit'].update(json_repaired=True, json_repaired_rounds=repaired_rounds)
    steps.append(dict(step='material_run_budget', **budget.snapshot()))
    if has_supplements:
        final[supplements.PRIVATE_KEY] = supplements.private_area(delivery, conn, run_id)
    return final, steps
