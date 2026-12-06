"""Encounter-only Studio trial proof and admin fact-check approval.

All proof is read from host-owned rows. A declaration or model-generated status
is never approval. No new workflow or registry is introduced.
"""
import hashlib
import json
import uuid
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path

from app.core.database import execute, fetch_one, fetch_all, loads_json, dumps_json, utc_now_iso

APPROVAL_KEY = 'encounter_trial_approval'
APPROVAL_EVENT = 'encounter_trial_fact_check_approved'
APPROVAL_SCOPE = 'record_facts_and_source_locations'
CONTENT_FIELDS = ('logic_notes', 'input_schema_json', 'output_schema_json', 'runtime_mode',
    'runtime_adapter', 'execution_protocol', 'tool_runtime_tools_json', 'agent_policy_json',
    'skill_config_json', 'evidence_convergence_json', 'launch_contract_json')


def has_encounter_input(version):
    schema = version.get('input_schema') or loads_json(version.get('input_schema_json'), {})
    return isinstance(schema, dict) and any(isinstance(f, dict) and f.get('type') == 'encounter'
                                          for f in schema.get('fields', []))


def version_fingerprint(version):
    """Executable content, including bundle bytes; approval/publish state excluded."""
    content = {}
    for key in CONTENT_FIELDS:
        value = version.get(key)
        if key.endswith('_json'):
            value = loads_json(value, None) if isinstance(value, str) else value
        content[key] = value
    from app.services.skill_service import _refresh_launch_contract_for_publish
    content['launch_contract_json'] = _refresh_launch_contract_for_publish(
        {'execution_profile': 'general_flexible'}, version)
    meta = loads_json(version.get('authoring_meta_json'), {}) or {}
    content['evidence_required'] = meta.get('evidence_required') is True
    from app.services.packet_classification_sources import TARGET_LABEL_MATCHING_KEY
    if TARGET_LABEL_MATCHING_KEY in meta:
        content[TARGET_LABEL_MATCHING_KEY] = meta[TARGET_LABEL_MATCHING_KEY]
    root = version.get('bundle_root_path')
    content['bundle'] = []
    if root:
        directory = Path(root)
        if not directory.is_dir():
            raise ValueError('encounter_trial_bundle_unavailable')
        content['bundle'] = [(str(p.relative_to(directory)), hashlib.sha256(p.read_bytes()).hexdigest())
                             for p in sorted(directory.rglob('*')) if p.is_file()]
    return hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _packet_source_identity_matches(coverage, context):
    matches = (context.get('object_collection') == 'record_source_rows'
        and context.get('source_kind') == 'mda_medcase'
        and coverage['object_generation'] == dict(kind='source_only',
            version_id=context['version_id'], parse_run_id=context['parse_run_id'],
            snapshot_sha256=context['file_sha256'], manifest_sha256=context['manifest_ref'],
            structure_id=context['structure_id']))
    if not matches or 'fixed_calculation' not in coverage:
        return matches
    from app.services.check_items_contract import digest
    fixed = coverage['fixed_calculation']
    plan = coverage['packet_v2']['fact_preparation'].get('calculation_plan')
    generation = {key: value for key, value in coverage['object_generation'].items() if key != 'structure_id'}
    mapping = {obj['object_id']:[m['row_id'] for m in obj['members']] for obj in coverage['objects']}
    return (plan is not None and fixed.get('plan_hash') == digest(plan)
            and fixed.get('source_identity') == generation and fixed.get('object_mapping_hash') == digest(mapping)
            and isinstance(fixed.get('receipt_hash'), str) and len(fixed['receipt_hash']) == 64)


def trial_proof(conn, skill_id, version_id, run_id, *, lock=True):
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                        (skill_id, version_id))
    if not version or not has_encounter_input(version):
        raise ValueError('encounter_trial_version_required')
    run = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,)) if run_id else None
    if not run:
        raise ValueError('encounter_trial_run_required')
    snapshot = loads_json(run.get('skill_version_snapshot_json'), {}) or {}
    if (not isinstance(snapshot, dict) or run.get('run_purpose') != 'studio_eval' or run.get('skill_id') != skill_id
            or run.get('skill_version_id') != version_id or snapshot.get('skill_version_id') != version_id
            or snapshot.get('skill_id') != skill_id):
        raise ValueError('encounter_trial_exact_version_required')
    fingerprint = version_fingerprint(version)
    if snapshot.get('encounter_trial_content_hash') != fingerprint:
        raise ValueError('encounter_trial_version_changed')
    # A run still in flight is not a failed proof: report it as in progress so the
    # UI does not ask for a re-run before this one has ended.
    if run.get('status') in ('queued', 'running'):
        raise ValueError('encounter_trial_run_in_progress')
    # S2 forbids mock transport. Additionally require a successful remote outer
    # call recorded by the host, so synthetic/mock historical rows fail closed.
    from app.services.patient_record_models import SKILL_RUN_TASK
    expected_model = (snapshot.get('_runtime_limits') or {}).get('model_name')
    audit = fetch_one(conn, '''SELECT audit_call_id,model_name FROM llm_call_audit
        WHERE run_id=%s AND task_name=%s AND (%s::text IS NULL OR model_name=%s)
        AND source_kind='general_run' AND source_id=%s
        AND status_code BETWEEN 200 AND 299 AND error_kind IS NULL
        AND request_hash IS NOT NULL ORDER BY created_at DESC LIMIT 1''', (run_id, SKILL_RUN_TASK, expected_model, expected_model, run_id))
    from app.services.record_per_object_fanout import enabled as per_object_enabled, real_trial_audits
    from app.services.per_check_packet_service import real_trial_audits as packet_trial_audits
    from app.services.per_check_packet_contract import INTERNAL_KEY, SOURCE_ENUMERATION_SUMMARY
    from app.services.patient_record_run_context import start_run_context

    def require_active_record():
        try:
            return start_run_context(conn, run_id, lock=lock)[0]
        except Exception as exc:
            raise ValueError('encounter_trial_active_record_required') from exc

    context = record_rejection = None

    def verify_record_before_page_read(report, reads):
        nonlocal context, record_rejection
        # The page codec checks its own QA authorization. First preserve this
        # gate's diagnostic for an invalid run owner or frozen record.
        try:
            from app.services.patient_record_bound_snapshot import launch_reading_session
            from app.services.patient_record_runtime_source import full_validation

            def use_full_validation():
                reads.close()
                reads.enter_context(full_validation())

            try:
                session = reads.enter_context(launch_reading_session(conn, run_id))
                context = require_active_record()
                if session is not None:
                    session.on_proof_reuse_failure = use_full_validation
            except (ValueError, TypeError, KeyError, AttributeError, OSError):
                # Historical bindings may not satisfy the fast reader's
                # snapshot fences. Re-run the original full live check.
                use_full_validation()
                context = require_active_record()
            if (report.get('encounter_ref') != {k: context[k] for k in ('encounter_id', 'version_id')}
                    or not _packet_source_identity_matches(report['coverage_snapshot'], context)):
                raise ValueError('encounter_trial_report_gate_required')
        except ValueError as exc:
            record_rejection = exc
            return False
        return True

    options = loads_json(run.get('options_json'), {})
    report = None
    packet_report_validated = False
    if INTERNAL_KEY in options:
        report = loads_json(run.get('output_object_json'), {})
        frozen = options[INTERNAL_KEY]
        if isinstance(frozen, dict) and frozen.get('coverage_projection') == SOURCE_ENUMERATION_SUMMARY:
            with ExitStack() as reads:
                audit = packet_trial_audits(conn, run, report=report, options=options,
                    before_material_read=lambda report: verify_record_before_page_read(report, reads))
        else:
            audit = packet_trial_audits(conn, run, report=report, options=options)
        packet_report_validated = audit is True
    elif per_object_enabled(version):
        audit = real_trial_audits(conn, run)
    if record_rejection is not None:
        raise record_rejection
    if not audit:
        raise ValueError('encounter_trial_real_model_required')
    from app.core.forbidden_models import ForbiddenModelError, assert_model_allowed
    if isinstance(audit, dict):
        try:
            assert_model_allowed(audit.get('model_name'), where='encounter_trial_real_model')
        except ForbiddenModelError as exc:
            raise ValueError('encounter_trial_real_model') from exc
    if context is None:
        context = require_active_record()
    if report is None:
        report = loads_json(run.get('output_object_json'), None)
    if isinstance(report, dict) and report.get('analysis_completion') == 'not_completed':
        raise ValueError('encounter_trial_analysis_not_completed')
    trace = loads_json(run.get('trace_json'), {}) or {}
    agent_trace = loads_json(run.get('agent_trace_json'), {}) or {}
    report_gate = (trace.get('patient_record_report') if isinstance(trace, dict) else None) or (
        agent_trace.get('patient_record_report') if isinstance(agent_trace, dict) else None) or {}
    from app.services.check_items_contract import declaration, validate_saved, verify_saved_snapshot, SCHEMA
    contract=declaration(version)
    from app.services.material_blocks.record_writing import (
        has_declaration as writing_present, declaration as writing_declaration, writing_source_audit_present,
        writing_checkpoint_present, writing_checkpoint_valid,
    )
    if writing_present(version):
        from app.services.common_result_exit_service import verify_submission
        from app.services.check_result_completion import derive, saved_trace
        try:
            writing_declaration(version, complete=True)
        except ValueError as exc:
            raise ValueError('encounter_trial_report_gate_required') from exc
        stored_trace = saved_trace(run)
        proof_result = dict(output=run.get('output'), output_object=report, trace=stored_trace)
        if (run.get('status') != 'success' or not isinstance(report, dict)
                or report.get('record_evidence_status') not in ('verified', 'partial', 'not_found')
                or report.get('encounter_ref') != {k: context[k] for k in ('encounter_id', 'version_id')}
                or any(not isinstance(report.get(k), list) for k in ('facts', 'issues', 'gaps'))
                or report.get('clinical_review_status') != 'pending_pharmacist_review'
                # Writing's terminal seal does not use the check-items input
                # envelope. Its source identity is frozen in the bound manifest.
                or not verify_submission(proof_result, run_id=run_id, version_id=version_id)):
            raise ValueError('encounter_trial_report_gate_required')
        writing = report.get('record_writing') or {}
        if not isinstance(writing, dict):
            raise ValueError('encounter_trial_report_gate_required')
        source_audit = writing_source_audit_present(writing)
        reading = writing.get('reading') or {}
        compact = writing_checkpoint_present(writing)
        manifest = (writing.get('audit_manifest') if source_audit and not compact
            else reading.get('manifest') if isinstance(reading, dict) else None)
        identity = {k: context.get(k) for k in ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id',
            'document_id', 'file_id', 'file_sha256', 'version_revision', 'source_kind', 'source_manifest', 'manifest_ref')}
        identity['source_kind'] = context.get('source_kind') or 'pdf'
        if (not isinstance(manifest, dict) or manifest.get('identity') != identity
                or source_audit and writing.get('audit_run_id') != run_id
                or compact and not writing_checkpoint_valid(writing, run_id=run_id, version_id=version_id)):
            raise ValueError('encounter_trial_report_gate_required')
        try:
            complete = derive(report, status=run['status'], trace=stored_trace, version=version)['state'] == 'complete'
        except (ValueError, KeyError, TypeError, AttributeError):
            complete = False
        if not complete:
            raise ValueError('encounter_trial_analysis_not_completed')
    elif contract is not None:
        from app.services.common_result_exit_service import verify_submission
        stored_trace=trace.get('agent_trace',trace) if trace else agent_trace
        proof_result=dict(output=run.get('output'),output_object=report,trace=stored_trace)
        inputs=loads_json(run.get('inputs_json'),{})
        if (run.get('status')!='success' or not isinstance(report,dict) or report.get('schema_version')!=SCHEMA
                or report.get('encounter_ref')!={k:context[k] for k in ('encounter_id','version_id')}
                or not verify_submission(proof_result,run_id=run_id,version_id=version_id,original_input=inputs,check_input=True)):
            raise ValueError('encounter_trial_report_gate_required')
        saved_snapshot = stored_trace.get('check_items_snapshot')
        if packet_report_validated:
            verify_saved_snapshot(report, saved_snapshot)
        else:
            validate_saved(report, snapshot=saved_snapshot)
        coverage=report['coverage_snapshot']
        generation_matches = not any(coverage['object_generation'].get(k) != context.get(k)
            for k in ('generation_id','structure_id','parse_run_id','terminology_ref'))
        from app.services.packet_v2_contract import MODE as PACKET_V2
        if report.get('execution_mode') == PACKET_V2:
            # v2 enumerates original source rows, not classified fact generations.
            # Match the exact identity frozen by TableRowAccumulator.bind_items.
            generation_matches = _packet_source_identity_matches(coverage, context)
        if (coverage['checks']!=contract['checks'] or coverage['skill_version_id']!=version_id or coverage['run_id']!=run_id
                or not generation_matches
                or report['evidence_floor']!=stored_trace.get('evidence_floor')):
            raise ValueError('encounter_trial_report_gate_required')
        if report['completion']['status']=='not_completed':
            raise ValueError('encounter_trial_analysis_not_completed')
    else:
        if (run.get('status') != 'success' or not isinstance(report, dict)
                or report.get('record_evidence_status') not in ('verified', 'partial', 'not_found')
                or report.get('encounter_ref') != {k: context[k] for k in ('encounter_id', 'version_id')}
                or any(not isinstance(report.get(k), list) for k in ('facts', 'issues', 'gaps'))
                or report.get('clinical_review_status') != 'pending_pharmacist_review'
                or not isinstance(report_gate, dict)
                or report_gate.get('step') != 'patient_record_result_contract'
                or report_gate.get('status') != 'success'
                or report_gate.get('record_evidence_status') != report.get('record_evidence_status')):
            raise ValueError('encounter_trial_report_gate_required')
    fixed = (report.get('coverage_snapshot') or {}).get('fixed_calculation') or {}
    return version, {'run_id': run_id, 'skill_id': skill_id, 'skill_version_id': version_id,
        'encounter_id': context['encounter_id'], 'record_version_id': context['version_id'],
        'content_hash': fingerprint,
        'report_hash': hashlib.sha256(dumps_json(report).encode()).hexdigest(),
        **{key: fixed[key] for key in ('plan_hash', 'receipt_hash') if key in fixed}}


def _timestamp(value):
    try:
        return datetime.fromisoformat(str(value)).replace(tzinfo=None).isoformat()
    except (TypeError, ValueError):
        return None


def encounter_publish_readiness(conn, skill_id, version_id, version, *, lock=True):
    """Return a reason on failure, else None. Called at every promotion boundary."""
    run_id = version.get('last_dryrun_run_id')
    try:
        live_version, proof = trial_proof(conn, skill_id, version_id, run_id, lock=lock)
    except ValueError as exc:
        return str(exc)
    return _approval_readiness(conn, version_id, live_version, proof)


def _approval_readiness(conn, version_id, live_version, proof):
    meta = loads_json(live_version.get('authoring_meta_json'), {}) or {}
    approval = meta.get(APPROVAL_KEY)
    if not isinstance(approval, dict) or not live_version.get('dryrun_approved_at'):
        return 'encounter_trial_fact_check_required'
    if (any(approval.get(k) != v for k, v in proof.items())
            or approval.get('scope') != APPROVAL_SCOPE or approval.get('approver_role') != 'admin'
            or _timestamp(live_version['dryrun_approved_at']) != _timestamp(approval.get('approved_at'))):
        return 'encounter_trial_approval_invalid'
    event = fetch_one(conn, '''SELECT payload_json FROM nl_authoring_events
        WHERE event_id=%s AND skill_version_id=%s AND event_type=%s AND success IS TRUE''',
        (approval.get('audit_event_id'), version_id, APPROVAL_EVENT))
    if not event or loads_json(event.get('payload_json'), {}) != approval:
        return 'encounter_trial_approval_audit_required'
    return None


def assert_encounter_publish_ready(conn, version):
    # Callers prefetch different columns. Do not silently treat omitted input
    # schema as a non-encounter skill. Read the complete live row at this boundary.
    if conn is None:
        if has_encounter_input(version):
            raise ValueError('encounter_trial_run_required')
        return
    if 'input_schema_json' in version and not has_encounter_input(version):
        return
    version_id = version.get('skill_version_id')
    if not version_id:
        return
    live = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s FOR UPDATE', (version_id,))
    if not live or not has_encounter_input(live):
        return
    reason = encounter_publish_readiness(conn, live['skill_id'], version_id, live)
    if reason:
        raise ValueError(reason)


def approve_encounter_trial(conn, *, skill_id, version_id, run_id, user_id, note=None, review_digest=None):
    if note is not None and (not isinstance(note, str) or len(note) > 2000):
        raise ValueError('encounter_trial_note_invalid')
    # Re-read role from DB; an ordinary member cannot supply is_admin=True.
    actor = fetch_one(conn, 'SELECT role,is_active,access_profile FROM users WHERE user_id=%s FOR SHARE', (user_id,))
    if (not actor or actor['role'] != 'admin' or actor['is_active'] is not True
            or actor.get('access_profile') == 'chat_first'):
        raise PermissionError('encounter_trial_admin_approval_required')
    fetch_one(conn, 'SELECT skill_id FROM skills WHERE skill_id=%s FOR UPDATE', (skill_id,))
    fetch_one(conn, 'SELECT skill_version_id FROM skill_versions WHERE skill_version_id=%s FOR UPDATE', (version_id,))
    from app.services.run_process_retention import lock_reference_run
    from app.services.skill_reference_scope_service import is_workspace_version
    lock_reference_run(conn, run_id)
    from app.services.authoring_workspace_identity import allowed_review
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s', (skill_id, version_id))
    if version and not allowed_review(conn, version, run_id, lock=True, review_digest=review_digest)[0]:
        raise ValueError('workspace_review_target_changed')
    version, proof = trial_proof(conn, skill_id, version_id, run_id)
    approval = {**proof, 'approved_by': user_id, 'approver_role': 'admin', 'approved_at': utc_now_iso(),
                'scope': APPROVAL_SCOPE, 'audit_event_id': str(uuid.uuid4())}
    if review_digest and is_workspace_version(version):
        approval['review_digest'] = review_digest
    approval['note'] = (note or '').strip() or None
    meta = loads_json(version.get('authoring_meta_json'), {}) or {}
    meta[APPROVAL_KEY] = approval
    execute(conn, '''INSERT INTO nl_authoring_events(event_id,event_type,skill_version_id,payload_json,success,created_at)
        VALUES(%s,%s,%s,%s,TRUE,%s)''', (approval['audit_event_id'], APPROVAL_EVENT, version_id,
                                     dumps_json(approval), approval['approved_at']))
    execute(conn, '''UPDATE skill_versions SET authoring_meta_json=%s,last_dryrun_run_id=%s,dryrun_approved_at=%s
        WHERE skill_id=%s AND skill_version_id=%s''',
        (dumps_json(meta), run_id, approval['approved_at'], skill_id, version_id))
    return approval


def encounter_trial_readiness(conn, *, skill_id, version_id, version, role, run_id=None):
    """Read-only UI projection of the existing trial and publish gates."""
    from app.services.skill_normalizer.publish_gate_errors import readiness_for_publish_gate_error
    from app.services.authoring_workspace_identity import allowed_review, review_readiness
    can_select, run_id = allowed_review(conn, version, run_id)
    meta = loads_json(version.get('authoring_meta_json'), {}) or {}
    workspace_review = bool((meta.get('form_source') or {}).get('workspace_root_id'))
    if can_select and not run_id:
        latest = fetch_one(conn, """SELECT run_id FROM general_runs WHERE skill_id=%s AND skill_version_id=%s
            AND run_purpose='studio_eval' ORDER BY created_at DESC,run_id DESC LIMIT 1""", (skill_id, version_id))
        run_id = (latest or {}).get('run_id')
    reason = None
    historical = bool(run_id and run_id == version.get('last_dryrun_run_id') and version.get('dryrun_approved_at'))
    if can_select or historical:
        try:
            # Read-only; a trial start may be binding the record.
            verified = trial_proof(conn, skill_id, version_id, run_id, lock=False)
        except ValueError as exc:
            reason = str(exc)
    else:
        reason = 'workspace_review_target_changed'
    if (can_select or historical) and run_id == version.get('last_dryrun_run_id'):
        publish_reason = reason if reason is not None else _approval_readiness(conn, version_id, *verified)
    else:
        publish_reason = encounter_publish_readiness(conn, skill_id, version_id, version, lock=False)
    review = {}
    approval = meta.get(APPROVAL_KEY) or {}
    if workspace_review and role == 'admin':
        receipt = review_readiness(conn, version) or {}
        if can_select and receipt.get('ready') and receipt.get('run_id') == run_id:
            review = {key: receipt[key] for key in ('review_digest', 'review_items')}
        can_select = bool(review)
    approved = publish_reason is None and (not workspace_review or historical)
    if review and approval.get('review_digest') != review['review_digest'] and not version.get('is_published'):
        approved = False
    return dict(run_id=run_id, trial_valid=reason is None, reason=reason,
        message_zh=readiness_for_publish_gate_error(ValueError(reason))['message_zh'] if reason else None,
        publish_reason=publish_reason,
        publish_message_zh=readiness_for_publish_gate_error(ValueError(publish_reason))['message_zh'] if publish_reason else None,
        can_approve=role == 'admin' and can_select and reason is None,
        approved=approved,
        approval=meta.get(APPROVAL_KEY),
        **review,
        **({'workspace_review_current': can_select} if workspace_review else {}))


def _has_saved_encounter_approval(version):
    meta = loads_json(version.get('authoring_meta_json'), {})
    approval = meta.get(APPROVAL_KEY) if isinstance(meta, dict) else None
    approved_at = _timestamp(version.get('dryrun_approved_at'))
    return (isinstance(approval, dict) and approved_at is not None
            and bool(version.get('last_dryrun_run_id'))
            and approval.get('run_id') == version['last_dryrun_run_id'] == version['run_id']
            and approval.get('skill_id') == version['skill_id']
            and approval.get('skill_version_id') == version['skill_version_id']
            and approval.get('scope') == APPROVAL_SCOPE and approval.get('approver_role') == 'admin'
            and _timestamp(approval.get('approved_at')) == approved_at)


def pending_encounter_trials(conn):
    """Admin queue of candidates. The exact trial is proved on open and approval."""
    from app.core.forbidden_models import is_forbidden_model
    from app.services.patient_record_models import SKILL_RUN_TASK

    rows = fetch_all(conn, """SELECT sv.skill_id, sv.skill_version_id, sv.version_label, s.skill_name,
            sv.input_schema_json, sv.authoring_meta_json, sv.last_dryrun_run_id, sv.dryrun_approved_at,
            trial.run_id, trial.created_at AS trial_created_at, audit.model_name
        FROM skill_versions sv JOIN skills s ON s.skill_id=sv.skill_id
        LEFT JOIN authoring_form_drafts source ON source.form_draft_id::text =
            NULLIF(sv.authoring_meta_json, '')::jsonb->'form_source'->>'form_draft_id'
        LEFT JOIN authoring_form_drafts root ON root.form_draft_id::text =
            NULLIF(sv.authoring_meta_json, '')::jsonb->'form_source'->>'workspace_root_id'
            AND source.assist_json->'workspace_source'->>'root_id'=root.form_draft_id::text
            AND source.owner_user_id=root.owner_user_id AND root.state<>'archived'
        JOIN LATERAL (
            SELECT r.run_id, r.user_id, r.status, r.archived_at, r.created_at FROM general_runs r
            WHERE r.skill_id=sv.skill_id AND r.skill_version_id=sv.skill_version_id AND r.run_purpose='studio_eval'
              AND r.parent_run_id IS NULL
              AND ((NULLIF(sv.authoring_meta_json, '')::jsonb->'form_source'->>'workspace_root_id') IS NULL OR (
                root.assist_json->'workspace'->>'root_id'=root.form_draft_id::text
                AND root.assist_json->'workspace'->>'skill_id'=sv.skill_id
                AND root.assist_json->'workspace'->'current'->>'version_id'=sv.skill_version_id
                AND root.assist_json->'workspace'->'review_target'->>'version_id'=sv.skill_version_id
                AND root.assist_json->'workspace'->'review_target'->>'run_id'=r.run_id
                AND r.user_id=root.owner_user_id AND r.external_run_id IS NULL))
            ORDER BY r.created_at DESC, r.run_id DESC LIMIT 1
        ) trial ON trial.status='success' AND trial.archived_at IS NULL
        JOIN LATERAL (
            SELECT a.model_name FROM (
                SELECT trial.run_id
                UNION ALL
                SELECT child.run_id FROM general_runs child
                WHERE child.parent_run_id=trial.run_id AND child.skill_id=sv.skill_id
                  AND child.skill_version_id=sv.skill_version_id AND child.user_id IS NOT DISTINCT FROM trial.user_id
                  AND child.run_purpose='studio_eval' AND child.status='success'
            ) source JOIN llm_call_audit a ON a.run_id=source.run_id AND a.source_id=source.run_id
            WHERE a.source_kind='general_run'
              AND a.task_name=%s AND a.status_code BETWEEN 200 AND 299 AND a.error_kind IS NULL
              AND BTRIM(a.request_hash)<>'' AND BTRIM(a.model_name)<>''
            ORDER BY a.created_at DESC, a.audit_call_id DESC LIMIT 1
        ) audit ON TRUE
        WHERE sv.is_published=0 AND s.status IS DISTINCT FROM 'archived'
        ORDER BY sv.created_at DESC, sv.skill_version_id DESC""", (SKILL_RUN_TASK,))
    eligible = [row for row in rows if has_encounter_input(row) and not is_forbidden_model(row['model_name'])
                and not _has_saved_encounter_approval(row)]
    from app.services.authoring_workspace_identity import allowed_review
    eligible = [row for row in eligible if allowed_review(conn, row, row['run_id'])[0]]
    from app.services.skill_run_router_service import _run_list_subjects
    subjects = _run_list_subjects(conn, [row['run_id'] for row in eligible], mask_record_numbers=True)
    return [dict(skill_id=row['skill_id'], version_id=row['skill_version_id'], run_id=row['run_id'],
                 skill_name=row['skill_name'], version_label=row['version_label'], readiness_state='needs_check',
                 trial_created_at=row['trial_created_at'], object_display_name=subjects.get(row['run_id']))
            for row in eligible]
