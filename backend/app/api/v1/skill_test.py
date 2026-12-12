"""Saved-version trial endpoints: previews, check-runner trials and external-write readiness."""
from __future__ import annotations

from app.services.general_run_persistence import fetch_one_run_write as fetch_one

from app.schemas.skill_runs import SupplementaryFileInput

import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.deps import get_db, require_role
from app.schemas.auth import CurrentUser
from app.core.config import get_settings
from app.core.database import fetch_all, loads_json, utc_now_iso
from app.llm.data_stream_format import data_stream_headers
from app.services.general_run_event_service import append_general_run_event


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/skill-editor", tags=["skill-editor"])

# ─── Schemas ──────────────────────────────────────────────────────────


class SavedVersionPreviewRequest(BaseModel):
    model_config = {"extra": "forbid"}

    inputs: dict[str, object] = Field(default_factory=dict)
    supplementary_files: list[SupplementaryFileInput] = Field(default_factory=list, max_length=3)
    input_files: list[str] = Field(default_factory=list, max_length=8)
    runtime_options: dict[str, object] = Field(default_factory=dict)


def _saved_version_preview_headers(run_id: str) -> dict[str, str]:
    from app.llm.data_stream_format import data_stream_headers

    headers = data_stream_headers()
    headers["X-Run-Id"] = run_id
    # The local frontend and API use different origins in development. Expose
    # only this feature-local identifier so polling/cancel/source preview work.
    headers["Access-Control-Expose-Headers"] = "X-Run-Id"
    return headers


def _require_saved_version_preview() -> None:
    # skill_test_router is mounted unconditionally. Keep this new surface hidden
    # when Skill Studio is disabled without changing the historical test-prompt.
    if not get_settings().feature_skill_studio:
        raise HTTPException(status_code=404, detail="skill studio is disabled")


def _cancel_saved_version_preview_run(
    conn,
    run_id: str,
    *,
    user_id: str,
    is_admin: bool,
) -> dict[str, object]:
    row = fetch_one(
        conn,
        "SELECT run_id, user_id, status, run_purpose FROM general_runs WHERE run_id = %s",
        (run_id,),
    )
    if (
        not row
        or str(row.get("run_purpose") or "") != "studio_eval"
        or (not is_admin and str(row.get("user_id") or "") != user_id)
    ):
        raise HTTPException(status_code=404, detail="Preview run not found")
    if row.get("status") in {"queued", "running"}:
        from app.services.general_run_cancel_service import request_intent
        intent = request_intent(conn, run_id, reason="user_stop")
        conn.commit()  # Cancellation is durable before any row/event/FK lock.
        available = conn.execute("SELECT run_id FROM general_runs WHERE run_id=%s "
            "FOR NO KEY UPDATE SKIP LOCKED", (run_id,)).fetchone()
        if not available:
            return dict(run_id=run_id, status=row["status"], cancelled=False,
                cancel_requested=True, cancel_requested_at=(intent or {}).get("requested_at"))
    from app.services.general_run_lifecycle_service import request_cancel_cascade
    request_cancel_cascade(conn, run_id, reason='user_stop', force_close=False)
    conn.commit()
    status = str(row.get("status") or "")
    now = utc_now_iso()

    if status == "queued":
        # Nothing has executed yet, so stopping it really is instantaneous and
        # this entry can own the terminal write. The `status = 'queued'` guard
        # makes it atomic against a worker picking the run up right now: if the
        # worker won, the UPDATE matches nothing and this falls through to the
        # running-run path below.
        stopped = fetch_one(
            conn,
            """
            UPDATE general_runs
            SET status = 'cancelled', cancel_requested_at = %s, ended_at = %s,
                error_text = COALESCE(error_text, 'user_stop')
            WHERE run_id = %s AND status = 'queued' AND run_purpose = 'studio_eval'
            RETURNING run_id
            """,
            (now, now, run_id),
        )
        conn.commit()
        if stopped:
            append_general_run_event(
                conn,
                run_id,
                event_type="run_progress",
                status="cancelled",
                label="已取消",
                detail="user_stop",
                payload={
                    "source": "skill_studio_preview",
                    "display_title": "已取消",
                    "display_summary": "这次测试还没有开始执行，已直接取消",
                },
            )
            conn.commit()
            return {
                "run_id": run_id,
                "status": "cancelled",
                "cancelled": True,
                "cancel_requested": True,
            }
        row = fetch_one(
            conn,
            "SELECT status FROM general_runs WHERE run_id = %s",
            (run_id,),
        ) or {}
        status = str(row.get("status") or "")

    if status != "running":
        return {
            "run_id": run_id,
            "status": status,
            "cancelled": status == "cancelled",
            "cancel_requested": status == "cancelled",
        }

    # A run that has already started keeps a single terminal-write owner: the
    # worker. This entry only records that a stop was *requested* — writing
    # `ended_at`/`cancelled` here would stamp the request moment as the moment
    # execution stopped, and the worker's `WHERE status = 'running'` guard would
    # then discard the real stop time, the partial trace and the terminal event.
    requested = fetch_one(
        conn,
        """
        UPDATE general_runs
        SET cancel_requested_at = COALESCE(cancel_requested_at, %s)
        WHERE run_id = %s AND status = 'running' AND run_purpose = 'studio_eval'
        RETURNING run_id, cancel_requested_at
        """,
        (now, run_id),
    )
    conn.commit()
    if requested:
        append_general_run_event(
            conn,
            run_id,
            event_type="run_progress",
            status="running",
            label="正在取消",
            detail="user_stop",
            payload={
                "source": "skill_studio_preview",
                "display_title": "正在取消",
                "display_summary": "已收到取消请求，正在等待这一步安全停下",
            },
        )
        conn.commit()
        return {
            "run_id": run_id,
            "status": "running",
            "cancelled": False,
            "cancel_requested": True,
            "cancel_requested_at": requested.get("cancel_requested_at") or now,
        }
    current = fetch_one(
        conn,
        "SELECT status, cancel_requested_at FROM general_runs WHERE run_id = %s",
        (run_id,),
    ) or {}
    current_status = str(current.get("status") or "")
    return {
        "run_id": run_id,
        "status": current_status,
        "cancelled": current_status == "cancelled",
        "cancel_requested": bool(current.get("cancel_requested_at")),
    }


def _trial_model_usage(conn, run_id: str) -> dict[str, int] | None:
    from app.services.run_model_usage import run_model_usage
    return run_model_usage(conn, run_id, fetch=fetch_one)


def _project_saved_version_preview(conn, run_id: str, *, user_id: str, is_admin: bool, **kwargs) -> dict[str, object]:
    # One preview re-checks the bound material once per step and exit; read it once for the whole preview.
    from app.services.workspace_workflow_material import read_once
    with read_once():
        return _saved_version_preview_projection(conn, run_id, user_id=user_id, is_admin=is_admin, **kwargs)


def _saved_version_preview_projection(
    conn,
    run_id: str,
    *,
    user_id: str,
    is_admin: bool,
) -> dict[str, object]:
    """Safe status projection for one studio_eval preview run.

    `/general-tasks/{run_id}` reads `production_skill_runs_view`, which filters
    `run_purpose = 'production_review'`, so a Studio preview is structurally
    invisible there and always 404s.  This reads `general_runs` directly, but
    only for the caller's own `studio_eval` run, and only projects the fields
    TestRunner needs.  studio_eval never enters the production view or list.
    """
    from app.services.chat_artifact_service import validate_knowledge_grounding
    from app.services.trace_view_service import parse_general_run_trace_view

    row = fetch_one(
        conn,
        """
        SELECT run_id, skill_id, skill_version_id, user_id, status, runtime_mode,
               execution_protocol, run_purpose, output, error_text, error_stage,
               output_artifacts_json, output_object_json, warnings_json, workflow_trace_json,
               agent_trace_json, trace_json, trace_version,
               started_at, ended_at, duration_ms, created_at, cancel_requested_at, skill_version_snapshot_json,
               author_result_json, inputs_json, input_files_json, options_json, output_file_id, process_cleared_at,
               archived_at
        FROM general_runs
        WHERE run_id = %s
        """,
        (run_id,),
    )
    if (
        not row
        or str(row.get("run_purpose") or "") != "studio_eval"
        or (not is_admin and str(row.get("user_id") or "") != user_id)
    ):
        raise HTTPException(status_code=404, detail="Preview run not found")

    from app.services.skill_run_router_service import studio_run_read_error
    # The saved-version preview is the workspace's checked projection; it withholds groups one by one.
    if error := studio_run_read_error(conn, row, user_id=user_id, role='admin' if is_admin else 'member',
                                      projection=True):
        if str(error).startswith('SUPPLEMENT_'):
            raise HTTPException(403, error)
        raise HTTPException(404, 'Preview run not found')
    from app.services.authoring_workspace_identity import preview_attempt
    workspace_attempt = preview_attempt(conn, row, include_adapter=True)
    if workspace_attempt is False:
        raise HTTPException(404, 'Preview run not found')
    from app.services.authoring_workspace_adapters import ADAPTERS
    adapter = ADAPTERS.get(workspace_attempt.pop('adapter_key', None)) if workspace_attempt else None
    from app.services.packet_result_recovery_service import schedule_terminal_packet_recovery, recovery_notice, project_target_terminal_read
    from app.services.author_result_edits import result_hash
    saved_report = loads_json(row.get('output_object_json'), None)
    row=project_target_terminal_read(conn,row)
    schedule_terminal_packet_recovery(run_id, row=row)
    agent_trace, workflow_trace, trace_version, _convergence, grounding = parse_general_run_trace_view(dict(row))

    def _loads(field: str, fallback):
        raw = row.get(field)
        if not raw:
            return fallback
        try:
            return json.loads(raw) if isinstance(raw, str) else raw
        except (ValueError, TypeError):
            return fallback

    payload: dict[str, object] = {
        "run_id": str(row.get("run_id") or ""),
        "skill_id": str(row.get("skill_id") or ""),
        "skill_version_id": str(row.get("skill_version_id") or ""),
        "status": str(row.get("status") or ""),
        "runtime_mode": str(row.get("runtime_mode") or "default"),
        "execution_protocol": row.get("execution_protocol"),
        "run_purpose": "studio_eval",
        "output": row.get("output"),
        "error_text": row.get("error_text"),
        "error_stage": row.get("error_stage"),
        "output_object": _loads("output_object_json", None),
        "artifacts": _loads("output_artifacts_json", []),
        "warnings": _loads("warnings_json", []),
        "started_at": row.get("started_at"),
        "ended_at": row.get("ended_at"),
        "duration_ms": row.get("duration_ms"),
        "created_at": row.get("created_at"),
        "cancel_requested_at": row.get("cancel_requested_at"),
        "archived_at": row.get("archived_at"),
        "trace_version": trace_version,
    }
    if workspace_attempt is not None:
        payload['workspace_attempt'] = workspace_attempt
    if notice := recovery_notice(row):
        payload['warnings'].append(notice)
    from app.services.packet_v2_progress import read_progress
    packet_progress = read_progress(conn, dict(row))
    if packet_progress is not None:
        payload['packet_progress'] = packet_progress
    else:
        from app.services.skill_run_router_service import read_business_progress
        payload['business_stages'] = read_business_progress(conn, run_id, payload['status'])
    if agent_trace is not None:
        payload["trace"] = agent_trace
    if workflow_trace is not None:
        payload["workflow_trace"] = workflow_trace
    result_report = payload['output_object']
    author_result = _loads('author_result_json', None)
    from app.services.workspace_material_binding import result_readback

    try:
        readback = result_readback(conn, row, user_id=user_id)
    except (HTTPException, ValueError, TypeError, KeyError, OSError) as exc:
        raise HTTPException(404, 'Preview run not found') from exc
    if readback is not None:
        public_result, author_result = readback
        grounding = public_result['knowledge_grounding']
        result_report = public_result['output_object']
        payload.update(output=public_result['output'], output_object=result_report)
    from app.services.runtime_limit_visibility import safe_for_saved_run as for_saved_run
    from app.services.patient_record_access import saved_writing_excerpt_reader
    read_excerpt = saved_writing_excerpt_reader(conn, user_id, result_report)
    completion = for_saved_run(dict(row, output_object=result_report), error_target=payload,
        **({'read_writing_excerpt': read_excerpt} if read_excerpt else {}))
    from app.services.workflow_result_completion import project_saved
    display = {**payload, 'inputs': _loads('inputs_json', {})}
    completion = project_saved(conn, display,
        user_id=user_id, role='admin' if is_admin else 'member') or completion
    if completion and completion.get('parts'):
        payload['workflow_trace'] = display['workflow_trace']
    if completion:
        payload['result_completion'] = completion
    from app.services.skill_result_view_service import (
        NO_KNOWLEDGE_DOCS, attention_text, result_view_source, result_reader_view,
        run_uses_files, run_without_knowledge_scope, with_run_warnings,
    )
    warning_options = dict(admin=is_admin, uses_files=run_uses_files(dict(row)),
        empty_knowledge_scope=run_without_knowledge_scope(dict(row)))
    payload['technical_access'] = is_admin
    if isinstance(saved_report, dict):
        payload['item_review_report_hash'] = result_hash(saved_report)
    payload['result_view_source'] = result_view_source(row, author_result, conn)
    if isinstance(author_result, dict) and author_result.get('shape'):
        # The author sees the same sealed text as in the published result.
        from app.services.author_result_edits import run_edits
        from app.services.skill_result_view_service import author_view, completion_view
        payload['result_view'] = completion_view(
            author_view(author_result, () if readback is not None else run_edits(conn, run_id),
                editable=readback is None,
                run_id=run_id, version_id=row.get('skill_version_id'), read_writing_excerpt=read_excerpt),
            result_report, completion=completion)
        writing = result_report.get('record_writing') if isinstance(result_report, dict) else None
        if completion and completion.get('record_writing') and isinstance(writing, dict):
            from app.services.material_blocks.record_writing import writing_checkpoint_present
            if writing_checkpoint_present(writing):
                completion = payload['result_view'].get('result_completion') or completion
                payload['result_completion'] = completion
        if 'item_review_report_hash' in payload:
            payload['result_view']['item_review_report_hash'] = payload['item_review_report_hash']
    if isinstance(result_report, dict):
        from app.services.patient_record_report_presentation import report_view
        view = report_view(result_report, technical=is_admin)
        if view is not result_report:
            payload['patient_record_report_view'] = view
            if not is_admin:
                payload['output_object'] = view
        if result_report.get('encounter_ref') and not is_admin:
            payload['output'] = None
    snapshot = _loads('skill_version_snapshot_json', {}) or {}
    from app.services.saved_run_status import read_authorized_run_detail_status
    payload['result_status_facts'] = read_authorized_run_detail_status(
        conn, run_id, user_id=user_id, role='admin' if is_admin else 'member',
        inputs=_loads('inputs_json', {}) or {}, report=result_report, completion=completion)
    if isinstance(snapshot, dict):
        payload['skill_version_snapshot'] = {k: snapshot[k] for k in
            ('skill_id', 'skill_version_id', 'version_label', 'workflow_cards_display_snapshot',
             # Content-release validation confirms a trial against this reference scope.
             'reference_basis_hash') if k in snapshot}
    # Reuse the existing validator so an unverified grounding payload is dropped
    # rather than shown as a real source.
    validated = validate_knowledge_grounding(grounding)
    if validated is not None:
        payload["knowledge_grounding"] = validated
    from app.services.run_answer_projection import project_run_answer
    project_run_answer(payload, {**row, 'output': payload['output'], 'output_object': result_report},
                       trace=agent_trace, technical_access=is_admin)
    # The technical preview API retains the saved diagnostic and its stage.
    # The browser still uses the same reader message as an ordinary member.
    if is_admin and (saved_error := row.get('error_text')) and payload['error_text'] != saved_error:
        payload['reader_error_text'] = payload['error_text']
        payload['error_text'] = saved_error
    # Project the cleaned warnings with the saved scope before the generic reader pass.
    warnings = payload.pop('warnings')
    result_view = payload.get('result_view')
    warning_view = with_run_warnings(result_view or {}, warnings, **warning_options)
    if result_view is not None:
        payload['result_view'] = warning_view
    reader_warnings = warning_view['warning_messages']
    payload['basis_material_unavailable'] = attention_text(NO_KNOWLEDGE_DOCS) in reader_warnings
    payload['basis_scope_empty'] = warning_options['empty_knowledge_scope']
    if readback is not None:
        from app.services.workspace_workflow_result import redact_reader_payload
        redact_reader_payload(payload, result_report)
    from app.services.reference_lookup import reference_viewer
    with reference_viewer(conn, user_id=user_id, is_admin=is_admin):
        reader_payload = result_reader_view(payload, role='admin' if is_admin else 'member')
        packet = None
        if workspace_attempt is not None:
            from app.services.skill_result_view_service import workspace_packet_view
            present = getattr(adapter, 'reader_presenter', workspace_packet_view)
            packet = present(reader_payload)
    if workspace_attempt is not None:
        if packet is not None:
            reader_payload['workspace_result'] = packet
    from app.services.skill_result_view_service import packet_presentation
    reader_payload.update(packet_presentation(reader_payload.get('patient_record_report_view')
                                              or reader_payload.get('output_object')))
    reader_payload['warnings'] = warnings if is_admin else reader_warnings
    reader_payload['reader_warnings'] = reader_warnings
    if reader_payload.get('status') not in ('running', 'pending', 'queued'):
        reader_payload['model_usage'] = _trial_model_usage(conn, run_id)
    from app.services.run_fields import run_answers
    if (asked := run_answers(snapshot, _loads('inputs_json', {}))) is not None:
        reader_payload['run_answers'] = asked
    return reader_payload


class CheckRunnerTrialInspectRequest(BaseModel):
    file_id: str = Field(min_length=1)
    sheet: str | None = None


class CheckRunnerTrialPreviewRequest(BaseModel):
    file_id: str = Field(min_length=1)
    mapping: dict


def _require_check_runner_trial_version(conn, skill_id, version_id, current_user):
    from app.services.check_runner.contract import declaration
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id=%s AND execution_profile='general_flexible'", (skill_id,))
    if not skill or (current_user.role != 'admin' and
            (skill.get('owner_user_id') or skill.get('updated_by')) != current_user.user_id):
        raise HTTPException(404, 'Skill not found')
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s', (skill_id, version_id))
    if not version:
        raise HTTPException(404, 'Skill version not found')
    try:
        if declaration(dict(version)) is None:
            raise ValueError('check_runner_trial_version_required')
    except (ValueError, TypeError, KeyError) as exc:
        raise HTTPException(422, 'check_runner_trial_version_required') from exc
    return dict(version)


@router.post('/{skill_id}/versions/{version_id}/trial-inspect')
def api_inspect_check_runner_trial(skill_id: str, version_id: str, payload: CheckRunnerTrialInspectRequest,
                                  conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.check_runner.contract import declaration
    from app.services.check_runner.tools import REGISTRY
    from app.services.table_review_entry_service import file_path, inspect_table
    version = _require_check_runner_trial_version(conn, skill_id, version_id, current_user)
    declared = declaration(version)
    enabled = sorted({name for check in declared['checks'] for name in check['tools']})
    try:
        result = inspect_table(file_path(conn, payload.file_id, current_user.user_id, current_user.role == 'admin'), payload.sheet, generic=True)
    except ValueError as exc:
        raise HTTPException(422, 'check_runner_trial_mapping_invalid') from exc
    return dict(result, scopes=declared['scopes'], tool_inputs=[dict(tool=name, label=REGISTRY[name].label,
        inputs=[dict(key=key, label=label, required=required) for key, label, required in REGISTRY[name].inputs]) for name in enabled])


@router.post('/{skill_id}/versions/{version_id}/trial-preview')
def api_preview_check_runner_trial(skill_id: str, version_id: str, payload: CheckRunnerTrialPreviewRequest,
                                  conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.check_runner import TrialOptions, _trial_material, _trial_digest
    version = _require_check_runner_trial_version(conn, skill_id, version_id, current_user)
    try:
        options = TrialOptions.model_validate(dict(stage='list', file_id=payload.file_id, mapping=payload.mapping))
        material = _trial_material(conn, dict(user_id=current_user.user_id, caller_is_admin=current_user.role == 'admin'), version, options)
        stats = material['structure_preview']
        return dict(counts=stats, ready=bool(stats['rows']), material_hash=_trial_digest(material),
            mapping_hash=_trial_digest(options.mapping.model_dump()), file_hash=material['file_hash'],
            samples=[dict(rows=o['row_indices'], fields={'分组键': o['group_key'] or ''}, gaps=o['gaps'],
                          object_rows=o['rows']) for o in material['objects']])
    except (ValueError, TypeError, KeyError) as exc:
        raise HTTPException(422, 'check_runner_trial_mapping_invalid') from exc


def _valid_check_runner_trial(row):
    from app.services.check_runner.report import validate_report
    try:
        value = loads_json(row.get('output_object_json'), {})
        option = loads_json(row.get('options_json'), {}).get('check_runner_trial', {})
        if (row['status'] != 'success' or value.get('schema_version') != 'check_runner/v1'
                or value.get('kind') != 'trial' or value.get('stage') not in ('list', 'fill')
                or value['stage'] != option.get('stage') or value['coverage']['scope_pending']
                or not isinstance(value['units'], list) or not value['units']
                or value['coverage']['total'] != len(value['units'])
                or any(u.get('status', 'decided') != 'decided' for u in value['units'])
                or not isinstance(value['groups'], list) or not isinstance(value['objects'], list)
                or any(not value['material'].get(k) for k in ('file_id', 'file_hash', 'mapping_hash', 'scope_decl_hash'))):
            return None
        if value['stage'] == 'fill':
            if not value.get('list_run_id') or not value['objects']:
                return None
            for obj in value['objects']:
                validate_report(obj, binding=obj['binding'])
                if (obj['completion']['technical_incomplete'] or row.get('skill_version_id')
                        and obj['binding']['skill_version_id'] != row['skill_version_id']):
                    return None
        elif value['objects']:
            return None
        return value
    except (ValueError, TypeError, KeyError, AttributeError):
        return None


def _project_check_runner_trial_status(conn, skill_id, version_id, *, user_id):
    """Latest usable trials belong to this owner and this saved version only."""
    from app.services.patient_record_run_access import bound_run_read_access
    version = fetch_one(conn, '''SELECT v.skill_version_id FROM skill_versions v
        JOIN skills s ON s.skill_id=v.skill_id WHERE s.skill_id=%s AND v.skill_version_id=%s
        AND COALESCE(NULLIF(s.owner_user_id,''),s.updated_by)=%s''', (skill_id, version_id, user_id))
    if not version:
        raise HTTPException(404, 'Skill version not found')
    stages = {}
    for row in fetch_all(conn, '''SELECT run_id,skill_version_id,status,options_json,output_object_json,created_at
        FROM general_runs WHERE user_id=%s AND skill_id=%s AND skill_version_id=%s
        AND run_purpose='studio_eval' AND status='success' ORDER BY created_at DESC,run_id DESC''',
        (user_id, skill_id, version_id)):
        value = _valid_check_runner_trial(row)
        if value is None or value['stage'] in stages:
            continue
        _, error = bound_run_read_access(conn, row['run_id'], user_id)
        if error:
            continue
        # The owner's own run input lets a reload continue from the exact mapping that run confirmed.
        mapping = loads_json(row.get('options_json'), {}).get('check_runner_trial', {}).get('mapping')
        stages[value['stage']] = dict(run_id=row['run_id'], stage=value['stage'],
            created_at=row['created_at'], output_object=value, mapping=mapping)
        if len(stages) == 2:
            break
    status = 'fill' if 'fill' in stages else 'list' if 'list' in stages else None
    return dict(skill_id=skill_id, skill_version_id=version_id, status=status,
        label={'list': '列过清单', 'fill': '试填完成'}.get(status),
        list_run=stages.get('list'), fill_run=stages.get('fill'))


@router.get('/{skill_id}/versions/{version_id}/trial-status')
def api_check_runner_trial_status(skill_id: str, version_id: str, conn=Depends(get_db),
                                 current_user: CurrentUser = Depends(require_role('viewer'))):
    return _project_check_runner_trial_status(conn, skill_id, version_id, user_id=current_user.user_id)


# ─── POST /skill-editor/test-prompt ──────────────────────────────────


@router.post(
    "/{skill_id}/versions/{version_id}/preview-stream",
    dependencies=[Depends(_require_saved_version_preview)],
)
async def api_preview_saved_version(
    skill_id: str,
    version_id: str,
    req: SavedVersionPreviewRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    return await start_saved_version_preview(conn, skill_id, version_id, req, current_user=current_user)


async def start_saved_version_preview(conn, skill_id, version_id, req, *, current_user, reserved_run_id=None,
                                      expected_material_revision=None, workspace_material_binding=None):
    from app.services.skill_run_service import stream_skill_run, validate_inputs
    from app.services.workspace_material_binding import public_payload

    skill = fetch_one(
        conn,
        """
        SELECT * FROM skills
        WHERE skill_id = %s AND execution_profile = 'general_flexible'
        """,
        (skill_id,),
    )
    if not skill:
        raise HTTPException(status_code=404, detail="Skill not found")
    owner_id = str(skill.get("owner_user_id") or skill.get("updated_by") or "")
    if current_user.role != "admin" and owner_id != current_user.user_id:
        raise HTTPException(status_code=404, detail="Skill not found")
    version = fetch_one(
        conn,
        "SELECT * FROM skill_versions WHERE skill_id = %s AND skill_version_id = %s",
        (skill_id, version_id),
    )
    if not version:
        raise HTTPException(status_code=404, detail="Skill version not found")
    from app.services import managed_workflow
    _reject_private_workflow_step(version)
    from app.services.skill_reference_scope_service import is_workspace_version
    if is_workspace_version(version):
        from app.services.authoring_form_service import AuthoringFormError
        from app.services.authoring_workspace_service import require_workspace_writes, validate_saved_version_self_edits
        try:
            require_workspace_writes()
            validate_saved_version_self_edits(conn, version, user_id=current_user.user_id,
                                              is_admin=current_user.role == 'admin')
        except AuthoringFormError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    if managed_workflow.definition(version) is not None and not (reserved_run_id and workspace_material_binding):
        raise HTTPException(status_code=409, detail='workspace_workflow_trial_in_workspace')
    # Studio-only host snapshot. Never trust a client-supplied historical identity.
    from app.services import decision_trial_authoring_service as decision_trials
    req.inputs = public_payload(req.inputs)
    options = public_payload(req.runtime_options or {})
    options.pop(decision_trials.SNAPSHOT_KEY, None)
    authoring_trial = options.pop('authoring_trial', None)
    if authoring_trial is not None:
        try:
            options[decision_trials.SNAPSHOT_KEY] = decision_trials.freeze_trial_conditions(
                conn, authoring_trial=authoring_trial, version=dict(version), inputs=req.inputs,
                input_files=req.input_files, user_id=current_user.user_id, is_admin=current_user.role == 'admin')
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(status_code=getattr(exc, 'status_code', 422), detail=str(exc)) from exc
    req.runtime_options = options
    if isinstance(req.runtime_options, dict) and 'check_runner_trial' in req.runtime_options:
        from app.services.check_runner import trial_inputs
        try:
            req.inputs = trial_inputs(dict(version), req.inputs, req.runtime_options['check_runner_trial'])
        except ValueError as exc:
            raise HTTPException(status_code=422, detail='check_runner_trial_options_invalid') from exc
    from app.services.run_fields import RunFieldTooLong, require_fitting
    try:
        require_fitting(dict(version), req.inputs)
    except RunFieldTooLong as exc:
        raise HTTPException(status_code=422, detail=exc.detail) from exc
    missing = validate_inputs(dict(version), req.inputs)
    if missing:
        raise HTTPException(
            status_code=422,
            detail={"error": "missing_required_fields", "fields": missing},
        )
    try:
        run_id, stream = await stream_skill_run(
            conn,
            dict(skill),
            dict(version),
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
            inputs=req.inputs,
            input_files=req.input_files,
            supplementary_files=[f.model_dump(exclude_none=True) for f in req.supplementary_files],
            source="skill_studio_preview",
            runtime_options=req.runtime_options,
            lifecycle_enforcement="allow_non_active",
            run_purpose="studio_eval",
            **({"reserved_run_id": reserved_run_id, "expected_material_revision": expected_material_revision}
               if reserved_run_id else {}),
            **({'workspace_material_binding': workspace_material_binding}
               if workspace_material_binding is not None else {}),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return StreamingResponse(stream, headers=_saved_version_preview_headers(run_id))


@router.get('/{skill_id}/versions/{version_id}/previews', dependencies=[Depends(_require_saved_version_preview)])
def api_list_saved_version_previews(
    skill_id: str, version_id: str, page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100), archived: bool = False, conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role('member')),
):
    from app.services.skill_access_policy import is_skill_owner_or_admin
    from app.services.skill_run_router_service import studio_history_rows
    if archived and current_user.role != 'admin':
        raise HTTPException(403, 'admin_filter_required')
    skill = fetch_one(conn, """SELECT s.owner_user_id,s.updated_by FROM skills s
        JOIN skill_versions v ON v.skill_id=s.skill_id
        WHERE s.skill_id=%s AND v.skill_version_id=%s AND s.execution_profile='general_flexible'""",
        (skill_id, version_id))
    if not skill or not is_skill_owner_or_admin(skill, current_user):
        raise HTTPException(404, 'Skill version not found')
    rows = studio_history_rows(conn, skill_id=skill_id, version_id=version_id,
                               user_id=current_user.user_id, role=current_user.role, archived=archived)
    start = (page - 1) * page_size
    fields = ('run_id', 'status', 'created_at', 'started_at', 'ended_at', 'duration_ms',
              'archived_at', 'can_archive')
    return dict(items=[{key: row[key] for key in fields} for row in rows[start:start+page_size]],
                total=len(rows), page=page, page_size=page_size)


@router.post(
    "/previews/{run_id}/cancel",
    dependencies=[Depends(_require_saved_version_preview)],
)
def api_cancel_saved_version_preview(
    run_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    return _cancel_saved_version_preview_run(
        conn,
        run_id,
        user_id=current_user.user_id,
        is_admin=current_user.role == "admin",
    )


@router.get(
    "/previews/{run_id}",
    dependencies=[Depends(_require_saved_version_preview)],
)
def api_get_saved_version_preview(
    run_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    return _project_saved_version_preview(
        conn,
        run_id,
        user_id=current_user.user_id,
        is_admin=current_user.role == "admin",
    )


@router.get(
    "/{skill_id}/versions/{version_id}/external-write-readiness",
    dependencies=[Depends(_require_saved_version_preview)],
)
def api_external_write_publish_readiness(
    skill_id: str,
    version_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    """Whether this exact Version's bound external writes have been tested.

    The same resolver the publish gate raises from, read-only.  Without it the
    editor could only learn the verdict by pressing 发布 and reading the refusal,
    which is both a worse experience and — because a page reload forgets any run
    it witnessed — the reason a tested Version could look untested after a
    refresh.
    """

    from app.services.skill_service import external_operation_publish_readiness

    skill = fetch_one(
        conn,
        "SELECT skill_id, owner_user_id, updated_by FROM skills "
        "WHERE skill_id = %s AND execution_profile = 'general_flexible'",
        (skill_id,),
    )
    if not skill:
        raise HTTPException(status_code=404, detail="Skill not found")
    owner_id = str(skill.get("owner_user_id") or skill.get("updated_by") or "")
    if current_user.role != "admin" and owner_id != current_user.user_id:
        raise HTTPException(status_code=404, detail="Skill not found")
    version = fetch_one(
        conn,
        "SELECT skill_version_id FROM skill_versions WHERE skill_id = %s AND skill_version_id = %s",
        (skill_id, version_id),
    )
    if not version:
        raise HTTPException(status_code=404, detail="Skill version not found")
    # The gate attributes the proof to the skill owner, so the projection has to
    # ask the same question — an admin reading this must not be told a run of
    # their own would count.
    return external_operation_publish_readiness(
        conn, skill_id=skill_id, version_id=version_id, owner_user_id=owner_id
    )


def _reject_private_workflow_step(version):
    from app.services.managed_workflow import reject_independent_step

    try:
        reject_independent_step(version)
    except ValueError as exc:
        raise HTTPException(404, 'Skill version not found') from exc


# ─── GET /skill-editor/models ────────────────────────────────────────


# ─── PATCH /skill-editor/{skill_id} ──────────────────────────────────

