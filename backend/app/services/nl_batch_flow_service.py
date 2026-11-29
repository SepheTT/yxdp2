"""Plain-language creation coordinator over the existing form and V2 owners."""
from app.core.database import fetch_one, loads_json
from app.services.authoring_form_service import AuthoringFormError
from app.services.fixed_batch_authoring import definition_for
from app.services.general_workflow_v2_service import DependencyUnavailable


def eligible_single(conn, *, skill_id, version_id, kind, user_id, is_admin):
    from app.services.general_workflow_v2_service import DbDependencyResolver
    from app.services.patient_record_skill_input import schema_fields
    from app.services.decision_rules_lifecycle import declaration
    resolved = DbDependencyResolver(conn, user_id=user_id, is_admin=is_admin,
        ensure_bindings=False).resolve_skill(node_id='batch_single', skill_id=skill_id, skill_version_id=version_id)
    if resolved.get('external_write_capable'):
        raise ValueError('batch_flow_published_readonly_required')
    child = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s', (skill_id, version_id))
    if not child or not child.get('is_published') or child.get('runtime_mode') != 'deep_agent':
        raise ValueError('batch_flow_published_readonly_required')
    schema = loads_json(child.get('output_schema_json'), {}) or {}
    ledger = False
    if kind == 'table':
        from app.services.check_items_contract import declaration as check_items, TABLE_MARKER
        from app.services.material_blocks.skill_input import config
        ledger = config(child).get('table_review_contract') == TABLE_MARKER and check_items(child) is not None
    if not schema.get('author_shape') and not schema.get('decision_rules') and not ledger:
        raise ValueError('batch_flow_report_contract_required')
    if kind == 'encounter':
        from app.services.encounter_skill_run_launch import eligible_child
        from app.services.patient_record_publish_service import assert_encounter_publish_ready
        child = eligible_child(conn, skill_id=skill_id, version_id=version_id, user_id=user_id)
        assert_encounter_publish_ready(conn, child)
        fields = schema_fields(child)
        # The current fixed shell passes only the record and optional focus.
        if (len([f for f in fields if f.get('type') == 'encounter']) != 1 or any(
                f.get('type') != 'encounter' and f.get('key') not in ('focus', 'focus_scope') for f in fields)):
            raise ValueError('batch_flow_extra_inputs_unsupported')
    else:
        if declaration(child) is not None:
            raise ValueError('decision_table_batch_unsupported')
        definition_for(child, kind)  # Validates the real single text input contract.
    return dict(child)


def options(conn, *, user_id, is_admin=False):
    from app.services.general_workflow_v2_service import build_workflow_v2_skill_catalog
    result = []
    for item in build_workflow_v2_skill_catalog(conn, user_id=user_id, is_admin=is_admin):
        fields = item.get('input_fields') or []
        kind = 'encounter' if any(f.get('type') == 'encounter' for f in fields) else 'table'
        try:
            child = eligible_single(conn, skill_id=item['skill_id'], version_id=item['version_id'],
                                    kind=kind, user_id=user_id, is_admin=is_admin)
        except (ValueError, OSError, DependencyUnavailable):
            continue
        result.append(dict(skill_id=item['skill_id'], version_id=item['version_id'], object_kind=kind,
            name=item['display_name'], version_label=item.get('version_label') or '',
            description=child.get('clinical_intent') or child.get('logic_notes') or ''))
    return result


def assemble(conn, form, *, user_id, is_admin):
    plan = form.batch_plan
    if plan.unsupported_reason:
        raise AuthoringFormError('batch_flow_out_of_scope')
    if not plan.confirmed or not plan.child_skill_id or not plan.child_version_id:
        raise AuthoringFormError('batch_flow_confirm_single_required')
    if plan.object_kind == 'table' and plan.grouping == 'unspecified':
        raise AuthoringFormError('batch_flow_grouping_required')
    if not plan.summary_requirement.strip():
        raise AuthoringFormError('batch_flow_summary_required')
    try:
        child = eligible_single(conn, skill_id=plan.child_skill_id, version_id=plan.child_version_id,
            kind=plan.object_kind, user_id=user_id, is_admin=is_admin)
    except (ValueError, DependencyUnavailable) as exc:
        raise AuthoringFormError(getattr(exc, 'code', str(exc)), 409) from exc
    original = form.authoring_entry.original_text if form.authoring_entry else plan.original_text
    from app.services.fixed_batch_authoring import table_execution_settings
    execution = table_execution_settings(child) if plan.object_kind == 'table' else None
    if execution and execution['table_input_policy']['grouping'] != plan.grouping:
        raise AuthoringFormError('batch_flow_grouping_mismatch', 409)
    return dict(object_type='workflow', display_name=form.name, description=form.purpose or original,
        workflow_spec=dict(format='general_workflow_v2', workflow_definition=definition_for(child, plan.object_kind),
                           **{**(execution or {}), 'batch_report': {'requirement': plan.summary_requirement}}),
        resources=[], environment_requirements=[], open_questions=[])


def validate_source(conn, session, candidate, *, user_id, is_admin):
    from app.schemas.authoring_form import parse_form
    from app.services.authoring_form_assembler import form_candidate_hash
    source = session['form_source']
    try:
        form = parse_form(source['batch_form'])
        rebuilt = assemble(conn, form, user_id=user_id, is_admin=is_admin)
        return [] if form_candidate_hash(rebuilt) == form_candidate_hash(candidate) else ['form_source_changed']
    except (ValueError, KeyError, AuthoringFormError):
        return ['form_source_changed']
