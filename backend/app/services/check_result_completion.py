"""Read-only check-result interpretation. Never write this projection into a sealed report.

Execution success, delivered judgements and evidence quality are independent.
Only persisted denominators can prove coverage; stopping is never that proof.
"""
from __future__ import annotations
import json
import hashlib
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


NO_RESULT_TEXT = '这次没能生成结果，请稍后重新运行'
# The host's own record that nothing a conclusion can rest on was delivered (skill_input owns when).
NO_VERIFIABLE_RESULT = '尚未形成有已交付病历原文或已核验查找范围支持的有效检查结果，未完成检查'


def record_no_usable_result(report):
    """A record report no conclusion may rest on (structure only, any task type).

    A degraded closeout, or no verified fact and the host's no-verifiable-result
    gap. A host-confirmed "not recorded" search never gets that gap, even when cut short.
    """
    if not (isinstance(report, dict) and report.get('encounter_ref') and isinstance(report.get('facts'), list)):
        return False
    if report.get('report_degradation'):
        return True
    verified = any(f.get('record_evidence_status') == 'verified' and f.get('record_refs') for f in report['facts'])
    return not verified and any(
        g.get('code') == 'coverage_incomplete' and g.get('detail_origin') != 'model'
        and str(g.get('detail') or '').endswith(NO_VERIFIABLE_RESULT) for g in report.get('gaps') or [])


CITATION_MISMATCH_TEXT = '部分结论的出处没能对上病历原文，请对照原文核对后再用'
_REMOVED_FACT = re.compile(r'^事实 ?\S+ 的病历原文引用未通过核对')


def _pending(label, reason, *, manual=False):
    # The item's class decides the step: wording never guesses "补资料/重试".
    why = str(reason or '')
    action = ('人工核对' if manual or any(s in why for s in ('权限', '不可查看', '缺少分组号', '范围未判定'))
        else '重新运行')
    return dict(label=str(label or '检查项'), reason=str(reason or '尚未交付结论'),
        next_step=action)


def _model_gap_item(gap):
    """What the model said is still missing: a person checks it once the material is supplied."""
    detail = re.sub(r'[（(]?(?<![A-Za-z0-9_])[a-z][a-z0-9]*(?:_[a-z0-9]+)+(?![A-Za-z0-9_])[)）]?', '',
                    str(gap.get('detail') or ''))
    detail = re.sub(r'[，,、；;\s]+([，,、；;。]|$)', r'\1', detail).strip(' ，,、；;。') or '部分所需材料'
    return _pending('还缺', detail + '（需要补充材料后核对）', manual=True)


def _title(problem):
    # A short handle: the full issue (and its fact markers) is listed in the report itself.
    text = re.sub(r'[（(]?\{fact:[^}]*\}[）)]?', '', str(problem or '')).strip()
    head = re.split(r'[：:，,。；;]', text, maxsplit=1)[0] or text
    return (head[:30] + '…') if len(head) > 30 else (head or '问题提示')


def record_issue_review_item(issue):
    return _pending(_title(issue.get('problem')),
                    '；'.join(issue.get('evidence_floor_reasons') or []) or '问题的部分出处尚未核实',
                    manual=True)


def is_published_record_issue(issue):
    return (issue.get('record_evidence_status') == 'verified'
            and issue.get('basis_status') in ('verified', 'source_verified')
            and issue.get('evidence_floor_verdict') != '需人工')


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


def for_saved_run(row, *, read_writing_excerpt=None):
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
    if (is_check_result(report) or report.get('schema_version') == 'ordinary_file_result/v1'
            or options.get('_table_object_binding') or snapshot.get('_unavailable_references')
            or contract.get('kind') in ('patient_record_report', 'check_items_report', 'check_runner_report')):
        c = derive(report, status=row.get('status'), trace=saved_trace(row), version=snapshot,
            run_id=row.get('run_id'), version_id=row.get('skill_version_id'), read_writing_excerpt=read_writing_excerpt)
    from app.services.runtime_limit_visibility import build_visibility
    visibility = build_visibility(report=report, status=row.get('status'), trace=saved_trace(row),
        frozen=snapshot.get('_runtime_limits'), completion=c, run_id=row.get('run_id'), version=snapshot,
        author=_object(row.get('author_result_json')) or _object(row.get('author_result')),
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
        (report.get('material_coverage') or {}).get('stop_reason'),
        (report.get('record_writing') or {}).get('stop_reason')]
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


QUESTION_SCOPE_NOTE = '这份结果按本次问题整理，其他资料没有全读，如需核对请查看原文。'


def question_scoped_delivery(report, version=None):
    if report.get('schema_version') or report.get('decision'):
        return False
    return (report.get('material_coverage') or {}).get('question_scoped') is True or question_report(report, version)


def material_delivery_missing(report):
    coverage = required_material_coverage(report)
    expected, delivered = coverage.get('expected_count'), coverage.get('delivered_count')
    return type(expected) is int and type(delivered) is int and expected > 0 and delivered < expected


def _blocker_parts(report, version):
    """(model gaps, delivery gaps). Model gaps wait for a person; scoped delivery counts only back them."""
    if isinstance(report.get('record_writing'), dict):
        # This branch has its own complete-source receipt; prepared check
        # material and an empty ledger do not describe its writing obligations.
        return [], []
    model = [_model_gap_item(gap) for gap in report.get('gaps') or []
             if gap.get('code') == 'coverage_incomplete' and gap.get('detail_origin') == 'model']
    delivery = []
    coverage = required_material_coverage(report)
    expected, delivered = coverage.get('expected_count'), coverage.get('delivered_count')
    scoped = question_scoped_delivery(report, version)
    if material_delivery_missing(report) and (model or not scoped):
        scope = '本次必需' if coverage.get('delivery_scope') == 'required' else '已列出'
        why = f'{scope} {expected} 条材料，实际交付 {delivered} 条，尚有 {expected-delivered} 条未交付'
        if scoped:
            why += '；本次按问题读取，模型另自报未查全，需核对其明确缺口'
        delivery.append(_pending('材料交付范围', why))
    return model, delivery


def completion_blockers(report, *, version=None):
    """Negative evidence can downgrade completion; it never proves coverage.

    Counts alone do not make unread default material a question obligation.
    Explicit model gaps and non-scoped delivery gaps remain blockers.
    """
    model, delivery = _blocker_parts(report, version)
    return model + delivery


def _writing_missing_proof(writing, check_id):
    from app.services.material_blocks.record_writing import encoded
    proof = (writing.get('missing_checks') or {}).get(check_id) or {}
    body, reading = proof.get('body') or {}, writing.get('reading') or {}
    return (bool(re.fullmatch(r'S[1-9][0-9]*', str(check_id)))
        and check_id not in (writing.get('sources') or {})
        and proof.get('checked') is True and proof.get('sent') is True
        and body.get('check_id') == check_id and body.get('target') == proof.get('target')
        and bool(proof.get('target')) and bool(writing.get('manifest_id'))
        and body.get('reading_scope') == writing.get('manifest_id')
        and reading.get('manifest_complete') is True and reading.get('source_read_complete') is True
        and not writing_reading_has_gaps(reading)
        and type(reading.get('total_chars')) is int
        and all(reading.get(k) == reading['total_chars'] for k in ('acquired_chars', 'delivered_chars', 'processed_chars'))
        and bool(re.fullmatch(r'sha256:[0-9a-f]{64}', str(proof.get('review_hash') or '')))
        and proof.get('body_hash') == proof.get('sent_hash')
        == hashlib.sha256(encoded(body).encode('utf-8')).hexdigest())


def writing_reading_has_gaps(reading):
    return bool(reading.get('gaps') or reading.get('manifest_gaps') or reading.get('source_table_gaps')
        or (reading.get('manifest') or {}).get('gaps'))


def writing_table_gap_notice(reading):
    from collections import Counter

    counts = Counter(gap['page_no'] for gap in reading.get('source_table_gaps') or [])
    if not counts:
        return None
    locations = ''.join(f"第 {page} 页有{'一' if count == 1 else count}张表未能读取，"
        for page, count in sorted(counts.items()))
    return '本次根据可读取的病历内容整理。' + locations + '请核对原页，或重新上传清晰版本。'


def record_writing_parts(report, version=None, *, run_id=None, version_id=None, read_writing_excerpt=None):
    """Read the host's prose and review receipts, never a model's completion claim."""
    from app.services.material_blocks.record_writing import (
        saved_writing_support_valid, writing_support_contract_present,
        saved_writing_source_audit, writing_source_audit_present, _support_hash, _support_text,
        checkpoint_question_continuation, checkpoint_writing_source_audit,
        writing_checkpoint_present, writing_checkpoint_valid,
        windowed_writing_present, writing_generation_part, SECTION_SHAPE_ERROR, SECTION_SHAPE_MESSAGE,
        DRAFT_EMPTY_MESSAGE, empty_draft_report, citation_tokens,
    )
    from app.services.patient_record_sourceqa_enhanced import (
        CITATION_PARSE_VERSION, writing_heading, writing_table_structure,
    )
    writing = report.get('record_writing') or {}
    support_contract = writing_support_contract_present(writing)
    compact = writing_checkpoint_present(writing)
    source_audit = compact or writing_source_audit_present(writing)
    windowed = windowed_writing_present(writing)
    compact_valid = compact and writing_checkpoint_valid(writing, run_id=run_id,
        version_id=version_id or (version or {}).get('skill_version_id'))
    manifest_hash = _support_hash(writing.get('audit_manifest')) if source_audit and not compact else None
    reading = writing.get('reading') or {}
    if compact and not compact_valid:
        reading = dict(manifest_complete=False)
    if compact:
        def excerpt(alias):
            source = (writing['sources'].get(alias) or {}).get('source')
            return read_writing_excerpt(source) if source else None

        def source_decision(segment, *, recheck_spelling=False):
            return checkpoint_writing_source_audit(segment, valid=compact_valid,
                read_excerpt=excerpt if recheck_spelling and read_writing_excerpt else None)
    else:
        def source_decision(segment, *, recheck_spelling=False):
            return saved_writing_source_audit(writing, segment, manifest_hash=manifest_hash,
                recheck_spelling=recheck_spelling)
    total = reading.get('total_chars')
    reading_complete = (reading.get('source_read_complete') is True
        and reading.get('manifest_complete') is True and type(total) is int and total >= 0
        and all(type(reading.get(k)) is int and reading[k] == total
            for k in ('acquired_chars', 'delivered_chars', 'processed_chars'))
        and not any(reading.get(k) for k in ('pending_acquisition', 'pending_read', 'pending_assessment'))
        and not writing_reading_has_gaps(reading))
    if windowed:
        reading_complete = reading_complete and _writing_window_coverage(writing, reading, compact=compact)
    schema = _object((version or {}).get('output_schema')) or _object((version or {}).get('output_schema_json'))
    shape = (version or {}).get('author_shape')
    if not isinstance(shape, dict):
        shape = schema.get('author_shape')
    records = [s for s in writing.get('sections') or [] if isinstance(s, dict)]
    # Saved runs freeze the shape at the top level; ordinary versions nest it.
    # Only shape-free legacy calls may use delivered sections as a denominator.
    definitions = (shape.get('sections') or []) if isinstance(shape, dict) else [
        dict(key=s.get('key'), title=f'第{n}节') for n, s in enumerate(records, 1)]
    prose = writing.get('prose') if isinstance(writing.get('prose'), str) else ''
    segments = [s for s in writing.get('segments') or [] if isinstance(s, dict)]
    by_id, cursor = {}, 0
    position_ok = writing.get('prose_hash') == hashlib.sha256(prose.encode('utf-8')).hexdigest()
    for segment in segments:
        ident, start, end = (segment.get(k) for k in ('segment_id', 'start', 'end'))
        valid = (ident and ident not in by_id and type(start) is int and type(end) is int
            and start == cursor and start <= end <= len(prose) and segment.get('text') == prose[start:end])
        position_ok = position_ok and bool(valid)
        cursor = end if type(end) is int else cursor
        if ident:
            by_id[ident] = segment
    position_ok = position_ok and cursor == len(prose)
    parts, mapping_gaps = [], []
    if not position_ok:
        mapping_gaps.append('正文位置或覆盖范围尚未核实')
    if writing.get('diagnostics'):
        mapping_gaps.append('正文分节或核对仍有缺口')
    shape_failures = {part.get('section_key') for part in writing.get('generation_parts') or []
        if isinstance(part, dict) and part.get('status') == 'failed' and part.get('error') == SECTION_SHAPE_ERROR}
    empty_drafts = windowed and reading_complete and empty_draft_report(writing)
    not_found = (empty_drafts and total > 0 and writing.get('stop_reason') is None
        and writing.get('completed') is True and writing.get('status') == 'completed'
        and not prose and not segments and not mapping_gaps)
    for definition in definitions:
        key, title = definition.get('key'), definition.get('title') or '章节'
        matches = [s for s in records if s.get('key') == key]
        row = matches[0] if len(matches) == 1 else {}
        problems = [] if len(matches) == 1 else ['章节结果缺失或重复']
        ids = row.get('segment_ids') or []
        selected = [by_id[i] for i in ids if i in by_id]
        start, end = row.get('start'), row.get('end')
        mapped = (position_ok and len(ids) == len(set(ids)) == len(selected)
            and ids == [s.get('segment_id') for s in segments if s.get('section_key') == key]
            and type(start) is int and type(end) is int and 0 <= start <= end <= len(prose)
            and (not selected or (selected[0]['start'] == start and selected[-1]['end'] == end))
            and all(s.get('section_key') == key for s in selected))
        if not mapped:
            problems.append('本节正文位置尚未核实')
        if row.get('title') != title:
            problems.append('章节标题尚未对齐')
        if not_found and row.get('status') == 'not_found' and row.get('completed') is True and not problems:
            parts.append(dict(key=key, title=title, segments=[], claims=[], heading_ids=[], mapping_valid=True,
                completed=True, not_found=True, problems=[], generation_failure=None))
            continue
        continuation_audits = {}
        if compact_valid and mapped and row.get('title') == title and read_writing_excerpt:
            projected = []
            for segment in selected:
                joined = (checkpoint_question_continuation(writing, projected[-1], segment, read_excerpt=excerpt)
                    if projected else None)
                if joined:
                    merged, audit = joined
                    projected[-1] = merged
                    continuation_audits[merged['segment_id']] = audit
                else:
                    projected.append(segment)
            selected = projected
        claims, headings = [], []
        for index, segment in enumerate(selected):
            if segment.get('kind') == 'structure':
                if segment.get('text', '').strip():
                    headings.append(segment['segment_id'])
                continue
            at_line_start = mapped and (segment['start'] == 0 or prose[segment['start'] - 1] in '\n\r')
            at_line_end = mapped and (segment['end'] == len(prose) or prose[segment['end']] in '\n\r'
                or (segment['end'] > segment['start'] and prose[segment['end'] - 1] in '\n\r'))
            table = (mapped and at_line_start and at_line_end and not segment.get('evidence_refs')
                and not segment.get('missing_check_ids')
                and writing_table_structure(segment.get('text', ''), prose[segment['end']:segment['end'] + 4096]))
            heading = table or ((not compact or compact_valid) and at_line_start and at_line_end
                and not segment.get('evidence_refs') and not segment.get('missing_check_ids')
                and writing_heading(segment.get('text', '')) and any(
                    s.get('kind') != 'structure' and s.get('text', '').strip()
                    and not writing_heading(s.get('text', '')) for s in selected[index+1:]))
            if heading and segment.get('kind') != 'heading':
                diagnostics = segment.get('diagnostics') or []
                heading = bool(diagnostics and all(d.get('code') == 'citation_missing' for d in diagnostics))
                if heading and source_audit:
                    audit = source_decision(segment)
                    heading = audit['completed'] and bool(audit['diagnostics']) and all(
                        d.get('code') == 'citation_missing' for d in audit['diagnostics'])
            if heading:
                headings.append(segment['segment_id'])
                continue
            if source_audit:
                audit = continuation_audits.get(segment['segment_id']) or source_decision(segment, recheck_spelling=True)
                disposition = ('blocked' if audit['result'] == 'blocked' else
                    'source_checked' if audit['completed'] and audit['result'] == 'source_available' else 'unreviewed')
                if not audit['completed']:
                    problems.append('有句子的出处检查尚未完成')
                claims.append(dict(segment, projection_status=disposition, reviewed=False,
                    audit_completed=audit['completed'], audit_result=audit['result'],
                    diagnostics=audit['diagnostics'], valid_source_refs=audit['valid_source_refs'],
                    literal_audit=audit.get('literal_audit') or segment.get('literal_audit'),
                    missing_proof_valid=False, citation_bindings_valid=bool(audit['valid_source_refs'])))
                continue
            disposition = segment.get('status')
            receipt = segment.get('review_receipt') or {}
            valid_receipt = (receipt.get('protocol_validated') is True
                and all(receipt.get(k) for k in ('candidate_hash', 'evidence_hash', 'review_hash')))
            scope_refs = None
            if windowed:
                try:
                    part = writing_generation_part(writing, segment)
                    scope_refs = set(part['input_refs'])
                    outside = set(segment['evidence_refs'] + segment['missing_check_ids']) - scope_refs
                    valid_receipt = valid_receipt and not outside
                except (KeyError, TypeError, ValueError):
                    valid_receipt = False
                    scope_refs, outside = set(), set()
                if outside:
                    claims.append(dict(segment, projection_status='blocked', reviewed=False,
                        diagnostics=[dict(code='source_invalid', reason='writing_source_not_in_generation_input',
                            message='本句出处未送达本次成文。')], valid_source_refs=[],
                        missing_proof_valid=False, citation_bindings_valid=False))
                    problems.append(BLOCKED_PROBLEM)
                    continue
            if support_contract:
                valid_receipt = bool(valid_receipt and saved_writing_support_valid(writing, segment))
            diagnostics = [d for d in segment.get('diagnostics') or [] if isinstance(d, dict)]
            classified = bool(diagnostics) and all(d.get('code') in ('detail_unverified', 'support_unestablished')
                and d.get('message') for d in diagnostics)
            aliases = segment.get('evidence_refs') or []
            missing = segment.get('missing_check_ids') or []
            if writing.get('citation_parse_version') == CITATION_PARSE_VERSION:
                written, unknown_marks = citation_tokens(segment.get('text') or '', writing)
            else:
                tokens = re.findall(r'\[([^\]\r\n]+)\]', segment.get('text') or '')
                written = [token for token in tokens if re.fullmatch(r'S[1-9][0-9]*', token)]
                unknown_marks = [token for token in tokens if token not in written]
            written_missing = [ref for ref in written if ref in missing]
            written_sources = [ref for ref in written if ref not in missing]
            proof_pool, source_pool = writing.get('missing_checks') or {}, writing.get('sources') or {}
            missing_proof_valid = all(_writing_missing_proof(writing, ref) for ref in set(missing))
            if missing:
                missing_proof_valid = (missing_proof_valid and valid_receipt
                    and disposition == 'verified' and receipt.get('verdict') == 'supported')
            # Missing canonical sources prevent credit; only the runtime's
            # completed source check can establish a host hard block.
            unknown = any(re.fullmatch(r'S[1-9][0-9]*', ref)
                and ref not in missing and ref not in proof_pool
                and (ref not in source_pool or source_pool[ref].get('source_kind') not in ('record', 'reference', 'run_input')
                    or not isinstance(source_pool[ref].get('source'), dict)
                    or not source_pool[ref]['source'].get('source_ref'))
                for ref in set(aliases + written_sources))
            bindings = (bool(aliases or missing) and not unknown
                and not unknown_marks and not set(aliases).intersection(missing)
                and not any(ref in proof_pool for ref in aliases)
                and set(aliases) == set(written_sources)
                and set(missing) == set(written_missing) and missing_proof_valid)
            reviewed = bindings and valid_receipt and ((disposition == 'verified' and receipt.get('verdict') == 'supported')
                or (disposition == 'flagged' and classified and receipt.get('verdict') in ('unsupported', 'conflict', 'unknown')))
            if not missing_proof_valid or any(d.get('code') == 'absence_unverified' for d in diagnostics):
                disposition, reviewed = 'unreviewed', False
            # Generation checkpoints have not necessarily resolved originals.
            # Preserve host hard blocks; missing canonical data is not itself a completed check.
            if segment.get('status') == 'blocked':
                disposition = 'blocked'
            if disposition == 'blocked':
                problems.append(BLOCKED_PROBLEM)
            elif not reviewed:
                disposition = 'unreviewed'
                problems.append('有句子尚未完成支持关系核对')
            claims.append(dict(segment, projection_status=disposition, reviewed=bool(reviewed),
                missing_proof_valid=missing_proof_valid, citation_bindings_valid=bool(bindings),
                valid_source_refs=[a for a in aliases if scope_refs is None or a in scope_refs]))
        if not claims or not any(s.get('text', '').strip() for s in claims):
            problems.append('本节尚未形成实质正文')
        if source_audit and claims and not any(_support_text(s.get('text', '')) for s in claims):
            problems.append('本节尚未形成实质正文')
        if windowed:
            plan = (writing.get('section_plans') or {}).get(key) or {}
            expected = plan.get('expected')
            generated = sum(p.get('section_key') == key and p.get('status') == 'generated'
                for p in writing.get('generation_parts') or [] if isinstance(p, dict))
            if not generated:
                problems.append('本节未生成')
            elif type(expected) is not int or expected <= 0 or generated != expected:
                problems.append('本节未写完')
        generation_failure = (SECTION_SHAPE_MESSAGE if key in shape_failures else
            DRAFT_EMPTY_MESSAGE if empty_drafts else None)
        if generation_failure:
            problems.append(generation_failure)
        complete = (row.get('completed') is True and row.get('status') == 'completed' and not problems
            and (row.get('audit_completed') is True and row.get('review_completed') is False
                and all(s['audit_completed'] for s in claims) if source_audit else row.get('review_completed') is True))
        parts.append(dict(key=key, title=title, segments=selected, claims=claims, heading_ids=headings, mapping_valid=mapped,
            completed=complete, problems=list(dict.fromkeys(problems)), generation_failure=generation_failure))
    expected_keys = {d.get('key') for d in definitions}
    if any(s.get('key') not in expected_keys for s in records):
        mapping_gaps.append('有结果未能归入作者确认的章节')
    if any(s.get('kind') != 'structure' and s.get('section_key') not in expected_keys for s in segments):
        mapping_gaps.append('有正文未能归入作者确认的章节')
    return reading, reading_complete, parts, mapping_gaps


def _writing_window_coverage(writing, reading, *, compact=False):
    from collections import defaultdict
    from app.services.material_blocks.full_read import union
    from app.services.material_blocks.record_writing import WINDOWED_WRITING_VERSION, _support_hash

    if writing.get('windowed_writing_version') != WINDOWED_WRITING_VERSION:
        return False
    scanned = defaultdict(list)
    flattened = []
    try:
        for index, window in enumerate(writing['draft_windows'], 1):
            if window['index'] != index:
                return False
            if window['status'] != 'processed':
                continue
            if (window['sent'] is not True or window['sent_body_hash'] != window['body_hash']
                    or not window['request_hashes'] or not window['response_hash']
                    or not isinstance(window['drafts'], dict)
                    or window['drafts_hash'] != _support_hash(window['drafts'])):
                return False
            if compact:
                for start, end in window['ranges']:
                    if type(start) is not int or type(end) is not int or not 0 <= start < end <= reading['total_chars']:
                        return False
                    flattened.append((start, end))
            else:
                for interval in window['ranges']:
                    scanned[interval['unit_id']].append([interval['start'], interval['end']])
        navigation = writing.get('navigation_ranges') or []
        if compact:
            for start, end in navigation:
                if type(start) is not int or type(end) is not int or not 0 <= start < end <= reading['total_chars']:
                    return False
                flattened.append((start, end))
            return union(flattened) == [[0, reading['total_chars']]]
        navigation_units = {u['unit_id'] for u in reading['manifest']['units'] if u.get('navigation_only')}
        for interval in navigation:
            if interval['unit_id'] not in navigation_units:
                return False
            scanned[interval['unit_id']].append([interval['start'], interval['end']])
        expected = {u['unit_id']:[[0, u['chars']]] for u in reading['manifest']['units'] if u['chars']}
        return {unit:union(ranges) for unit, ranges in scanned.items()} == expected
    except (KeyError, TypeError, ValueError):
        return False


BLOCKED_PROBLEM = '有句子找不到对应的病历原文，已先隐去'
WRITING_UNREAD_NOTICE = '病历较长，本次只读完了{share}，没读到的部分可能有遗漏；请重新运行或联系管理员。'
WRITING_UNREAD_PREFIX = WRITING_UNREAD_NOTICE.split('{share}')[0]
WRITING_BUDGET_STOP = '病历较长，本次没能全部读完写完；请重新运行或联系管理员。'
WRITING_BUDGET_STOPS = frozenset({'cumulative_input_cap', 'time_cap', 'max_steps', 'model_attempt_cap', 'input_cap'})


def writing_reading_notice(reading):
    """One plain sentence for readers; positions stay in the saved reading for technical details."""
    total, processed = reading.get('total_chars'), reading.get('processed_chars')
    if (reading.get('manifest_complete') is not True or type(total) is not int or type(processed) is not int
            or not 0 <= processed <= total or not total):
        return '这份病历的阅读范围没能核实，没读到的部分可能有遗漏；请重新运行或联系管理员。'
    if processed == total:
        return '已读的病历内容都已整理；无法读取的部分可能有遗漏，请对照原页核对。'
    tenths = min(9, processed * 10 // total)
    share = '不到一成' if tenths < 1 else f'约{tenths}成'
    return WRITING_UNREAD_NOTICE.format(share=share)


def writing_reading_detail(reading):
    from app.services.material_blocks.full_read import union
    from app.services.material_blocks.record_writing import CHECKPOINT_VERSION

    total, delivered, processed = (reading.get(k) for k in ('total_chars', 'delivered_chars', 'processed_chars'))
    if (reading.get('manifest_complete') is not True or not all(type(v) is int for v in (total, delivered, processed))
            or not 0 <= processed <= delivered <= total):
        return '原文阅读范围尚未核实。'
    missing_tables = reading.get('source_table_gaps') or []
    label = '可读原文' if missing_tables else '原文'
    detail = f'{label}共 {total} 字，已整理 {processed} 字，已送达但尚未整理 {delivered - processed} 字，未读 {total - delivered} 字。'
    compact = reading.get('range_encoding') == CHECKPOINT_VERSION
    if compact:
        by_page = reading.get('pending_position_kind') == 'page'
    else:
        units = (reading.get('manifest') or {}).get('units') or []
        by_page = bool(units) and all(type(u.get('page_no')) is int for u in units)
        positions = {u['unit_id']:u['page_no'] if by_page else i for i,u in enumerate(units, 1)}
    unit_label = '页' if by_page else '段原文'
    for key, label in (('pending_read', '未读范围'), ('pending_assessment', '已送达待整理范围')):
        intervals = reading.get(key) or []
        ranges = intervals if compact else union((n,n+1) for interval in intervals
            if (n := positions.get(interval.get('unit_id'))) is not None)
        if ranges:
            listed = '、'.join(f'第 {a} {unit_label}' if b == a+1 else f'第 {a} 至 {b-1} {unit_label}'
                for a,b in ranges)
            detail += f'{label}涉及{listed}。'
    return detail


def writing_has_audited_body(writing_parts):
    """Partial delivery needs a mapped, visible sentence with a usable own source."""
    from app.services.material_blocks.record_writing import _support_text
    from app.services.patient_record_sourceqa_enhanced import writing_heading, writing_without_citations

    def body_sentence(claim):
        refs = claim['valid_source_refs']
        checked = claim.get('audit_completed') is True or (
            claim.get('reviewed') is True and claim.get('citation_bindings_valid') is True)
        if not checked or claim['projection_status'] == 'blocked' or not refs:
            return False
        text = writing_without_citations(claim['text'])
        return any(c.isalnum() for c in _support_text(text)) and not writing_heading(text)

    _, _, parts, mapping_gaps = writing_parts
    return not mapping_gaps and any(part['mapping_valid'] and any(
        body_sentence(claim) for claim in part['claims']) for part in parts)


def writing_partial_scope(writing, reading):
    from app.services.material_blocks.record_writing import WINDOW_PARTIAL_STOPS, windowed_writing_present

    stop = writing.get('stop_reason')
    if reading.get('source_table_gaps') and stop is None:
        return True
    return (windowed_writing_present(writing) and stop in WINDOW_PARTIAL_STOPS
        and writing.get('semantic_review') is False)


def _record_writing_completion(report, *, status=None, trace=None, reason=None, version=None,
                               run_id=None, version_id=None, writing_parts=None, read_writing_excerpt=None):
    from app.services.material_blocks.record_writing import (
        DRAFT_SHAPE_ERROR, DRAFT_EMPTY, DRAFT_EMPTY_MESSAGE, writing_checkpoint_present, writing_source_audit_present,
        windowed_writing_present,
    )
    writing_parts = (writing_parts or
        record_writing_parts(report, version, run_id=run_id, version_id=version_id, read_writing_excerpt=read_writing_excerpt))
    reading, reading_complete, parts, mapping_gaps = writing_parts
    writing = report.get('record_writing') or {}
    source_audit = writing_checkpoint_present(writing) or writing_source_audit_present(writing)
    pending, manual = [], []
    table_notice = writing_table_gap_notice(reading)
    # While the run is still reading, a partial share is progress, not a conclusion; the "运行中" label says enough.
    if not reading_complete and status not in ACTIVE:
        if windowed_writing_present(writing) or reading.get('source_table_gaps'):
            detail = writing_reading_notice(reading)
            if table_notice:
                detail = table_notice + ' ' + detail
        else:
            total, delivered, processed = (reading.get(k) for k in ('total_chars', 'delivered_chars', 'processed_chars'))
            detail = ('原文总范围尚未确认' if reading.get('manifest_complete') is not True else
                f'原文共 {total} 字，实际送达 {delivered} 字，已有效处理 {processed} 字；尚有未读、待处理或无法读取的范围')
        pending.append(_pending('原文阅读', detail))
    if not parts:
        pending.append(_pending('正文整理', '未取得作者确认的章节结果'))
    for part in parts:
        if not part['completed']:
            pending.append(_pending(part['title'], '；'.join(part['problems']) or '本节尚未整理完整'))
    pending.extend(_pending('正文整理', gap) for gap in mapping_gaps)
    claims = [s for part in parts for s in part['claims']]
    from app.services.author_result_service import writing_reader_reason
    for part in parts:
        for segment in part['claims']:
            if source_audit and segment.get('audit_completed') and segment.get('audit_result') in ('needs_check', 'blocked'):
                manual.append(_pending(part['title'], writing_reader_reason(segment), manual=True))
            elif segment['projection_status'] == 'flagged':
                manual.append(_pending(part['title'], '；'.join(d['message'] for d in segment.get('diagnostics') or []
                    if d.get('code') in ('detail_unverified', 'support_unestablished') and d.get('message')), manual=True))
    for resource in (version or {}).get('_unavailable_references') or []:
        manual.append(_pending('资料“' + resource['display_name'] + '”', resource['reason'], manual=True))
    stops = [c for c in _stops(report, trace) if c != 'findings_complete']
    draft_stop_labels = {DRAFT_SHAPE_ERROR: '部分原文整理答复的格式有误，未能整理。', DRAFT_EMPTY: DRAFT_EMPTY_MESSAGE}
    stop_labels = list(dict.fromkeys(draft_stop_labels[c] if c in draft_stop_labels
        else WRITING_BUDGET_STOP if c in WRITING_BUDGET_STOPS else stop_label(c) for c in stops))
    pending.extend(_pending('本次写作', label) for label in stop_labels)
    not_found = bool(parts) and all(part.get('not_found') for part in parts)
    if not not_found and not source_audit and (writing.get('review') or {}).get('status') != 'completed':
        pending.append(_pending('正文复核', '本次正文的支持关系核对尚未完成'))
    if writing.get('completed') is False or writing.get('status') in ('partial', 'incomplete'):
        pending.append(_pending('正文整理', '本次写作尚未完成，已生成正文保留；未核实的句子已就地标注'))
    if reason:
        pending.append(_pending('本次写作', reason))
    if status in FAILED and not pending:
        pending.append(_pending('本次写作', '运行中断，已生成正文保留；未核实的句子已就地标注'))
    state = 'processing' if status in ACTIVE else 'incomplete' if pending else 'complete'
    partial_delivery = (state == 'incomplete' and status not in FAILED and writing.get('partial_delivery') is True
        and writing_partial_scope(writing, reading)
        and writing_has_audited_body(writing_parts))
    label = '运行中' if state == 'processing' else '部分完成' if partial_delivery else '未完成' if state == 'incomplete' else (
        f'已完成，{len(manual)} 处细节待核' if manual else '已完成')
    scope_note = table_notice
    if not_found:
        scope_note = (f'已逐一处理全部 {len(writing["draft_windows"])} 个原文窗口，'
            f'覆盖全文 {reading["total_chars"]} 字。')
    elif not scope_note and windowed_writing_present(writing) and reading.get('source_priority_fallback') is True:
        source_kind = ((reading.get('manifest') or {}).get('identity') or {}).get('source_kind')
        order_label = '原页序' if source_kind == 'pdf' else '原文顺序'
        scope_note = f'原文类别无法可靠识别，本次按{order_label}读取。'
    return dict(state=state, label=label, coverage_known=reading_complete, expected=len(parts) or None,
        scope_note=scope_note, checked=sum(p['completed'] for p in parts), manual_count=len(manual),
        issue_count=None, pending=pending, manual=manual, stop_reasons=stop_labels,
        can_claim_clear=False, record_writing=dict(reading={**reading, 'completed': reading_complete},
            semantic_review=writing.get('semantic_review'),
            **(dict(partial_delivery=True) if partial_delivery else {}),
            sections=dict(expected=len(parts), completed=sum(p['completed'] for p in parts)),
            heading_count=sum(len(p['heading_ids']) for p in parts),
            **({'reading_detail': writing_reading_detail(reading)} if not reading_complete
                and (windowed_writing_present(writing) or reading.get('source_table_gaps')) else {}),
            subheading_count=sum(len([s for s in p['segments'] if s['segment_id'] in p['heading_ids']
                and s.get('kind') != 'structure']) for p in parts),
            segments={key: sum(s['projection_status'] == key for s in claims)
                for key in (('source_checked', 'verified', 'flagged', 'unreviewed', 'blocked') if source_audit
                    else ('verified', 'flagged', 'unreviewed', 'blocked'))},
            judgements=dict(total=None, automatic=None, manual=None, automatic_rate=None)))


def material_gap_notes(gaps, *, scope_unknown=False):
    notes = ['原表行的归属需要核对，请确认编号再运行。'] if scope_unknown else []
    formula_cells = [gap['coordinate'] for gap in gaps if gap.get('coordinate')]
    if formula_cells:
        notes.append('公式值未核对（' + '、'.join(formula_cells) + '），请核对原表或上传已核实的值。')
    return notes


def table_material_coverage(item):
    """Material facts frozen by the partial-table parser."""
    return dict(scope_unknown=bool(item.get('group_unknown')),
                gaps=(item.get('gaps') or []) if 'unreadable_cells' in item else [])


def derive(report=None, *, status=None, trace=None, reason=None, version=None, run_id=None, version_id=None,
           read_writing_excerpt=None, material_coverage=None):
    """Return a display contract, not a new persisted lifecycle state.

    Missing information stays unknown. Caller must perform ACL, identity, seal
    and evidence validation before handing any result to the user.
    """
    report = report or {}
    if isinstance(report.get('record_writing'), dict):
        return _record_writing_completion(report, status=status, trace=trace, reason=reason, version=version,
            run_id=run_id, version_id=version_id, read_writing_excerpt=read_writing_excerpt)
    question = question_report(report, version)
    pending, manual = [], []
    unfinished_reasons = []
    known = False
    has_unreadable_sources = False
    expected = None
    issue_count = done = 0
    interrupted = status in FAILED
    coverage = material_coverage or {}
    gaps = coverage.get('gaps') or (report.get('coverage_snapshot') or {}).get('material_gaps') or []
    for notice in material_gap_notes(gaps, scope_unknown=coverage.get('scope_unknown', False)):
        pending.append(_pending('原表覆盖', notice, manual=True))
        manual.append(_pending('原表覆盖', notice, manual=True))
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
    if schema == 'ordinary_file_result/v1':
        from app.services.tool_runtime.ordinary_file_submission import is_complete, report_gaps, row_review_items

        accounted = report.get('coverage') or {}
        expected, done = accounted.get('expected'), accounted.get('delivered') or 0
        known = type(expected) is int and expected > 0
        has_unreadable_sources = bool(accounted.get('gaps'))
        # Count held cells for a completed row result. The result view separately
        # lists unreadable source locations.
        local = is_complete(report)
        if local and report['shape']['kind'] == 'row':
            manual.extend(_pending(label, notice, manual=True) for label, notice in row_review_items(report))
        else:
            (manual if local else pending).extend(
                _pending('主资料', notice, manual=local) for notice in report_gaps(report))
    elif schema == 'check_items/v1':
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
        page_gaps = report.get('page_gaps') or []
        known, expected = bool(sections or page_gaps), len(sections) + len(page_gaps)
        if not known:
            pending.append(_pending('原文阅读', '本次没有可核对的分段结果'))
        for gap in page_gaps:
            pending.append(_pending('原文阅读', gap['notice'], manual=True))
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
            if not is_published_record_issue(i):
                manual.append(record_issue_review_item(i))
            else:
                issue_count += 1
        # Causes that mean "every item concluded, some on short evidence".
        manual_only = {'degraded_to_manual', 'class_confirmation'}
        from app.services.patient_record_report_presentation import gap_detail
        citation_mismatch = False
        for g in report.get('gaps') or []:
            detail = gap_detail(g)
            if g.get('code') == 'coverage_incomplete' and g.get('detail_origin') == 'model':
                continue  # One shared conservative rule below, including scoped questions.
            # New model explanations are display text, never host coverage annotations.
            host_detail = '' if g.get('detail_origin') == 'model' else detail
            if g.get('code') == 'coverage_incomplete' and _REMOVED_FACT.match(host_detail):
                # A fact whose citation failed was removed; the rest still stands. One plain line for all of them.
                citation_mismatch = True
                continue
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
        if citation_mismatch:
            manual.append(_pending('出处核对', CITATION_MISMATCH_TEXT, manual=True))
    for resource in (version or {}).get('_unavailable_references') or []:
        manual.append(_pending('资料“' + resource['display_name'] + '”',
            resource['reason'] + '；涉及它且缺少其他已核对依据的判断待人工核对', manual=True))
    model_gaps, delivery_gaps = _blocker_parts(report, version)
    manual.extend(model_gaps)
    if not question_scoped_delivery(report, version):
        pending.extend(delivery_gaps)
    if reason:
        pending.append(_pending('本次检查', reason))
    if interrupted and not pending:
        pending.append(_pending('本次检查', '运行中断，未形成完整检查结论'))
    # Record question reports only. A failure says only "no result" when the host has nothing
    # more specific to say (no stop, gap or reason); other result types keep their own wording.
    unexplained_failure = status in ('failed', 'error') and not stops and not manual and not reason
    unusable = (status not in ACTIVE and status not in ('cancelled', 'stopped')
                and (question or question_scoped_delivery(report, version))
                and (record_no_usable_result(report) or unexplained_failure))
    unusable_detail = None
    if unusable:
        unusable_detail = dict(pending=pending, manual=manual,
                               stop_reasons=[stop_label(c) for c in stops if c != 'findings_complete'])
        pending, manual, stops = [_pending('本次运行', NO_RESULT_TEXT)], [], []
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
        '没有可核对的逐项结果，查了哪些还需确认。')
    if coverage.get('scope_unknown'):
        scope_note = '原表行的归属待核对，未纳入应查项数。'
    from app.services.packet_target_selection import SCHEMA as TARGET_SCOPE_SCHEMA
    selection = (report.get('preparation_coverage') or {}).get('target_selection') or {}
    scope_unknown = (selection.get('counts') or {}).get('unknown', 0) if selection.get('schema_version') == TARGET_SCOPE_SCHEMA else 0
    if scope_unknown:
        scope_note = f'有 {scope_unknown} 条记录需人工核对是否属于检查范围。'
    if question_scoped_delivery(report, version) and material_delivery_missing(report):
        scope_note = QUESTION_SCOPE_NOTE
    if unusable:
        scope_note = None  # nothing was produced, so there is no scope to qualify
    from collections import Counter
    return dict(state=state, label=label, coverage_known=known, expected=expected, scope_note=scope_note,
        **(dict(unfinished_reasons=[dict(reason=why, count=count) for why, count in Counter(unfinished_reasons).items()]) if unfinished_reasons else {}),
        **(dict(no_usable_result=unusable_detail) if unusable_detail else {}),
        checked=done, manual_count=len(manual), issue_count=issue_count,
        pending=pending, manual=manual, stop_reasons=[stop_label(c) + ('（各项结论已全部提交）' if after_all_submitted else '')
            for c in stops if c != 'findings_complete'],
        can_claim_clear=state == 'complete' and known and not manual and not has_unreadable_sources
        and not scope_unknown and issue_count == 0)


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
    if c.get('no_usable_result'):
        summary['no_usable_result'] = True  # the reasons stay in the report and detail, not in list rows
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
    coverage = table_material_coverage(item)
    return derive(None if coverage['scope_unknown'] else report, status=state, trace=trace, material_coverage=coverage,
        reason=None if coverage['scope_unknown'] else reason or (None if report or result else '尚未取得可核验报告'))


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
