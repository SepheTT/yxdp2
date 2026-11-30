"""Old flow/batch drafts (mode='workflow') as stored data.

They can no longer be created or edited (Batch 2 retired the old flow editor),
but existing rows still open read-only, and an ability started from one of their
steps ("为这一步新建能力") stays an editable child while its return is pending.
Tests that need such rows insert them directly instead of going through the
retired creation path.
"""
from uuid import uuid4

from psycopg.types.json import Jsonb

from app.core.database import fetch_one
from app.schemas.authoring_form import WorkflowFormInput
from app.services import authoring_form_service as forms


def legacy_workflow_form(**fields):
    return WorkflowFormInput(**{'mode': 'workflow', 'name': '固定流程', 'cards': {
        'schema_version': 'workflow_cards/v1', 'form_revision': 0,
        'steps': [{'step_id': 'review', 'description': '检查'}]}, **fields})


def insert_legacy_workflow(conn, *, owner, form=None, contexts=None, state='editing'):
    form = form or legacy_workflow_form()
    data = form.model_dump() if hasattr(form, 'model_dump') else form
    return fetch_one(conn, '''INSERT INTO authoring_form_drafts
        (form_draft_id,owner_user_id,create_request_id,schema_version,form_json,generation_json,state)
        VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
        (str(uuid4()), owner, str(uuid4()), forms.FORM_SCHEMA_VERSION, Jsonb(data),
         Jsonb({'workflow_return_contexts': contexts}) if contexts else None, state))


def pending_child(conn, *, owner, form, is_admin=True, step_id='review', parent_form=None):
    """An ability draft whose return to an old flow step is still pending."""
    child = forms.create_form(conn, create_request_id=str(uuid4()), form=form, user_id=owner,
                              is_admin=is_admin, _workflow_child=True)
    parent = insert_legacy_workflow(conn, owner=owner, form=parent_form, contexts={step_id: dict(
        context_id=step_id, request_id=str(uuid4()), step_id=step_id, source_revision=0, step_hash='legacy',
        state='pending', child_form_draft_id=child['form_draft_id'])})
    return child, parent
