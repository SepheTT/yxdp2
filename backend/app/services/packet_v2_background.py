"""Reversible background representation and exact JSON delivery spans.

This codec only factors repeated syntax. It never selects or normalizes facts.
"""
from copy import deepcopy
import json
import re

from app.services.check_items_contract import ItemIdentityError

ENCODING = 'background-rows/v2'
INSTRUCTIONS = ('背景采用background-rows/v2：common适用于全部背景行，组内attributes是补充字段，rows每行首项是E证据号。'
    '有text_parts时，其余各项是原值，原文按text_parts[0]、值1、text_parts[1]、值2交替拼接，最后加末段；'
    '无text_parts时第二项就是完整原文。标题和字段名同样属于原文，引用须使用还原后的原文与该行E号。')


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


def encode(publics, *, templates=True):
    attributes = [{k:deepcopy(v) for k,v in public.items() if k not in ('ref', 'text', 'object_ids')}
        for public in publics]
    common = {k:v for k,v in (attributes[0] if attributes else {}).items()
        if all(k in a and a[k] == v for a in attributes)}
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
    return dict(schema_version=ENCODING, common=common, groups=groups)


def decode(value):
    """Yield the exact public text and the JSON paths proving all of its parts."""
    if (not isinstance(value, dict) or set(value) != {'schema_version', 'common', 'groups'}
            or value['schema_version'] != ENCODING or not isinstance(value['common'], dict)
            or not isinstance(value['groups'], list)):
        raise ItemIdentityError('packet_background_encoding_invalid')
    for i, group in enumerate(value['groups']):
        if (not isinstance(group, dict) or 'rows' not in group or set(group)-{'rows','attributes','text_parts'}
                or not isinstance(group['rows'], list) or not isinstance(group.get('attributes', {}), dict)
                or set(group.get('attributes', {})) & set(value['common'])):
            raise ItemIdentityError('packet_background_encoding_invalid')
        common = dict(value['common'], **group.get('attributes', {}))
        if common.get('kind') != 'background_row' or any(k in common for k in ('text','ref','object_ids')):
            raise ItemIdentityError('packet_background_encoding_invalid')
        parts = group.get('text_parts')
        for j, row in enumerate(group['rows']):
            if not isinstance(row, list) or not row or any(not isinstance(v, str) for v in row):
                raise ItemIdentityError('packet_background_encoding_invalid')
            if parts is None:
                if len(row) != 2:
                    raise ItemIdentityError('packet_background_encoding_invalid')
                text = row[1]
            else:
                if any(not isinstance(p, str) for p in parts) or len(parts) != len(row):
                    raise ItemIdentityError('packet_background_encoding_invalid')
                text = ''.join(p+v for p,v in zip(parts, row[1:]))+parts[-1]
            paths = [('common',)]
            if 'attributes' in group:
                paths.append(('groups',i,'attributes'))
            if parts is not None:
                paths.append(('groups',i,'text_parts'))
            paths.append(('groups',i,'rows',j))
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
