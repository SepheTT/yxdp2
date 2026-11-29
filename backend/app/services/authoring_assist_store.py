"""What the creation assistant said about a draft, and what the author chose, kept beside the form.

Never part of the form: saving here does not bump the revision or touch the form hash. Each entry
records the revision it was made against, so the page can tell what is current and what is older.
Taking a suggestion changes the form itself and goes through the normal save.
"""
from __future__ import annotations

import hashlib
import json
import re

from psycopg.types.json import Jsonb

from app.core.database import fetch_one, utc_now_iso

CHOICES = ('apply', 'self', 'skip')
VERDICTS = ('right', 'wrong')
MAX_TRIAL_ROUNDS = 20
MAX_TRIAL_RUNS = 10
MAX_TEXT = 2000
RUN_ID = re.compile(r'^[0-9a-fA-F-]{8,64}$')


def item_key(*parts) -> str:
    """A suggestion's identity across reviews: its kind, place, quote and wording, not its position."""
    exact = [str(p or '').strip() for p in parts]
    return hashlib.sha256(json.dumps(exact, ensure_ascii=False).encode()).hexdigest()[:16]


def public_assist(assist):
    return {key: value for key, value in assist.items() if key not in ('workspace', 'workspace_source')}


def _update(conn, form_draft_id: str, user_id: str, change) -> dict:
    from app.services import authoring_form_service as forms
    row = forms._owned(conn, form_draft_id, user_id, for_update=True)
    forms.require_independent_entry(conn, row, row['form_json'])
    forms.reject_question_form(row)
    if row['state'] == 'archived':
        raise forms.AuthoringFormError('form_archived', 409)
    assist = dict(row.get('assist_json') or {})
    change(assist, row)
    saved = fetch_one(conn, '''UPDATE authoring_form_drafts SET assist_json=%s, updated_at=now()
        WHERE form_draft_id=%s RETURNING assist_json''', (Jsonb(assist), form_draft_id))
    conn.commit()
    return public_assist(saved['assist_json'])


def save_review(conn, *, form_draft_id, user_id, revision, review) -> dict | None:
    """Kept only while the form is still at the revision it looked at; a later edit makes it moot."""
    def change(assist, row):
        if row['revision'] == revision:
            assist['review'] = dict(revision=revision, at=utc_now_iso(), result=review)
    return _update(conn, form_draft_id, user_id, change)


def set_choice(conn, *, form_draft_id, user_id, key, choice, review_at, expected_revision=None) -> dict:
    """A choice answers one suggestion of one look; a choice sent for an older look is refused."""
    from app.services import authoring_form_service as forms
    if choice is not None and choice not in CHOICES:
        raise forms.AuthoringFormError('assist_choice_invalid', 422)

    def change(assist, row):
        review = assist.get('review') or {}
        if review.get('at') != review_at:
            raise forms.AuthoringFormError('assist_review_changed', 409)
        revision = expected_revision if expected_revision is not None else review.get('revision')
        if row['revision'] != revision:
            raise forms.AuthoringFormError('form_revision_conflict', 409)
        result = review.get('result') or {}
        keys = {item.get('key') for item in [*(result.get('issues') or []), *(result.get('questions') or [])]}
        if key not in keys:
            raise forms.AuthoringFormError('assist_item_not_found', 404)
        choices = dict(assist.get('choices') or {})
        if (choices.get(key) or {}).get('applied'):
            raise forms.AuthoringFormError('assist_edit_changed', 409)
        if choice is None:
            choices.pop(key, None)
        else:
            choices[key] = dict(choice=choice, at=utc_now_iso(), revision=row['revision'], review_at=review_at)
        assist['choices'] = choices
    return _update(conn, form_draft_id, user_id, change)


def change_adopted_text(conn, *, form_draft_id, user_id, is_admin, key, choice, review_at, expected_revision, text=None):
    """Save the exact accepted edit and its choice under the same draft lock."""
    from copy import deepcopy
    from app.services import authoring_form_service as forms
    from app.services.authoring_assist_service import valid_edit

    row = forms._owned(conn, form_draft_id, user_id, for_update=True)
    forms.reject_question_form(row)
    if row['state'] == 'archived':
        raise forms.AuthoringFormError('form_archived', 409)
    assist = deepcopy(row.get('assist_json') or {})
    review = assist.get('review') or {}
    if review.get('at') != review_at:
        raise forms.AuthoringFormError('assist_review_changed', 409)
    result = review.get('result') or {}
    question = next((q for q in result.get('questions', []) if q.get('key') == key), None)
    issue = next((i for i in result.get('issues', []) if i.get('key') == key), None)
    if not question and not issue:
        raise forms.AuthoringFormError('assist_item_not_found', 404)
    choices = assist.setdefault('choices', {})
    previous = choices.get(key) or {}
    applied = previous.get('applied') or {}
    receipt = dict(key=key, choice=choice, review_at=review_at, expected_revision=expected_revision, text=text)
    if assist.get('last_text_choice') == receipt:
        return forms.get_form(conn, form_draft_id=form_draft_id, user_id=user_id, is_admin=is_admin)
    if expected_revision != row['revision']:
        raise forms.AuthoringFormError('form_revision_conflict', 409)
    form = forms.parse_form(row['form_json'])
    if choice is None:
        section = applied.get('section')
        if section not in forms.COMMON_AUTHORING_SECTIONS or getattr(form, section) != applied.get('after'):
            raise forms.AuthoringFormError('assist_edit_changed', 409)
        after = applied['before']
        choices.pop(key)
    elif choice == 'apply' and not previous.get('applied'):
        if question:
            edit = valid_edit(form, dict(section=question.get('section'), op='append', text=text))
        elif issue.get('kind') == '应由程序计算':
            edit = None
        else:
            edit = valid_edit(form, issue.get('edit'))
        if not edit:
            raise forms.AuthoringFormError('assist_edit_changed', 409)
        section = edit['section']
        before = getattr(form, section)
        if edit['op'] == 'append':
            after = (before.rstrip() + '\n' if before.strip() else '') + edit['text']
        else:
            after = before.replace(edit['find'], edit['text'], 1)
        choices[key] = dict(choice='apply', at=utc_now_iso(), revision=row['revision'] + 1, review_at=review_at,
            applied=dict(section=section, before=before, after=after))
    else:
        raise forms.AuthoringFormError('assist_choice_invalid', 422)
    assist['last_text_choice'] = receipt
    updated = form.model_copy(update={section: after})
    return forms.update_form(conn, form_draft_id=form_draft_id, expected_revision=expected_revision,
                             form=updated, user_id=user_id, is_admin=is_admin, _assist=assist)


def confirm_understanding(conn, *, form_draft_id, user_id, revision) -> dict:
    """The author confirmed what the platform made of the checks at this revision. The confirmation is the
    checklist's own review hash, so a later prepare that organizes the same checklist keeps it."""
    from app.services import authoring_form_service as forms
    from app.services.authoring_form_compile_service import _generation

    def change(assist, row):
        if row['revision'] != revision:
            raise forms.AuthoringFormError('form_revision_conflict', 409)
        generation = _generation(row, revision) or {}
        if not generation.get('checks_review_hash'):
            raise forms.AuthoringFormError('form_prepare_required', 409)
        assist['understanding'] = dict(hash=generation['checks_review_hash'], at=utc_now_iso(), revision=revision)
    return _update(conn, form_draft_id, user_id, change)


def save_shape_proposal(conn, *, form_draft_id, user_id, revision, proposal) -> dict:
    def change(assist, row):
        if row['revision'] == revision:
            assist['shape_proposal'] = dict(revision=revision, at=utc_now_iso(), result=proposal)
    return _update(conn, form_draft_id, user_id, change)


def _text(value, limit=MAX_TEXT) -> str:
    return str(value or '')[:limit]


def _clean_run(run) -> dict:
    from app.services import authoring_form_service as forms
    if not isinstance(run, dict) or not RUN_ID.match(str(run.get('run_id') or '')):
        raise forms.AuthoringFormError('assist_trial_invalid', 422)
    verdict = run.get('verdict')
    if verdict is not None and verdict not in VERDICTS:
        raise forms.AuthoringFormError('assist_trial_invalid', 422)
    feedback = run.get('feedback') if isinstance(run.get('feedback'), dict) else None
    diagnosis = run.get('diagnosis') if isinstance(run.get('diagnosis'), dict) else None
    return dict(run_id=str(run['run_id']), label=_text(run.get('label'), 200),
                input=run.get('input') if isinstance(run.get('input'), dict) else {}, verdict=verdict,
                feedback=dict(kind=_text(feedback.get('kind'), 40), text=_text(feedback.get('text'))) if feedback else None,
                diagnosis=dict(cause=_text(diagnosis.get('cause'), 40), evidence=_text(diagnosis.get('evidence')))
                if diagnosis else None)


def save_trial_rounds(conn, *, form_draft_id, user_id, rounds, is_admin=False) -> dict:
    """Each round: the version that ran, the materials it ran on and what the author marked. A run new to
    the record must be the caller's own readable trial of this draft, on the version its round names."""
    from app.services import authoring_form_service as forms
    from app.services.authoring_trial_diagnose_service import draft_trial_row
    if not isinstance(rounds, list) or len(rounds) > MAX_TRIAL_ROUNDS:
        raise forms.AuthoringFormError('assist_trial_invalid', 422)
    clean = []
    for item in rounds:
        runs = item.get('runs') if isinstance(item, dict) else None
        if not isinstance(runs, list) or len(runs) > MAX_TRIAL_RUNS or not str(item.get('version_id') or ''):
            raise forms.AuthoringFormError('assist_trial_invalid', 422)
        clean.append(dict(version_id=_text(item['version_id'], 64), at=_text(item.get('at'), 40) or utc_now_iso(),
                          change=_text(item.get('change')), runs=[_clean_run(run) for run in runs]))

    def change(assist, row):
        prior_runs = {run['run_id']: run for item in assist.get('trial_rounds') or [] for run in item.get('runs') or []}
        known = {run['run_id']: item.get('version_id') for item in assist.get('trial_rounds') or [] for run in item.get('runs') or []}
        for item in clean:
            for run in item['runs']:
                if run['run_id'] in known:
                    # A run already on record stays on the version it ran on.
                    if known[run['run_id']] != item['version_id']:
                        raise forms.AuthoringFormError('assist_trial_invalid', 422)
                for key in ('annotations', 'reviewed_at', 'reviewed_revision'):
                    if key in prior_runs.get(run['run_id'], {}):
                        run[key] = prior_runs[run['run_id']][key]
                # Always bind on the server, including re-confirmation of a known run.
                trial = draft_trial_row(conn, row, run['run_id'], user_id=user_id, is_admin=is_admin)
                if str(trial['skill_version_id']) != item['version_id']:
                    raise forms.AuthoringFormError('assist_trial_invalid', 422)
                from app.services.decision_rules_lifecycle import declaration
                version = fetch_one(conn, 'SELECT output_schema_json,skill_config_json FROM skill_versions WHERE skill_version_id=%s', (item['version_id'],))
                rule = declaration(version or {})
                if rule:
                    run['rules_hash'] = rule['sha256']
                    run['stale'] = False
        assist['trial_rounds'] = clean
    return _update(conn, form_draft_id, user_id, change)
