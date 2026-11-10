"""Reversible background representation and exact JSON delivery spans.

This codec only factors repeated syntax. It never selects or normalizes facts.
"""
from copy import deepcopy
import json
import re

from app.services.check_items_contract import ItemIdentityError

LEGACY_ENCODING = 'background-rows/v2'
ENCODING = 'background-rows/v3'
ENCODINGS = (LEGACY_ENCODING, ENCODING)
LEGACY_INSTRUCTIONS = ('背景采用background-rows/v2：common适用于全部背景行，组内attributes是补充字段，rows每行首项是E证据号。'
    '有text_parts时，其余各项是原值，原文按text_parts[0]、值1、text_parts[1]、值2交替拼接，最后加末段；'
    '无text_parts时第二项就是完整原文。标题和字段名同样属于原文，引用须使用还原后的原文与该行E号。')
INSTRUCTIONS = (LEGACY_INSTRUCTIONS.replace(LEGACY_ENCODING, ENCODING)
    + 'value_groups内values按字段顺序给共同原值，null位置依次取该组rows中E号后的原始时间值；'
    '组外rows仍给全部原值，每行是一次独立记录，时间列表不表示连续区间。')


def instructions(encoding):
    return LEGACY_INSTRUCTIONS if encoding == LEGACY_ENCODING else INSTRUCTIONS


def dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def split_text(text):
    # Values remain strings, including empty values, newlines and leading zeros.
    # Even an apparent label inside a value is safe: decoding is byte-for-byte.
    labels = list(re.finditer(r'(?m)^[^\S\r\n]*[^\r\n:：]{1,80}[:：][ \t]*', text))
    if len(labels) < 2:
        return None
    parts = [text[:labels[0].end()], *[m.group() for m in labels[1:]], '']
    values = [text[m.end():labels[i+1].start() if i+1 < len(labels) else len(text)]
        for i, m in enumerate(labels)]
    return parts, values


def time_indexes(parts):
    """Recognise explicit time labels only, never infer a record's timeline."""
    return [i for i, part in enumerate(parts[:-1]) if re.search(
        r'日期|时间|时刻|时点|(?i:(?<![a-z])(?:date|time|timestamp)(?![a-z]))',
        part.rsplit('\n', 1)[-1])]


def group_rows(group):
    """Share identical non-time values inside one exact template/attribute group.

    Undated and singleton rows keep every original value. None is only a wire
    placeholder; original values are always strings, including empty strings.
    """
    times = time_indexes(group.get('text_parts', []))
    if not times:
        return
    candidates, index = [], {}
    for row in group['rows']:
        if any(not row[i+1].strip() for i in times):
            continue
        values = [None if i in times else v for i, v in enumerate(row[1:])]
        key = dumps(values)
        if key not in index:
            index[key] = dict(values=values, rows=[])
            candidates.append(index[key])
        index[key]['rows'].append([row[0], *[row[i+1] for i in times]])
    shared = [c for c in candidates if len(c['rows']) > 1]
    if shared:
        refs = {row[0] for c in shared for row in c['rows']}
        group['rows'] = [r for r in group['rows'] if r[0] not in refs]
        group['value_groups'] = shared


def encode(publics, *, templates=True, encoding=ENCODING, group_values=True):
    if encoding not in ENCODINGS:
        raise ItemIdentityError('packet_background_encoding_invalid')
    attributes = [{k:deepcopy(v) for k,v in public.items() if k not in ('ref', 'text', 'object_ids')}
        for public in publics]
    common = {k:v for k,v in (attributes[0] if attributes else {}).items()
        if all(k in a and (dumps(a[k]) == dumps(v) if encoding == ENCODING else a[k] == v)
            for a in attributes)}
    groups, index = [], {}
    for public, fields in zip(publics, attributes):
        extra = {k:v for k,v in fields.items() if k not in common}
        split = split_text(public['text']) if templates else None
        parts, values = split if split else (None, [public['text']])
        key = dumps([extra, parts])
        if key not in index:
            group = dict(rows=[])
            if extra:
                group['attributes'] = extra
            if parts is not None:
                group['text_parts'] = parts
            index[key] = group
            groups.append(group)
        index[key]['rows'].append([public['ref'], *values])
    if encoding == ENCODING and templates and group_values:
        for group in groups:
            group_rows(group)
    return dict(schema_version=encoding, common=common, groups=groups)


def decode(value):
    """Yield the exact public text and the JSON paths proving all of its parts."""
    if (not isinstance(value, dict) or set(value) != {'schema_version', 'common', 'groups'}
            or value['schema_version'] not in ENCODINGS or not isinstance(value['common'], dict)
            or not isinstance(value['groups'], list)):
        raise ItemIdentityError('packet_background_encoding_invalid')
    for i, group in enumerate(value['groups']):
        allowed = {'rows','attributes','text_parts'}
        if value['schema_version'] == ENCODING:
            allowed.add('value_groups')
        if (not isinstance(group, dict) or 'rows' not in group or set(group)-allowed
                or not isinstance(group['rows'], list) or not isinstance(group.get('attributes', {}), dict)
                or set(group.get('attributes', {})) & set(value['common'])):
            raise ItemIdentityError('packet_background_encoding_invalid')
        common = dict(value['common'], **group.get('attributes', {}))
        if common.get('kind') != 'background_row' or any(k in common for k in ('text','ref','object_ids')):
            raise ItemIdentityError('packet_background_encoding_invalid')
        parts = group.get('text_parts')
        if parts is not None and (not isinstance(parts, list) or len(parts) < 2
                or any(not isinstance(p, str) for p in parts)):
            raise ItemIdentityError('packet_background_encoding_invalid')
        streams = [(group['rows'], None, ('groups',i,'rows'), [])]
        if 'value_groups' in group:
            if parts is None or not isinstance(group['value_groups'], list):
                raise ItemIdentityError('packet_background_encoding_invalid')
            for j, shared in enumerate(group['value_groups']):
                if (not isinstance(shared, dict) or set(shared) != {'values','rows'}
                        or not isinstance(shared['values'], list) or len(shared['values']) != len(parts)-1
                        or not any(v is None for v in shared['values'])
                        or [k for k,v in enumerate(shared['values']) if v is None] != time_indexes(parts)
                        or any(v is not None and not isinstance(v, str) for v in shared['values'])
                        or not isinstance(shared['rows'], list)):
                    raise ItemIdentityError('packet_background_encoding_invalid')
                prefix = ('groups',i,'value_groups',j)
                streams.append((shared['rows'], shared['values'], (*prefix,'rows'), [(*prefix,'values')]))
        for rows, fixed, row_path, shared_paths in streams:
            for j, row in enumerate(rows):
                if not isinstance(row, list) or not row or any(not isinstance(v, str) for v in row):
                    raise ItemIdentityError('packet_background_encoding_invalid')
                values = row[1:]
                if fixed is not None:
                    if len(values) != sum(v is None for v in fixed) or any(not v.strip() for v in values):
                        raise ItemIdentityError('packet_background_encoding_invalid')
                    dynamic = iter(values)
                    values = [next(dynamic) if v is None else v for v in fixed]
                if parts is None:
                    if len(values) != 1:
                        raise ItemIdentityError('packet_background_encoding_invalid')
                    text = values[0]
                else:
                    if len(parts) != len(values)+1:
                        raise ItemIdentityError('packet_background_encoding_invalid')
                    text = ''.join(p+v for p,v in zip(parts, values))+parts[-1]
                paths = [('common',)]
                if 'attributes' in group:
                    paths.append(('groups',i,'attributes'))
                if parts is not None:
                    paths.append(('groups',i,'text_parts'))
                paths.extend(shared_paths)
                paths.append((*row_path,j))
                yield dict(deepcopy(common), ref=row[0], text=text), paths


def publics(body):
    """Enumerate every material once, with all public metadata and value spans."""
    for key in ('target_materials','background_do_not_answer','materials'):
        values = body[key]
        if key == 'background_do_not_answer' and isinstance(values, dict):
            for public, paths in decode(values):
                yield public, [(key,*p) for p in paths]
        else:
            for i, public in enumerate(values):
                yield public, [(key,i)]


def serialize_spans(value):
    chunks, spans, offset = [], {}, 0
    def append(s):
        nonlocal offset
        chunks.append(s)
        offset += len(s)
    def visit(item, path):
        start = offset
        if isinstance(item, dict):
            append('{')
            for i,(key,v) in enumerate(item.items()):
                if i: append(',')
                append(dumps(key)+':')
                visit(v, (*path,key))
            append('}')
        elif isinstance(item, list):
            append('[')
            for i,v in enumerate(item):
                if i: append(',')
                visit(v, (*path,i))
            append(']')
        else:
            append(dumps(item))
        spans[path] = (start,offset)
    visit(value, ())
    return ''.join(chunks), spans
