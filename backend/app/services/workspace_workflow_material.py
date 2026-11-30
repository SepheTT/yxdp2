"""Material selection and child scope for the fixed workflow providers."""
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
import functools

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
CHAIN = 'step_chain'
TABLE = 'table_batch'
TABLE_TRIAL_MAX = 2
TABLE_NODE = 'judge'
CHAIN_READER = 'step_1'
CHAIN_WRITER = 'step_2'
CHAIN_FILE_FIELD = 'material_file'
CHAIN_HANDOFF_FIELD = 'previous'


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


def chain_selection(conn, file_id, *, user_id):
    """One main file; the first step reads it through the single-file reader."""
    from app.services.ordinary_file_material import open_material

    if not isinstance(file_id, str) or not file_id:
        raise ValueError('workspace_material_invalid')
    manifest = open_material(conn, file_id=file_id, user_id=user_id).manifest()
    item = dict(file_id=file_id, material_revision=manifest['material_revision'])
    return dict(kind=CHAIN, objects=[dict(item, item_key=digest(item))])


def _table_mapping(mapping, *, policy, grouping):
    from app.services.authoring_workspace_table import Mapping, confirmed_mapping, _parse
    from app.services.fixed_batch_authoring import validate_table_grouping

    if not isinstance(mapping, dict) or grouping not in ('row', 'group'):
        raise ValueError('workspace_material_invalid')
    if policy:
        mapping = confirmed_mapping(mapping, policy)
    else:
        # Exactly what the ordinary table entry previews and starts with (calculation and tool
        # columns included), so the frozen material and the runtime read the same groups.
        _parse(Mapping, {k: v for k, v in mapping.items() if k in Mapping.model_fields})
        mapping = deepcopy(mapping)
    validate_table_grouping(grouping, mapping)
    return mapping


def table_material(conn, file_id, mapping, *, policy, grouping, user_id):
    """The confirmed mapping and the whole table as the batch reads it."""
    if not isinstance(file_id, str) or not file_id:
        raise ValueError('workspace_material_invalid')
    mapping = _table_mapping(mapping, policy=policy, grouping=grouping)
    return mapping, _read_table(conn, file_id, mapping, user_id=user_id, allow_partial=bool(policy))


def table_selection(conn, file_id, mapping, *, policy, grouping, user_id, limit=TABLE_TRIAL_MAX):
    """The whole table as the batch reads it; each object keeps the runtime's own item key."""
    from app.services.table_review_service import digest as table_digest

    mapping, material = table_material(conn, file_id, mapping, policy=policy, grouping=grouping, user_id=user_id)
    if not 1 <= len(material['objects']) <= limit:
        raise ValueError('workspace_workflow_table_size')
    return dict(kind=TABLE, file_id=file_id, mapping=mapping, policy=policy, grouping=grouping,
                material_hash=table_digest(material), objects=[dict(item_key=obj['item_key'],
                row_indices=obj['row_indices']) for obj in material['objects']])


def _read_table(conn, file_id, mapping, *, user_id, allow_partial):
    """The same prepared groups the table runtime reads, opened under the library grant of this reader."""
    from app.services.table_prescription_material import prepare_table_prescriptions
    from app.services.table_review_entry_service import file_path

    actor = records.load_user(conn, user_id)
    path = file_path(conn, file_id, user_id, actor.role == 'admin', verify_content=True)
    tool_definitions = None
    if mapping.get('tool_inputs'):
        # The same registry fallback the runtime read uses (user_table_review.read_material).
        from app.services.check_runner.tools import REGISTRY
        tool_definitions = [dict(tool=name, inputs=[dict(key=key, required=False) for key, _, _ in REGISTRY[name].inputs])
                            for name in mapping['tool_inputs'] if name in REGISTRY]
    if mapping.get('mapping_version') != 'user-table-coordinates/v1':
        raise ValueError('generic_table_mapping_required')
    return prepare_table_prescriptions(path, file_id=file_id, sheet=mapping['sheet'], header_rows=mapping['header_rows'],
        data_start_row=mapping['data_start_row'], column_mapping=mapping['column_mapping'],
        mapping_version=mapping['mapping_version'], group_key_field=mapping.get('group_key_field'),
        supply_days_mapping=mapping.get('supply_days_mapping'), group_continuation=mapping.get('group_continuation'),
        tool_inputs=mapping.get('tool_inputs'), tool_definitions=tool_definitions, allow_partial=allow_partial)


# One reader operation (a page, a preview, an access check) re-checks the same bound material many
# times: once per step claim, per readback, per exit. Within that one operation the answer cannot
# change, so it is read once; nothing is kept between operations.
_READS = ContextVar('workspace_material_reads', default=None)


@contextmanager
def read_once():
    token = _READS.set({}) if _READS.get() is None else None
    try:
        yield
    finally:
        if token is not None:
            _READS.reset(token)


def reads_once(function):
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        with read_once():
            return function(*args, **kwargs)
    return wrapper


def cached(key, compute):
    cache = _READS.get()
    if cache is None:
        return compute()
    if key not in cache:
        try:
            cache[key] = (True, compute())
        except Exception as exc:  # the same refusal is raised again for the same read
            cache[key] = (False, exc)
    ok, value = cache[key]
    if not ok:
        raise value
    return deepcopy(value) if isinstance(value, (dict, list)) else value


def read_selection(conn, saved, *, user_id):
    return cached(('selection', user_id, digest(saved)), lambda: _read_selection(conn, saved, user_id=user_id))


def _read_selection(conn, saved, *, user_id):
    kind = saved.get('kind')
    if kind == TABLE:
        from app.schemas.skill_runs import BATCH_OBJECT_MAX

        # The size was enforced when this table was chosen; a re-read only proves it is unchanged.
        current = table_selection(conn, saved['file_id'], saved['mapping'], policy=saved.get('policy'),
                                  grouping=saved['grouping'], user_id=user_id, limit=BATCH_OBJECT_MAX)
        if current != saved:
            raise ValueError('workspace_material_changed')
        return current
    if kind == CHAIN:
        if len(saved.get('objects') or []) != 1:
            raise ValueError('workspace_material_binding_invalid')
        current = chain_selection(conn, saved['objects'][0]['file_id'], user_id=user_id)
        if current != saved:
            raise ValueError('workspace_material_changed')
        return current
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


def _chain_inputs(declared):
    """Each declared chain step's node and its single input key (either declaration version)."""
    from app.services import workspace_workflow_chain as chains
    return {step['node']: step['input_key'] for step in chains.steps((declared or {}).get('requirements'))}


def _child_item(material, node_id, object_key, declared=None):
    if material['kind'] == CHAIN:
        expected_nodes = tuple(_chain_inputs(declared)) if declared else (CHAIN_READER, CHAIN_WRITER)
    else:
        expected_nodes = {RECORDS: ('check_record',), SECTIONS: ('organize',), TABLE: (TABLE_NODE,)}[material['kind']]
    if node_id not in expected_nodes:
        return None
    if material['kind'] == CHAIN:
        # A step outside an iteration carries the runtime's root object key.
        return material['objects'][0] if object_key == 'root' and material['objects'][0] else None
    return next((item for item in material['objects'] if item and item['item_key'] == object_key), None)


def chain_step_files(material, node_id):
    """Only the first step reads the bound file; later steps receive the handoff only."""
    return [material['objects'][0]['file_id']] if node_id == CHAIN_READER else []


def _child_selection(material, item, node_id):
    files = chain_step_files(material, node_id) if material['kind'] == CHAIN else []
    return dict(item_hash=digest(item), input_files=files, supplementary_files=[])


def freeze_child_material(conn, declared, binding, material, *, node_id, object_key, inputs, input_files, user_id):
    item = _child_item(material, node_id, object_key, declared)
    if not item:
        raise ValueError('workspace_material_binding_invalid')
    selection = _child_selection(material, item, node_id)
    if material['kind'] == CHAIN:
        # The first step receives exactly the bound file; every later step only the earlier step's text.
        key = _chain_inputs(declared)[node_id]
        expected = ({key: item['file_id']} if node_id == CHAIN_READER else None)
        if (input_files != selection['input_files']
                or (expected is not None and inputs != expected)
                or (expected is None and (set(inputs) != {key} or not isinstance(inputs[key], str)))):
            raise ValueError('workspace_material_binding_invalid')
        return selection
    if input_files:
        raise ValueError('workspace_material_binding_invalid')
    if material['kind'] == TABLE and (len(inputs) != 1 or not all(isinstance(v, str) for v in inputs.values())):
        # The reviewer receives only the rendered object text of this item.
        raise ValueError('workspace_material_binding_invalid')
    if material['kind'] == RECORDS:
        from app.services.patient_record_skill_input import contains_encounter
        if [value for value in inputs.values() if contains_encounter(value)] != [item['resource']]:
            raise ValueError('workspace_material_binding_invalid')
    return selection


def verify_child_material(conn, declared, binding, material, claim, *, user_id):
    item = _child_item(material, claim['node_id'], claim['object_key'], declared)
    if item is None or claim['selection'] != _child_selection(material, item, claim['node_id']):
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
