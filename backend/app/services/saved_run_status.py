"""Shared read projection for run lists and the authorized formal detail."""

from app.core.database import fetch_all, loads_json
from app.services.check_result_completion import (
    ACTIVE, FAILED, derive, is_published_record_issue, question_report, record_issue_review_item, saved_trace,
)
from app.services.result_display import report_status_overrides
from app.services.run_result_status_projection import (
    classify_run_result, get_run_result_status_key, project_batch_result_facts, project_run_result_facts, run_status_labels,
)


def _object(value):
    parsed = loads_json(value, {})
    return parsed if isinstance(parsed, dict) else {}


def _bound_record(row, report):
    return bool(row.get('record_version_id') and report.get('encounter_ref') == {
        'encounter_id': row.get('encounter_id'), 'version_id': row['record_version_id'],
    })


def _unfinished_summary(status, completion=None, error_stage=None):
    from app.services.skill_result_view_service import completion_reason_summary, first_completion_reason

    if reason := first_completion_reason(completion or {}):
        return completion_reason_summary(reason)[:100]
    if status == 'cancelled':
        return '本次运行已停止'
    if error_stage in ('preparation', 'prepare'):
        return '所需材料尚未准备好'
    if status in FAILED or status == 'partial_failed':
        return '处理过程中出错，打开结果可查看详情'
    return '还有内容没处理完'


def project_verified_report(status, kind, report, *, trace, version=None, object_label=None, author_completion=None):
    from app.services.skill_result_view_service import representative_report_item

    ledger = report
    if report.get('evidence_policy') == 'layered_evidence/v1':
        # Raw answers remain available for review; only adopted results can publish findings.
        report = {**report, 'items': [item if item['adoption_status'] == 'adopted'
            else {**item, 'completion_state': 'not_checked'} for item in report['items']]}
    completion = derive(report, status=status, trace=trace, version=version)
    if kind == 'other' and author_completion is not None:
        # A record question's summary was saved at run end; the live reading of the same report is current.
        author_completion = {**author_completion, 'state': completion['state'], 'manual_count': completion['manual_count']}
    if not completion['expected'] or (
        (report.get('object_scope') or {}).get('mode') == 'scope_first/v1'
        and (report.get('completion') or {}).get('assessed_pairs') == 0
    ):
        completion['can_claim_clear'] = False
    facts = project_run_result_facts(status, kind, completion=completion,
                                    has_published_issues=bool(completion['issue_count']), author_completion=author_completion)
    if kind == 'check' and (labels := report_status_overrides(report)):
        facts['labels'] = run_status_labels(labels)
    summary = None
    if facts['state'] == 'incomplete' and not facts['has_issues']:
        summary = _unfinished_summary(status, completion)
    elif ledger.get('schema_version') in ('check_items/v1', 'check_runner/v1'):
        code = 'issue' if facts['has_issues'] else 'manual_required'
        summary = representative_report_item(ledger, code, object_label)
    elif kind == 'check' and report.get('encounter_ref'):
        if facts['has_issues']:
            summary = next((record_issue_review_item(issue)['label'] for issue in report.get('issues') or []
                            if is_published_record_issue(issue)), None)
        elif facts['needs_manual']:
            summary = next((item['label'] for item in completion['manual']), None)
    if summary:
        facts['summary'] = summary
    return facts


def _project_saved_run(row):
    if row.get('writing_partial_delivery') is True:
        facts = project_run_result_facts(row['status'], 'other', completion={'state': 'incomplete'})
        return {**facts, 'summary': _unfinished_summary(row['status'])}

    version = _object(row.get('skill_version_snapshot_json'))
    material = _object(version.get('_material_plan_snapshot'))
    schema = (_object(material.get('output_schema')) or _object(version.get('output_schema'))
              or _object(version.get('output_schema_json')) or _object(row.get('output_schema_json')))
    contract = _object(schema.get('result_contract'))
    report = _object(row.get('output_object_json'))
    declared_kind = None
    if _object(material.get('creation_intent')).get('kind') == 'writing':
        declared_kind = 'other'
    elif material.get('record_reading_contract') in ('bound_document_items_v1', 'bound_document_items_per_object_v1'):
        declared_kind = 'check'
    elif not report and (contract.get('kind') in ('text', 'json', 'file') or (
            _object(material.get('plan')) and classify_run_result(contract) == 'unknown'
            and question_report({'encounter_ref': True}, version))):
        declared_kind = 'other'
    if row['is_batch']:
        facts = project_batch_result_facts(row['status'], classify_run_result(contract, declared_kind=declared_kind), [])
        if facts['kind'] == 'check' and (labels := (contract.get('display') or {}).get('labels')):
            facts['labels'] = run_status_labels(labels)
        return facts

    kind = classify_run_result(contract, report, declared_kind=declared_kind, version=version)
    if kind == 'unknown' and (row.get('is_floor_report') or contract.get('kind') in ('text', 'json', 'file')):
        kind = 'other'
    author_completion = None
    if kind == 'other' and row.get('has_author_result'):
        author_completion = _object(row.get('completion_summary_json'))
        author_completion['needs_manual'] = row.get('author_needs_manual') is True
    # An author result's own saved completion says when nothing usable was finished.
    saved = {'state': 'incomplete'} if (author_completion or {}).get('state') == 'incomplete' else None
    fallback = project_run_result_facts(row['status'], kind, completion=saved, author_completion=author_completion)
    if kind == 'check' and (labels := (contract.get('display') or {}).get('labels')):
        fallback['labels'] = run_status_labels(labels)
    if fallback['state'] == 'incomplete':
        fallback['summary'] = _unfinished_summary(row['status'], error_stage=row.get('error_stage'))
    record_question = kind == 'other' and question_report(report, version)
    if (kind != 'check' and not record_question) or not report or row['status'] in ACTIVE or not row.get('skill_version_id'):
        return fallback

    try:
        from app.services.common_result_exit_service import verify_submission
        trace = saved_trace(row)
        result = dict(output=row['output'], output_object=report, trace=trace)
        item_ledger = report.get('schema_version') in ('check_items/v1', 'check_runner/v1')
        if not verify_submission(result, run_id=row['run_id'], version_id=row['skill_version_id'],
                                 original_input=_object(row.get('inputs_json')) if item_ledger else None,
                                 check_input=item_ledger):
            return fallback

        agent = trace.get('agent_trace') or trace
        if report.get('schema_version') == 'check_items/v1':
            from app.services.check_items_contract import validate_saved
            validate_saved(report)
            coverage = report['coverage_snapshot']
            if (coverage.get('run_id') != row['run_id'] or coverage.get('skill_version_id') != row['skill_version_id']
                    or report.get('record_reading_contract') and not _bound_record(row, report)
                    or report['evidence_floor'] != agent.get('evidence_floor')):
                return fallback
        elif report.get('schema_version') == 'check_runner/v1':
            from app.services.check_runner import report as check_runner
            binding = report.get('binding') or {}
            if (binding.get('run_id'), binding.get('skill_version_id')) != (row['run_id'], row['skill_version_id']):
                return fallback
            check_runner.validate_report(report, binding=binding)
            if check_runner.evidence_floor(report) != agent.get('evidence_floor'):
                return fallback
        else:
            # Non-ledger record writers bind their source identity in the approved
            # patient record report. A rule score has its own author-defined meaning.
            gate = agent.get('patient_record_report') or {}
            if (report.get('decision') or not _bound_record(row, report)
                    or gate.get('step') != 'patient_record_result_contract' or gate.get('status') != 'success'
                    or report.get('record_evidence_status') not in ('verified', 'partial', 'not_found')
                    or gate.get('record_evidence_status') != report['record_evidence_status']):
                return fallback

        return project_verified_report(row['status'], kind, report, trace=trace, version=version,
                                       author_completion=author_completion)
    except (ValueError, KeyError, TypeError, AttributeError):
        # A saved row that fails proof contributes only its execution state.
        return fallback


def read_authorized_run_status_facts(conn, authorized_run_ids):
    """Fetch once, only after authorization and paging. Never return a proof payload."""
    if not authorized_run_ids:
        return {}
    # Current check ledgers serialize schema_version first. Record reports put
    # encounter_ref first and have a real record binding. The prefix is a read
    # guard, not proof; Python checks the full schema, seal and binding.
    # A terminal row without a host submission receipt cannot publish facts.
    # Check for that marker before transferring its potentially large report.
    # On interruption, only a possible issue can outrank execution state.
    interrupted = sorted(FAILED | {'partial_failed', 'interrupted'})
    rows = fetch_all(conn, r"""
        WITH candidates AS MATERIALIZED (
            SELECT r.run_id, r.status, r.error_stage, r.skill_version_id, r.skill_id, r.skill_version_snapshot_json,
                b.encounter_id, b.version_id AS record_version_id,
                substring(r.output_object_json from 1 for 100) ~
                    '^[[:space:]]*[{][[:space:]]*"schema_version"[[:space:]]*:[[:space:]]*"evidence_floor/v1"' AS is_floor_report,
                CASE WHEN (strpos(COALESCE(r.inputs_json, ''), '"_batch_check"') > 0
                       OR strpos(COALESCE(r.inputs_json, ''), '"_table_review"') > 0)
                       AND r.inputs_json IS JSON OBJECT
                     THEN COALESCE(json_typeof(r.inputs_json::json -> '_batch_check') = 'object', false)
                       OR COALESCE(json_typeof(r.inputs_json::json -> '_table_review') = 'object', false)
                     ELSE false END AS is_batch,
                COALESCE(substring(r.author_result_json from 1 for 100) ~
                    '^[[:space:]]*[{][[:space:]]*"schema"[[:space:]]*:[[:space:]]*"author_result/v1"', false)
                    AS has_author_result,
                r.status <> ALL(%s)
                AND NOT CASE WHEN r.skill_version_snapshot_json IS JSON OBJECT
                    THEN COALESCE(r.skill_version_snapshot_json::json #>>
                         '{_material_plan_snapshot,creation_intent,kind}' = 'writing', false)
                    ELSE false END
                AND (strpos(COALESCE(r.trace_json, ''), '"result_submission"') > 0
                     OR strpos(COALESCE(r.agent_trace_json, ''), '"result_submission"') > 0)
                AND CASE
                    WHEN substring(r.output_object_json from 1 for 100) ~
                         '^[[:space:]]*[{][[:space:]]*"schema_version"[[:space:]]*:[[:space:]]*"check_(items|runner)/v1"'
                    THEN r.status <> ALL(%s) OR r.output_object_json ~
                         '"(conclusion_code|code)"[[:space:]]*:[[:space:]]*"issue"'
                    WHEN b.run_id IS NOT NULL AND substring(r.output_object_json from 1 for 100) ~
                         '^[[:space:]]*[{][[:space:]]*"encounter_ref"[[:space:]]*:'
                    THEN r.status <> ALL(%s) OR r.output_object_json ~ '"issues"[[:space:]]*:[[:space:]]*\[[[:space:]]*[{]'
                    ELSE false END AS has_report
              FROM general_runs r
              LEFT JOIN encounter_run_bindings b ON b.run_id = r.run_id
             WHERE r.run_id = ANY(%s)
        )
        SELECT c.*, v.output_schema_json,
               a.state = 'manual_required' AND a.organized IS DISTINCT FROM 'false' AS author_needs_manual,
               CASE WHEN NOT c.is_batch AND c.status = 'success' AND r.completion_state = 'incomplete'
                          AND strpos(COALESCE(r.completion_summary_json, ''), '"partial_delivery"') > 0
                          AND r.completion_summary_json IS JSON OBJECT
                    THEN (r.completion_summary_json::json #> '{record_writing,partial_delivery}')::text = 'true'
                    ELSE false END AS writing_partial_delivery,
               CASE WHEN NOT c.is_batch AND c.has_author_result
                    THEN r.completion_summary_json END AS completion_summary_json,
               CASE WHEN c.has_report AND NOT c.is_batch THEN r.output END AS output,
               CASE WHEN c.has_report AND NOT c.is_batch THEN r.output_object_json END AS output_object_json,
               CASE WHEN c.has_report AND NOT c.is_batch THEN r.inputs_json END AS inputs_json,
               CASE WHEN c.has_report AND NOT c.is_batch THEN r.trace_json END AS trace_json,
               CASE WHEN c.has_report AND NOT c.is_batch
                          AND strpos(COALESCE(r.trace_json, ''), '"result_submission"') = 0
                    THEN r.agent_trace_json END AS agent_trace_json
          FROM candidates c JOIN general_runs r USING (run_id)
          LEFT JOIN skill_versions v ON v.skill_id = c.skill_id AND v.skill_version_id = c.skill_version_id
          LEFT JOIN LATERAL json_to_record(CASE WHEN NOT c.is_batch AND c.has_author_result
                    AND c.status = 'success' AND r.completion_summary_json IS NOT NULL
                    AND strpos(r.author_result_json, '"manual_required"') > 0
                    AND r.author_result_json IS JSON OBJECT THEN r.author_result_json::json END
                ) AS a(state text, organized text) ON TRUE
    """, (sorted(ACTIVE), interrupted, interrupted, list(authorized_run_ids)))
    facts_by_id = {}
    for row in rows:
        facts = _project_saved_run(row)
        facts['status_key'] = get_run_result_status_key(row['status'], facts)
        facts_by_id[row['run_id']] = facts
    return facts_by_id


def filter_run_result_page(conn, candidates, *, result_status, page, page_size, read_facts=read_authorized_run_status_facts):
    """Filter the exact saved badge before paging and keep facts only for returned rows."""
    wanted = {'manual', 'unfinished'} if result_status == 'attention' else {result_status}
    start = (page - 1) * page_size
    total, selected = 0, {}
    # Bound the proofs loaded together, even when an account has a long history.
    for offset in range(0, len(candidates), 50):
        group = candidates[offset:offset + 50]
        facts_by_id = read_facts(conn, [row['run_id'] for row in group])
        for row in group:
            run_id = row['run_id']
            facts = facts_by_id.get(run_id)
            key = facts['status_key'] if facts else get_run_result_status_key(row['status'])
            if key in wanted:
                if start <= total < start + page_size:
                    selected[run_id] = facts
                total += 1
    return total, selected


def read_authorized_run_detail_status(conn, run_id, *, user_id, role, inputs, report=None, completion=None):
    """Detail alone can verify the batch's child results."""
    facts = read_authorized_run_status_facts(conn, [run_id]).get(run_id)
    if facts and facts['state'] != 'processing' and (inputs.get('_batch_check') or inputs.get('_table_review')):
        from app.services.skill_result_view_service import ResultViewError, batch_status

        try:
            if batch := batch_status(conn, run_id, user_id=user_id, role=role):
                if batch['kind'] == 'check' and not batch.get('labels') and facts.get('labels'):
                    batch['labels'] = facts['labels']
                return batch
        except ResultViewError:
            pass
    writing = report.get('record_writing') if isinstance(report, dict) else None
    if (facts and facts['kind'] == 'other' and facts['state'] == 'complete'
            and isinstance(writing, dict) and completion and completion.get('record_writing')
            and completion['state'] == 'incomplete'):
        from app.services.material_blocks.record_writing import writing_checkpoint_present

        if writing_checkpoint_present(writing):
            # Detail can also detect missing sources when reading the full result.
            partial = {**facts, 'state': 'incomplete', 'summary': _unfinished_summary('success', completion)}
            return {**partial, 'status_key': get_run_result_status_key('success', partial)}
    return facts
