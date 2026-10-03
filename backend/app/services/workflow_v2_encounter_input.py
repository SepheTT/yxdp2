"""Strict V2 resource values. These IDs never become prompt text or grants."""
from pydantic import ValidationError

from app.schemas.skill_runs import EncounterInput


def encounter_value(value):
    if not isinstance(value, dict):
        raise ValueError('workflow_encounter_input_invalid')
    try:
        resource = EncounterInput.model_validate(value)
    except ValidationError as exc:
        raise ValueError('workflow_encounter_input_invalid') from exc
    if any(v != v.strip() for v in (resource.encounter_id, resource.version_id)):
        raise ValueError('workflow_encounter_input_invalid')
    return resource.model_dump()


def encounter_list(value, *, resolve_id=None):
    if not isinstance(value, list) or not 1 <= len(value) <= 50:
        raise ValueError('workflow_encounter_batch_size_invalid')
    resources = [encounter_value(item) for item in value]
    identities = [resolve_id(item['encounter_id']) if resolve_id else item['encounter_id']
                  for item in resources]
    if len(set(identities)) != len(identities):
        raise ValueError('workflow_encounter_duplicate')
    return resources


def resource_start_inputs(definition, inputs, *, resolve_id=None):
    from app.services.general_workflow_v2_service import workflow_v2_start_fields
    from app.services.patient_record_skill_input import contains_encounter
    fields = workflow_v2_start_fields(definition)
    declared = {f['key']: f for f in fields if f['type'] in ('encounter', 'list<encounter>')}
    values = dict(inputs)
    for key, field in declared.items():
        value = values.get(key)
        if value is None:
            if field.get('required'):
                raise ValueError('workflow_encounter_input_required')
            continue
        values[key] = (encounter_list(value, resolve_id=resolve_id)
                       if field['type'] == 'list<encounter>' else encounter_value(value))
    if any(contains_encounter(v) for k, v in values.items() if k not in declared):
        raise ValueError('PATIENT_RECORD_ENCOUNTER_NOT_DECLARED')
    return values
