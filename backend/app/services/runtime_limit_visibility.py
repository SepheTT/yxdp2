"""Small, rebuildable trace projection. Never changes a sealed result or a budget.

Producers supply facts at the comparison/delivery boundary. Historical stop codes
can establish a hit, but cannot recover its value from today's defaults.
"""
from copy import deepcopy
import json
import logging

logger = logging.getLogger(__name__)


def safe_projection(projector, *args, fallback=None, error_target=None,
                    error_code='runtime_limits_projection_failed', **kwargs):
    """Optional telemetry must never own submission, persistence or a read.

    Do not log the exception message/traceback: either can contain source text.
    On failure preserve an existing presentation, without inventing completion.
    """
    try:
        return projector(*args, **kwargs)
    except Exception as exc:
        diagnostic = dict(code=error_code, exception_type=type(exc).__name__)
        try:
            logger.warning('runtime_limits_error code=%s exception_type=%s',
                diagnostic['code'], diagnostic['exception_type'])
        except Exception:
            pass  # A broken logging handler must not acquire the same authority.
        if isinstance(error_target, dict):
            error_target['runtime_limits_error'] = diagnostic
        if isinstance(fallback, dict):
            return {**fallback, 'runtime_limits_error': diagnostic}
        return fallback


def safe_build_visibility(*, error_target=None, **kwargs):
    def project():
        return build_visibility(**{key: value() if callable(value) else value for key, value in kwargs.items()})
    return safe_projection(project, fallback={}, error_target=error_target)


def safe_hit(*args, **kwargs):
    return safe_projection(hit, *args, fallback={}, **kwargs)


def _safe_metadata_list(projector, *args, **kwargs):
    result = safe_projection(projector, *args, fallback={}, **kwargs)
    return [result] if isinstance(result, dict) else result


def safe_prefix_hit(**kwargs):
    return _safe_metadata_list(prefix_hit, **kwargs)


def safe_payload_window_hits(*args, **kwargs):
    return _safe_metadata_list(payload_window_hits, *args, **kwargs)


def safe_candidate_window_hits(*args, **kwargs):
    return _safe_metadata_list(candidate_window_hits, *args, **kwargs)


def safe_sqlite_delivery_hits(payload):
    return _safe_metadata_list(sqlite_delivery_hits, payload)


def safe_review_quote_window(quotes, *, scope, max_chars=None):
    # Preserve the existing review prompt if optional sampling metadata fails.
    selected = [str(q) for q in quotes if q][:6]
    if max_chars is not None:
        selected = [q[:max_chars] for q in selected]
    result = safe_projection(review_quote_window, quotes, scope=scope, max_chars=max_chars,
        fallback=dict(quotes=selected))
    diagnostic = result.pop('runtime_limits_error', None)
    if diagnostic:
        result['limit_hits'] = [dict(runtime_limits_error=diagnostic)]
    return result


def safe_source_qa_visibility(frozen, state, result, *, turn_id, input_ceiling=None):
    def project():
        ceiling = input_ceiling() if callable(input_ceiling) else input_ceiling
        return source_qa_visibility(frozen, state, result, turn_id=turn_id, input_ceiling=ceiling)
    return safe_projection(project, fallback={}, error_target=result,
        error_code='source_qa_visibility_failed')


def _existing_completion(value):
    if not isinstance(value, dict):
        return None
    report = _object(value.get('output_object')) or _object(value.get('output_object_json'))
    # A detail view's trace is the inner agent trace; it must not hide the saved
    # summary at trace_json.runtime_limits when both layouts are present.
    traces = [_object(value.get(key)) for key in ('trace', 'trace_json')]
    for candidate in (value.get('result_completion'), report.get('result_completion'),
            *[_object(trace.get('runtime_limits')).get('result_completion') for trace in traces]):
        if (isinstance(candidate, dict) and isinstance(candidate.get('state'), str)
                and candidate['state'] in {'complete', 'incomplete', 'coverage_unknown', 'processing'}):
            return candidate
    return None


def safe_saved_completion(row, *, error_target=None):
    """Carry saved metadata through a detail view without deriving a new state."""
    return safe_projection(_existing_completion, row, error_target=error_target,
        error_code='completion_projection_failed')


def _safe_completion(name, *args, fallback=None, error_target=None, **kwargs):
    def project():
        from app.services import check_result_completion
        return getattr(check_result_completion, name)(*args, **kwargs)
    return safe_projection(project, fallback=fallback, error_target=error_target,
        error_code='completion_projection_failed')


def safe_for_saved_run(row, *, error_target=None, read_writing_excerpt=None):
    target = error_target if error_target is not None else row
    return _safe_completion('for_saved_run', row,
        fallback=safe_saved_completion(row, error_target=target), error_target=target,
        **({'read_writing_excerpt': read_writing_excerpt} if read_writing_excerpt else {}))


def safe_derive(report=None, *, error_target=None, fallback=None, **kwargs):
    return _safe_completion('derive', report, fallback=fallback or _existing_completion(report),
        error_target=error_target, **kwargs)


def safe_table_item_completion(item, *, error_target=None, **kwargs):
    return _safe_completion('table_item_completion', item, fallback=_existing_completion(item),
        error_target=error_target if error_target is not None else item, **kwargs)


def safe_table_projection(projection):
    def project():
        from app.services.check_result_completion import table_projection
        # That projector replaces item.result rather than mutating its report.
        candidate = {**projection, 'items': [dict(item) for item in projection['items']]}
        return table_projection(candidate)
    return safe_projection(project, fallback=projection, error_code='completion_projection_failed')


def safe_batch_counts(completions, *, fallback=None, error_target=None):
    return _safe_completion('batch_counts', completions, fallback=fallback, error_target=error_target)


def safe_list_summary(completion):
    # A failed optional summary must not put full pending/manual prose on a list.
    fallback = ({**{k:v for k,v in completion.items() if k != 'runtime_limits'}, 'pending':[], 'manual':[]}
        if isinstance(completion, dict) else None)
    return _safe_completion('list_summary', completion, fallback=fallback)


def safe_explanation(completion):
    return _safe_completion('explanation', completion, fallback='')


def safe_completion_blockers(report, *, error_target=None):
    return _safe_completion('completion_blockers', report, fallback=[], error_target=error_target)


def safe_persisted_result_output(result):
    output = result.get('output', '')
    sealed = (result.get('patient_record_report_active') is True
        or _object(result.get('trace')).get('result_submission'))
    fallback = output if sealed or not isinstance(output, str) else output[:32000]
    return safe_projection(lambda: persisted_output_delivery(result)[0], fallback=fallback, error_target=result)


def safe_observe_file_delivery(messages, steps, state):
    diagnostic = {}
    safe_projection(observe_file_delivery, messages, steps, state, error_target=diagnostic)
    if diagnostic:
        steps.append(dict(tool='runtime_limits_error', **diagnostic))


def safe_trace_visibility(payload, *, result=None, status=None, version=None, run_id=None):
    def project():
        _, save_hits = persisted_output_delivery(result or {})
        trace = {**payload, **(dict(limit_hits=save_hits) if save_hits else {})}
        snapshot = version or {}
        visibility = build_visibility(report=(result or {}).get('output_object'), status=status,
            trace=trace, frozen=snapshot.get('_runtime_limits'), version=snapshot, run_id=run_id,
            frozen_ref=dict(run_id=run_id, skill_version_id=snapshot.get('skill_version_id'),
                path='skill_version_snapshot_json._runtime_limits') if snapshot.get('_runtime_limits') else None)
        previous_error = (result or {}).get('runtime_limits_error')
        return {**(dict(limit_hits=save_hits) if save_hits else {}), 'runtime_limits': visibility,
            **(dict(runtime_limits_error=previous_error) if previous_error else {})}
    return safe_projection(project, fallback={})


ALIASES = {
    'output_truncated': 'output_cap', 'report_output_truncated': 'output_cap',
    'finalize_output_truncated': 'output_cap',
    'tool_call_batch_truncated': 'max_steps', 'object_timeout': 'node_time_cap',
    'record_object_parent_budget_exhausted': 'time_cap',
    'record_object_capacity_exceeded': 'object_count_cap',
    'prefetch_time_cap': 'time_cap', 'prefetch_response_cap': 'read_total_cap',
    'submission_no_progress': 'retry_cap',
    'workflow_node_timeout': 'node_time_cap', 'workflow_run_budget_exceeded': 'time_cap',
    'workflow_execution_limit_exceeded': 'execution_count_cap',
}
LIMITS = {
    'input_cap': ('S', 'tokens', '单次输入放不下本次所需内容'),
    'cumulative_input_cap': ('C', 'tokens', '本次剩余额度不足以继续并完成收尾'),
    'output_cap': ('O', 'tokens', '本次输出达到上限，部分结果尚未完整提交'),
    'max_steps': ('max_steps', 'calls', '本次检查已达到处理次数上限'),
    'max_rounds': ('max_rounds', 'calls', '本次检查已达到处理次数上限'),
    'model_attempt_cap': ('max_attempts', 'calls', '本次检查已达到处理次数上限'),
    'time_cap': ('T', 'seconds', '本次剩余时间不足以继续'),
    'node_time_cap': ('item_seconds', 'seconds', '部分对象或步骤的处理时间已用完'),
    'read_window_cap': ('read.max_chars', 'chars', '部分资料尚未完整交付'),
    'read_total_cap': ('read.total', 'calls', '本次读取额度已用完'),
    'object_count_cap': ('object_count', 'objects', '请求范围超过一次可处理的对象数'),
    'tool_result_cap': ('tool.result', 'chars', '工具返回的内容只交付了一部分'),
    'retry_cap': ('recovery.attempts', 'calls', '连续尝试后仍未保存新结果，已停止本次处理'),
    'queue_time_cap': ('queue.seconds', 'seconds', '后台等待时间过长，本次尚未开始读取资料'),
    'execution_count_cap': ('workflow.node_executions', 'calls', '本次流程的步骤执行次数已用完'),
    'retrieval_window_cap': ('retrieval.window', 'objects', '本次判断只查看了候选窗口，未核对全部候选或整节原文'),
    'context_history_cap': ('context.window', 'objects', '用于理解当前要求的历史引用或产物候选有省略'),
    'result_projection_cap': ('result.window', 'chars', '本次预览或复核只使用了部分内容，完整原文仍需核对'),
}
SOURCES = {'platform_default', 'skill_declared', 'frozen', 'environment', 'model_registry', 'unknown'}
EFFECTS = {'continued', 'incomplete', 'complete_before_stop', 'unknown', 'quote_preview'}


def hit(raw_code, *, limit_key=None, unit=None, phase='assess', owner=None,
        effective_value=None, used=None, attempted=None, reserved=None,
        measurement='unknown', source='unknown', origin='unknown', constraints=None,
        unfinished=None, effect='unknown', evidence_refs=None, enforced=True):
    """Only host-chosen metadata belongs here; never tool arguments or source text."""
    code = ALIASES.get(raw_code, raw_code)
    if code not in LIMITS:
        raise ValueError('runtime_limit_code_unknown')
    key, default_unit, _ = LIMITS[code]
    return dict(code=code, raw_codes=[raw_code], limit_key=limit_key or key,
        unit=unit or default_unit, phase=phase, owner=owner or {},
        effective_value=effective_value, used=used, attempted=attempted, reserved=reserved,
        measurement=measurement, source=source if source in SOURCES else 'unknown',
        origin=origin if origin in SOURCES else 'unknown', constraints=constraints or [],
        enforced=enforced, effect=effect if effect in EFFECTS else 'unknown',
        unfinished=unfinished or [], evidence_refs=evidence_refs or [],
        next_step=dict(action='manual_review', available=False,
            text='请查看未完成范围，补查原文或缩小范围重新运行。'))


def _object(value):
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value or '{}')
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def _events(trace):
    """Only known host containers, never recurse through material/model output."""
    trace = _object(trace)
    if isinstance(trace.get('runtime_limits_error'), dict):
        yield dict(runtime_limits_error=trace['runtime_limits_error'])
    for key in ('retrieval_meta', 'routing_trace'):
        if isinstance(trace.get(key), dict):
            yield from _events(trace[key])
    for entry in trace.get('limit_hits') or []:
        if isinstance(entry, dict):
            yield entry
    for step in [*(trace.get('steps') or []), *(trace.get('nodes') or [])]:
        if not isinstance(step, dict):
            continue
        for entry in step.get('limit_hits') or []:
            if isinstance(entry, dict):
                yield entry
        for key in ('retrieval_meta', 'routing_trace'):
            if isinstance(step.get(key), dict):
                yield from _events(step[key])
        raw = step.get('error_code') or step.get('code')
        if raw in ('workflow_node_timeout', 'workflow_run_budget_exceeded', 'workflow_execution_limit_exceeded') and not any(
                e.get('code') == ALIASES[raw] for e in step.get('limit_hits') or []):
            yield hit(raw, phase='assess', owner=dict(node_id=step.get('node_id')),
                source='unknown', effect='incomplete', evidence_refs=['workflow_trace.nodes:'+str(step.get('node_id'))])
    for key in ('agent_trace', 'workflow_trace'):
        if isinstance(trace.get(key), dict):
            yield from _events(trace[key])
    summary = trace.get('runtime_limits') or {}
    if isinstance(summary, dict) and isinstance(summary.get('runtime_limits_error'), dict):
        yield dict(runtime_limits_error=summary['runtime_limits_error'])
    # Historical host summaries can omit the envelope version. Known enforced
    # hits remain evidence even when their cached completion says complete.
    if isinstance(summary, dict) and summary.get('visibility_version', 1) == 1:
        for entry in summary.get('hits') or []:
            if isinstance(entry, dict):
                yield entry


def _stops(report, trace):
    from app.services.check_result_completion import _stops as saved_stops
    yield from saved_stops(report, trace)
    agent = trace.get('agent_trace') or trace
    for step in agent.get('steps') or []:
        if isinstance(step, dict) and step.get('tool') in ('tool_loop_finalize', 'table_output_truncated'):
            yield step.get('reason')
            yield step.get('failure')
            if step.get('tool') == 'table_output_truncated':
                yield 'output_truncated'


def _legacy_hit(code, frozen, trace):
    normalized = ALIASES.get(code, code)
    key, unit, _ = LIMITS[normalized]
    # A snapshot is a constraint, not proof of the actual clamped child/share/
    # request limit. Only current producers observe the comparison itself.
    entry = hit(code, unit=unit, unfinished=[dict(kind='unsubmitted', known=False,
        unknown_reason='historical_remaining_scope_not_recorded')])
    agent = trace.get('agent_trace') or trace
    observed_key = {'S': 'max_input', 'C': 'max_total_input', 'max_attempts': 'max_attempts'}.get(key)
    observed = next((s for s in reversed(agent.get('steps') or []) if isinstance(s, dict)
        and s.get('step') == 'record_loop_budget' and type(s.get(observed_key)) in (int, float)), None) if observed_key else None
    if observed:
        entry['effective_value'] = observed[observed_key]
        provenance = (observed.get('limit_sources') or {}).get(key) or {}
        entry.update(source=provenance.get('source', 'unknown'), origin=provenance.get('origin', 'unknown'),
            evidence_refs=['agent_trace.steps:record_loop_budget'])
    if type(frozen.get(key)) in (int, float):
        entry['constraints'] = [dict(key=key, value=frozen[key], source='frozen',
            basis=frozen.get('C_source') if key == 'C' else None)]
    return entry


def _mark_saved_quote_previews(entries, report, author):
    if (not isinstance(author, dict) or not author.get('shape') or author.get('organized') is False
            or not isinstance(report.get('facts'), list) or not isinstance(report.get('issues'), list)):
        return
    candidates = [entry for entry in entries if entry.get('effect') == 'incomplete'
                  and entry.get('phase') == 'organize'
                  and entry.get('limit_key') == 'author_material.prefix_chars']
    if not candidates:
        return
    from app.services.author_result_service import materials
    _, refs = materials({'output_object': report}, include_identity=True)
    for entry in candidates:
        scopes = entry.get('unfinished') or []
        if len(scopes) != 1:
            continue
        scope = scopes[0]
        source = refs.sources.get((scope.get('scope_ref') or {}).get('ref_id')) or {}
        delivery = source.get('quote_delivery')
        if (source.get('delivered_record_quote') and not source.get('object_delivery')
                and delivery == dict(original_chars=scope.get('expected'), delivered_chars=scope.get('delivered'))):
            entry['effect'] = 'quote_preview'
            entry['next_step'] = dict(action='manual_review', available=False,
                                      text='此处展示引文节选，可打开出处查看原文。')


def build_visibility(*, report=None, status=None, trace=None, frozen=None,
                     frozen_ref=None, completion=None, version=None, run_id=None, author=None):
    """One normalizer for persisted terminal traces and read-only detail views."""
    from app.services.check_result_completion import derive, is_check_result, completion_blockers, required_material_coverage, ACTIVE
    report, trace, frozen = _object(report), _object(trace), _object(frozen)
    completion = deepcopy(completion)
    if completion is None and is_check_result(report):
        completion = derive(report, status=status, trace=trace, version=version)
    if completion is None and completion_blockers(report, version=version):
        completion = derive({}, status=status)
        completion['pending'].extend(completion_blockers(report, version=version))
        if status not in ACTIVE:
            completion.update(state='incomplete', label='未完成', can_claim_clear=False)
    observed = list(_events(trace))
    diagnostic = next((e['runtime_limits_error'] for e in observed if e.get('runtime_limits_error')), None)
    entries = [deepcopy(e) for e in observed
               if e.get('enforced') is True and e.get('code') in LIMITS]
    _mark_saved_quote_previews(entries, report, author)
    explicit_codes = {raw for e in entries for raw in [e['code'], *(e.get('raw_codes') or [])]}
    for raw in _stops(report, trace):
        if raw and ALIASES.get(raw, raw) in LIMITS and raw not in explicit_codes and ALIASES.get(raw, raw) not in explicit_codes:
            entries.append(_legacy_hit(raw, frozen, trace))
            explicit_codes.add(raw)
    unique = {}
    for entry in entries:
        entry['owner'] = {**(dict(run_id=run_id) if run_id else {}), **(entry.get('owner') or {})}
        scope = [(u.get('kind'), u.get('scope_ref'), u.get('range')) for u in entry.get('unfinished') or []]
        identity = json.dumps([entry.get('owner'), entry.get('limit_key'), entry['code'],
            entry.get('phase'), scope], sort_keys=True)
        if identity in unique:
            current = unique[identity]
            current['raw_codes'] = sorted(set(current.get('raw_codes', []) + entry.get('raw_codes', [])))
            continue
        unique[identity] = entry
    entries = list(unique.values())
    if report.get('schema_version') == 'check_items/v1':
        missing = [dict(object_id=i.get('object_id'), check_id=i.get('check_id'))
            for i in report.get('items') or [] if i.get('origin') == 'host_missing'
            or i.get('conclusion_code') == 'not_checked' or i.get('completion_state') == 'not_checked']
        for entry in entries:
            if missing and entry['code'] in ('input_cap', 'cumulative_input_cap', 'max_steps',
                    'max_rounds', 'model_attempt_cap', 'time_cap', 'output_cap'):
                entry['unfinished'] = [dict(kind='unsubmitted', known=True,
                    scope_ref=dict(pairs=missing), remaining=len(missing))]
    coverage = required_material_coverage(report)
    expected, delivered = coverage.get('expected_count'), coverage.get('delivered_count')
    if type(expected) is int and type(delivered) is int and expected > delivered:
        for entry in entries:
            if entry['code'] in ('input_cap', 'cumulative_input_cap', 'model_attempt_cap', 'time_cap', 'max_steps', 'max_rounds'):
                entry['unfinished'] = [dict(kind='unread', known=True,
                    scope_ref=dict(kind='required_material_objects' if coverage.get('delivery_scope') == 'required'
                        else 'material_objects'), expected=expected,
                    delivered=delivered, remaining=expected-delivered)]
    # A saved summary may refine an originally unknown range. Reconcile that
    # range first, then collapse the same raw+projected fact again.
    reconciled = {}
    for entry in entries:
        identity = json.dumps([entry.get('owner'), entry.get('limit_key'), entry['code'], entry.get('phase'),
            entry.get('unfinished') or []], sort_keys=True)
        reconciled.setdefault(identity, entry)
    entries = list(reconciled.values())
    # A known full table ledger can prove that only its closing rounds were cut.
    for entry in entries:
        # A rejected whole-document probe falls back to chapter reads; it does
        # not stop the QA turn. Probe bytes do not measure the remaining question
        # scope. Keep that effect unknown unless a host receipt establishes a
        # gap; a model's "answered" cannot prove coverage either.
        whole_document_probe = entry.get('limit_key', '').startswith('source_qa.whole_document.')
        if entry.get('effect') == 'unknown' and not whole_document_probe and entry['code'] in {
                'input_cap', 'cumulative_input_cap', 'max_steps', 'max_rounds',
                'model_attempt_cap', 'time_cap', 'node_time_cap', 'output_cap', 'object_count_cap'}:
            entry['effect'] = ('complete_before_stop' if completion and completion['state'] == 'complete'
                and completion.get('coverage_known') else 'incomplete')
        if entry['effect'] == 'complete_before_stop':
            entry['next_step'] = dict(action='manual_review', available=False,
                text='各项结果已全部提交，可查看已保存结果。')
        elif entry['effect'] == 'continued':
            entry['next_step'] = dict(action='manual_review', available=False,
                text='曾省略的内容已在本次运行内补齐。')
    if completion is None:
        completion = derive({}, status=status)
    incomplete = any(e['effect'] == 'incomplete' and e.get('phase') != 'organize' for e in entries)
    if incomplete and status not in ACTIVE:
        label = completion['label'] if (completion.get('record_writing') or {}).get('partial_delivery') is True else '未完成'
        completion.update(state='incomplete', label=label, can_claim_clear=False)
    safe_completion = {k: v for k, v in completion.items() if k != 'runtime_limits'}
    info = ['此处展示引文节选，可打开出处查看原文。'] if any(
        e['effect'] == 'quote_preview' for e in entries) else []
    text = message([e for e in entries if e['effect'] != 'quote_preview'],
                   report=report, completion=completion, version=version)
    unavailable = (version or {}).get('_unavailable_references') or []
    if unavailable:
        from app.services.reference_readiness_service import notice
        text = notice(unavailable) + '；涉及它且缺少其他已核对依据的判断待人工核对。' + text
    return dict(**(dict(runtime_limits_error=diagnostic) if diagnostic else {}),
        visibility_version=1, frozen_ref=frozen_ref, hits=entries,
        result_completion=safe_completion,
        organization_completion='incomplete' if any(e.get('phase') == 'organize' and e['effect'] == 'incomplete' for e in entries) else None,
        message=text, **({'info_messages': info} if info else {}))


def message(entries, *, report=None, completion=None, version=None):
    from app.services.check_result_completion import required_material_coverage, question_scoped_delivery
    report = report or {}
    coverage = required_material_coverage(report)
    expected, delivered = coverage.get('expected_count'), coverage.get('delivered_count')
    material_scope = '本次必需' if coverage.get('delivery_scope') == 'required' else '已列出'
    model_gap = any(g.get('code') == 'coverage_incomplete' and g.get('detail_origin') == 'model'
        for g in report.get('gaps') or [])
    if not entries:
        missing_delivery = type(expected) is int and type(delivered) is int and expected > delivered
        if (missing_delivery and not model_gap and question_scoped_delivery(report, version)
                and completion and completion['state'] == 'coverage_unknown'):
            return (f'本次按问题读取，覆盖范围待核对；{material_scope}{expected}条材料、实际交付{delivered}条，'
                '其余条目未全读，尚未确认是否属于本次要求；请按当前问题核对范围，必要时补读。')
        if completion and completion['state'] == 'incomplete' and (model_gap or missing_delivery):
            text = '本次未完成' + ('：仍有要求未检查' if model_gap else '')
            if type(expected) is int and type(delivered) is int and expected > delivered:
                text += f'；{material_scope}{expected}条材料、实际交付{delivered}条，尚有{expected-delivered}条未交付'
            elif expected == 0:
                text += '；材料清单为空，检查范围未知'
            return text + '；请补查未读或未查范围，或缩小范围重新运行。'
        return ''
    unread_titles = list(dict.fromkeys((u.get('scope_ref') or {}).get('document_title')
        for e in entries if e.get('limit_key', '').startswith(('source_qa.whole_document.', 'source_qa.read_budget.'))
        for u in e.get('unfinished') or [] if (u.get('scope_ref') or {}).get('document_title')))
    if unread_titles:
        return ('本次没能读完' + '、'.join('《' + title + '》' for title in unread_titles)
            + '，这些资料里可能还有相关内容。未核实的部分只能说“本次未读到”，不能说“资料里没写”；请缩小资料范围或分开提问，也可核对原文。')
    entry = next((e for e in entries if e['effect'] == 'incomplete' and e.get('phase') != 'organize'),
        next((e for e in entries if e['effect'] == 'incomplete'),
            next((e for e in entries if e['effect'] == 'unknown'),entries[0])))
    uncertain_read = entry['code'] == 'read_window_cap' and entry['effect'] == 'unknown' and entry['phase'] == 'read'
    if entry.get('phase') == 'organize' and entry['effect'] == 'incomplete':
        text = '执行结果已保留，但整理时达到本次上限，尚未整理完整；请先查看原始结果，核对后重试整理。'
    elif entry['effect'] == 'complete_before_stop':
        text = '各项结果已全部提交；最后收尾时达到本次上限，不影响已保存的逐项结果。'
    elif entry['effect'] == 'continued':
        text = '本次曾分段交付内容，省略部分已补齐。'
    elif entry.get('limit_key') == 'source_qa.history':
        text = '本次历史消息有省略，未确认已理解全部上下文；若问题依赖早前或较长内容，请重新写明要求。'
    elif entry.get('limit_key') == 'source_qa.model_visible':
        text = '部分已读取资料或补查范围未送入回答模型，未确认已覆盖全部要求；请查看未交付范围，必要时拆分问题重新提问。'
    elif entry.get('limit_key', '').startswith('source_qa.whole_document.'):
        if any(u.get('unknown_reason') == 'no_target_units_delivered_after_fallback' for u in entry.get('unfinished') or []):
            text = '目标资料全文超过本次容量，已退回相关章节读取，但目标资料正文仍未交付；本次未完成，请拆分提问或核对原文。'
        else:
            text = '目标资料全文超过本次容量，已退回相关章节读取；全文尚未完整交付，不能据此认定未读部分没有答案；请按未读范围拆分提问或核对原文。'
    elif entry.get('limit_key', '').startswith('chat.attachments.'):
        text = '附件预览有省略，原文件仍可按需读取；尚未确认所需范围已全部核对，请查看原文件或分段提问。'
    elif entry.get('limit_key', '').startswith('consistency_review.'):
        text = '一致性复核只查看了部分引用，尚未核对完整依据；原报告仍保留，请人工核对完整原文。'
    elif entry.get('limit_key', '').startswith('structure.'):
        text = '文书目录的分类或边界基于抽样片段，识别范围需核对；这不表示病历正文已完整检查。'
    elif entry['code'] in ('retrieval_window_cap', 'context_history_cap', 'result_projection_cap'):
        text = LIMITS[entry['code']][2] + '；请明确所需来源，并核对完整原文。'
    elif uncertain_read:
        text = '有些资料只读了部分，如需确认，请查看原文。'
    else:
        source = {'platform_default':'平台规则', 'skill_declared':'技能声明', 'frozen':'本次运行已确定的额度',
            'environment':'运行配置', 'model_registry':'资料处理容量', 'unknown':'具体来源未记录'}.get(entry.get('source'), '具体来源未记录')
        if entry['code'] == 'model_attempt_cap' and entry.get('effective_value') is not None:
            text = f"本次检查的处理次数上限为{entry['effective_value']}次（{source}），剩余次数不足以继续"
        else:
            text = LIMITS[entry['code']][2]
        unfinished = entry.get('unfinished') or []
        known = next((u for u in unfinished if u.get('known') and type(u.get('remaining')) is int and u['remaining'] > 0), None)
        if known:
            kind = (known.get('scope_ref') or {}).get('kind')
            suffix = ('条必需材料' if kind == 'required_material_objects' else '条材料' if kind == 'material_objects' else '项')
            text += '；还有部分内容未处理完' if entry.get('unit') == 'chars' else f"；尚有{known['remaining']}{suffix}未完成"
        elif any(not u.get('known') for u in unfinished):
            text += '；材料清单为空，检查范围未知' if expected == 0 else '；未完成范围的数量暂时无法确定'
        if model_gap:
            text += '；另有要求未检查'
        text += '；请按列出的未读或未查范围补查，或缩小范围重新运行。'
    pending_keys = [e.get('limit_key', '') for e in entries if e['effect'] in ('incomplete', 'unknown')]
    if uncertain_read:
        pending_keys = list(dict.fromkeys(pending_keys))
    pending = sum(not key.startswith('consistency_review.') for key in pending_keys) + any(
        key.startswith('consistency_review.') for key in pending_keys)
    return text + (f'另有 {pending - 1} 处需要核对。' if pending > 1 else '')


def source_qa_unread_documents(frozen, traces):
    """Use the existing whole-read limit receipts, shared by model and user."""
    titles = {d['source_document_id']: d.get('document_title') or d.get('source_title') or d['source_document_id']
        for d in (frozen.get('context') or {}).get('documents') or []}
    complete = {d.get('document_id') for t in traces for d in t.get('whole_document') or []
        if d.get('fallback_path') == 'whole_document' and not d.get('rejection_reason')}
    unfinished = {}
    for trace in traces:
        for entry in whole_document_hits(frozen, trace, turn_id=None):
            for item in entry.get('unfinished') or []:
                doc_id = (item.get('scope_ref') or {}).get('document_id')
                if doc_id and doc_id not in complete:
                    unfinished[doc_id] = dict(document_id=doc_id, document_title=titles.get(doc_id, doc_id))
    return list(unfinished.values())


def source_qa_visibility(frozen, state, result, *, turn_id, input_ceiling=None):
    """Project only explicit QA guards and transport receipts, never TimeoutError guesses."""
    from app.services.check_result_completion import derive
    entries = []
    error = str(result.get('error') or '').split(':', 1)[-1]
    budget = state.get('budget') or {}
    attempts = state.get('attempts') or []
    values = {
        'source_qa_input_capacity_exceeded': ('input_cap', 'max_input_bytes', input_ceiling, 'utf8_bytes', state.get('input_bytes'), 'assess'),
        'source_qa_call_limit': ('model_attempt_cap', 'max_calls', frozen.get('max_calls'), 'calls', state.get('calls'), 'assess'),
        'source_qa_supplement_limit': ('read_total_cap', 'max_supplements', frozen.get('max_supplements'), 'calls', None, 'retrieve'),
        'source_qa_deadline': ('time_cap', 'deadline_seconds', frozen.get('deadline_seconds'), 'seconds', None, 'assess'),
        'source_qa_queue_expired': ('queue_time_cap', 'deadline_seconds', frozen.get('deadline_seconds'), 'seconds', None, 'queue'),
        'reading_action_budget_exhausted': ('read_total_cap', 'max_actions', budget.get('max_actions'), 'calls', budget.get('action_count'), 'read'),
        'reading_text_budget_exhausted': ('read_total_cap', 'max_total_bytes', budget.get('max_total_bytes'), 'utf8_bytes', budget.get('consumed_bytes'), 'read'),
    }
    history=frozen.get('history_delivery') or {}
    omitted_chars=history.get('selected_original_chars',0)-history.get('selected_delivered_chars',0)
    if history.get('omitted_messages',0)>0 or omitted_chars>0:
        entries.append(hit('tool_result_cap',phase='read',limit_key='source_qa.history',
            effective_value=history.get('max_chars'),unit='chars',source='frozen',effect='unknown',
            constraints=[dict(key='max_messages',value=history.get('max_messages'),source='frozen')],
            unfinished=[dict(kind='history_omitted',known=True,remaining=omitted_chars,
                scope_ref=dict(omitted_messages=history.get('omitted_messages',0)))]))
    for trace_index, trace in enumerate(state.get('traces') or []):
        observed = [*whole_document_hits(frozen, trace, turn_id=turn_id),
            *_events(trace.get('retrieval') or {}), *_events(trace.get('package_source') or {})]
        for entry in observed:
            entry = deepcopy(entry)
            entry['owner'] = {**(entry.get('owner') or {}), 'turn_id':turn_id, 'qa_trace_index':trace_index}
            entries.append(entry)
        omitted=trace.get('model_sources_omitted') or []
        if omitted or trace.get('model_reading_scope_omitted') or trace.get('input_capacity_omitted_feedback'):
            entries.append(hit('tool_result_cap',phase='assess',limit_key='source_qa.model_visible',
                source='frozen',effect='unknown',constraints=[dict(key='max_input_bytes',value=input_ceiling,source='frozen')],
                unfinished=[dict(kind='not_delivered',known=bool(omitted),remaining=len(omitted) if omitted else None,
                    scope_ref=dict(source_ids=omitted,reading_scope_omitted=bool(trace.get('model_reading_scope_omitted')),
                        feedback_omitted=bool(trace.get('input_capacity_omitted_feedback'))))]))
    if error in values:
        code, key, value, unit, used, phase = values[error]
        entries.append(hit(code, limit_key='source_qa.'+key, effective_value=value, unit=unit,
            used=used, measurement='actual' if used is not None else 'unknown', phase=phase,
            source='frozen' if key in frozen else 'platform_default' if value is not None else 'unknown',
            owner=dict(turn_id=turn_id), effect='incomplete',
            unfinished=[dict(kind='not_started' if phase == 'queue' else 'unread', known=False,
                unknown_reason='remaining_question_scope_not_enumerated')]))
    for attempt in attempts:
        terminal = attempt.get('terminal') or {}
        if terminal.get('stop_reason') == 'length' or terminal.get('finish_reason') == 'length':
            entries.append(hit('output_cap', phase='submit', limit_key='source_qa.max_tokens',
                effective_value=None, unit='tokens', source='unknown', owner=dict(turn_id=turn_id),
                constraints=[dict(key='requested_max_tokens',value=4096,source='platform_default')],
                effect='continued' if result.get('status') == 'success' else 'incomplete'))
    titles = {d['document_id']: d['document_title'] for d in source_qa_unread_documents(frozen, state.get('traces') or []) if d['document_title'] != d['document_id']}
    for entry in entries:
        for item in entry.get('unfinished') or []:
            scope = item.get('scope_ref') or {}
            if scope.get('document_id') in titles:
                scope['document_title'] = titles[scope['document_id']]
    c = derive({}, status=result.get('status'))
    if result.get('completeness') in ('partial', 'insufficient'):
        c.update(state='incomplete', label='未完成')
    elif result.get('completeness') in ('answered', 'complete') and result.get('status') == 'success':
        c.update(state='coverage_unknown', label='已生成回答，覆盖范围待核对', coverage_known=False)
    return build_visibility(status=result.get('status'), trace=dict(limit_hits=entries), completion=c,
        frozen_ref=dict(turn_id=turn_id, path='chat_agent_turns.dispatch_context_json.source_qa', hash=frozen.get('hash')))


def persisted_output_delivery(result):
    """The existing 32000-character save boundary, shared with its trace projection."""
    output = result.get('output', '')
    if (result.get('patient_record_report_active') is True
            or (result.get('trace') or {}).get('result_submission') or len(output) <= 32000):
        return output, []
    return output[:32000], [hit('output_cap', phase='persist', limit_key='result.persisted_chars',
        effective_value=32000, used=32000, attempted=len(output), unit='chars', measurement='actual',
        source='platform_default', effect='incomplete', unfinished=[dict(kind='not_saved', known=True,
            range=dict(start=32000, end=len(output)), remaining=len(output)-32000)])]


def sqlite_delivery_hits(payload):
    """The query result is the scope, not the database/table or a skill denominator."""
    delivery = payload.get('delivery') or {}
    entries = []
    for key, omitted, value, unit, known in (
            ('rows', int(bool(delivery.get('has_more_rows'))), delivery.get('row_limit'), 'rows', False),
            ('field_chars', delivery.get('fields_truncated', 0), delivery.get('field_chars_limit'), 'chars', True),
            ('response_chars', delivery.get('response_rows_omitted', 0), delivery.get('response_chars_limit'), 'chars', True)):
        if not omitted:
            continue
        entries.append(hit('tool_result_cap', phase='read', limit_key='sqlite.'+key,
            effective_value=value, unit=unit, source='platform_default', effect='unknown',
            unfinished=[dict(kind='query_fields' if key=='field_chars' else 'query_rows', known=known,
                remaining=omitted if known else None, at_least=omitted if not known else None,
                scope_ref=dict(scope='query_result', delivered_rows=payload.get('row_count')),
                unknown_reason=None if known else 'query_total_not_counted')]))
    return entries


def prefix_hit(*, key, original, delivered, maximum, scope=None, phase='read',
               code='read_window_cap', effect='unknown', unit='chars'):
    """Record an observed prefix/window, never source text or inferred totals."""
    if original is not None and original <= delivered:
        return []
    return [hit(code, limit_key=key, phase=phase, effective_value=maximum,
        used=delivered, attempted=original, unit=unit, source='platform_default',
        measurement='actual', effect=effect, unfinished=[dict(kind='not_delivered',
            scope_ref=scope or {}, range=dict(start=delivered, end=original),
            remaining=original-delivered if original is not None else None,
            known=original is not None, unknown_reason=None if original is not None else 'total_not_measured')])]


def whole_document_hits(frozen, trace, *, turn_id):
    """Consume the reader's recorded rejection, not a second whole-read budget."""
    entries = []
    for decision in trace.get('whole_document') or []:
        before_history, after_history = decision.get('history_bytes'), decision.get('actual_history_bytes')
        if (decision.get('history_trimmed') is True and type(before_history) is int
                and type(after_history) is int and before_history > after_history):
            entries.append(hit('context_history_cap', limit_key='source_qa.history', phase='prepare',
                unit='utf8_bytes', used=after_history, attempted=before_history, measurement='actual',
                source='frozen', owner=dict(turn_id=turn_id, document_id=decision.get('document_id')),
                unfinished=[dict(kind='history_omitted', known=True, remaining=before_history-after_history,
                    scope_ref=dict(scope='whole_document_history_trim'))]))
        reason = decision.get('rejection_reason')
        if reason == 'not_attempted:reading_budget_exhausted':
            budget = trace.get('budget') or {}
            guards = [('max_actions', 'action_count', 'calls', 'platform_default'),
                ('max_total_bytes', 'consumed_bytes', 'utf8_bytes', 'frozen')]
            exhausted = [(key, used, unit, source) for key, used, unit, source in guards
                if type(budget.get(key)) is int and type(budget.get(used)) is int and budget[used] >= budget[key]]
            for key, used, unit, source in exhausted or [('reading_budget', None, 'calls', 'unknown')]:
                entry = hit('read_total_cap', limit_key='source_qa.read_budget.'+key, phase='read',
                    effective_value=budget.get(key), used=budget.get(used), unit=unit, source=source,
                    measurement='actual' if used is not None else 'unknown',
                    owner=dict(turn_id=turn_id, document_id=decision.get('document_id')),
                    unfinished=[dict(kind='not_started', known=False,
                        scope_ref=dict(document_id=decision.get('document_id')),
                        unknown_reason='reading_budget_exhausted_before_target_read')])
                entry['raw_codes'].append(reason)
                entries.append(entry)
            continue
        if not decision.get('attempted') or reason not in {
                'unit_count_exceeded', 'source_bytes_exceeded', 'expanded_read_bytes_exceeded', 'model_input_exceeded'}:
            continue  # Empty/unsupported/authorization and unattempted reads are not capacity hits.
        constraints = []
        if reason == 'model_input_exceeded':
            code = 'input_cap'
            byte_limit, token_limit = decision.get('model_input_byte_limit'), decision.get('model_input_token_limit')
            size, tokens = decision.get('model_input_bytes'), decision.get('model_input_tokens')
            token_hit = type(tokens) is int and type(token_limit) is int and tokens > token_limit
            key, value, attempted, used, unit = ('model_input_token_limit', token_limit, tokens,
                decision.get('actual_model_input_tokens'), 'tokens') if token_hit else (
                'model_input_byte_limit', byte_limit, size, decision.get('actual_model_input_bytes'), 'utf8_bytes')
            constraints = [dict(key=k, value=decision[k], source='frozen')
                for k in ('model_input_byte_limit', 'model_input_token_limit') if decision.get(k) is not None]
        elif reason == 'unit_count_exceeded':
            # The trace saved the probe count, but not the effective unit cap.
            code, key, value, unit = 'read_total_cap', 'max_units', None, 'units'
            attempted = decision.get('unit_count') if decision.get('inventory_complete') is False else None
            used = decision.get('delivered_unit_count')
        else:
            code, key, value, unit = 'read_total_cap', 'max_bytes', None, 'utf8_bytes'
            # The reader compares a per-document share and remaining budget;
            # that effective share was not saved. Do not replace it by today's
            # default or recompute it from a potentially changed document list.
            attempted = decision.get('source_bytes' if reason == 'source_bytes_exceeded' else 'expanded_bytes')
            used = decision.get('delivered_bytes')
            constraints = [dict(key=k, value=frozen[k], source='frozen')
                for k in ('max_read_bytes', 'whole_document_max_bytes') if frozen.get(k) is not None]
        # The reader updates delivered_unit_count after the chapter fallback;
        # actual_model_input_bytes can include history/question/other sources.
        # No target units delivered is a known gap. A positive count alone is
        # not proof of covering the question, nor a denominator for its scope.
        no_target_delivery = (decision.get('fallback_path') == 'target_sections_existing_query_read'
            and type(decision.get('unit_count')) is int and decision['unit_count'] > 0
            and type(decision.get('delivered_unit_count')) is int and decision['delivered_unit_count'] == 0)
        entry = hit(code, limit_key='source_qa.whole_document.'+key, phase='read', unit=unit,
            effective_value=value, attempted=attempted, used=used, constraints=constraints,
            measurement='estimated' if unit == 'tokens' else 'actual',
            source='frozen' if value is not None else 'unknown',
            effect='incomplete' if no_target_delivery else 'unknown',
            owner=dict(turn_id=turn_id, document_id=decision.get('document_id')),
            unfinished=[dict(kind='unread', known=False,
                scope_ref=dict(document_id=decision.get('document_id'), fallback_path=decision.get('fallback_path'),
                    inventory_complete=decision.get('inventory_complete'), unit_count=decision.get('unit_count'),
                    delivered_unit_count=decision.get('delivered_unit_count'),
                    actual_model_input_bytes=decision.get('actual_model_input_bytes')),
                unknown_reason='no_target_units_delivered_after_fallback' if no_target_delivery else
                    'fallback_sections_do_not_prove_whole_document_delivery')],
            evidence_refs=['source_qa.traces.whole_document'])
        entry['raw_codes'].append(reason)
        entries.append(entry)
    return entries


def payload_window_hits(original, delivered, *, key, scope=None, phase='read'):
    """Compare host payload projections; retain paths/counts, never field values."""
    entries = []
    def visit(before, after, path=()):
        if isinstance(before, dict):
            after = after if isinstance(after, dict) else {}
            for field in ('text', 'content', 'excerpt', 'snippet', 'parent_context', 'quote_text'):
                if isinstance(before.get(field), str):
                    entries.extend(prefix_hit(key=key+'.text', original=len(before[field]),
                        delivered=len(after.get(field) or ''), maximum=len(after.get(field) or ''),
                        scope={**(scope or {}), 'path': list(path+(field,))}, phase=phase))
            for field, value in before.items():
                if field not in {'results', 'items', 'fragments', 'groups', 'sources', 'parent_context', 'data'}:
                    continue
                if isinstance(value, (dict, list)):
                    visit(value, after.get(field), path+(field,))
        elif isinstance(before, list):
            after = after if isinstance(after, list) else []
            entries.extend(prefix_hit(key=key+'.items', original=len(before), delivered=len(after),
                maximum=len(after), scope={**(scope or {}), 'path': list(path)}, phase=phase, unit='objects'))
            for index, item in enumerate(before[:len(after)]):
                visit(item, after[index], path+(index,))
    visit(original, delivered)
    return entries


def review_quote_window(quotes, *, scope, max_chars=None):
    quotes = [str(q) for q in quotes if q]
    selected = [q[:max_chars] if max_chars is not None else q for q in quotes[:6]]
    entries = prefix_hit(key='consistency_review.quotes', original=len(quotes), delivered=len(selected),
        maximum=6, unit='objects', phase='assess', scope=scope, code='result_projection_cap')
    if max_chars is not None:
        for index, quote in enumerate(quotes[:6]):
            entries.extend(prefix_hit(key='consistency_review.quote_chars', original=len(quote),
                delivered=len(selected[index]), maximum=max_chars, phase='assess',
                scope={**scope, 'quote_index': index}, code='result_projection_cap'))
    return dict(quotes=selected, **(dict(limit_hits=entries) if entries else {}))


def candidate_window_hits(candidates, bounded, *, candidate_limit, text_limit):
    entries = prefix_hit(key='answerability.candidates', original=len(candidates), delivered=len(bounded),
        maximum=candidate_limit, phase='assess', unit='objects', code='retrieval_window_cap',
        scope=dict(scope='returned_candidates_only'))
    by_id = {c['candidate_id']: c for c in candidates}
    for candidate in bounded:
        original = by_id[candidate['candidate_id']]
        for field in ('text', 'parent_context'):
            before, after = original.get(field), candidate.get(field)
            if field == 'parent_context':
                before, after = (before or {}).get('text'), (after or {}).get('text')
            entries.extend(prefix_hit(key='answerability.'+field, original=len(str(before or '')),
                delivered=len(str(after or '')), maximum=text_limit, phase='assess', code='retrieval_window_cap',
                scope=dict(candidate_id=candidate['candidate_id'], scope='candidate_prefix_only')))
    return entries


def observe_file_delivery(messages, steps, state):
    """Reconcile unreferenced files only after actual model-input delivery.

    A returned tool value alone cannot clear a gap. Paths are run-local, EOF
    must be observed, and disjoint/tail-only reads cannot prove full coverage.
    """
    import hashlib
    seen = state.setdefault('seen', set())
    files = state.setdefault('files', {})
    for message in messages:
        if message.get('role') != 'tool':
            continue
        content = message.get('content') or ''
        identity = message.get('tool_call_id') or hashlib.sha256(str(content).encode()).hexdigest()
        if identity in seen:
            continue
        seen.add(identity)
        payload = _object(content)
        if payload.get('ok') is not True:
            continue
        if 'command' in payload:
            files.clear()  # A new command may have replaced any writable file.
        for stream in ('stdout', 'stderr'):
            path = payload.get(stream+'_offload_path')
            if path:
                record = files.setdefault(path, dict(ranges=[], total=None))
                record['ranges'].append((0, len(payload.get(stream) or '')))
                record['total'] = payload.get(stream+'_original_chars')
        path, text = payload.get('path'), payload.get('content')
        if path and isinstance(text, str) and 'offset' in payload:
            record = files.setdefault(path, dict(ranges=[], total=None))
            start = payload['offset']
            record['ranges'].append((start, start+len(text)))
            if payload.get('eof') is True and (text or start == 0):
                record['total'] = start+len(text)
    for step in steps:
        for entry in step.get('limit_hits') or []:
            if entry.get('limit_key') not in ('read_file.max_chars', 'sandbox.stdout.max_chars', 'sandbox.stderr.max_chars'):
                continue
            for gap in entry.get('unfinished') or []:
                record = files.get((gap.get('scope_ref') or {}).get('path'))
                if not record or type(record['total']) is not int:
                    continue
                end, total = 0, record['total']
                for start, stop in sorted(record['ranges']):
                    if start > end:
                        break
                    end = max(end, stop)
                if end >= total:
                    entry['effect'] = 'continued'
                    gap.update(known=True, remaining=0, delivered=total)
                else:
                    gap.update(known=True, remaining=total-end, delivered=end,
                        range=dict(start=end, end=total))
