"""Read-only check-result interpretation. Never write this projection into a sealed report.

Execution success, delivered judgements and evidence quality are independent.
Only persisted denominators can prove coverage; stopping is never that proof.
"""
from __future__ import annotations
import json
import re

from app.services.runtime_limits import stop_label, pending_reason

ACTIVE = {'pending', 'queued', 'running', 'retrying', 'enqueueing', 'cancel_requested', 'cancelling'}
FAILED = {'failed', 'error', 'cancelled', 'stopped', 'blocked'}
TECHNICAL = {'not_submitted', 'invalid_submission', 'call_failed'}
SECTION_REASONS = dict(boundary_pending='边界待补', unread_source='原文尚未完整交付',
    structure_gap='结构缺口', no_entries_declaration_missing='空段缺少无条目说明或检查范围',
    invalid_json='结果格式不完整', column_mismatch='本段栏目不一致',
    table_alignment_unknown='表格位置关系待核', table_matrix_untrusted='表格矩阵需人工核对',
    unmapped_original_units='部分原文尚未覆盖')


def _pending(label, reason, *, manual=False):
    why = str(reason or '')
    action = ('人工核对' if manual or any(s in why for s in ('权限', '不可查看', '缺少分组号', '范围未判定'))
        else '重试' if any(s in why for s in ('服务', '失败', '超时', '报错'))
        else '补资料' if any(s in why for s in ('资料', '未交付', '原文', '结构缺口', '边界')) else '重试')
    return dict(label=str(label or '检查项'), reason=str(reason or '尚未交付结论'),
        next_step=action)


def _title(problem):
    # A short handle: the full issue (and its fact markers) is listed in the report itself.
    text = re.sub(r'[（(]?\{fact:[^}]*\}[）)]?', '', str(problem or '')).strip()
    head = re.split(r'[：:，,。；;]', text, maxsplit=1)[0] or text
    return (head[:30] + '…') if len(head) > 30 else (head or '问题提示')


def _object(raw):
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw or '{}')
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def saved_trace(row):
    """Read both existing trace layouts; a legacy trace is still saved evidence."""
    trace = _object(row.get('trace')) or _object(row.get('trace_json'))
    agent = _object(row.get('agent_trace_json'))
    if agent and not trace.get('agent_trace') and not trace.get('steps'):
        trace = {**trace, 'agent_trace': agent}
    options = _object(row.get('options')) or _object(row.get('options_json'))
    if row.get('cancel_requested_at') and options.get('_cancel_source'):
        trace = {**trace, '_cancel_source': options['_cancel_source']}
    if row.get('status') in ('failed', 'cancelled') and row.get('cancel_requested_at'):
        trace = {**trace, '_cancelled': True}
    return trace


def for_saved_run(row):
    """Recognize a check even when its old report is missing, from saved host metadata."""
    report = _object(row.get('output_object')) or _object(row.get('output_object_json'))
    snapshot = _object(row.get('skill_version_snapshot')) or _object(row.get('skill_version_snapshot_json'))
    schema = _object(snapshot.get('output_schema_json')) or _object(snapshot.get('output_schema'))
    contract = schema.get('result_contract') or {}
    options = _object(row.get('options')) or _object(row.get('options_json'))
    c = None
    from app.services.workflow_result_completion import workflow_parts, compose
    parts = workflow_parts(row)
    if parts:
        c = compose(parts, status=row.get('status'))
    if (is_check_result(report) or options.get('_table_object_binding') or snapshot.get('_unavailable_references')
            or contract.get('kind') in ('patient_record_report', 'check_items_report', 'check_runner_report')):
        c = derive(report, status=row.get('status'), trace=saved_trace(row), version=snapshot)
    from app.services.runtime_limit_visibility import build_visibility
    visibility = build_visibility(report=report, status=row.get('status'), trace=saved_trace(row),
        frozen=snapshot.get('_runtime_limits'), completion=c, run_id=row.get('run_id'), version=snapshot,
        frozen_ref=dict(run_id=row.get('run_id'), path='skill_version_snapshot_json._runtime_limits')
            if snapshot.get('_runtime_limits') else None)
    if visibility.get('runtime_limits_error'):
        row['runtime_limits_error'] = visibility['runtime_limits_error']
        return {**c, 'runtime_limits_error': visibility['runtime_limits_error']} if c else None
    if visibility['hits'] or visibility.get('message') or completion_blockers(report, version=snapshot):
        return {**visibility['result_completion'], 'runtime_limits': visibility}
    return c


def _stops(report, trace):
    trace = trace or {}
    agent = trace.get('agent_trace') or trace
    steps = agent.get('steps') or []
    reasons = [(report.get('completion') or {}).get('stop_reason'),
        (report.get('material_coverage') or {}).get('stop_reason')]
    reasons += [agent.get('stop_reason')]
    reasons += [s.get('stop_reason') or s.get('reason') for s in steps
        if s.get('step') in ('findings_complete_submit', 'tool_loop_stop') or s.get('tool') == 'tool_loop_finalize']
    if trace.get('_cancelled') or trace.get('cancelled'):
        reasons.append('cancelled')
    cancellation = {'user': 'user_cancelled', 'time_budget': 'system_time_budget'}.get(trace.get('_cancel_source'), 'cancelled')
    reasons = [cancellation if r == 'cancelled' else r for r in reasons]
    return list(dict.fromkeys(r for r in reasons if r))


BUDGET_STOPS = {'cumulative_input_cap', 'input_cap', 'time_cap', 'max_steps', 'max_rounds', 'model_attempt_cap'}


def budget_stop_after_full_table_ledger(report, stops):
    """A table object is delivered whole and every item passes its own evidence floor,
    so a repeat stop with every pair saved only cut the closing rounds, even
    when evidence gaps leave conclusions manual. Keep existing budget semantics.
    Records read material incrementally; a stop there keeps meaning "not finished"."""
    c = report.get('completion') or {}
    items = report.get('items') or []
    codes = [s for s in stops if s != 'findings_complete']
    return bool(report.get('schema_version') == 'check_items/v1' and report.get('table_ref')
        and codes and (set(codes) == {'tool_call_repeated'}
            or set(codes) <= BUDGET_STOPS and c.get('status') == 'complete')
        and c.get('host_missing_pairs') == 0
        and type(c.get('expected_pairs')) is int and c['expected_pairs'] == len(items)
        and len({(i.get('object_id'), i.get('check_id')) for i in items}) == len(items)
        and not any(i.get('origin') == 'host_missing' or i.get('conclusion_code') == 'not_checked'
                    or i.get('completion_state') == 'not_checked' for i in items))


def is_check_result(report):
    return isinstance(report, dict) and (report.get('schema_version') in ('check_items/v1', 'check_runner/v1')
        or bool(report.get('encounter_ref') and 'facts' in report and 'issues' in report)
        or 'sections' in report and 'rows' in report)


def required_material_coverage(report):
    """Read the host's required subset without changing enumerated-object facts.

    Old reports have no subset receipt: their existing counts remain the only
    delivery evidence, including historical question-scoped zero-delivery runs.
    """
    coverage = report.get('material_coverage') or {}
    fields = ('expected_count', 'delivered_count', 'pending_count')
    values = [coverage.get('required_' + field) for field in fields]
    if (all(type(value) is int and value >= 0 for value in values)
            and values[0] == values[1] + values[2]
            and type(coverage.get('required_expected_complete')) is bool):
        return {**coverage, **dict(zip(fields, values)),
            'expected_complete': coverage['required_expected_complete'],
            'delivery_scope': 'required',
            'objects': [obj for obj in coverage.get('objects') or [] if obj.get('required_delivery') is True]}
    return coverage


def ledger_scope_closed(report):
    """Saved positive proof for the historical all-outside-scope exception."""
    ledger = report.get('ledger') or []
    coverage = required_material_coverage(report)
    identities = {row.get('entry_id') for row in ledger}
    return bool(ledger and None not in identities and len(identities) == len(ledger)
        and all(row.get('verdict') == 'not_applicable' for row in ledger)
        and report.get('ledger_status') == 'complete' and not report.get('issues')
        and not report.get('ledger_missing_entries') and coverage.get('expected_complete') is True
        and coverage.get('pending_count') == 0
        and coverage.get('expected_count') == coverage.get('delivered_count') == len(ledger))


def question_report(report, version=None):
    """An explicit unledgered record plan, never a table/checker/rule result."""
    if not report.get('encounter_ref') or report.get('schema_version') or report.get('decision'):
        return False
    version = version or {}
    config = _object(version.get('skill_config')) or _object(version.get('skill_config_json'))
    # Run snapshots freeze the plan under _material_plan_snapshot; versions keep it in config.
    plan = config.get('material_plan') or (_object(version.get('_material_plan_snapshot')) or {}).get('plan') or {}
    if plan:
        # Historical reports can contain navigation-generated ledger rows. The
        # frozen declaration decides whether those were ever a skill checklist.
        medication_ledger = any(b.get('block') == 'record.medications' for b in plan.get('blocks') or [])
        # Match validate_plan: ledger_mode may be omitted and inferred from blocks.
        mode = plan.get('ledger_mode', 'medication_entries' if medication_ledger else 'not_applicable')
        return mode == 'not_applicable' and not medication_ledger
    mode = (report.get('material_coverage') or {}).get('ledger_mode')
    return mode == 'not_applicable' or mode is None and report.get('ledger_status') == 'not_applicable' and not report.get('ledger')


def question_scoped_delivery(report, version=None):
    if report.get('schema_version') or report.get('decision'):
        return False
    return (report.get('material_coverage') or {}).get('question_scoped') is True or question_report(report, version)


def material_delivery_missing(report):
    coverage = required_material_coverage(report)
    expected, delivered = coverage.get('expected_count'), coverage.get('delivered_count')
    return type(expected) is int and type(delivered) is int and expected > 0 and delivered < expected


def completion_blockers(report, *, version=None):
    """Negative evidence can downgrade completion; it never proves coverage.

    Counts alone do not make unread default material a question obligation.
    Explicit model gaps and non-scoped delivery gaps remain blockers.
    """
    result = []
    from app.services.patient_record_report_presentation import gap_detail
    for gap in report.get('gaps') or []:
        if gap.get('code') == 'coverage_incomplete' and gap.get('detail_origin') == 'model':
            result.append(_pending('模型自述的未完成范围', gap_detail(gap) or '模型说明部分要求尚未完成'))
    coverage = required_material_coverage(report)
    expected, delivered = coverage.get('expected_count'), coverage.get('delivered_count')
    scoped = question_scoped_delivery(report, version)
    if material_delivery_missing(report) and (result or not scoped):
        scope = '本次必需' if coverage.get('delivery_scope') == 'required' else '已列出'
        why = f'{scope} {expected} 条材料，实际交付 {delivered} 条，尚有 {expected-delivered} 条未交付'
        if scoped:
            why += '；本次按问题读取，模型另自报未查全，需核对其明确缺口'
        result.append(_pending('材料交付范围', why))
    return result


def derive(report=None, *, status=None, trace=None, reason=None, version=None):
    """Return a display contract, not a new persisted lifecycle state.

    Missing information stays unknown. Caller must perform ACL, identity, seal
    and evidence validation before handing any result to the user.
    """
    report = report or {}
    question = question_report(report, version)
    pending, manual = [], []
    unfinished_reasons = []
    known = False
    expected = None
    issue_count = done = 0
    interrupted = status in FAILED
    if question and ((report.get('material_coverage') or {}).get('interrupted') or report.get('report_degradation')):
        interrupted = True
    # Explicit finish and an unchanged-findings closeout both end normally;
    # neither proves coverage, which only a saved denominator can.
    stops = _stops(report, trace)
    if status == 'cancelled' and not stops:
        stops = [_stops({}, {**(trace or {}), '_cancelled': True})[0]]
    schema = report.get('schema_version')
    after_all_submitted = budget_stop_after_full_table_ledger(report, stops)
    for code in stops:
        if code != 'findings_complete' and not after_all_submitted:
            interrupted = True
            pending.append(_pending('本次检查', stop_label(code)))
    if schema == 'check_items/v1':
        items = report.get('items') or []
        c = report.get('completion') or {}
        expected = c.get('expected_pairs')
        keys = {(i.get('object_id'), i.get('check_id')) for i in items}
        known = type(expected) is int and expected == len(items) == len(keys)
        for i in items:
            label = (i.get('object_name') or '') + ' · ' + (i.get('check_label') or '检查项')
            state = i.get('completion_state')
            if i.get('conclusion_code') == 'not_checked' or state == 'not_checked' or i.get('origin') == 'host_missing':
                why = pending_reason(i)
                pending.append(_pending(label, why))
                unfinished_reasons.append(why)
            elif state == 'manual_required' or i.get('conclusion_code') == 'manual_required' or i.get('gap_reasons'):
                manual.append(_pending(label, pending_reason(i), manual=True))
            else:
                done += 1
                issue_count += i.get('conclusion_code') == 'issue'
        if not known:
            pending.append(_pending('检查清单', '已保存的检查项与应查项数不一致，覆盖未确认'))
    elif schema == 'check_runner/v1':
        cells = report.get('cells') or []
        c = report.get('completion') or {}
        known = bool('cells' in report and 'units' in report and 'checks' in report and c
            and c.get('total') == len(cells))
        expected = len(cells) if known else None
        checks = {i['check_id']: i.get('label') for i in report.get('checks') or []}
        for cell in cells:
            label = (cell.get('target_label') or '条目') + ' · ' + (checks.get(cell.get('check_id')) or '检查项')
            if cell.get('code') == 'not_checked' or cell.get('gap') in TECHNICAL:
                pending.append(_pending(label, cell.get('explanation') or cell.get('gap_label')))
            elif cell.get('code') == 'manual_required':
                manual.append(_pending(label, cell.get('need') or cell.get('explanation') or cell.get('gap_label'), manual=True))
            else:
                done += 1
                issue_count += cell.get('code') == 'issue'
        for unit in report.get('units') or []:
            if unit.get('status') != 'decided':
                pending.append(_pending('原表行 ' + str((unit.get('source') or {}).get('row', '?')), unit.get('reason') or '范围尚未判定'))
        coverage = report.get('coverage') or {}
        if coverage.get('unassigned'):
            pending.append(_pending('原表行', '存在未归属的原表行，检查范围未判定'))
        if c.get('technical_incomplete') and not pending:
            pending.append(_pending('核查清单', '部分检查未执行或未提交'))
        for pair in report.get('pairs') or []:
            if pair.get('status') == 'db_unavailable':
                pending.append(_pending(checks.get(pair.get('check_id')) or '配对检查', '核对资料服务暂不可用，本项未能执行'))
    elif 'sections' in report and 'rows' in report:
        sections = report.get('sections') or []
        known, expected = bool(sections), len(sections)
        for s in sections:
            label = '第' + str(s.get('section_index', '?')) + '段'
            codes = [s.get('reason'), *(s.get('gaps') or [])]
            why = '；'.join(SECTION_REASONS.get(c, '本段覆盖待核对') for c in codes if c)
            if s.get('status') not in ('complete', 'no_entries_declared') or s.get('gaps') or s.get('gap_units'):
                pending.append(_pending(label, why or '本段尚未交付完整结果'))
            elif s.get('needs_manual'):
                manual.append(_pending(label, why or '本段依据需核对', manual=True))
            else:
                done += 1
        for n, row in enumerate(report.get('rows') or [], 1):
            if row.get('status') == '需人工' or row.get('review_reasons'):
                manual.append(_pending(f'结果第{n}行', '；'.join(row.get('review_reasons') or []) or '依据不足', manual=True))
    elif report.get('encounter_ref'):
        ledger = [] if question else report.get('ledger') or []
        coverage = required_material_coverage(report)
        # Material counts are not a skill checklist. Only a real per-item ledger
        # with host-confirmed enumeration can establish the denominator.
        known = bool(ledger and report.get('ledger_status') != 'not_applicable'
            and len({r.get('entry_id') for r in ledger}) == len(ledger)
            and all(r.get('entry_id') for r in ledger)
            and coverage.get('expected_complete') is True and not coverage.get('question_scoped'))
        expected = len(ledger) if known else None
        for r in ledger:
            label, verdict = r.get('name') or r.get('entry_id'), r.get('verdict') or ''
            missing_dimensions = [d for d in (r.get('dimensions') or {}).values() if d.get('verdict') == 'not_checked']
            if verdict in ('not_checked', 'partial_checked') or missing_dimensions:
                pending.append(_pending(label, r.get('reason')))
            elif verdict in ('class_confirmation_required', 'manual_required'):
                manual.append(_pending(label, r.get('reason'), manual=True))
            else:
                done += 1
        for r in ([] if question else report.get('ledger_missing_entries') or []):
            pending.append(_pending(r.get('name') or r.get('entry_id'), '未提交检查结论'))
        if coverage.get('pending_count') and not question and not coverage.get('question_scoped'):
            undelivered = [o for o in coverage.get('objects') or [] if o.get('delivery_status') != 'delivered']
            pending.extend(_pending(o.get('entry_id') or o.get('object_id'), '所需原文未交付') for o in undelivered)
            if not undelivered:
                pending.append(_pending('所需材料', f"尚有 {coverage['pending_count']} 条原文未交付"))
        for i in report.get('issues') or []:
            if i.get('record_evidence_status') == 'blocked':
                continue
            if i.get('evidence_floor_verdict') == '需人工' or i.get('record_evidence_status') != 'verified' or i.get('basis_status') not in ('verified', 'source_verified'):
                manual.append(_pending(_title(i.get('problem')), '；'.join(i.get('evidence_floor_reasons') or []) or '问题的部分出处尚未核实', manual=True))
            else:
                issue_count += 1
        # Causes that mean "every item concluded, some on short evidence".
        manual_only = {'degraded_to_manual', 'class_confirmation'}
        from app.services.patient_record_report_presentation import gap_detail
        for g in report.get('gaps') or []:
            detail = gap_detail(g)
            if g.get('code') == 'coverage_incomplete' and g.get('detail_origin') == 'model':
                continue  # One shared conservative rule below, including scoped questions.
            # New model explanations are display text, never host coverage annotations.
            host_detail = '' if g.get('detail_origin') == 'model' else detail
            if question and g.get('code') == 'coverage_incomplete' and not interrupted:
                causes = set(g.get('reasons') or [])
                if causes and causes <= {'material_incomplete','material_gap','items_not_checked'}:
                    continue  # historical navigation obligations, never a skill checklist
                manual.append(_pending('依据缺口', detail or '部分依据需人工核对', manual=True))
                continue
            if g.get('code') == 'coverage_incomplete' and g.get('reasons') is not None and set(g['reasons']) <= manual_only:
                continue  # the degraded items are listed one by one below
            if g.get('code') == 'coverage_incomplete' and (g.get('removed_issue') or '已移除，需人工复核' in host_detail
                    or '保留已核实事实支持的问题，需人工核对' in host_detail):
                # A conclusion that failed its citation check: checked, evidence short.
                manual.append(_pending('依据缺口', detail, manual=True))
            elif g.get('code') == 'coverage_incomplete':
                # This exact old host annotation counted therapeutic judgements,
                # even when every item had been checked and excluded. Do not
                # suppress any other saved gap, interruption or stop reason.
                if host_detail == '未形成治疗用药检查结论' and ledger_scope_closed(report):
                    continue
                pending.append(_pending('检查范围', detail or '存在未执行、未交付或中断的检查'))
            elif g.get('code') in ('record_evidence_missing', 'basis_not_found', 'recognition_uncertain'):
                manual.append(_pending('依据缺口', detail or {
                    'record_evidence_missing':'病历缺少所需记载', 'basis_not_found':'未找到可核对依据',
                    'recognition_uncertain':'原文识别存疑'}[g['code']], manual=True))
    for resource in (version or {}).get('_unavailable_references') or []:
        manual.append(_pending('资料“' + resource['display_name'] + '”',
            resource['reason'] + '；涉及它且缺少其他已核对依据的判断待人工核对', manual=True))
    pending.extend(completion_blockers(report, version=version))
    if reason:
        pending.append(_pending('本次检查', reason))
    if interrupted and not pending:
        pending.append(_pending('本次检查', '运行中断，未形成完整检查结论'))
    if status in ACTIVE:
        state, label = 'processing', '运行中'
    elif pending or interrupted:
        state, label = 'incomplete', '未完成'
    elif question_scoped_delivery(report, version) and material_delivery_missing(report):
        state, label = 'coverage_unknown', '结果已生成，覆盖范围待核对'
    elif not known and not question:
        state, label = 'coverage_unknown', '结果已生成，覆盖范围待核对'
    else:
        state = 'complete'
        label = f'已完成，需人工 {len(manual)} 项' if manual else '已完成'
    # Not an unchecked item: a statement about what the platform can prove.
    scope_note = ('此技能无逐项清单，覆盖范围由技能自述' if question else None if known else
        '没有可核验的逐项检查结果，覆盖范围待核对')
    if question_scoped_delivery(report, version) and material_delivery_missing(report):
        scope_note = ('本次按问题读取；其余预先整理的条目未全读，尚未确认是否属于本次要求。'
            '完成判断另以明确缺口、执行中断及实际提交为准。')
    from collections import Counter
    return dict(state=state, label=label, coverage_known=known, expected=expected, scope_note=scope_note,
        **(dict(unfinished_reasons=[dict(reason=why, count=count) for why, count in Counter(unfinished_reasons).items()]) if unfinished_reasons else {}),
        checked=done, manual_count=len(manual), issue_count=issue_count,
        pending=pending, manual=manual, stop_reasons=[stop_label(c) + ('（各项结论已全部提交）' if after_all_submitted else '')
            for c in stops if c != 'findings_complete'],
        can_claim_clear=state == 'complete' and known and not manual and issue_count == 0)


def batch_counts(completions):
    counts = dict(total=len(completions), completed=0, manual=0, incomplete=0, processing=0, coverage_unknown=0)
    for c in completions:
        if c['state'] == 'complete':
            counts['completed'] += 1
            counts['manual'] += bool(c['manual_count'])
        elif c['state'] == 'processing':
            counts['processing'] += 1
        elif c['state'] == 'coverage_unknown':
            counts['coverage_unknown'] += 1
        else:
            counts['incomplete'] += 1
    counts['label'] = (f"共 {counts['total']} 份 = 已完成 {counts['completed']}（其中需人工 {counts['manual']}）"
        + (f" + 覆盖待核对 {counts['coverage_unknown']}" if counts['coverage_unknown'] else '')
        + f" + 未完成 {counts['incomplete']} + 运行中 {counts['processing']}")
    return counts


def explanation(c):
    return '；'.join([c['label'], *([c['scope_note']] if c.get('scope_note') else []),
        *[f"{i['label']}：{i['reason']}；下一步：{i['next_step']}" for i in [*c['pending'], *c['manual']]]])


def list_summary(c):
    # No report prose or source excerpts on list summaries.
    summary = {k: v for k, v in c.items() if k != 'runtime_limits'}
    if c.get('parts'):
        summary['parts'] = [{**p, 'result_completion': list_summary(p['result_completion'])}
            if isinstance(p.get('result_completion'), dict) else dict(p) for p in c['parts']]
    if c.get('runtime_limits'):
        summary['limit_codes'] = sorted({e['code'] for e in c['runtime_limits']['hits']})
        summary['limit_message'] = c['runtime_limits']['message']
    return {**summary, 'pending': [], 'manual': []}


def table_item_completion(item, *, parent_status=None, fallback_report=None, trace=None):
    result = item.get('result') or {}
    report = result.get('check_items_report') or result.get('check_runner_report') or fallback_report
    state = item.get('execution_status') or item.get('status')
    if parent_status in FAILED and state in ACTIVE:
        state = 'stopped'
    reason = item.get('safe_reason')
    if any(g.get('reason') == 'group_key_missing' for g in item.get('gaps') or []):
        reason = '原表行缺少分组号，检查范围未判定'
    return derive(report, status=state, trace=trace,
        reason=reason or (None if report or result else '尚未取得可核验报告'))


def table_projection(projection):
    """Decorate an ACL-checked table projection in memory, including both tracks."""
    for item in projection['items']:
        result = item.get('result') or {}
        report = result.get('check_items_report') or result.get('check_runner_report')
        c = table_item_completion(item, parent_status=projection.get('status'))
        item['result_completion'] = c
        if report:
            key = 'check_items_report' if 'check_items_report' in result else 'check_runner_report'
            item['result'] = {**result, key: {**report, 'result_completion': c}}
    projection['completion_counts'] = batch_counts([i['result_completion'] for i in projection['items']])
    return projection
