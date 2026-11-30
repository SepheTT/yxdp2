"""Lossless JSON-to-item codec and request-local, single-level evidence numbers."""
from collections import Counter
from copy import deepcopy
import json
import re

from app.services.check_items_contract import COLUMNS

ANSWER_SHAPE_POLICY = 'v1'
ANSWER_SHAPE_REPAIR = {
    'packet_answer_shape_invalid': '上次的检查答复结构不正确，请只返回一个含 items 数组的 JSON 对象。',
    'packet_invalid_json': '上次的检查答复不是可唯一解析的 JSON，请只返回一个合法 JSON 对象。'
        '顶层只有 items 数组，同名字段只写一次。',
}


def unique_keys(pairs):
    value = {}
    for k, v in pairs:
        if k in value:
            raise ValueError('packet_duplicate_json_key')
        value[k] = v
    return value


def _same_json(a, b):
    """JSON equality is type-aware (true is not 1), including nested values."""
    if isinstance(a, dict) and isinstance(b, dict):
        return (not any(conflict for _, conflict in getattr(a, 'duplicates', []))
            and not any(conflict for _, conflict in getattr(b, 'duplicates', []))
            and a.keys() == b.keys() and all(_same_json(a[k], b[k]) for k in a))
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same_json(x, y) for x, y in zip(a, b))
    return type(a) is type(b) and a == b


class _JSONObject(dict):
    def __init__(self, pairs=()):
        super().__init__()
        self.duplicates = []
        for key, value in pairs:
            if key in self:
                self.duplicates.append((key, not _same_json(self[key], value)))
            else:
                self[key] = value


def _plain(value):
    if isinstance(value, dict):
        return {k:_plain(v) for k,v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def _diagnostics(value, path=()):
    result = [dict(code='packet_duplicate_json_key_conflict' if conflict else 'packet_duplicate_json_key_ignored',
        path=[*path, key]) for key, conflict in getattr(value, 'duplicates', [])]
    children = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else []
    for key, child in children:
        result.extend(_diagnostics(child, (*path, key)))
    return result


class _ParsedRow(dict):
    """Host-only diagnostics travel to submission, never as answer fields."""
    def __init__(self, value, diagnostics):
        super().__init__(value)
        self.parse_diagnostics = diagnostics


def _answer_items(value, *, tolerance):
    if tolerance and isinstance(value, list):
        return value, []
    if not isinstance(value, dict):
        return None, []
    candidates = [(value, [])] if 'items' in value else []
    if tolerance:
        for key, child in value.items():
            if key != 'items' and isinstance(child, dict) and 'items' in child:
                candidates.append((child, [key]))
    if len(candidates) != 1 or not tolerance and set(value) != {'items'}:
        return None, []
    owner, path = candidates[0]
    for envelope in (value, owner):
        if any(isinstance(child, list) and any(isinstance(row, dict)
                and ('object_id' in row or 'check_id' in row) for row in child)
                for key, child in envelope.items() if key != 'items'):
            return None, []
    warnings = []
    for envelope, prefix in [(value, []), *([(owner, path)] if path else [])]:
        if any(conflict for _, conflict in getattr(envelope, 'duplicates', [])):
            raise ValueError('packet_duplicate_json_key')
        warnings.extend(dict(code='packet_duplicate_json_key_ignored', path=[*prefix, key])
            for key, _ in getattr(envelope, 'duplicates', []))
    items = owner['items']
    return (items, warnings) if isinstance(items, list) else (None, [])


def parse(response, targets, *, policy=None):
    """Never recover partial rows; truncation leaves all targets for coverage repair."""
    if response.get('finish_reason') in ('length', 'max_tokens'):
        return dict(error='output_truncated', rows=[], missing=[list(p) for p in targets], extras=[])
    if response.get('tool_calls'):
        return dict(error='packet_unexpected_tools', rows=[], missing=[], extras=[])
    from app.services.packet_v2_contract import OUTPUT_PARSE_POLICY
    tolerant = policy == OUTPUT_PARSE_POLICY
    try:
        value = json.loads(response.get('content', ''), object_pairs_hook=_JSONObject if tolerant else unique_keys,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError('nonfinite_json')))
        raw_items, page_warnings = _answer_items(value,
            tolerance=response.get('packet_answer_shape_policy') == ANSWER_SHAPE_POLICY)
    except (ValueError, TypeError):
        return dict(error='packet_invalid_json', rows=[], missing=[], extras=[])
    if raw_items is None:
        return dict(error='packet_answer_shape_invalid', rows=[], missing=[], extras=[])
    items = []
    for row in raw_items:
        if tolerant and isinstance(row, dict):
            diagnostics = [*page_warnings, *_diagnostics(row)]
            # Conflicting identity fields have no unique owner; leave coverage
            # missing for repair rather than selecting either identity.
            if any(d['code'] == 'packet_duplicate_json_key_conflict' and d['path'] in
                    (['object_id'], ['check_id']) for d in diagnostics):
                items.append(None)
            else:
                items.append(_ParsedRow(_plain(row), diagnostics))
        else:
            items.append(row)
    expected = {tuple(p) for p in targets}
    def key(row):
        if isinstance(row, dict) and all(isinstance(row.get(k), str) for k in ('object_id', 'check_id')):
            return row['object_id'], row['check_id']
        return None
    counts = Counter(key(row) for row in items)
    rows = [deepcopy(row) for row in items if key(row) in expected and counts[key(row)] == 1]
    missing = [list(p) for p in targets if counts[tuple(p)] != 1]
    extras = [dict(object_id=k[0], check_id=k[1], count=n) if k else dict(count=n, invalid_identity=True)
        for k, n in counts.items() if k not in expected]
    return dict(error=None, rows=rows, missing=missing, extras=extras,
        candidates=[deepcopy(row) for row in items if key(row) in expected])


def one_ref(value):
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r'\s*[\[【]?\s*[eE][\s_:.#-]*([0-9]{1,8})\s*[\]】]?\s*', value)
    return f'E{int(match[1]):04d}' if match and int(match[1]) > 0 else None


def refs(value, host_map):
    ref = one_ref(value)
    if ref:
        return [ref] if ref in host_map else None
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r'\s*([eE][\s_:.#]*[0-9]+)\s*(?:-|~|～|—|至)\s*([eE][\s_:.#]*[0-9]+)\s*', value)
    if not match:
        return None
    first, last = one_ref(match[1]), one_ref(match[2])
    if not first or not last:
        return None
    lo, hi = int(first[1:]), int(last[1:])
    if lo > hi or hi-lo+1 > len(host_map):
        return None
    result = [f'E{i:04d}' for i in range(lo, hi+1)]
    return result if all(r in host_map for r in result) else None


def host_role(material, object_id, check_id=None):
    """The delivered identity owns the role; an answer cannot rename evidence."""
    kind = material['wire_kind']
    if 'source_pairs' in material and [object_id, check_id] not in material['source_pairs']:
        return None
    if material.get('kind') == 'fixed_calculation':
        return 'calculation' if [object_id, check_id] in material.get('fixed_pairs', ()) else None
    if kind == 'target_row':
        return 'object_original' if object_id in material['object_ids'] else 'background'
    if kind == 'calculation':
        return 'calculation' if object_id in material['object_ids'] else None
    if kind == 'reference' and material.get('object_ids') and object_id not in material['object_ids']:
        # A per-object standard belongs to its own objects on a shared page.
        return None
    return dict(background_row='background', narrative='background', reference='reference_original',
        local_rule='local_rule_original', rule='local_rule_original')[kind]


def submission(row, *, start_row, parse_diagnostics=None):
    """The existing item entry receives raw content plus a frozen codec envelope."""
    oid, cid = row['object_id'], row['check_id']
    cells = dict(object_id=oid, check_id=cid, conclusion_code='', conclusion='',
        reason=row.get('reason') if isinstance(row.get('reason'), str) else '',
        recommendation=row.get('recommendation') if isinstance(row.get('recommendation'), str) else '')
    envelope = dict(cells=cells, basis=deepcopy(row.get('basis')), packet_v2_raw=deepcopy(dict(row)))
    diagnostics = parse_diagnostics if parse_diagnostics is not None else getattr(row, 'parse_diagnostics', [])
    if diagnostics:
        envelope['packet_v2_parse'] = deepcopy(diagnostics)
    return dict(columns=list(COLUMNS), start_row=start_row, rows=[envelope])
