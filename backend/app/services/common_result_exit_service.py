"""One host result submission boundary; wrappers consume its saved decision.

Readers still own source identity and delivery checks. This module owns the
finding floor and terminal projection, not clinical judgement or execution.
"""
from copy import deepcopy
import hashlib
import hmac
import json

from app.services.evidence_floor_service import (
    apply_evidence_floor, audit_structured_floor, evidence_config,
    original_records, qualify_basis, ITEM_REASONS, REASONS,
)

RULE_CHANGE = '平台底线规则变化：缺少本次已核对依据的判断改为需人工。'
PATIENT_REASONS = {
    **REASONS,
    'basis_unverified': '指南依据未通过病历报告合同核对，需人工核实。',
    'basis_not_found': '本次未找到可核对的指南依据，需人工核实。',
    'record_evidence_partial': '病历事实部分未完整核对，需人工核实。',
    'record_evidence_unverified': '病历事实未通过原文核对，需人工核实。',
    'rule_inconsistent': ITEM_REASONS['rule_inconsistent'],
}


def terminal_status(result, *, cancel_requested=False):
    payload = result if isinstance(result, dict) else {}
    raw_status = str(payload.get('status') or '').strip().lower()
    trace = payload.get('trace') if isinstance(payload.get('trace'), dict) else {}
    if cancel_requested or raw_status == 'cancelled' or trace.get('cancelled'):
        return 'cancelled'
    return 'failed' if raw_status and raw_status != 'success' else 'success'


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), default=str).encode()).hexdigest()


def _body(result, run_id, version_id, input_hash):
    trace = result.get('trace') or {}
    trace = trace.get('agent_trace', trace)
    return dict(run_id=run_id, skill_version_id=version_id, input_hash=input_hash,
        result_hash=_digest({k: result.get(k) for k in ('output', 'output_object')}),
        floor_hash=_digest(trace.get('evidence_floor')))


def seal_submission(result, *, run_id='', version=None, original_input=None):
    """Called only by host executors after source/file gates and formatting."""
    from app.services.knowledge_source_projection_service import _receipt_seal_secret
    body = _body(result, run_id, str((version or {}).get('skill_version_id') or ''), _digest(original_input))
    body['schema_version'] = 'common_result_exit/v1'
    body['seal'] = hmac.new(_receipt_seal_secret(), b'common-result-exit/v1\0' +
        json.dumps(body, sort_keys=True).encode(), hashlib.sha256).hexdigest()
    result.setdefault('trace', {})['result_submission'] = body
    return result


def verify_submission(result, *, run_id, version_id=None, original_input=None, check_input=False):
    from app.services.knowledge_source_projection_service import _receipt_seal_secret
    trace = result.get('trace') or {}
    receipt = trace.get('agent_trace', trace).get('result_submission')
    if not isinstance(receipt, dict) or receipt.get('schema_version') != 'common_result_exit/v1':
        return False
    body = {k: v for k, v in receipt.items() if k != 'seal'}
    expected = hmac.new(_receipt_seal_secret(), b'common-result-exit/v1\0' +
        json.dumps(body, sort_keys=True).encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(str(receipt.get('seal') or ''), expected):
        return False
    if (receipt['run_id'] != run_id
            or (version_id is not None and receipt['skill_version_id'] != version_id)
            or (check_input and receipt['input_hash'] != _digest(original_input))):
        return False
    computed = _body(result, run_id, receipt['skill_version_id'], receipt['input_hash'])
    return receipt['result_hash'] == computed['result_hash'] and receipt['floor_hash'] == computed['floor_hash']


def _item_marker(version):
    from app.services.material_blocks.skill_input import config
    return (config(version or {}).get('table_review_contract') or config(version or {}).get('record_reading_contract')
            or ((version or {}).get('_material_plan_snapshot') or {}).get('record_reading_contract'))


def submission_input(version, fallback, *, conn, run_id):
    """Item reports bind the full frozen input, not the model's display text."""
    from app.services.document_section_organize import section_version
    from app.services.check_runner.contract import declaration as runner_declaration
    from app.services.workspace_material_binding import declaration as workspace_declaration, KEY as MATERIAL_KEY
    if workspace_declaration(version) is not None:
        from contextlib import nullcontext
        from app.core.database import get_conn, loads_json
        from app.services.workspace_material_binding import saved_row

        with nullcontext(conn) if conn is not None else get_conn() as host:
            row = saved_row(host, run_id)
        binding = (loads_json((row or {}).get('options_json'), {}) or {}).get(MATERIAL_KEY) or {}
        return (binding.get('private') or {}).get('manifest')
    if (_item_marker(version) not in ('bound_document_items_v1', 'bound_document_items_per_object_v1', 'frozen_table_items_v1')
            and not section_version(version) and runner_declaration(version or {}) is None):
        return fallback
    from contextlib import nullcontext
    from app.core.database import fetch_one, get_conn, loads_json
    with nullcontext(conn) if conn is not None else get_conn() as host:
        row = fetch_one(host, 'SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,))
    if row is None:
        raise ValueError('check_items_run_input_required')
    return loads_json(row.get('inputs_json'), {})


def _patient_floor(result, version):
    """Translate the existing identity gate's accepted facts/refs, never re-match."""
    report = result.get('output_object')
    if result.get('status') not in ('success', 'cancelled'):
        result['status'] = 'failed'
    if not isinstance(report, dict):
        result.update(status='failed', output='', error='PATIENT_RECORD_REPORT_INVALID')
        return
    facts = {f['fact_id']: f for f in report.get('facts', [])}
    findings = []
    config = evidence_config(version)
    for issue in report.get('issues', []):
        text = '\n'.join(str(issue.get(k) or '') for k in ('problem', 'trigger', 'reasoning', 'recommendation'))
        records = [r for fid in issue.get('fact_ids', []) if fid in facts
            and facts[fid].get('record_evidence_status') == 'verified' for r in facts[fid].get('record_refs', [])]
        sources = issue.get('basis_refs', []) if issue.get('basis_status') == 'source_verified' else []
        # validate_report already checked delivery, identity and literal excerpts.
        # Adopt its two independent decisions; a partial record is not a rejected
        # guideline citation, and report prose must not be matched a second time.
        gaps = []
        if issue.get('basis_status') != 'source_verified':
            gaps.append('basis_not_found' if issue.get('basis_status') == 'not_found' else 'basis_unverified')
        if issue.get('record_evidence_status') != 'verified':
            gaps.append('record_evidence_partial' if issue.get('record_evidence_status') == 'partial'
                        else 'record_evidence_unverified')
        if issue.get('consistency_review'):
            gaps.append('rule_inconsistent')
        finding = dict(conclusion=issue.get('problem', ''), reason=text,
            verdict='需人工' if gaps else '已核对依据', require='source_text',
            basis=[*({'kind': 'kb', **r} for r in sources), *({'kind': 'record', **r} for r in records)],
            gap_reasons=gaps, review_reasons=[PATIENT_REASONS[g] for g in gaps], rejected_citations=[])
        findings.append(finding)
        issue['evidence_floor_verdict'] = finding['verdict']
        issue['evidence_floor_reasons'] = finding['review_reasons']
    if report.get('record_reading_contract') == 'skill_loop_v1':
        downgraded = set()
        for row in report.get('ledger', []):
            if row.get('verdict') in ('not_checked', 'class_confirmation_required'):
                continue
            records = [r for fid in row.get('fact_ids', []) if fid in facts
                and facts[fid].get('record_evidence_status') == 'verified' for r in facts[fid].get('record_refs', [])]
            sources = row.get('basis_refs', []) if row.get('basis_status') == 'source_verified' else []
            text = str(row.get('reason') or '')
            _, gaps = qualify_basis(text, config=config, record=records, source_basis=sources)
            if row.get('record_evidence_status') != 'verified':
                gaps.append('record_evidence_unverified')
            if row.get('basis_status') == 'unverified':
                gaps.append('basis_unverified')
            # Keep the existing completion gate, but ledger states are coverage
            # metadata, not additional clinical judgements in floor.findings.
            row['evidence_floor_verdict'] = '需人工' if gaps else '已核对依据'
            row['evidence_floor_reasons'] = [PATIENT_REASONS[g] for g in gaps]
            if gaps:
                downgraded.add(row['entry_id'])
                row.update(verdict='not_checked', reason='本次已交付依据不足，需人工核对：' + text)
                for dimension in row.get('dimensions', {}).values():
                    if dimension['verdict'] == 'checked':
                        dimension.update(verdict='not_checked', reason='本次已交付依据不足，需人工核对')
        if downgraded:
            report['ledger_status'] = 'partial'
            report['analysis_completion'] = 'partial' if report.get('issues') else 'not_completed'
            for obj in report.get('material_coverage', {}).get('objects', []):
                if obj.get('entry_id', obj.get('object_id')) in downgraded:
                    obj['check_status'] = 'not_checked'
    from app.services.check_result_completion import question_report
    # Completing a question-scoped check is not evidence verification. Keep
    # source rejections/material gaps manual even when its execution completed.
    question_gaps = question_report(report, version) and bool(
        report.get('gaps') or (report.get('material_coverage') or {}).get('needs_manual'))
    floor = dict(schema_version='evidence_floor/v1', findings=findings,
        needs_manual=any(f['gap_reasons'] for f in findings) or
            (report.get('record_reading_contract') == 'skill_loop_v1' and
             (report.get('analysis_completion') in ('partial', 'not_completed') or question_gaps)))
    report['evidence_floor'] = floor
    result.setdefault('trace', {})['evidence_floor'] = floor
    result['evidence_floor_active'] = True
    from app.services.patient_record_result_contract import render_report
    if {'facts', 'unreferenced_issue_count', 'ledger', 'ledger_status'} <= report.keys():
        result['output'] = render_report(report)
    elif floor['needs_manual']:
        result['output'] = '【需人工】' + str(result.get('output') or '')


def submit_result(result, *, version=None, original_input=None, registry=None, refs=None,
                  sources=None, run_id='', rejected_claims=(), source_required=None, allow_source_markers=False, item_accumulator=None, item_stop_reason=None,
                  check_runner_binding=None, check_runner_object=None, decision_session=None, read_windows=()):
    """All early exits pass here before the final decision-bearing seal."""
    from app.services.workspace_material_binding import provider

    if claimed := provider(version):
        return claimed[0].accept_runtime_result(result, version=version, run_id=run_id, original_input=original_input)
    from app.services.decision_rules_lifecycle import declaration, version_fingerprint
    rule = declaration(version or {})
    if rule is not None and decision_session is None:
        obj = result.get('output_object')
        decision = obj.get('decision') if isinstance(obj, dict) else None
        if (isinstance(decision, dict) and decision.get('rules_hash') == rule['sha256']
                and decision.get('version_hash') == version_fingerprint(version)
                and verify_submission(result, run_id=run_id, version_id=version.get('skill_version_id'))):
            # A second terminal writer adopts the host calculation, never model prose.
            result = deepcopy(result)
            result['decision_active'] = True
            return seal_submission(result, run_id=run_id, version=version, original_input=original_input)
    result = _submit_result(result, version=version, original_input=original_input, registry=registry,
        refs=refs, sources=sources, run_id=run_id, rejected_claims=rejected_claims,
        source_required=source_required, allow_source_markers=allow_source_markers, item_accumulator=item_accumulator, item_stop_reason=item_stop_reason,
        check_runner_binding=check_runner_binding, check_runner_object=check_runner_object, read_windows=read_windows)
    if rule is None:
        return result
    from app.services.decision_runtime_service import DecisionSession, attach_decision
    if decision_session is None:
        # A model that omitted the tool still gets a deterministic unknown result.
        decision_session = DecisionSession(version, run_id=run_id)
    if decision_session.run_id != run_id or decision_session.version != version:
        raise ValueError('评分事实与本次运行不一致')
    result = attach_decision(result, decision_session)
    return seal_submission(result, run_id=run_id, version=version, original_input=original_input)


def _submit_result(result, *, version=None, original_input=None, registry=None, refs=None,
                  sources=None, run_id='', rejected_claims=(), source_required=None, allow_source_markers=False, item_accumulator=None, item_stop_reason=None,
                  check_runner_binding=None, check_runner_object=None, read_windows=()):
    """Submit normal, budget, recovered or failed output before it is published.

    Existing file/completion gates run before final sealing; their failures are
    preserved. A saved host floor is authoritative and is never quote-matched twice.
    """
    result = deepcopy(result)
    from app.services.check_runner import contract as runner_contract, report as runner_report
    runner = runner_contract.declaration(version or {})
    value = result.get('output_object')
    if runner is not None or isinstance(value, dict) and value.get('schema_version') == runner_contract.SCHEMA:
        if runner is None:
            raise ValueError('check_runner_declaration_required')
        if isinstance(value, dict) and value.get('kind') == 'trial':
            from app.services.check_runner import validate_trial_submission
            validate_trial_submission(result, version=version, run_id=run_id,
                original_input=original_input, check_input=True)
            return result
        if value is None and terminal_status(result) in ('failed', 'cancelled'):
            result.setdefault('trace', {})['evidence_floor'] = dict(schema_version='evidence_floor/v1', findings=[], needs_manual=True)
            return seal_submission(result, run_id=run_id, version=version, original_input=original_input)
        if check_runner_binding is None:
            runner_report.validate_submission(result, version=version, run_id=run_id,
                original_input=original_input, check_input=True)
            result.update(check_runner_report_active=True, evidence_floor_active=True)
            return result
        if (check_runner_binding['run_id'] != run_id
                or check_runner_binding['skill_version_id'] != version.get('skill_version_id')):
            raise ValueError('check_runner_report_binding_invalid')
        if (check_runner_object is None or check_runner_binding != runner_report.binding_for(
                run_id=run_id, version_id=version.get('skill_version_id'), obj=check_runner_object)):
            raise ValueError('check_runner_report_input_hash_invalid')
        runner_report.validate_report(value, binding=check_runner_binding)
        runner_report.validate_declaration(value, runner)
        floor = runner_report.evidence_floor(value)
        result.setdefault('trace', {})['evidence_floor'] = floor
        result.update(output=json.dumps(value, ensure_ascii=False), check_runner_report_active=True,
            evidence_floor_active=True, verification_status='needs_manual' if floor['needs_manual'] else 'verified')
        result['status'] = ('cancelled' if terminal_status(result) == 'cancelled' else
                            'failed' if value['completion']['technical_incomplete'] else terminal_status(result))
        if result['status'] == 'failed': result.setdefault('error_stage', 'check_runner_incomplete')
        return seal_submission(result, run_id=run_id, version=version, original_input=original_input)
    from app.services.check_items_contract import declaration, SCHEMA, render, validate_saved
    if (_item_marker(version) in ('bound_document_items_v1', 'bound_document_items_per_object_v1', 'frozen_table_items_v1')
            and item_accumulator is None and terminal_status(result) == 'failed' and result.get('output_object') is None):
        # A fatal run still needs durable error/audit writeback, never a valid item report.
        trace=result.setdefault('trace',{})
        if not isinstance(trace,dict):
            trace={'steps':trace};result['trace']=trace
        trace['evidence_floor']=dict(schema_version='evidence_floor/v1',findings=[],needs_manual=True)
        result.setdefault('output', '')
        result.update(status='failed',patient_record_report_active=False,evidence_floor_active=False,verification_status='needs_manual')
        return seal_submission(result,run_id=run_id,version=version,original_input=original_input)
    contract = declaration(version)
    is_items = contract is not None or (isinstance(result.get('output_object'),dict) and result['output_object'].get('schema_version') == SCHEMA)
    if is_items:
        if item_accumulator is None:
            if not verify_submission(result,run_id=run_id,version_id=(version or {}).get('skill_version_id'),original_input=original_input,check_input=True):
                exc = ValueError('check_items_host_submission_required')
                exc.partial_trace = deepcopy(result.get('trace') or {})
                raise exc
            validate_saved(result['output_object'])
            return result
        report,floor = item_accumulator.finish(getattr(item_accumulator,'item_final_ack',result.get('output')),
            reason=item_stop_reason or getattr(item_accumulator,'item_final_stop_reason',None))
        validate_saved(report,snapshot=item_accumulator.item_snapshot)
        table_domain = report.get('table_review_contract') == 'frozen_table_items_v1'
        result.update(output=render(report),output_object=report,patient_record_report_active=not table_domain,evidence_floor_active=True)
        result.setdefault('trace',{}).update(evidence_floor=deepcopy(floor),
            check_items_snapshot=deepcopy(item_accumulator.item_snapshot),
            document_delivery_snapshot=item_accumulator.registry.export_delivery_windows(),
            patient_record_report=dict(step='check_items_contract',status='success'))
        from app.services.material_blocks.supplements import PRIVATE_KEY, private_area
        if not table_domain and item_accumulator.item_input.conn is not None:
            result['trace'][PRIVATE_KEY]=private_area(item_accumulator.item_input.delivery,item_accumulator.item_input.conn,run_id)
        warnings = result.setdefault('warnings', [])
        warnings.extend(w for w in item_accumulator.warnings if w not in warnings)
        result['verification_status']='needs_manual' if floor['needs_manual'] else 'verified'
        result['status']=terminal_status(result)
        return seal_submission(result,run_id=run_id,version=version,original_input=original_input)
    if registry is not None and run_id and registry.run_id != run_id:
        sources = []
    trace = result.get('trace')
    if not isinstance(trace, dict):
        trace = {'steps': trace} if isinstance(trace, list) else {}
        result['trace'] = trace
    from app.services.structured_table_result_service import table_contract, qualify_table_submission
    if table_contract(version) and 'evidence_floor' not in trace:
        served = sources
        if served is not None:
            served = [s for s in served if s.get('origin_run_id') == run_id]
        table, floor = qualify_table_submission(result.get('output'), registry=registry, sources=served, run_id=run_id,
            reason=trace.get('table_output_stop_reason'), reading_progress=trace.get('reading_progress', []))
        result.update(output=json.dumps(table, ensure_ascii=False), output_object=table, evidence_floor_active=True)
        trace['evidence_floor'] = floor
        if table['completion']['notice']:
            result.setdefault('warnings', []).append(table['completion']['notice'])
        if registry is not None:
            from app.services.evidence_floor_service import delivered_sources
            trace.setdefault('knowledge_grounding_audit', {})['served_sources'] = delivered_sources(registry)
    elif result.get('patient_record_report_active') and 'evidence_floor' not in trace:
        _patient_floor(result, version)
    elif 'evidence_floor' not in trace:
        # Persisted sources must belong to this execution. Live registries have
        # already enforced their own run/registry identity in delivered_sources.
        if sources is not None:
            sources = [s for s in sources if s.get('origin_run_id') == (run_id or getattr(registry, 'run_id', ''))]
        result = apply_evidence_floor(result, version=version, original_input=original_input,
            registry=registry, refs=refs, sources=sources, run_id=run_id,
            rejected_claims=rejected_claims, source_required=source_required, allow_source_markers=allow_source_markers,
            read_windows=read_windows)
        obj = result.get('output_object')
        if isinstance(obj, (dict, list)) and not (isinstance(obj, dict) and obj.get('schema_version') == 'evidence_floor/v1'):
            from app.services.evidence_floor_service import delivered_sources
            obj, floor = audit_structured_floor(obj, version=version, records=original_records(original_input),
                sources=sources if sources is not None else delivered_sources(registry, refs),
                run_id=run_id, rejected_claims=rejected_claims)
            result['output_object'] = obj
            if floor['findings']:
                prior = result.setdefault('trace', {}).setdefault('evidence_floor', floor)
                if prior is not floor:
                    prior['findings'].extend(floor['findings'])
                    prior['needs_manual'] |= floor['needs_manual']
                result['evidence_floor_active'] = True
    floor = result.setdefault('trace', {}).setdefault('evidence_floor', dict(
        schema_version='evidence_floor/v1', findings=[], needs_manual=False))
    if floor.get('needs_manual'):
        floor['rule_change'] = RULE_CHANGE
        warnings = result.setdefault('warnings', [])
        if RULE_CHANGE not in warnings:
            warnings.append(RULE_CHANGE)
        if result.get('patient_record_report_active') and isinstance(result.get('output_object'), dict):
            result['output_object']['platform_rule_change'] = RULE_CHANGE
            if RULE_CHANGE not in result['output']:
                result['output'] += '\n' + RULE_CHANGE
    result['verification_status'] = ('needs_manual' if floor.get('needs_manual') else
        'verified' if floor.get('findings') else 'not_applicable')
    result['status'] = terminal_status(result)
    return seal_submission(result, run_id=run_id or getattr(registry, 'run_id', ''),
        version=version, original_input=original_input)


def adopt_child_result(child, *, run_id, version_id=None, parent_version=None, original_input=None, check_input=False):
    """Adopt host data after the caller checks persisted child/parent ownership.

    Historical host floors remain usable; no new execution can omit submission.
    A wrapper may tighten a requirement without re-evaluating any quote.
    """
    result = deepcopy(child)
    trace = result.get('trace') or {}
    trace = trace.get('agent_trace', trace)
    if isinstance(result.get('output_object'), dict) and result['output_object'].get('schema_version') == 'check_runner/v1':
        from app.services.check_runner import report
        if not verify_submission(result, run_id=run_id, version_id=version_id, original_input=original_input, check_input=check_input):
            raise ValueError('child_result_submission_invalid')
        value = result['output_object']
        binding = value['binding']
        if binding['run_id'] != run_id or version_id is not None and binding['skill_version_id'] != version_id:
            raise ValueError('child_result_submission_invalid')
        report.validate_report(value, binding=binding)
        if trace.get('evidence_floor') != report.evidence_floor(value):
            raise ValueError('child_result_floor_mismatch')
        return result
    if 'result_submission' in trace and not verify_submission(result, run_id=run_id, version_id=version_id,original_input=original_input,check_input=check_input):
        raise ValueError('child_result_submission_invalid')
    if isinstance(result.get('output_object'),dict) and result['output_object'].get('schema_version') == 'check_items/v1':
        from app.services.check_items_contract import validate_saved
        if not verify_submission(result,run_id=run_id,version_id=version_id,original_input=original_input,check_input=check_input):
            raise ValueError('child_result_submission_invalid')
        validate_saved(result['output_object'])
        if result['output_object']['evidence_floor'] != trace.get('evidence_floor'):
            raise ValueError('child_result_floor_mismatch')
        # Explicit parent requirements add composition gaps; the signed child stays unchanged.
        from app.services.check_items_contract import parent_item_gaps
        extra=parent_item_gaps(result['output_object'],parent_version)
        if extra['findings']:
            result['wrapper_evidence_floor']=extra
            result['verification_status']='needs_manual'
        return result
    floor = trace.get('evidence_floor')
    if not isinstance(floor, dict) or floor.get('schema_version') != 'evidence_floor/v1':
        raise ValueError('child_result_submission_missing')
    if not isinstance(floor.get('findings'), list) or not isinstance(floor.get('needs_manual'), bool):
        raise ValueError('child_result_submission_invalid')
    for finding in floor['findings']:
        if (not isinstance(finding, dict) or finding.get('verdict') not in ('已核对依据', '需人工')
                or not isinstance(finding.get('reason'), str)
                or not isinstance(finding.get('conclusion'), str)
                or any(not isinstance(finding.get(k), list) for k in
                       ('basis', 'gap_reasons', 'review_reasons', 'rejected_citations'))):
            raise ValueError('child_result_submission_invalid')
        text = finding['reason']
        source_only = any(e['require'] == 'source_text' and e['item'] in text
            for e in evidence_config(parent_version).get('evidence_requirements', []))
        if source_only and finding.get('require') != 'derived':
            finding['require'] = 'source_text'
            if not any(b.get('kind') == 'kb' for b in finding.get('basis', [])):
                finding['verdict'] = '需人工'
                if 'source_text_required' not in finding['gap_reasons']:
                    finding['gap_reasons'].append('source_text_required')
                    finding['review_reasons'].append(REASONS['source_text_required'])
                    result['output'] = '【需人工】' + str(result.get('output') or '')
                floor['needs_manual'] = True
    items = [f for f in floor['findings'] if f.get('derived_from') != 'item_judgements']
    if not any(not f['gap_reasons'] for f in items):
        for summary in floor['findings']:
            if summary.get('derived_from') == 'item_judgements' and 'summary_unsupported' not in summary['gap_reasons']:
                summary['gap_reasons'].append('summary_unsupported')
                summary['review_reasons'].append(REASONS['summary_unsupported'])
                summary['verdict'] = '需人工'
                floor['needs_manual'] = True
    if floor['needs_manual']:
        floor['rule_change'] = RULE_CHANGE
        if RULE_CHANGE not in result.setdefault('warnings', []):
            result['warnings'].append(RULE_CHANGE)
    if isinstance(result.get('output_object'), dict) and result['output_object'].get('schema_version') == 'evidence_floor/v1':
        result['output_object'] = deepcopy(floor)
    result['verification_status'] = 'needs_manual' if floor['needs_manual'] else 'verified' if floor['findings'] else 'not_applicable'
    result['trace'] = trace
    result['evidence_floor_active'] = bool(floor['findings'] or floor['needs_manual'])
    return result


def inherit_floors(result, floors):
    """A composition projects host decisions; it does not match quotes again."""
    if floors:
        findings = [deepcopy(f) for floor in floors for f in floor['findings']]
        result.setdefault('trace', {})['evidence_floor'] = dict(
            schema_version='evidence_floor/v1', findings=findings,
            needs_manual=any(floor.get('needs_manual') for floor in floors) or any(f['gap_reasons'] for f in findings))
        notes = [deepcopy(note) for floor in floors for note in floor.get('summary_notes', [])]
        if notes:
            result['trace']['evidence_floor']['summary_notes'] = notes
        result['evidence_floor_active'] = bool(findings or result['trace']['evidence_floor']['needs_manual'])
    return result


def submit_legacy_review(analysis, *, run_id, version=None, original_input=None):
    """Adapter for the graph's existing bind_evidence/guardrail decisions."""
    from app.graph.evidence_utils import is_valid_evidence_item, normalize_evidence_source_scope
    analysis = deepcopy(analysis)
    findings = []
    for item in analysis.get('findings', []):
        basis = [dict(kind='kb' if normalize_evidence_source_scope(e) == 'kb' else 'record', **e)
            for e in item.get('evidence', []) if is_valid_evidence_item(e)]
        gaps = ['citation_rejected'] if item.get('blocked') else []
        if not basis:
            gaps.append('basis_missing')
        finding = dict(conclusion=str(item.get('finding_type') or ''),
            reason=str(item.get('reasoning_path') or ''), verdict='需人工' if gaps else '已核对依据',
            require='record', basis=basis, gap_reasons=gaps,
            review_reasons=[REASONS[g] for g in gaps], rejected_citations=[])
        item['evidence_floor_verdict'] = finding['verdict']
        findings.append(finding)
    floor = dict(schema_version='evidence_floor/v1', findings=findings,
        needs_manual=any(f['gap_reasons'] for f in findings))
    if floor['needs_manual']:
        analysis['manual_review_recommended'] = True
        analysis['platform_rule_change'] = RULE_CHANGE
    analysis['evidence_floor'] = floor
    result = submit_result({'output': '', 'output_object': analysis,
        'trace': {'evidence_floor': floor}}, run_id=run_id, version=version, original_input=original_input)
    analysis = result['output_object']
    analysis['result_submission'] = result['trace']['result_submission']
    return analysis


def adopted_floor(result):
    """Composition floor, with child originals still covered by their own seal."""
    trace=result.get('trace') or {}
    floor=deepcopy(trace.get('agent_trace',trace)['evidence_floor'])
    extra=result.get('wrapper_evidence_floor') or {}
    floor['findings'].extend(deepcopy(extra.get('findings',[])))
    floor['needs_manual'] |= bool(extra.get('needs_manual'))
    return floor
