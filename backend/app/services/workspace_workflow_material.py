"""Material selection and child scope for the fixed workflow providers."""
from fastapi import HTTPException

from app.core.database import fetch_one
from app.services import batch_check_service as batches, document_section_organize as sections
from app.services import patient_record_run_context as records
from app.services import patient_record_structure_storage as structures
from app.services import patient_record_facts_storage as facts
from app.services import patient_record_versions as versions
from app.services.skill_reference_scope_service import digest
from app.services.workflow_v2_encounter_input import encounter_list

RECORDS = 'encounter_batch'
SECTIONS = 'document_parts'


def _record_identity(conn, resource, actor):
    version, run = records.authorized_version(conn, resource['encounter_id'], resource['version_id'], actor)
    directory = structures.directory(conn, version, run)
    generation = facts.current_selection(conn, version, run, directory=directory)['generation']
    return dict(version_revision=version['revision'], parse_run_id=run['parse_run_id'], file_id=version['file_id'],
                file_sha256=version['file_sha256'], structure_id=records.material_structure_id(directory, generation),
                facts_generation_id=generation['generation_id'] if generation else None,
                page_manifest_hash=digest(records.chat.page_manifest(conn, run)))


def record_selection(conn, resources, *, user_id):
    selected = encounter_list(resources, resolve_id=lambda identity: versions.resolve(conn, identity))
    actor = records.load_user(conn, user_id)
    if batches.require_readable_selection(conn, selected, actor):
        raise ValueError('workspace_workflow_record_unavailable')
    return dict(kind=RECORDS, objects=[
        dict(item_key=digest(resource), resource=resource, identity=_record_identity(conn, resource, actor))
        for resource in selected])


def section_selection(conn, file_id, *, user_id, item_keys=None):
    selection = dict(kind=SECTIONS, **sections.select_document(conn, file_id=file_id, user_id=user_id))
    if item_keys is None:
        return selection
    if (not isinstance(item_keys, list) or not item_keys or any(not isinstance(key, str) for key in item_keys)
            or len(item_keys) != len(set(item_keys))):
        raise ValueError('workspace_workflow_sections_invalid')
    requested = set(item_keys)
    objects = [item for item in selection['objects'] if item['item_key'] in requested]
    if len(objects) != len(requested):
        raise ValueError('workspace_workflow_sections_changed')
    return {**selection, 'objects': objects, 'selected_item_keys': [item['item_key'] for item in objects],
            'original_object_count': len(selection['objects'])}


def read_selection(conn, saved, *, user_id):
    kind = saved.get('kind')
    if kind == SECTIONS:
        kwargs = {'item_keys': saved['selected_item_keys']} if 'selected_item_keys' in saved else {}
        current = section_selection(conn, saved['manifest']['file_id'], user_id=user_id, **kwargs)
        if current != saved:
            raise ValueError('workspace_material_changed')
        return current
    if kind != RECORDS or not saved.get('objects'):
        raise ValueError('workspace_material_binding_invalid')
    actor = records.load_user(conn, user_id)
    objects = []
    for item in saved['objects']:
        resource = item['resource']
        if item['item_key'] != digest(resource):
            raise ValueError('workspace_material_binding_invalid')
        try:
            identity = _record_identity(conn, resource, actor)
        except (HTTPException, ValueError, OSError):
            identity = None
        objects.append(item if identity == item['identity'] else None)
    if not any(objects):
        raise ValueError('workspace_material_unavailable')
    return dict(kind=kind, objects=objects)


def launch_selection(conn, saved, *, user_id):
    current = read_selection(conn, saved, user_id=user_id)
    if current != saved:
        raise ValueError('workspace_material_changed')
    return current


def _child_item(material, node_id, object_key):
    expected_node = 'check_record' if material['kind'] == RECORDS else 'organize'
    if node_id != expected_node:
        return None
    return next((item for item in material['objects'] if item and item['item_key'] == object_key), None)


def freeze_child_material(conn, declared, binding, material, *, node_id, object_key, inputs, input_files, user_id):
    item = _child_item(material, node_id, object_key)
    if not item or input_files:
        raise ValueError('workspace_material_binding_invalid')
    if material['kind'] == RECORDS:
        from app.services.patient_record_skill_input import contains_encounter
        if [value for value in inputs.values() if contains_encounter(value)] != [item['resource']]:
            raise ValueError('workspace_material_binding_invalid')
    return dict(item_hash=digest(item), input_files=[], supplementary_files=[])


def verify_child_material(conn, declared, binding, material, claim, *, user_id):
    item = _child_item(material, claim['node_id'], claim['object_key'])
    if item is None or claim['selection'] != dict(item_hash=digest(item), input_files=[], supplementary_files=[]):
        return False
    if material['kind'] == RECORDS:
        saved = fetch_one(conn, 'SELECT context_json FROM encounter_run_bindings WHERE run_id=%s', (claim['run_id'],))
        if saved:
            from app.core.database import loads_json
            context = loads_json(saved['context_json'], {})
            identity = item['identity']
            return (all(context.get(key) == value for key, value in item['resource'].items())
                    and all(context.get(key) == identity[key] for key in (
                        'version_revision', 'parse_run_id', 'file_id', 'file_sha256', 'structure_id'))
                    and context.get('generation_id') == identity['facts_generation_id']
                    and digest(context.get('page_manifest')) == identity['page_manifest_hash'])
        return False
    return True
