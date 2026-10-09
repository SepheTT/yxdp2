"""Deterministic cards -> existing Workflow V2. No writes, models or new runtime.

Refs use public output keys. A step's self ref is legal only in its handoff;
for an each card it selects the single body result, while later cards consume
that container's items/item_statuses/count. collect.values selects this card's
explicit wait_all helper. Machine IDs are derived from stable step identities.
"""
import hashlib
from typing import Any
from pydantic import ValidationError
from app.schemas.workflow_cards import WorkflowCards, MAX_OUTPUT_FIELDS, MAX_COLLECT_SOURCES
from app.services import general_workflow_v2_service as v2
from app.services.general_workflow_v2_registry import (
    NODE_SPECS, MAX_TOP_LEVEL_NODES, MAX_TOP_LEVEL_EDGES,
    WORKFLOW_V2_FORMAT, WORKFLOW_V2_SCHEMA_VERSION, WORKFLOW_V2_NODE_VERSION,
)
from app.services.general_workflow_v2_studio_projection import read_workflow_v2_call_contract


def _issue(code, step_id=None, field=None, **params):
    return dict(code=code, step_id=step_id, field=field, source='platform', params=params)


def _node(identity, kind, config, label=''):
    spec = NODE_SPECS[kind]
    return dict(id=identity, type=kind, node_version=WORKFLOW_V2_NODE_VERSION,
                label=label or spec.user_label, position={'x': 0, 'y': 0}, config=config,
                error_policy={'mode': 'stop', 'max_attempts': 1})


def _id(step_id, role):
    return 'card_' + hashlib.sha256(f'{step_id}:{role}'.encode()).hexdigest()[:24]


def _ref(node_id, output_key, path=None):
    return dict(scope='node', node_id=node_id, output_key=output_key, path=path or [])


def map_workflow_card_issue(item, step_node_map):
    """Never expose host messages, asset IDs or graph paths to the form."""
    code = item.get('code', 'cards_graph_invalid')
    step_id = next((sid for sid, mapping in step_node_map.items()
                    if item.get('node_id') is not None and item.get('node_id') in [mapping['container'], mapping['skill'],
                        mapping['merge'], *mapping['extracts']]), None)
    field = item.get('field') or ''
    if code == 'workflow_dependency_unresolved':
        code, field = 'workflow_skill_unavailable', 'skill_ref'
    elif code in {'workflow_graph_invalid', 'workflow_execution_budget_exceeded'}:
        return _issue('cards_graph_limit')
    elif code in {'workflow_value_ref_invalid', 'workflow_value_not_upstream'}:
        code = 'cards_source_not_upstream'
    elif code == 'workflow_type_mismatch':
        code = 'workflow_skill_input_invalid'
    if field.startswith('input_mapping.'):
        field = 'inputs.' + field.split('.', 1)[1]
    elif field.startswith('input_encoding'):
        code, field = 'cards_encoding_invalid', field.replace('input_encoding', 'inputs', 1)
    elif field == 'input_mapping':
        field = 'inputs'
    elif field == 'items_ref':
        field = 'items_source'
    elif field.startswith('body'):
        field = 'handoff'
    elif field not in {'skill_ref', 'inputs', 'items_source', 'handoff'}:
        field = 'output_fields' if step_id is None else None
    return _issue(code, step_id, field)


def validate_workflow_cards(conn, cards, *, user_id, is_admin=False, parent_skill=None):
    """Precheck an incomplete draft. A blocking issue means no projection/hash.

    The returned graph has no frozen dependencies. Apply owns their generation.
    Client DTOs cannot supply graph, map, manifest or hash fields.
    """
    try:
        # Revalidate model instances too; callers may have used model_construct.
        draft = WorkflowCards.model_validate(cards.model_dump() if isinstance(cards, WorkflowCards) else cards)
    except ValidationError as exc:
        issues = []
        for error in exc.errors(include_input=False):
            loc = error['loc']
            step_id = None
            if len(loc) > 1 and loc[0] == 'steps' and isinstance(loc[1], int):
                raw = cards.model_dump() if isinstance(cards, WorkflowCards) else cards
                rows = raw.get('steps', []) if isinstance(raw, dict) else []
                if loc[1] < len(rows) and isinstance(rows[loc[1]], dict):
                    sid = rows[loc[1]].get('step_id')
                    if isinstance(sid, str) and len(sid) <= 64:
                        step_id = sid
            code = 'cards_graph_limit' if error['type'] == 'too_long' else 'cards_dto_invalid'
            issues.append(_issue(code, step_id, str(loc[2] if step_id and len(loc) > 2 else loc[0]) if loc else None))
        return dict(revision=None, issues=issues, warnings=[], step_node_map={})
    rows = [s.model_dump() for s in draft.steps]
    result = dict(revision=draft.form_revision, issues=[], warnings=[], step_node_map={})
    issues, warnings, mapping = result['issues'], result['warnings'], result['step_node_map']
    def fail(code, sid=None, field=None):
        issues.append(_issue(code, sid, field))
    ids = [s['step_id'] for s in rows]
    if len(ids) != len(set(ids)):
        fail('cards_identity_invalid', field='steps')
    if not rows:
        fail('cards_skill_missing', field='steps')
    contracts = {}
    for s in rows:
        sid = s['step_id']
        mapping[sid] = dict(container=_id(sid, 'iteration' if s['handling'] == 'each' else 'skill'),
                            skill=_id(sid, 'skill'), merge=None, extracts=[])
        if not s['skill_ref']:
            fail('cards_skill_missing', sid, 'skill_ref')
        else:
            pin = s['skill_ref']
            try:
                contract = read_workflow_v2_call_contract(conn, skill_id=pin['skill_id'],
                    version_id=pin['skill_version_id'], user_id=user_id, is_admin=is_admin)
            except v2.WorkflowV2Error as exc:
                fail(exc.code, sid, 'skill_ref')
                continue
            if not contract.get('callable'):
                fail('workflow_skill_unavailable', sid, 'skill_ref')
            else:
                contracts[sid] = contract
        if s['handling'] is None:
            fail('cards_handling_missing', sid, 'handling')
        if s['handling'] == 'each' and s['items_source'] is None:
            fail('cards_items_source_required', sid, 'items_source')
        if s['handling'] == 'all' and s['items_source'] is not None:
            fail('cards_items_source_invalid', sid, 'items_source')
        if not s['handoff'] or (s['handling'] == 'each' and len(s['handoff']) != 1):
            fail('cards_handoff_missing', sid, 'handoff')
        if len({h['key'] for h in s['handoff']}) != len(s['handoff']):
            fail('cards_identity_invalid', sid, 'handoff')
    if issues:
        return result
    start = {f.key: f.type for f in draft.start_fields}
    row_by_id = {s['step_id']: s for s in rows}
    order = {sid: i for i, sid in enumerate(ids)}
    # Reuse the V2 type walker, including known list indices and invalid scalar
    # paths. Handoffs may be unconsumed, so graph validation alone misses them.
    path_checker = v2._Validator(parent_skill=parent_skill, user_id=user_id, is_admin=is_admin, resolver=None)
    def walk(path, base, sid, field):
        return path_checker._walk_path(path, base, owner_node_id=mapping.get(sid, {}).get('skill', 'cards_output'), field=field)
    deliveries = {}
    for s in rows:
        sid = s['step_id']
        public = {f['key']: f['type'] for f in contracts[sid]['output_fields']}
        for h in s['handoff']:
            source = h['source']
            if source['scope'] != 'step' or source['step_id'] != sid or source['output_key'] not in public:
                fail('cards_handoff_missing', sid, 'handoff')
        if s['handling'] == 'each':
            h = s['handoff'][0]['source']
            element = walk(h['path'], public.get(h['output_key'], 'unknown'), sid, 'handoff')
            deliveries[sid] = dict(items='unknown' if element == 'unknown' else f'list<{element}>',
                                   item_statuses='list<object>', count='number')
        else:
            for h in s['handoff']:
                walk(h['source']['path'], public.get(h['source']['output_key'], 'unknown'), sid, 'handoff')
            deliveries[sid] = public

    def translate(source, sid, field, *, handoff=False, body=False):
        scope, key, path = source['scope'], source['output_key'], source['path']
        actual = 'unknown'
        if scope == 'start':
            actual = start.get(key, 'unknown')
            ref = _ref('cards_start', key, path)
        elif scope == 'iteration':
            if not body:
                fail('cards_source_not_upstream', sid, field)
            actual = 'number' if key == 'index' else 'unknown'
            if key == 'item' and sid:
                items = row_by_id[sid]['items_source']
                if items:
                    _, items_type = translate(items, sid, 'items_source')
                    actual = items_type[5:-1] if items_type.startswith('list<') else 'unknown'
            ref = dict(scope='iteration', output_key=key, path=path)
        elif scope == 'collect':
            if not sid or not mapping[sid]['merge'] or handoff:
                fail('cards_collect_invalid', sid, field)
            ref = _ref(mapping.get(sid, {}).get('merge') or 'missing_collect', key, path)
            actual = 'object'
        else:
            target = source['step_id']
            if target not in mapping or (not handoff and sid and order[target] >= order[sid]):
                fail('cards_source_not_upstream', sid, field)
            own_body = handoff and target == sid
            node_id = mapping.get(target, {}).get('skill' if own_body else 'container', 'missing_step')
            actual = ({f['key']: f['type'] for f in contracts[sid]['output_fields']}.get(key, 'unknown')
                      if own_body else deliveries.get(target, {}).get(key, 'unknown'))
            if target in row_by_id and not own_body and row_by_id[target]['handling'] == 'all':
                confirmed = row_by_id[target]['handoff']
                if not any(h['source']['output_key'] == key and path[:len(h['source']['path'])] == h['source']['path'] for h in confirmed):
                    fail('cards_handoff_missing', sid, field)
            ref = _ref(node_id, key, path)
        actual = walk(path, actual, sid, field)
        if actual == 'unknown':
            warnings.append(_issue('cards_path_requires_trial', sid, field))
        return ref, actual

    nodes = [_node('cards_start', 'start_input', {'fields': [f.model_dump() for f in draft.start_fields]})]
    edges = []
    def connect(source, target, into=None):
        edge = dict(id='edge_' + hashlib.sha256(f'{source}:{target}:default:control'.encode()).hexdigest()[:24],
                    source=source, source_port='default', target=target, target_port='control')
        collection = edges if into is None else into
        if edge not in collection:
            collection.append(edge)
    previous = 'cards_start'
    for s in rows:
        sid, each = s['step_id'], s['handling'] == 'each'
        m = mapping[sid]
        body_nodes, body_edges = [], []
        helpers = body_nodes if each else nodes
        local_previous = None
        if s['collect_sources']:
            m['merge'] = _id(sid, 'merge')
            refs = [dict(key=c['key'], value_ref=translate(c['source'], sid, 'collect_sources')[0]) for c in s['collect_sources']]
            upstream = {r['value_ref'].get('node_id') for r in refs}
            if each or not 2 <= len(refs) <= MAX_COLLECT_SOURCES or len(upstream) < 2 or len({c['key'] for c in refs}) != len(refs) or any(c['source']['scope'] != 'step' for c in s['collect_sources']):
                fail('cards_collect_invalid', sid, 'collect_sources')
            nodes.append(_node(m['merge'], 'merge', dict(mode='wait_all', inputs=refs)))
            for source in sorted(upstream - {None}):
                connect(source, m['merge'])
            # Retain the sequence even if the selected sources precede the last card.
            connect(previous, m['merge'])
            previous = m['merge']
        input_mapping, encodings = {}, {}
        child_fields = {f['key']: f for f in contracts[sid]['input_fields']}
        for key, binding in sorted(s['inputs'].items()):
            ref, actual = translate(binding['source'], sid, 'inputs.' + key, body=each)
            target = child_fields.get(key)
            if target is None:
                fail('workflow_skill_input_invalid', sid, 'inputs.' + key)
            elif target['type'] is None or target['type'] in {'file', 'artifact', 'list<file>', 'list<artifact>'}:
                fail('cards_contract_unsupported', sid, 'inputs.' + key)
            if binding['transform']:
                if actual not in {'file', 'list<file>'}:
                    fail('workflow_skill_input_invalid', sid, 'inputs.' + key)
                extract_id = _id(sid, 'extract_' + key)
                m['extracts'].append(extract_id)
                mode = 'list' if actual == 'list<file>' else 'single'
                helpers.append(_node(extract_id, 'document_extract', dict(input_mode=mode, file_ref=ref)))
                if each:
                    if local_previous:
                        connect(local_previous, extract_id, body_edges)
                    local_previous = extract_id
                else:
                    connect(previous, extract_id)
                    previous = extract_id
                ref, actual = _ref(extract_id, 'items' if mode == 'list' else 'text'), 'list<object>' if mode == 'list' else 'text'
            expected = target.get('type') if target else None
            if binding['encoding'] == 'json_text':
                encodings[key] = 'json_text'
                if expected != 'text' or not v2.json_text_source_type_allowed(actual):
                    fail('cards_encoding_invalid', sid, 'inputs.' + key)
            elif expected == 'text' and v2.json_text_source_type_allowed(actual) and actual != 'unknown':
                fail('cards_encoding_required', sid, 'inputs.' + key)
            input_mapping[key] = ref
        for key, target in child_fields.items():
            if target['required'] and key not in input_mapping:
                fail('workflow_skill_input_invalid', sid, 'inputs.' + key)
        config = {**s['skill_ref'], 'input_mapping': input_mapping}
        if encodings:
            config['input_encoding'] = encodings
        call = _node(m['skill'], 'skill', config, s['description'])
        if each:
            if local_previous:
                connect(local_previous, m['skill'], body_edges)
                # The existing validator permits iteration refs only at a root.
                if any(b['source']['scope'] == 'iteration' and not b['transform'] for b in s['inputs'].values()):
                    fail('cards_source_not_upstream', sid, 'inputs')
            body_nodes.append(call)
            body_output = translate(s['handoff'][0]['source'], sid, 'handoff', handoff=True)[0]
            items_ref = translate(s['items_source'], sid, 'items_source')[0]
            nodes.append(_node(m['container'], 'iteration', dict(items_ref=items_ref, max_concurrency=1,
                body=dict(nodes=body_nodes, edges=body_edges, output_ref=body_output)), s['description']))
        else:
            nodes.append(call)
            for h in s['handoff']:
                translate(h['source'], sid, 'handoff', handoff=True)
        connect(previous, m['container'])
        previous = m['container']
    outputs = [dict(key=f.key, label=f.label, value_ref=translate(f.source.model_dump(), None, 'output_fields')[0],
                    primary=f.primary, nullable=f.nullable) for f in draft.output_fields]
    # With no explicit final fields, use only the last confirmed delivery.
    if not outputs and rows:
        last = rows[-1]
        source = dict(scope='step', step_id=last['step_id'], output_key='items', path=[]) if last['handling'] == 'each' else last['handoff'][0]['source']
        h = last['handoff'][0]
        outputs.append(dict(key=h['key'], label=h['label'], value_ref=translate(source, None, 'output_fields')[0], primary=True, nullable=False))
    # Never omit partial-item status evidence from the final delivery.
    for s in rows:
        if s['handling'] == 'each':
            status_ref = _ref(mapping[s['step_id']]['container'], 'item_statuses')
            if not any(f['value_ref'] == status_ref for f in outputs):
                outputs.append(dict(key='statuses_' + _id(s['step_id'], 'status')[5:], label='每条的结果',
                                    value_ref=status_ref, primary=False, nullable=False))
    nodes.append(_node('cards_output', 'output', {'fields': outputs}))
    connect(previous, 'cards_output')
    if len(nodes) > MAX_TOP_LEVEL_NODES or len(edges) > MAX_TOP_LEVEL_EDGES or len(outputs) > MAX_OUTPUT_FIELDS:
        fail('cards_graph_limit')
    issues.extend(map_workflow_card_issue(i.as_dict(), mapping) for i in path_checker.issues)
    if issues:
        return result
    definition = dict(format=WORKFLOW_V2_FORMAT, schema_version=WORKFLOW_V2_SCHEMA_VERSION,
                      nodes=nodes, edges=edges, frozen_dependencies=None)
    try:
        status, host_issues, normalized = v2.compile_workflow_v2_for_version(conn,
            parent_skill=parent_skill or {}, workflow_definition=definition, user_id=user_id,
            is_admin=is_admin, freeze_dependencies=True, ensure_bindings=False)
    except v2.WorkflowV2Error as exc:
        fail(exc.code)
        return result
    issues.extend(map_workflow_card_issue(i, mapping) for i in host_issues)
    if status == 'error' or issues:
        return result
    # Keep the existing authoring/catalog gate as well as the graph compiler.
    from app.services.general_authoring_session_service import validate_workflow_v2_candidate
    candidate = dict(display_name='流程草稿', description='按已确认步骤生成',
                     workflow_spec={'workflow_definition': normalized})
    blocking = validate_workflow_v2_candidate(conn, candidate, session={'resources': [], 'collections': []},
        parent_skill=parent_skill or {}, user_id=user_id, is_admin=is_admin)
    for message in blocking:
        fail(str(message).split(':', 1)[0])
    if issues:
        return result
    normalized['frozen_dependencies'] = None
    result.update(projection=normalized, compiler_version=1,
                  execution_definition_hash=v2.compute_execution_definition_hash(normalized))
    # A warning is a static uncertainty, never an accepted type proof.
    result['warnings'] = []
    for warning in warnings:
        if warning not in result['warnings']:
            result['warnings'].append(warning)
    return result


def assemble_workflow_cards(conn, cards, **kwargs):
    """Same safe envelope for preparation; only issue-free output is executable."""
    return validate_workflow_cards(conn, cards, **kwargs)
