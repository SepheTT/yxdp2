"""Lossless v2 persistence codec. References never enter model input or seals.

Shared JSON is TEXT: JSONB would reorder keys and change the request wire.
Legacy inline rows remain readable until each installation migrates its history.
"""
from copy import deepcopy
import hashlib

from app.core.database import dumps_json, loads_json, fetch_one

FIELDS = ('frozen', 'preparation', 'windows')
REF = '$packet_storage_ref_v1'


def _key_order(value):
    if isinstance(value, dict):
        return {'dict': [[k, _key_order(v)] for k, v in value.items()]}
    if isinstance(value, list):
        return {'list': [_key_order(v) for v in value]}
    return None


def _ordered(value, layout):
    if layout is None:
        return value
    if 'dict' in layout:
        if set(value) != {k for k, _ in layout['dict']}:
            raise ValueError('packet_shared_frozen_drift')
        return {k: _ordered(value[k], order) for k, order in layout['dict']}
    if len(value) != len(layout['list']):
        raise ValueError('packet_shared_frozen_drift')
    return [_ordered(v, order) for v, order in zip(value, layout['list'])]


def shared_payload(frozen, preparation, windows):
    # Frozen values already live in options._packet_execution. Save only their
    # original recursive key order here, avoiding a second full frozen copy.
    return dict(frozen_key_order=_key_order(frozen), frozen_wire_hash=wire_hash(frozen),
        preparation=preparation, windows=windows)


def evidence_payload(windows):
    return dict(storage='packet_evidence/v1', windows=windows, hash=wire_hash(windows))


def wire_hash(value):
    return hashlib.sha256(dumps_json(value).encode()).hexdigest()


def freeze_resource(resource):
    common = {k: resource[k] for k in FIELDS}
    return {**{k: v for k, v in resource.items() if k not in FIELDS},
        '_packet_shared': dict(hash=wire_hash(common), keys=list(resource))}


def restore_resource(resource, shared):
    ref = resource.get('_packet_shared')
    if ref is None:
        return resource
    if not shared or ref['hash'] != wire_hash({k: shared[k] for k in FIELDS}):
        raise ValueError('packet_shared_input_drift')
    expanded = {**resource, **{k: shared[k] for k in FIELDS}}
    return {k: expanded[k] for k in ref['keys']}


def load_shared(conn, run_id):
    row = fetch_one(conn, 'SELECT packet_shared_json,options_json FROM general_runs WHERE run_id=%s', (run_id,))
    return expand_shared(row or {})


def expand_shared(row):
    shared = loads_json(row.get('packet_shared_json'), None)
    if shared and shared.get('storage') == 'packet_evidence/v1' and shared['hash'] != wire_hash(shared['windows']):
        raise ValueError('packet_shared_evidence_drift')
    if shared and 'frozen_key_order' in shared:
        frozen = _ordered(loads_json(row.get('options_json'), {})['_packet_execution'], shared['frozen_key_order'])
        if wire_hash(frozen) != shared['frozen_wire_hash']:
            raise ValueError('packet_shared_frozen_drift')
        shared = {**shared, 'frozen': frozen}
    return shared


def load_preparation(conn, run_id, cached):
    if not cached or cached.get('storage') != 'packet_shared/v1':
        return cached
    shared = load_shared(conn, run_id)
    if not shared:
        raise ValueError('packet_shared_input_missing')
    return {k: v for k, v in cached.items() if k != 'storage'} | {
        'preparation': shared['preparation'], 'windows': shared['windows']}


def _pack(value, candidates):
    # Compare exact serialized bytes, not semantic equality: key order matters.
    indexed = {}
    for root, path, candidate in candidates:
        encoded = dumps_json(candidate)
        if len(encoded) >= 512:
            indexed[hashlib.sha256(encoded.encode()).hexdigest()] = (root, path, encoded)
    def visit(node):
        if isinstance(node, (dict, list, str)):
            encoded = dumps_json(node)
            if len(encoded) >= 512:
                hashed = hashlib.sha256(encoded.encode()).hexdigest()
                match = indexed.get(hashed)
                if match and match[2] == encoded:
                    return {REF: dict(root=match[0], path=match[1], hash=hashed)}
            if isinstance(node, dict):
                return {k: visit(v) for k, v in node.items()}
            if isinstance(node, list):
                return [visit(v) for v in node]
        return node
    return visit(value)


def _window_candidates(windows, root, path):
    # Sent flags/ranges differ per page. The immutable source/text subtrees
    # still have one owner, including after process inputs have expired.
    yield root, path, windows
    if isinstance(windows, dict):
        for key, value in windows.items():
            if isinstance(value, (dict, list, str)):
                yield from _window_candidates(value, root, [*path, key])
    elif isinstance(windows, list):
        for index, value in enumerate(windows):
            if isinstance(value, (dict, list, str)):
                yield from _window_candidates(value, root, [*path, index])


def _resource_candidates(resource):
    candidates = [('resource', ['request'], resource['request'])] if 'request' in resource else []
    if 'windows' in resource:
        candidates.extend(_window_candidates(resource['windows'], 'resource', ['windows']))
    return candidates


def pack_permanent_result(result, windows):
    return _pack(result, list(_window_candidates(windows, 'evidence', ['windows'])))


def unpack(value, roots):
    roots = {**roots, 'self': value}
    def visit(node, seen=()):
        if isinstance(node, dict):
            if set(node) == {REF}:
                ref = node[REF]
                identity = (ref['root'], tuple(ref['path']))
                if identity in seen:
                    raise ValueError('packet_storage_reference_cycle')
                resolved = roots[ref['root']]
                for key in ref['path']:
                    resolved = resolved[key]
                resolved = visit(resolved, (*seen, identity))
                if wire_hash(resolved) != ref['hash']:
                    raise ValueError('packet_storage_reference_drift')
                return deepcopy(resolved)
            return {k: visit(v, seen) for k, v in node.items()}
        return [visit(v, seen) for v in node] if isinstance(node, list) else node
    return visit(value)


def pack_attempts(attempts, resource):
    candidates = _resource_candidates(resource)
    packed = _pack(attempts, candidates)
    for i, attempt in enumerate(attempts):
        for j, response in enumerate(attempt.get('packet_responses', [])):
            if response.get('checkpoint'):
                once = ('self', [i, 'packet_responses', j, 'response'], response['response'])
                packed[i]['packet_responses'][j]['checkpoint'] = _pack(response['checkpoint'], [*candidates, once])
    return packed


def pack_result(result, resource, attempts):
    candidates = _resource_candidates(resource)
    for i, attempt in enumerate(attempts):
        for j, response in enumerate(attempt.get('packet_responses', [])):
            checkpoint = response.get('checkpoint') or {}
            path = [i, 'packet_responses', j, 'checkpoint']
            if 'delivery' in checkpoint:
                candidates.append(('attempts', path + ['delivery'], checkpoint['delivery']))
            request = (checkpoint.get('submission') or {}).get('output_object', {}).get('request')
            if request:
                candidates.append(('attempts', path + ['submission', 'output_object', 'request'], request))
    return _pack(result, candidates)


def hydrate_row(conn, row, shared=None):
    if not row or row.get('profile') != 'per_check_packet/v2' or not row.get('frozen_input_json'):
        return row
    resource = loads_json(row['frozen_input_json'], {})
    if resource.get('process_cleared'):
        evidence = shared or load_shared(conn, row['parent_run_id'])
        if not evidence or evidence.get('storage') != 'packet_evidence/v1' or evidence['hash'] != wire_hash(evidence['windows']):
            raise ValueError('packet_shared_evidence_drift')
        result = unpack(loads_json(row['result_json'], None), {'evidence': evidence})
        return {**row, 'result_json': dumps_json(result) if result is not None else None}
    if '_packet_shared' not in resource:
        return row
    resource = restore_resource(resource, shared or load_shared(conn, row['parent_run_id']))
    attempts = unpack(loads_json(row['attempts_json'], []), {'resource': resource})
    result = unpack(loads_json(row['result_json'], None), {'resource': resource, 'attempts': attempts})
    return {**row, 'frozen_input_json': dumps_json(resource), 'attempts_json': dumps_json(attempts),
        'result_json': dumps_json(result) if result is not None else None}
