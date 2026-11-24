"""Shared read projection for run lists and the authorized formal detail."""

from app.core.database import fetch_all, loads_json
from app.services.check_result_completion import ACTIVE, FAILED, derive, question_report, saved_trace
from app.services.run_result_status_projection import (
    classify_run_result, project_batch_result_facts, project_run_result_facts,
)


def _object(value):
    parsed = loads_json(value, {})
    return parsed if isinstance(parsed, dict) else {}


def _bound_record(row, report):
    return bool(row.get('record_version_id') and report.get('encounter_ref') == {
        'encounter_id': row.get('encounter_id'), 'version_id': row['record_version_id'],
    })


def _project_saved_run(row):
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
        return project_batch_result_facts(row['status'], classify_run_result(contract, declared_kind=declared_kind), [])

    kind = classify_run_result(contract, report, declared_kind=declared_kind, version=version)
    fallback = project_run_result_facts(row['status'], kind)
    if kind != 'check' or not report or row['status'] in ACTIVE or not row.get('skill_version_id'):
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
            if report.get('evidence_policy') == 'layered_evidence/v1':
                # Raw answers remain available for review; only the adopted result can publish an issue.
                report = {**report, 'items': [item if item['adoption_status'] == 'adopted'
                    else {**item, 'completion_state': 'not_checked'} for item in report['items']]}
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

        completion = derive(report, status=row['status'], trace=trace, version=version)
        # An empty checklist cannot establish that the reader's material is clear.
        if not completion['expected']:
            completion['can_claim_clear'] = False
        return project_run_result_facts(row['status'], kind, completion=completion,
                                        has_published_issues=bool(completion['issue_count']))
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
            SELECT r.run_id, r.status, r.skill_version_id, r.skill_id, r.skill_version_snapshot_json,
                b.encounter_id, b.version_id AS record_version_id,
                CASE WHEN (strpos(COALESCE(r.inputs_json, ''), '"_batch_check"') > 0
                       OR strpos(COALESCE(r.inputs_json, ''), '"_table_review"') > 0)
                       AND r.inputs_json IS JSON OBJECT
                     THEN COALESCE(json_typeof(r.inputs_json::json -> '_batch_check') = 'object', false)
                       OR COALESCE(json_typeof(r.inputs_json::json -> '_table_review') = 'object', false)
                     ELSE false END AS is_batch,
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
               CASE WHEN c.has_report AND NOT c.is_batch THEN r.output END AS output,
               CASE WHEN c.has_report AND NOT c.is_batch THEN r.output_object_json END AS output_object_json,
               CASE WHEN c.has_report AND NOT c.is_batch THEN r.inputs_json END AS inputs_json,
               CASE WHEN c.has_report AND NOT c.is_batch THEN r.trace_json END AS trace_json,
               CASE WHEN c.has_report AND NOT c.is_batch
                          AND strpos(COALESCE(r.trace_json, ''), '"result_submission"') = 0
                    THEN r.agent_trace_json END AS agent_trace_json
          FROM candidates c JOIN general_runs r USING (run_id)
          LEFT JOIN skill_versions v ON v.skill_id = c.skill_id AND v.skill_version_id = c.skill_version_id
    """, (sorted(ACTIVE), interrupted, interrupted, list(authorized_run_ids)))
    return {row['run_id']: _project_saved_run(row) for row in rows}
