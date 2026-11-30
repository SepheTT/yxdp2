"""Parse resources before prompt rendering; identity comes from the host actor."""
from pydantic import ValidationError

from app.core.database import loads_json, fetch_one
from app.schemas.skill_runs import EncounterInput
from app.services import patient_record_run_context as contexts


def schema_fields(version):
    schema = version.get('input_schema')
    if schema is None:
        schema = loads_json(version.get('input_schema_json'), {})
    fields = (schema.get('fields') or []) if isinstance(schema, dict) else []
    return [f for f in fields if isinstance(f, dict)] if isinstance(fields, list) else []


def contains_encounter(value):
    if isinstance(value, dict):
        return bool({'encounter_id', 'version_id'} & value.keys()) or any(
            contains_encounter(v) for v in value.values())
    if isinstance(value, list):
        return any(contains_encounter(v) for v in value)
    return False


def validate_declaration(input_schema, output_schema):
    fields = (input_schema.get('fields') or []) if isinstance(input_schema, dict) else []
    declared = [f for f in fields if isinstance(f, dict) and f.get('type') == 'encounter']
    if len(declared) > 1:
        raise ValueError('PATIENT_RECORD_SINGLE_ENCOUNTER_REQUIRED')
    if declared:
        key = declared[0].get('key')
        if not isinstance(key, str) or not key.strip() or sum(isinstance(f, dict) and f.get('key') == key for f in fields) != 1:
            raise ValueError('PATIENT_RECORD_ENCOUNTER_FIELD_INVALID')
    def output_has_encounter(value):
        if isinstance(value, dict):
            return value.get('type') == 'encounter' or any(output_has_encounter(v) for v in value.values())
        return isinstance(value, list) and any(output_has_encounter(v) for v in value)
    if output_has_encounter(output_schema):
        raise ValueError('PATIENT_RECORD_ENCOUNTER_INPUT_ONLY')
    return declared


def parse_input(conn, version, inputs, *, user_id, input_files=None, case_id=None, supplementary_files=None,
                refresh_source=True):
    """Return text fields and one validated resource. Never grants from options/is_admin."""
    definition = version.get('compiled_dsl') or loads_json(version.get('compiled_dsl_json'), {}) or {}
    if version.get('runtime_mode') == 'workflow' and definition.get('format') == 'general_workflow_v2':
        if supplementary_files:
            raise ValueError('SUPPLEMENT_ENCOUNTER_REQUIRED')
        from app.services.workflow_v2_encounter_input import resource_start_inputs
        from app.services.patient_record_versions import resolve
        from app.services.batch_check_service import fixed_batch_child
        values = resource_start_inputs(definition, inputs, resolve_id=lambda eid: resolve(conn, eid),
                                       fixed_batch=fixed_batch_child(conn, definition) is not None)
        if contains_encounter(values) and (input_files or case_id):
            raise ValueError('PATIENT_RECORD_ENCOUNTER_MIXED_INPUT')
        if refresh_source:
            from app.services.general_workflow_v2_service import workflow_v2_start_fields
            for field in workflow_v2_start_fields(definition):
                if field['type'] not in ('encounter', 'list<encounter>') or values.get(field['key']) is None:
                    continue
                resources = values[field['key']] if field['type'] == 'list<encounter>' else [values[field['key']]]
                for resource in resources:
                    kind = fetch_one(conn, 'SELECT source_kind FROM encounter_versions WHERE version_id=%s',
                                     (resource['version_id'],))
                    # PDF batch admission remains owned by the existing per-item path.
                    if kind and kind['source_kind'] == 'mda_medcase':
                        refresh_resource(conn, resource, user_id)
        return values, None
    fields = schema_fields(version)
    declared = validate_declaration({'fields': fields}, {})
    key = declared[0]['key'] if declared else None
    resource = inputs.get(key) if key else None
    if declared and (input_files or case_id):
        raise ValueError('PATIENT_RECORD_ENCOUNTER_MIXED_INPUT')
    if any(contains_encounter(value) for name, value in inputs.items() if name != key):
        raise ValueError('PATIENT_RECORD_ENCOUNTER_NOT_DECLARED')
    if supplementary_files and resource is None:
        raise ValueError("SUPPLEMENT_ENCOUNTER_REQUIRED")
    if resource is None:
        if declared and declared[0].get('required'):
            raise ValueError('PATIENT_RECORD_ENCOUNTER_REQUIRED')
        return {k: v for k, v in inputs.items() if k != key}, None
    try:
        encounter = EncounterInput.model_validate(resource)
    except ValidationError as exc:
        raise ValueError('PATIENT_RECORD_ENCOUNTER_IDS_REQUIRED') from exc
    if any(v != v.strip() for v in (encounter.encounter_id, encounter.version_id)):
        raise ValueError('PATIENT_RECORD_ENCOUNTER_IDS_REQUIRED')
    if input_files or case_id:
        raise ValueError('PATIENT_RECORD_ENCOUNTER_MIXED_INPUT')
    from app.services.launch_contract_service import validate_encounter_launch_contract
    validate_encounter_launch_contract(version)
    refresh_resource(conn, encounter.model_dump(), user_id, refresh_source=refresh_source)
    from app.services.packet_v2_contract import enabled as packet_v2_enabled, freeze_route
    if packet_v2_enabled(version):
        from app.services.per_check_packet_contract import object_value, validate_packet_declaration
        validate_packet_declaration(version, validate_lookup_declarations=False)
        freeze_route(conn, object_value(version, 'skill_config')['packet_runtime'], version=version)
    else:
        from app.services.patient_record_models import resolve_skill_run_model
        resolve_skill_run_model(conn)  # Missing/wrong routes fail before persistence.
    return {k: v for k, v in inputs.items() if k != key}, encounter.model_dump()


def refresh_resource(conn, resource, user_id, *, refresh_source=True):
    user = contexts.load_user(conn, user_id)
    selected, _ = contexts.authorized_version(conn, resource['encounter_id'], resource['version_id'], user)
    if refresh_source:
        from app.services.patient_record_prerun_refresh import before_launch
        before_launch(selected, user)
