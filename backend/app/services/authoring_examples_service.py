"""Materials the author has judged, kept with the verdict, to rerun on later versions of the skill.

They belong to the skill a draft generated and only the draft's owner reads or changes them. Running
one is an ordinary trial on its saved input; matching compares the conclusion only, and a result
without one is left for the author to compare.
"""
from __future__ import annotations

import json
from uuid import uuid4

from psycopg.types.json import Jsonb

from app.core.database import fetch_all, fetch_one

MAX_EXAMPLES = 30
MAX_INPUT_CHARS = 20000


def _project(row: dict) -> dict:
    return dict(example_id=str(row['example_id']), skill_id=row['skill_id'], label=row['label'], input=row['input_json'],
                expected=row['expected_json'], source_run_id=row.get('source_run_id'), created_at=row['created_at'].isoformat())


def _draft_skill(conn, form_draft_id: str, user_id: str) -> tuple[str, dict]:
    """The skill this draft generated, and the draft itself (its trial targets decide which runs count)."""
    from app.services import authoring_form_service as forms
    draft = forms._owned(conn, form_draft_id, user_id)
    applied = [g['apply_result'] for g in (draft.get('generation_json') or {}).get('generations', []) if g.get('apply_result')]
    if not applied:
        raise forms.AuthoringFormError('examples_need_trial', 409)
    return str(applied[-1]['skill_id']), draft


def list_examples(conn, *, form_draft_id, user_id) -> dict:
    skill_id, _ = _draft_skill(conn, form_draft_id, user_id)
    rows = fetch_all(conn, '''SELECT * FROM authoring_examples WHERE skill_id=%s AND owner_user_id=%s AND archived_at IS NULL
        AND NOT (input_json ? 'workspace_review') ORDER BY created_at''', (skill_id, user_id))
    return dict(skill_id=skill_id, examples=[_project(r) for r in rows])


def save_example(conn, *, form_draft_id, user_id, is_admin, run_id, label, input, conclusion, note='', calculations=None, trial_input=None) -> dict:
    """Saved from one of this draft's own trials; judging the same material again replaces the verdict."""
    from app.services import authoring_form_service as forms
    from app.services.authoring_trial_source import draft_trial_row
    skill_id, draft = _draft_skill(conn, form_draft_id, user_id)
    from app.services.run_process_retention import lock_reference_run
    try:
        lock_reference_run(conn, str(run_id))
    except ValueError as exc:
        raise forms.AuthoringFormError('example_process_expired', 409, detail=str(exc)) from exc
    trial = draft_trial_row(conn, draft, run_id, user_id=user_id, is_admin=is_admin)
    label, conclusion, note = str(label or '').strip(), str(conclusion or '').strip(), str(note or '').strip()
    if (not isinstance(input, dict) or not input or 'workspace_review' in input
            or len(json.dumps(input, ensure_ascii=False)) > MAX_INPUT_CHARS
            or not label or len(label) > 200 or len(conclusion) > 100 or len(note) > 1000 or not (conclusion or note)):
        raise forms.AuthoringFormError('example_invalid', 422)
    expected = dict(conclusion=conclusion, note=note)
    from app.core.database import loads_json
    from app.services.decision_runtime_service import fact_snapshot
    from app.services.common_result_exit_service import verify_submission
    obj = loads_json(trial.get('output_object_json'), {}) or {}
    decision = obj.get('decision')
    if isinstance(decision, dict):
        trace = loads_json(trial.get('trace_json'), {}) or {}
        if (trial.get('status') != 'success' or not verify_submission(dict(output=trial.get('output'), output_object=obj, trace=trace),
                run_id=str(run_id), version_id=trial['skill_version_id'])):
            raise forms.AuthoringFormError('example_decision_not_verified', 422)
        # Bind saved facts to the actual trial input, never the client's copy.
        saved = fetch_one(conn, 'SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,))
        if loads_json((saved or {}).get('inputs_json'), {}) != input:
            raise forms.AuthoringFormError('example_input_mismatch', 422)
        expected['decision_facts'] = fact_snapshot(decision)
        expected['calculations'] = calculations if calculations is not None else decision['calculations']
        if trial_input is not None:
            expected['trial_input'] = trial_input

    same = fetch_one(conn, '''SELECT example_id FROM authoring_examples WHERE skill_id=%s AND owner_user_id=%s
        AND archived_at IS NULL AND input_json=%s FOR UPDATE''', (skill_id, user_id, Jsonb(input)))
    if same:
        row = fetch_one(conn, '''UPDATE authoring_examples SET label=%s, expected_json=%s, source_run_id=%s
            WHERE example_id=%s RETURNING *''', (label, Jsonb(expected), str(run_id), same['example_id']))
    else:
        count = fetch_one(conn, '''SELECT count(*) AS n FROM authoring_examples
            WHERE skill_id=%s AND owner_user_id=%s AND archived_at IS NULL
            AND NOT (input_json ? 'workspace_review')''', (skill_id, user_id))['n']
        if count >= MAX_EXAMPLES:
            raise forms.AuthoringFormError('examples_full', 409)
        row = fetch_one(conn, '''INSERT INTO authoring_examples(example_id, skill_id, owner_user_id, label, input_json,
            expected_json, source_run_id) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
            (str(uuid4()), skill_id, user_id, label, Jsonb(input), Jsonb(expected), str(run_id)))
    conn.commit()
    return _project(row)


def archive_example(conn, *, form_draft_id, user_id, example_id) -> dict:
    from app.services import authoring_form_service as forms
    skill_id, _ = _draft_skill(conn, form_draft_id, user_id)
    done = fetch_one(conn, '''UPDATE authoring_examples SET archived_at=now() WHERE example_id=%s AND skill_id=%s
        AND owner_user_id=%s AND archived_at IS NULL AND NOT (input_json ? 'workspace_review')
        RETURNING example_id''', (example_id, skill_id, user_id))
    if not done:
        raise forms.AuthoringFormError('example_not_found', 404)
    conn.commit()
    return dict(example_id=str(done['example_id']), archived=True)


def workspace_expectations(conn, *, skill_id, user_id, root_id, material, run_id, update=None):
    """A single example per workspace material and trial, with independent item verdicts.

    The owning workspace holds its row lock while writing. Its transaction
    commits both the feedback choice and the example.
    """
    from app.services import authoring_form_service as forms
    from app.services.skill_reference_scope_service import digest

    scope = {'root': root_id, 'material': digest(material)}
    args = skill_id, user_id, Jsonb({'workspace_review': dict(scope, run_id=run_id)})
    select = '''SELECT example_id,expected_json FROM authoring_examples
        WHERE skill_id=%s AND owner_user_id=%s AND input_json=%s AND archived_at IS NULL'''
    saved = fetch_one(conn, select, args)
    original = saved or fetch_one(conn, select, (skill_id, user_id, Jsonb({'workspace_review': scope})))
    items = ((original or {}).get('expected_json') or {}).get('items') or {}
    existing = {key: entry for key, entry in items.items()
                if entry.get('run_id') == run_id}
    if update is None:
        return existing
    for item_key, entry in update.items():
        if 'remove_mark_id' in entry:
            if (existing.get(item_key) or {}).get('mark_id') == entry['remove_mark_id']:
                existing.pop(item_key)
        else:
            existing[item_key] = entry
    if len(existing) > MAX_EXAMPLES:
        raise forms.AuthoringFormError('examples_full', 409)
    expected = Jsonb({'items': existing})
    if saved:
        conn.execute('UPDATE authoring_examples SET expected_json=%s WHERE example_id=%s',
                     (expected, saved['example_id']))
    else:
        conn.execute('''INSERT INTO authoring_examples(example_id,skill_id,owner_user_id,input_json,label,expected_json,source_run_id)
            VALUES (%s,%s,%s,%s,%s,%s,%s)''', (str(uuid4()), *args, '工作台逐项期望', expected, run_id))
    return existing
