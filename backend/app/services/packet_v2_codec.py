"""Lossless JSON-to-item codec and request-local, single-level evidence numbers."""
from collections import Counter
from copy import deepcopy
import json
import re

from app.services.check_items_contract import COLUMNS


def unique_keys(pairs):
    value = {}
    for k, v in pairs:
        if k in value:
            raise ValueError('packet_duplicate_json_key')
        value[k] = v
    return value


def parse(response, targets):
    """Malformed/truncated JSON has no recoverable identities and no followup."""
    if response.get('finish_reason') in ('length', 'max_tokens'):
        return dict(error='output_truncated', rows=[], missing=[], extras=[])
    if response.get('tool_calls'):
        return dict(error='packet_unexpected_tools', rows=[], missing=[], extras=[])
    try:
        value = json.loads(response.get('content', ''), object_pairs_hook=unique_keys,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError('nonfinite_json')))
    except (ValueError, TypeError):
        return dict(error='packet_invalid_json', rows=[], missing=[], extras=[])
    if not isinstance(value, dict) or set(value) != {'items'} or not isinstance(value['items'], list):
        return dict(error='packet_answer_shape_invalid', rows=[], missing=[], extras=[])
    expected = {tuple(p) for p in targets}
    def key(row):
        if isinstance(row, dict) and all(isinstance(row.get(k), str) for k in ('object_id', 'check_id')):
            return row['object_id'], row['check_id']
        return None
    counts = Counter(key(row) for row in value['items'])
    rows = [deepcopy(row) for row in value['items'] if key(row) in expected and counts[key(row)] == 1]
    missing = [list(p) for p in targets if counts[tuple(p)] != 1]
    extras = [dict(object_id=k[0], check_id=k[1], count=n) if k else dict(count=n, invalid_identity=True)
        for k, n in counts.items() if k not in expected]
    return dict(error=None, rows=rows, missing=missing, extras=extras,
        candidates=[deepcopy(row) for row in value['items'] if key(row) in expected])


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


def host_role(material, object_id):
    """The delivered identity owns the role; an answer cannot rename evidence."""
    kind = material['wire_kind']
    if kind == 'target_row':
        return 'object_original' if object_id in material['object_ids'] else 'background'
    if kind == 'calculation':
        return 'calculation' if object_id in material['object_ids'] else None
    return dict(background_row='background', narrative='background', reference='reference_original',
        local_rule='local_rule_original', rule='local_rule_original')[kind]


def submission(row, *, start_row):
    """The existing item entry receives raw content plus a frozen codec envelope."""
    oid, cid = row['object_id'], row['check_id']
    cells = dict(object_id=oid, check_id=cid, conclusion_code='', conclusion='',
        reason=row.get('reason') if isinstance(row.get('reason'), str) else '',
        recommendation=row.get('recommendation') if isinstance(row.get('recommendation'), str) else '')
    return dict(columns=list(COLUMNS), start_row=start_row, rows=[dict(cells=cells,
        basis=deepcopy(row.get('basis')), packet_v2_raw=deepcopy(row))])
