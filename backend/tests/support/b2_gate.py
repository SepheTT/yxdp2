"""Tracked zero-model acceptance helpers; no CLI or real-data dependencies."""
import json
from contextlib import ExitStack
from unittest.mock import patch


def start_clock(connection,run_id):
    """Start a replacement only before any model attempt or page admission."""
    from app.core.database import utc_now_iso
    with connection() as conn:
        row=conn.execute('SELECT * FROM general_runs WHERE run_id=%s FOR UPDATE',(run_id,)).fetchone()
        options=json.loads(row['options_json']);pool=options['_runtime_input_pool']
        audits=conn.execute('SELECT count(*) AS n FROM llm_call_audit WHERE run_id=%s',(run_id,)).fetchone()['n']
        ledger=conn.execute('SELECT count(*) AS n FROM workflow_v2_iteration_items WHERE parent_run_id=%s',(run_id,)).fetchone()['n']
        if row['status']!='success' or row['cancel_requested_at'] or pool['packet_attempts'] or audits or ledger:
            raise ValueError('reviewed_case_already_attempted')
        conn.execute("UPDATE general_runs SET options_json=(options_json::jsonb || jsonb_build_object('_packet_parent_started_at',%s::text))::text WHERE run_id=%s",(utc_now_iso(),run_id))


def admit_replacement(connection, plan, case):
    """Synthetic technical preview: fresh contract, same version/input/pool.

    The isolated test bootstrap owns network/DB guards. No old script, private
    artifact, model response or page ledger is imported or rewritten here.
    """
    from app.services import per_check_packet_service as packets, general_task_service as tasks
    from app.services import packet_layered_evidence as layered
    from app.services.common_result_exit_service import seal_submission
    from app.services.runtime_limits import freeze_packet_pool
    from app.services.packet_v2_contract import ANSWER_SCOPE_POLICY
    from app.api.deps import get_current_user,get_db
    from app.api.v1 import skill_test
    from app.schemas.auth import CurrentUser
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    with connection() as conn:
        original=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(case['run_id'],)).fetchone()
    if not original or original['skill_version_id']!=plan['skill_versions'][case['extract_thinking']]:
        raise ValueError('replacement_version_changed')
    def dry_run(host,version,**kwargs):
        report,floor=layered.report(host.item_snapshot,{}, {})
        report.update(execution_mode='per_check_packet/v2',gate_mode='B2C_PREFLIGHT_ONLY')
        result=dict(output=layered.render(report),output_object=report,trace=dict(evidence_floor=floor,
            check_items_snapshot=host.item_snapshot,patient_record_report=dict(step='check_items_contract',status='success')),
            status='success',warnings=[],patient_record_report_active=True,evidence_floor_active=True,verification_status='needs_manual')
        seal_submission(result,run_id=host.run_id,version=version,original_input=kwargs['original_input'])
        return result
    app=FastAPI();app.include_router(skill_test.router,prefix='/api/v1')
    app.dependency_overrides[get_current_user]=lambda:CurrentUser(plan['owner'],'admin','test','test','standard')
    def db():
        with connection() as conn:yield conn
    app.dependency_overrides[get_db]=db
    with ExitStack() as stack:
        stack.enter_context(patch.object(packets,'_run_v2',side_effect=dry_run))
        stack.enter_context(patch.object(tasks._EXECUTOR,'submit',side_effect=lambda fn,*a:fn(*a)))
        stack.enter_context(patch.object(tasks,'_call_llm_with_tools',side_effect=AssertionError('replacement_admission_must_not_call_model')))
        stack.enter_context(patch.object(tasks,'guarded_post',side_effect=AssertionError('replacement_admission_must_not_send_http')))
        with TestClient(app,raise_server_exceptions=False) as http:
            response=http.post(f"/api/v1/skill-editor/{plan['skill_id']}/versions/{original['skill_version_id']}/preview-stream",
                json=dict(inputs=json.loads(original['inputs_json'])['general_input']))
        if response.status_code!=200 or 'X-Run-Id' not in response.headers:
            raise ValueError('replacement_preview_failed')
    rid=response.headers['X-Run-Id']
    with connection() as conn:
        row=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
        frozen=json.loads(row['options_json'])['_packet_execution']
        expected=json.loads(original['options_json'])['_packet_execution']
        ignore={'run_id','packet_spec_hash','snapshot_hash','answer_scope_policy'}
        if (row['status']!='success' or frozen.get('answer_scope_policy')!=ANSWER_SCOPE_POLICY
                or {k:v for k,v in frozen.items() if k not in ignore}!={k:v for k,v in expected.items() if k not in ignore}):
            raise ValueError('replacement_frozen_identity_changed')
        conn.execute('UPDATE general_runs SET parent_run_id=%s WHERE run_id=%s',(plan['root_budget_run_id'],rid))
        freeze_packet_pool(conn,rid,frozen['runtime_config'])
    return dict(case,run_id=rid,replaces_run_id=original['run_id'])

def start_unattempted_case_clock(connection,run_id):
    """Precheck waiting is not model execution time; never rewind an attempt."""
    from app.core.database import utc_now_iso
    with connection() as conn:
        parent=conn.execute('SELECT * FROM general_runs WHERE run_id=%s FOR UPDATE',(run_id,)).fetchone()
        pages=conn.execute('SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s FOR UPDATE',(run_id,)).fetchall()
        audits=conn.execute('SELECT count(*) AS n FROM llm_call_audit WHERE run_id=%s',(run_id,)).fetchone()['n']
        options=json.loads(parent['options_json']) if parent else {}
        pool=options.get('_runtime_input_pool',{})
        if (not parent or parent['status']!='success' or parent['cancel_requested_at'] or not pages or audits
                or pool.get('packet_attempts') or any(pool.get('packet_usage',{}).values())
                or any(p['status']!='pending' or p['attempt'] or json.loads(p['attempts_json'] or '[]') or p['result_json'] for p in pages)):
            raise ValueError('gate_case_already_attempted_or_not_pending')
        started=utc_now_iso()
        conn.execute("UPDATE general_runs SET options_json=(options_json::jsonb || jsonb_build_object('_packet_parent_started_at',%s::text))::text WHERE run_id=%s",(started,run_id))
        return dict(previous=options.get('_packet_parent_started_at'),execution_started_at=started)

def gate_stop_reason(result):
    """Partial clinical/execution coverage is a valid, measurable gate result."""
    from app.services.packet_layered_evidence import validate_saved
    if result['status'] not in ('success','cancelled'):
        return 'gate_run_failed'
    report=result['report']
    try:
        if report.get('gate_mode')=='B2C_PREFLIGHT_ONLY':
            return 'gate_preflight_only_report'
        validate_saved(report)
    except (ValueError,KeyError,TypeError,IndexError,AttributeError):return 'gate_report_protocol_invalid'
    stop=(report.get('completion') or {}).get('stop_reason')
    if stop and stop not in ('time_cap','total_token_cap','cancelled'):
        return stop
    # Segment loss remains an execution gap. Unknown transport outcomes and
    # invalid wire identities/protocols additionally stop new gate admissions.
    fatal={'narrative_attempt_outcome_unknown','packet_attempt_outcome_unknown',
        'narrative_invalid_json','narrative_response_invalid','narrative_response_shape_invalid',
        'narrative_finish_reason_invalid','narrative_unexpected_tools',
        'packet_invalid_json','packet_answer_shape_invalid','packet_unexpected_tools','packet_transport_or_processing_failed'}
    return next((s['error_code'] for s in result['stages'] if s.get('error_code') in fatal),None)

def automatic_metrics(completion):
    expected=completion['expected_pairs'];host=completion['host_pairs']
    automatic=completion['model_pairs']-completion['clinical_manual_pairs']
    eligible=expected-host
    return dict(expected_pairs=expected,eligible_model_pairs=eligible,automatic_model_pairs=automatic,
        issue_or_no_concern_model_pairs=completion['automatic_pairs'],
        automatic_model_rate=automatic/eligible if eligible else None,
        automatic_total_pairs=automatic+host,automatic_total_rate=(automatic+host)/expected if expected else None)

def run_selected_cases(selected,run_one):
    results=[]
    for case in selected:
        result=run_one(case)
        reason=gate_stop_reason(result)
        report=result.pop('report')
        if not isinstance(report,dict):
            report={}
        elif report.get('gate_mode')=='B2C_PREFLIGHT_ONLY':
            result['stale_preflight_report_suppressed']=True
            report={}
        completion=report.get('completion') or {}
        metrics=(automatic_metrics(completion) if all(k in completion for k in
            ('expected_pairs','host_pairs','automatic_pairs','model_pairs','clinical_manual_pairs')) else None)
        result.update(completion=report.get('completion'),overall_verdict=report.get('overall_verdict'),
            preparation_ref=report.get('preparation_ref'),preparation_coverage=report.get('preparation_coverage'),
            automatic_conclusions=metrics,
            gate_stop_reason=reason)
        results.append(result)
        if reason:break
    return results
