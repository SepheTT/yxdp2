"""Lossless v2 persistence codec. References never enter model input or seals.

Shared JSON is TEXT: JSONB would reorder keys and change the request wire.
Legacy inline rows remain readable until each installation migrates its history.
"""
from copy import deepcopy
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib

from app.core.database import dumps_json, loads_json, fetch_one

FIELDS = ('frozen', 'preparation', 'windows')
REF = '$packet_storage_ref_v1'
_SHARED_READS = ContextVar('packet_shared_reads', default=None)


@contextmanager
def shared_reads(cache=None):
    """Bound a decoded owner to a single execution or recovery."""
    cache = {} if cache is None else cache
    token = _SHARED_READS.set(cache)
    try:
        yield cache
    finally:
        _SHARED_READS.reset(token)


def remember_published_shared(run_id, raw, payload, *, frozen, preparation, windows):
    cache = _SHARED_READS.get()
    if cache is not None and ('physical_windows' in payload or payload['preparation'] is not preparation):
        cache[run_id] = (raw, frozen, {**payload,
            'frozen':frozen, 'preparation':preparation, 'windows':windows})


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


def shared_payload(frozen, preparation, windows, *, conn=None, check=None):
    # Frozen values already live in options._packet_execution. Save only their
    # original recursive key order here, avoiding a second full frozen copy.
    payload = dict(frozen_key_order=_key_order(frozen), frozen_wire_hash=wire_hash(frozen),
        preparation=preparation, windows=windows)
    if conn is not None:
        from app.services.per_check_packet_contract import SOURCE_ENUMERATION_SUMMARY
        from app.services.packet_required_storage import pack_required_sources
        from app.services.packet_source_storage import pack_windows, map_materials
        if frozen.get('coverage_projection') == SOURCE_ENUMERATION_SUMMARY:
            required = preparation.get('required_sources')
            packed = pack_windows(conn, windows, check=check)
            if packed:
                from app.services import packet_shared_storage as ordinals
                if ordinals.supports(required, packed):
                    projected = ordinals.pack(map_materials(preparation, windows['windows'], packing=True),
                        windows['windows'], packed, check=check)
                    physical = ordinals.pack_physical(packed, check=check)
                    from app.services.packet_v2_required_sources import PAIR_VERSION
                    projection = ordinals.PAIR_FORMAT if required['schema_version'] == PAIR_VERSION else ordinals.FORMAT
                    payload.update(preparation=projected, physical_windows=physical,
                        windows=dict(windows, windows=None), projection=projection,
                        projection_hash=wire_hash([projected, physical]))
                    return payload
            compact = pack_required_sources(required)
            if compact is not required:
                payload['preparation'] = dict(preparation, required_sources=compact)
            if packed:
                payload.update(physical_windows=packed, windows=dict(windows, windows=None),
                    preparation=map_materials(payload['preparation'], windows['windows'], packing=True))
    return payload


def evidence_payload(windows, *, physical_windows=None):
    value = dict(storage='packet_evidence/v1', windows=windows, hash=wire_hash(windows))
    if physical_windows is not None:
        value.update(physical_windows=physical_windows, windows=dict(windows, windows=None))
    return value


def wire_hash(value):
    return hashlib.sha256(dumps_json(value).encode()).hexdigest()


def freeze_resource(resource):
    common = {k: resource[k] for k in FIELDS}
    return {**{k: v for k, v in resource.items() if k not in FIELDS},
        '_packet_shared': dict(hash=wire_hash(common), keys=list(resource))}


def restore_resource(resource, shared, *, proof=None):
    ref = resource.get('_packet_shared')
    if ref is None:
        return resource
    if not shared:
        raise ValueError('packet_shared_input_drift')
    expected_hash = proof.shared_hash() if proof is not None and shared is proof.shared else _shared_hash(shared)
    if ref['hash'] != expected_hash:
        raise ValueError('packet_shared_input_drift')
    expanded = {**resource, **{k: shared[k] for k in FIELDS}}
    return {k: expanded[k] for k in ref['keys']}


def _shared_hash(shared):
    return wire_hash({k: shared[k] for k in FIELDS})


class PacketProofRead:
    """An immutable decoded shared owner, used only inside one proof iterator."""
    def __init__(self, shared):
        self.shared = shared
        self._shared_hash = None
        self._evidence_hash = None
        self.literals = {}

    def shared_hash(self):
        if self._shared_hash is None:
            self._shared_hash = _shared_hash(self.shared)
        return self._shared_hash

    def evidence_hash(self):
        if self._evidence_hash is None:
            self._evidence_hash = wire_hash(self.shared['windows'])
        return self._evidence_hash


def load_shared(conn, run_id):
    row = fetch_one(conn, 'SELECT run_id,packet_shared_json,options_json FROM general_runs WHERE run_id=%s', (run_id,))
    return expand_shared(row or {}, conn=conn)


def expand_shared(row, *, conn=None):
    raw, run_id = row.get('packet_shared_json'), row.get('run_id')
    cache = _SHARED_READS.get()
    entry = cache.get(run_id) if cache is not None else None
    if entry is not None and entry[0] == raw and entry[1] == loads_json(row.get('options_json'), {}).get('_packet_execution'):
        return entry[2]
    shared = loads_json(raw, None)
    physical = shared.get('physical_windows') if shared else None
    projection = shared.get('projection') if shared else None
    if projection is not None:
        from app.services import packet_shared_storage as ordinals
        from app.services.packet_required_storage import PAIR_SCHEMA
        required = (shared.get('preparation') or {}).get('required_sources') or {}
        expected = ordinals.PAIR_FORMAT if required.get('schema_version') == PAIR_SCHEMA else ordinals.FORMAT
        if (projection != expected or physical is None
                or shared.get('projection_hash') != wire_hash([shared.get('preparation'), physical])):
            raise ValueError('packet_shared_projection_drift')
    compact_required = False
    if physical is not None:
        from app.services import packet_shared_storage as ordinals
        from app.services.packet_source_storage import restore_windows, map_materials
        windows = restore_windows(conn, shared['windows'], ordinals.unpack_physical(physical), run_id=run_id)
        shared['windows'] = windows
        if 'preparation' in shared:
            if projection is not None:
                shared['preparation'] = ordinals.unpack(shared['preparation'], windows['windows'])
            shared['preparation'] = map_materials(shared['preparation'], windows['windows'], packing=False)
    if shared and 'preparation' in shared and 'required_sources' in shared['preparation']:
        from app.services.packet_required_storage import restore_required_sources
        required = shared['preparation']['required_sources']
        restored = restore_required_sources(required)
        compact_required = restored is not required
        if compact_required:
            if projection is not None:
                restored = ordinals.restore_locations(restored, shared['windows']['windows'])
            shared['preparation']['required_sources'] = restored
    if shared and shared.get('storage') == 'packet_evidence/v1' and shared['hash'] != wire_hash(shared['windows']):
        raise ValueError('packet_shared_evidence_drift')
    if shared and 'frozen_key_order' in shared:
        frozen = _ordered(loads_json(row.get('options_json'), {})['_packet_execution'], shared['frozen_key_order'])
        if wire_hash(frozen) != shared['frozen_wire_hash']:
            raise ValueError('packet_shared_frozen_drift')
        shared = {**shared, 'frozen': frozen}
    if (physical is not None or compact_required) and cache is not None:
        cache[run_id] = (raw, loads_json(row.get('options_json'), {}).get('_packet_execution'), shared)
    return shared


def load_preparation(conn, run_id, cached, *, shared=None):
    if not cached or cached.get('storage') != 'packet_shared/v1':
        return cached
    shared = shared or load_shared(conn, run_id)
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


def unpack(value, roots, *, read_only=False, row_literals=None, shared_literals=None, decoded_roots=()):
    roots = {**roots, 'self': value}
    resolved_refs = {}
    references_seen = 0

    def visit(node, seen=()):
        nonlocal references_seen
        if isinstance(node, dict):
            if len(node) == 1 and REF in node:
                references_seen += 1
                ref = node[REF]
                name, path = ref['root'], tuple(ref['path'])
                identity = (name, path)
                if identity in seen:
                    raise ValueError('packet_storage_reference_cycle')
                if identity in resolved_refs:
                    resolved, resolved_hash = resolved_refs[identity]
                else:
                    target = roots[name]
                    for key in path:
                        target = target[key]
                    # Self and attempts address different roots across decodes. Share
                    # only literal values, keyed by the object, holding it while cached.
                    cache = row_literals
                    if shared_literals is not None and name == 'resource' and path and path[0] in FIELDS:
                        cache = shared_literals
                    entry = cache.get(id(target)) if cache is not None else None
                    if entry is None and cache is row_literals and shared_literals is not None:
                        entry = shared_literals.get(id(target))
                    if entry is not None:
                        _, resolved, resolved_hash = entry
                    else:
                        before = references_seen
                        # Attempts have already been traversed and all their references
                        # checked, including those the final result does not adopt.
                        resolved = target if name in decoded_roots else visit(target, (*seen, identity))
                        resolved_hash = wire_hash(resolved)
                        if cache is not None and references_seen == before:
                            cache[id(target)] = (target, resolved, resolved_hash)
                            if resolved is not target:
                                cache[id(resolved)] = (resolved, resolved, resolved_hash)
                    if read_only:
                        resolved_refs[identity] = (resolved, resolved_hash)
                if resolved_hash != ref['hash']:
                    raise ValueError('packet_storage_reference_drift')
                return resolved if read_only else deepcopy(resolved)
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


def hydrate_parts(conn, row, shared=None, *, proof=None):
    """Decode a v2 row. Read-only consumers may share validated reference values."""
    if not row or row.get('profile') != 'per_check_packet/v2' or not row.get('frozen_input_json'):
        return None
    read_only = proof is not None
    if proof is not None:
        shared = proof.shared
    resource = loads_json(row['frozen_input_json'], {})
    if resource.get('process_cleared'):
        evidence = shared or load_shared(conn, row['parent_run_id'])
        if not evidence or evidence.get('storage') != 'packet_evidence/v1':
            raise ValueError('packet_shared_evidence_drift')
        expected_hash = (proof.evidence_hash() if proof is not None and evidence is proof.shared
                         else wire_hash(evidence['windows']))
        if evidence['hash'] != expected_hash:
            raise ValueError('packet_shared_evidence_drift')
        result = unpack(loads_json(row['result_json'], None), {'evidence': evidence}, read_only=read_only)
        return resource, None, result
    if '_packet_shared' not in resource:
        return None
    resource = restore_resource(resource, shared or load_shared(conn, row['parent_run_id']), proof=proof)
    row_literals = {} if read_only else None
    shared_literals = proof.literals if read_only else None
    attempts = unpack(loads_json(row['attempts_json'], []), {'resource': resource}, read_only=read_only,
                      row_literals=row_literals, shared_literals=shared_literals)
    result = unpack(loads_json(row['result_json'], None), {'resource': resource, 'attempts': attempts},
                    read_only=read_only, row_literals=row_literals, shared_literals=shared_literals,
                    decoded_roots=('attempts',) if read_only else ())
    return resource, attempts, result


def hydrate_row(conn, row, shared=None):
    parts = hydrate_parts(conn, row, shared)
    if parts is None:
        return row
    resource, attempts, result = parts
    decoded = {**row, 'result_json': dumps_json(result) if result is not None else None}
    if not resource.get('process_cleared'):
        decoded.update(frozen_input_json=dumps_json(resource), attempts_json=dumps_json(attempts))
    return decoded
