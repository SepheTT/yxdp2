"""Pinned patient-record vocabulary, with an explicit historical adapter.

Lexical recognition preserves written tokens; it grants no semantic/evidence
status. Only match_term over the retained snapshot grants semantic status.
"""
import hashlib
import json
import re
from functools import lru_cache

from app.services.terminology_vocabulary import (
    VocabularySnapshot, _freeze, _plain, load_seed, match_term, match_key,
)

LEGACY_REF = {'mode': 'legacy', 'version': 'patient-record-terminology/pre-s3'}
WORD = r'A-Za-z0-9_Ａ-Ｚａ-ｚ０-９＿'


def freeze(snapshot, identity=None):
    return {'ref': snapshot.ref, 'payload': _plain(snapshot.payload), 'identity': identity}


def restore(context):
    if context is None:
        return None
    return _restore(json.dumps(context, ensure_ascii=False, sort_keys=True))


@lru_cache(maxsize=128)
def _restore(encoded):
    context = json.loads(encoded)
    ref, payload = context['ref'], context['payload']
    if ref.get('mode') == 'seed':
        snapshot = load_seed(ref)
        if _plain(snapshot.payload) != payload:
            raise ValueError('terminology_snapshot_hash_mismatch')
        return snapshot
    data = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    if (ref.get('mode') != 'release' or not ref.get('release_id') or
            hashlib.sha256(data.encode()).hexdigest() != ref.get('content_hash') or
            payload.get('schema_version') != 'terminology/v1' or
            payload.get('matcher_version') != 'whole-cell/v1'):
        raise ValueError('terminology_snapshot_hash_mismatch')
    snapshot = VocabularySnapshot(_freeze(payload), ref['content_hash'], ref['release_id'],
                                  ref.get('base_public_release_id'))
    if snapshot.ref != ref:
        raise ValueError('terminology_ref_unavailable')
    return snapshot


def _literal(text):
    # Width mappings and in-cell Chinese wrapping only. Nothing joins numbers,
    # ASCII fragments or combination glyphs; every match addresses original text.
    chars = []
    for c in text:
        if c.isspace():
            chars.append(r'\s+')
        elif '!' <= c <= '~':
            chars.append('[' + re.escape(c + chr(ord(c) + 0xFEE0)) + ']')
        else:
            chars.append(re.escape(c))
    out = ''.join(chars)
    return re.sub(r'(?<=[一-鿿])(?=[一-鿿])', r'\\s*', out)


def patterns(snapshot):
    return _patterns(json.dumps(snapshot.ref, sort_keys=True),
                     json.dumps(_plain(snapshot.payload), ensure_ascii=False, sort_keys=True))


@lru_cache(maxsize=128)
def _patterns(ref, payload):
    payload = json.loads(payload)
    result = {}
    number = r'(?:[0-9０-９]+(?:[.．][0-9０-９]+)?|[.．][0-9０-９]+)'
    grammars = {
        'interval_q_hours': _literal('q') + rf'\s*{number}\s*' + _literal('h'),
        'interval_chinese_hours': rf'每\s*{number}\s*' + _literal('小时') + r'(?:\s*(?:' + _literal('一次') + r'|[1１]\s*次))?',
        'count_chinese_per_day': '(?:' + '|'.join(_literal(w) for w in ('每日','每天','一天','一日')) + rf')\s*{number}\s*次',
        'count_per_day': rf'{number}\s*(?:次\s*[/／]\s*(?:日|天|[dｄ])|[/／]\s*' + _literal('day') + ')',
        'preoperative_event': _literal('术前') + rf'\s*{number}\s*(?:' + '|'.join(_literal(w) for w in ('min','分钟','h','小时')) + ')',
    }
    for dimension in ('route', 'frequency'):
        words = sorted({a['text'] for a in payload['aliases'] if a['dimension'] == dimension},
                       key=lambda x: (-len(x), x))
        parts = [_literal(w) for w in words]
        if dimension == 'frequency':
            parts = [grammars[g] for g in payload['grammars'] if g in grammars] + parts
        result[dimension] = r'(?:' + '|'.join(parts) + r')(?![' + WORD + '])'
    return result['route'], result['frequency']


def annotate(fields, snapshot, sources=None):
    if snapshot is None:
        return None
    result = {}
    for dimension in ('route', 'frequency'):
        raw = fields.get(dimension + '_raw') or fields.get(dimension)
        match = match_term(raw, dimension, snapshot)
        match['source_span_refs'] = _plain(sources.get(dimension, [])) if sources else []
        result[dimension] = match
    return result


def compact_matches(terminology):
    """Keep arithmetic/status/raw; source navigation is delivered separately."""
    return {dimension: {k: match.get(k) for k in ('raw_text', 'dimension', 'status', 'concept_id', 'timing')}
            for dimension, match in terminology.items()}


def require_single_cell(match, cells, snapshot):
    """A source-proven composite field is still not a whole physical cell term."""
    if match['status'] not in {'matched', 'broader_only', 'ambiguous'} or not match.get('raw_text'):
        return match
    pattern = patterns(snapshot)[0 if match['dimension'] == 'route' else 1]
    key = match_key(match['raw_text'])
    candidates = [{match_key(m.group()) for m in re.finditer(
        r'(?<![' + WORD + '])' + pattern, cell, re.I)} for cell in cells]
    containing = [keys for keys in candidates if key in keys]
    if not containing:
        match.update(status='unknown', recognized=False, concept_id=None, timing=None,
                     standard_mappings=[], reason='term_not_in_single_source_cell')
    elif match['dimension'] == 'frequency' and any(len(keys) > 1 for keys in containing):
        # The legacy field splitter may keep only the final token. Its original
        # fields/spans remain intact, but a multi-term cell grants no scalar timing.
        match.update(status='ambiguous', recognized=False, concept_id=None, timing=None,
                     standard_mappings=[], reason='multiple_terms_in_single_source_cell')
    return match


def attach_items(output, snapshot, source_snapshot=None):
    output['terminology_ref'] = snapshot.ref if snapshot else dict(LEGACY_REF)
    if snapshot:
        for bucket in ('items', 'unresolved_items', 'excluded_items'):
            for item in output[bucket]:
                item['terminology'] = annotate(item, snapshot, item.get('field_sources'))
                for dimension in ('route', 'frequency'):
                    if 'ambiguous_' + dimension in item.get('issues', []):
                        item['terminology'][dimension].update(status='ambiguous', recognized=False,
                            concept_id=None, timing=None)
                item['terminology_ref'] = snapshot.ref
                if source_snapshot:
                    units = {u['unit_id']: u for u in source_snapshot.get('units', [])}
                    rows = {(r['unit_id'], r['row_no']): r for r in source_snapshot.get('rows', [])}
                    for dimension, match in item['terminology'].items():
                        cells = []
                        for source in item.get('field_sources', {}).get(dimension, []):
                            row = rows.get((source.get('unit_id'), source.get('row_no')))
                            if row:
                                cells.extend(row.get('cells', []))
                                continue
                            unit = units.get(source.get('unit_id'), {})
                            grid = (unit.get('table_ref') or {}).get('raw_structure', {}).get('rows')
                            if grid:
                                number = source.get('row_no')
                                selected = [grid[number]] if isinstance(number, int) and 0 <= number < len(grid) else grid
                                cells.extend(str(c or '') for r in selected for c in r)
                            else:
                                cells.append(source.get('excerpt', ''))
                        require_single_cell(match, cells, snapshot)
    return output
