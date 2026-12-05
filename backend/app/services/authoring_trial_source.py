"""Authorization and provenance for a draft’s saved trial."""
from app.core.database import fetch_one


def trial_targets(draft: dict) -> set[tuple[str, str]]:
    """Every (skill, version) a trial of this draft runs on: each generated version, and for a document
    capability its batch entry, which is what its trials actually run."""
    targets = set()
    for g in (draft.get('generation_json') or {}).get('generations', []):
        applied = g.get('apply_result') or {}
        for target in (applied, applied.get('document_batch_entry') or {}):
            if target.get('skill_id') and target.get('version_id'):
                targets.add((str(target['skill_id']), str(target['version_id'])))
    return targets


def draft_trial_row(conn, draft: dict, run_id, *, user_id, is_admin):
    """A trial run the caller may read that came from one of this draft's own versions."""
    from app.services import authoring_form_service as forms
    row = _trial_row(conn, run_id, user_id=user_id, is_admin=is_admin)
    if (str(row['skill_id']), str(row['skill_version_id'])) not in trial_targets(draft):
        raise forms.AuthoringFormError('trial_run_not_from_draft', 409)
    return row


def _trial_row(conn, run_id, *, user_id, is_admin):
    """The same reader rule as the trial preview: the runner or an admin, and the record still readable."""
    from app.services import authoring_form_service as forms
    from app.services.patient_record_run_access import bound_run_read_access
    row = fetch_one(conn, '''SELECT run_id, skill_id, skill_version_id, user_id, status, run_purpose, output, output_object_json,
        author_result_json, agent_trace_json, trace_json, input_text, inputs_json, input_files_json FROM general_runs WHERE run_id=%s''', (run_id,))
    if not row or row.get('run_purpose') != 'studio_eval' or (not is_admin and str(row.get('user_id') or '') != user_id):
        raise forms.AuthoringFormError('trial_run_not_found', 404)
    _, error = bound_run_read_access(conn, run_id, user_id)
    if error:
        raise forms.AuthoringFormError('trial_run_not_found', 404)
    # The same read gate as every other reader of a saved run (workspace-bound runs included).
    from app.services.skill_run_router_service import studio_run_read_error
    if studio_run_read_error(conn, row, user_id=user_id, role='admin' if is_admin else 'member'):
        raise forms.AuthoringFormError('trial_run_not_found', 404)
    return row


