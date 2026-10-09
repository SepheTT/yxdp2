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


def _presentation_graph(definition):
    """Exact round-trip comparison except canvas coordinates/frozen manifest."""
    from copy import deepcopy
    value = deepcopy(definition)
    value['frozen_dependencies'] = None
    def clean(graph):
        for node in graph['nodes']:
            node.pop('position', None)
            if node['type'] == 'iteration':
                clean(node['config']['body'])
        graph['nodes'].sort(key=lambda n: n['id'])
        graph['edges'].sort(key=lambda e: e['id'])
    clean(value)
    return value


def project_workflow_cards(conn, definition, sidecar, *, user_id, is_admin=False, parent_skill=None):
    """Recognize the generated subset; the graph always owns executable values.

    Sidecar retains identities and prose not encoded in V2 (e.g. unconsumed
    handoff labels). It is only a hint: a full rebuild must account for every
    node, edge and config before cards may be written. Complex graphs are kept
    intact and returned as read-only, never replaced with the old form.
    """
    from copy import deepcopy
    from app.services.skill_brief import digest
    readonly = dict(reversible=False, reason='cards_projection_read_only',
        message='这个流程包含卡片无法还原的专业编辑，请继续在画布中编辑。',
        draft_etag_hash=v2.compute_draft_etag_hash(definition), cards_hash=digest(sidecar or {}),
        nodes=_readonly_nodes(definition))
    try:
        try:
            value, actual_map, root_ids = _recognizer_seed(definition, sidecar)
        except (AttributeError, KeyError, TypeError, ValueError):
            value, actual_map, root_ids = _recognizer_seed(definition, None)
        nodes = {n['id']: n for n in definition['nodes']}
        step_nodes = {s['step_id']: nodes[actual_map[s['step_id']]['container']] for s in value['steps']}
        reverse = {n['id']: sid for sid, n in step_nodes.items()}
        for step in value['steps']:
            reverse[actual_map[step['step_id']]['skill']] = step['step_id']
        def ref(raw, sid=None):
            result = dict(output_key=raw['output_key'], path=deepcopy(raw.get('path') or []))
            if raw['scope'] == 'iteration':
                return dict(scope='iteration', **result)
            nid = raw['node_id']
            if nid == root_ids['start']:
                return dict(scope='start', **result)
            if sid and nid == actual_map[sid]['merge']:
                return dict(scope='collect', **result)
            return dict(scope='step', step_id=reverse[nid], **result)
        value['start_fields'] = deepcopy(nodes[root_ids['start']]['config']['fields'])
        for step in value['steps']:
            sid = step['step_id']
            container = step_nodes[sid]
            each = container['type'] == 'iteration'
            local = {n['id']: n for n in container['config']['body']['nodes']} if each else nodes
            skill = local[actual_map[sid]['skill']]
            if skill['type'] != 'skill':
                return readonly
            expected_label = step['description'] or NODE_SPECS['iteration' if each else 'skill'].user_label
            if container.get('label') != expected_label:
                step['description'] = container.get('label') or ''
            step['handling'] = 'each' if each else 'all'
            step['skill_ref'] = {k: skill['config'][k] for k in ('skill_id', 'skill_version_id')}
            step['items_source'] = ref(container['config']['items_ref'], sid) if each else None
            if each:
                step['handoff'][0]['source'] = ref(container['config']['body']['output_ref'], sid)
            step['collect_sources'] = []
            merge = nodes.get(actual_map[sid]['merge'])
            if merge:
                step['collect_sources'] = [dict(key=i['key'], source=ref(i['value_ref'], sid)) for i in merge['config']['inputs']]
            step['inputs'] = {}
            for key, raw in skill['config']['input_mapping'].items():
                transform = None
                if raw.get('node_id') in actual_map[sid]['extracts']:
                    helper = local[raw['node_id']]
                    if helper['type'] != 'document_extract':
                        return readonly
                    raw = helper['config']['file_ref']
                    transform = 'read_file_text'
                step['inputs'][key] = dict(source=ref(raw, sid), transform=transform,
                    encoding=skill['config'].get('input_encoding', {}).get(key, 'native'))
        fields = nodes[root_ids['output']]['config']['fields']
        # Keep the original explicit/default selection when still identical.
        assembled = assemble_workflow_cards(conn, value, user_id=user_id, is_admin=is_admin, parent_skill=parent_skill)
        if assembled.get('projection', {}).get('nodes'):
            old_output = next(n for n in assembled['projection']['nodes'] if n['id'] == 'cards_output')['config']['fields']
        else:
            old_output = None
        if old_output != fields:
            value['output_fields'] = [dict(key=f['key'], label=f['label'], source=ref(f['value_ref']),
                primary=f['primary'], nullable=f['nullable']) for f in fields]
            assembled = assemble_workflow_cards(conn, value, user_id=user_id, is_admin=is_admin, parent_skill=parent_skill)
        assembled = restore_card_node_ids(assembled, actual_map, root_ids)
        if not assembled.get('projection') or _presentation_graph(assembled['projection']) != _presentation_graph(definition):
            return readonly
        value = WorkflowCards.model_validate(value).model_dump()
        return dict(reversible=True, cards=value, step_node_map=assembled['step_node_map'],
            execution_definition_hash=assembled['execution_definition_hash'],
            draft_etag_hash=v2.compute_draft_etag_hash(definition), cards_hash=digest(value))
    except (AttributeError, KeyError, TypeError, ValueError, StopIteration):
        return readonly


def _readonly_nodes(definition):
    rows = []
    def scan(nodes, parent=None):
        for n in nodes:
            rows.append(dict(node_id=n.get('id'), type=n.get('type'), label=n.get('label'), parent_node_id=parent))
            if n.get('type') == 'iteration':
                scan(n.get('config', {}).get('body', {}).get('nodes', []), n.get('id'))
    scan(definition.get('nodes', []))
    return rows


def _recognizer_seed(definition, sidecar):
    """Infer roles structurally; sidecar only supplies surviving identities/prose."""
    from copy import deepcopy
    from app.schemas.workflow_cards import WorkflowCard
    nodes = {n['id']: n for n in definition['nodes']}
    if len(nodes) != len(definition['nodes']):
        raise ValueError('duplicate node')
    starts = [n for n in nodes.values() if n['type'] == 'start_input']
    outputs = [n for n in nodes.values() if n['type'] == 'output']
    if len(starts) != 1 or len(outputs) != 1:
        raise ValueError('root roles unavailable')
    root = dict(start=starts[0]['id'], output=outputs[0]['id'], definition=definition)
    indegree = {nid: 0 for nid in nodes}
    outgoing = {nid: [] for nid in nodes}
    for e in definition['edges']:
        indegree[e['target']] += 1
        outgoing[e['source']].append(e['target'])
    ready = sorted(nid for nid, degree in indegree.items() if degree == 0)
    order = []
    while ready:
        nid = ready.pop(0);order.append(nid)
        for target in outgoing[nid]:
            indegree[target] -= 1
            if indegree[target] == 0:
                ready.append(target);ready.sort()
    if len(order) != len(nodes):
        raise ValueError('cyclic graph')
    hints = ((sidecar or {}).get('cards') or {}).get('steps') or []
    hint_map = (sidecar or {}).get('step_node_map') or {}
    hint_by_node = {}
    for hint in hints:
        hint = WorkflowCard.model_validate(hint).model_dump()
        mapping = hint_map.get(hint['step_id'], {})
        for nid in (mapping.get('container'), mapping.get('skill'), _id(hint['step_id'], 'iteration'), _id(hint['step_id'], 'skill')):
            if nid: hint_by_node[nid] = hint
    value = dict(schema_version='workflow_cards/v1', form_revision=((sidecar or {}).get('cards') or {}).get('form_revision', 0),
                 start_fields=[], steps=[], output_fields=[])
    actual_map = {};reverse = {}
    for nid in order:
        container = nodes[nid]
        if container['type'] not in {'skill', 'iteration'}:
            continue
        each = container['type'] == 'iteration'
        local = {n['id']: n for n in container['config']['body']['nodes']} if each else nodes
        calls = [n for n in local.values() if n['type'] == 'skill'] if each else [container]
        if len(calls) != 1:
            raise ValueError('unsupported body')
        skill = calls[0]
        hint = hint_by_node.get(nid)
        sid = hint['step_id'] if hint else 'step_' + hashlib.sha256(nid.encode()).hexdigest()[:20]
        step = deepcopy(hint) if hint else WorkflowCard(step_id=sid).model_dump()
        merge_ids = {r.get('node_id') for r in skill['config']['input_mapping'].values()
                     if r.get('node_id') in nodes and nodes[r['node_id']]['type'] == 'merge'}
        if len(merge_ids) > 1:
            raise ValueError('ambiguous merge')
        extracts = [r['node_id'] for r in skill['config']['input_mapping'].values()
                    if r.get('node_id') in local and local[r['node_id']]['type'] == 'document_extract']
        actual_map[sid] = dict(container=nid, skill=skill['id'], merge=next(iter(merge_ids), None), extracts=extracts,
            extract_by_key={key: ref['node_id'] for key, ref in skill['config']['input_mapping'].items() if ref.get('node_id') in extracts})
        reverse[nid] = sid;reverse[skill['id']] = sid
        value['steps'].append(step)
    # Non-sidecar handoffs are derived from actual consumers. No unconsumed
    # public outputs are falsely described as an explicitly selected handoff.
    refs = []
    def scan(obj):
        if isinstance(obj, dict):
            if obj.get('scope') == 'node' and 'output_key' in obj:
                refs.append(obj)
            else:
                for val in obj.values(): scan(val)
        elif isinstance(obj, list):
            for val in obj: scan(val)
    scan(definition)
    for step in value['steps']:
        sid = step['step_id'];mapping = actual_map[sid];container = nodes[mapping['container']]
        if container['type'] == 'iteration':
            raw = container['config']['body']['output_ref']
            source = dict(scope='step', step_id=sid, output_key=raw['output_key'], path=raw.get('path') or [])
            step['handoff'] = [dict(key='result', label='交付结果', source=source)] if not step['handoff'] else step['handoff']
        else:
            used = [r for r in refs if r.get('node_id') == mapping['skill']]
            if not step['handoff']:
                step['handoff'] = [dict(key='delivery_0', label='交付结果', source=dict(scope='step', step_id=sid, output_key='text', path=[]))] if not used else []
            for raw in used:
                key, path = raw['output_key'], raw.get('path') or []
                if not any(h['source']['output_key'] == key and path[:len(h['source']['path'])] == h['source']['path'] for h in step['handoff']):
                    key_index = len(step['handoff'])
                    while any(h['key'] == 'delivery_' + str(key_index) for h in step['handoff']):
                        key_index += 1
                    step['handoff'].append(dict(key='delivery_' + str(key_index), label='交付结果',
                        source=dict(scope='step', step_id=sid, output_key=key, path=path)))
    return value, actual_map, root


def restore_card_node_ids(assembled, actual_map, root_ids):
    """Host-only remapping: clients never choose executable IDs or node maps."""
    from copy import deepcopy
    if not assembled.get('projection'):
        return assembled
    result = deepcopy(assembled)
    rename = {'cards_start': root_ids['start'], 'cards_output': root_ids['output']}
    for sid, mapping in result['step_node_map'].items():
        original = actual_map.get(sid)
        if not original:
            continue  # New card has its deterministic ID; existing IDs survive.
        for role in ('container', 'skill', 'merge'):
            if role == 'container' and mapping['container'] != mapping['skill'] and original['container'] == original['skill']:
                continue
            if mapping[role] and original[role]:
                rename[mapping[role]] = original[role]
        # Extract identity follows its input key, not arbitrary list ordering.
        for node in result['projection']['nodes']:
            local = node['config']['body']['nodes'] if node['type'] == 'iteration' else [node]
            for child in local:
                if child['id'] == mapping['skill']:
                    # Original extracts are inferred by role and consumed key.
                    for key, ref in child['config']['input_mapping'].items():
                        if ref.get('node_id') in mapping['extracts']:
                            # The caller annotates input-key roles from the actual graph.
                            target = original.get('extract_by_key', {}).get(key)
                            if target:
                                rename[ref['node_id']] = target
    original_edges = {}
    def remember(graph):
        for edge in graph.get('edges', []):
            original_edges[(edge['source'], edge['target'], edge['source_port'], edge['target_port'])] = edge['id']
        for node in graph.get('nodes', []):
            if node['type'] == 'iteration': remember(node['config']['body'])
    remember(root_ids.get('definition') or dict(nodes=[], edges=root_ids.get('edges', [])))
    def rewrite(obj):
        if isinstance(obj, dict):
            if 'node_id' in obj:
                obj['node_id'] = rename.get(obj['node_id'], obj['node_id'])
            if 'nodes' in obj and 'edges' in obj:
                for n in obj['nodes']:
                    n['id'] = rename.get(n['id'], n['id'])
                for e in obj['edges']:
                    e['source'] = rename.get(e['source'], e['source']);e['target'] = rename.get(e['target'], e['target'])
                    e['id'] = original_edges.get((e['source'], e['target'], e['source_port'], e['target_port']),
                        'edge_' + hashlib.sha256(f"{e['source']}:{e['target']}:{e['source_port']}:{e['target_port']}".encode()).hexdigest()[:24])
            for val in obj.values():rewrite(val)
        elif isinstance(obj, list):
            for val in obj:rewrite(val)
    rewrite(result['projection'])
    for mapping in result['step_node_map'].values():
        for role in ('container', 'skill', 'merge'):
            mapping[role] = rename.get(mapping[role], mapping[role])
        mapping['extracts'] = [rename.get(nid, nid) for nid in mapping['extracts']]
    result['execution_definition_hash'] = v2.compute_execution_definition_hash(result['projection'])
    return result


def workflow_cards_display_snapshot(version, *, conn=None):
    """Content-free card display for an exact version/run, never an editor DTO.

    A stale or incomplete sidecar cannot explain a run. Version identity comes
    from the frozen graph; the display name is read once when freezing a run.
    """
    from app.core.database import loads_json
    from copy import deepcopy
    try:
        graph = version.get('compiled_dsl') or loads_json(version.get('compiled_dsl_json'), {})
        meta = version.get('authoring_meta') or loads_json(version.get('authoring_meta_json'), {})
        sidecar = meta.get('workflow_cards')
        if not isinstance(sidecar, dict) or sidecar.get('schema_version') != 'workflow_cards/v1':
            return None
        if sidecar.get('execution_definition_hash') != v2.compute_execution_definition_hash(graph):
            return None
        value, mapping, roots = _recognizer_seed(graph, sidecar)
        nodes = {n['id']: n for n in graph['nodes']}
        all_nodes = dict(nodes)
        for node in nodes.values():
            if node['type'] == 'iteration':
                all_nodes.update({n['id']: n for n in node['config']['body']['nodes']})
        covered = {roots['start'], roots['output']}
        frozen = (graph.get('frozen_dependencies') or {}).get('skills') or {}
        steps = []
        if not value['steps'] or len(value['steps']) != len(sidecar['cards']['steps']):
            return None
        for step in value['steps']:
            sid = step['step_id']
            actual = mapping[sid]
            node_map = {k: deepcopy(actual[k]) for k in ('container', 'skill', 'merge', 'extracts')}
            if any(node_map[k] != sidecar['step_node_map'][sid].get(k) for k in node_map):
                return None
            ids = {actual['container'], actual['skill'], *actual['extracts']}
            if actual['merge']:
                ids.add(actual['merge'])
            if covered & ids:
                return None
            covered.update(ids)
            call = all_nodes[actual['skill']]['config']
            dependency = frozen.get(actual['skill']) or {}
            if any(call[k] != dependency.get(k) for k in ('skill_id', 'skill_version_id')):
                return None
            name = dependency.get('skill_name')
            if not name and conn is not None:
                from app.core.database import fetch_one
                name = (fetch_one(conn, 'SELECT skill_name FROM skills WHERE skill_id=%s', (call['skill_id'],)) or {}).get('skill_name')
            steps.append(dict(step_id=sid, node_map=node_map,
                label=str(nodes[actual['container']].get('label') or '流程步骤')[:4000],
                skill_name=str(name or '调用能力（名称未记录）')[:4000],
                version_label=str(dependency.get('version_label') or '')[:200],
                skill_id=call['skill_id'], skill_version_id=call['skill_version_id']))
        if covered != set(all_nodes):
            return None
        return dict(steps=steps)
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
