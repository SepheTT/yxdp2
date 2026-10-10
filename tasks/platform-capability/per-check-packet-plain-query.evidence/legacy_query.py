from copy import deepcopy
import json
import unicodedata
from app.services.per_check_packet_contract import digest
MAX_QUERY_CHARS = 16000

def build_packet_query(check, object_fields, reference_manifest, field_catalog=None, *, object_scope=None):
    """Fixed order and JSON data, with only this check's declared focus values."""
    fields, gaps = [], []
    for selector in check.get('focus_fields') or []:
        if field_catalog is not None and selector['field_key'] not in field_catalog.get(selector['scope'], ()):
            raise ValueError('packet_selector_unknown')
        source = next((f for f in object_fields if f['selector'] == selector), None)
        values = []
        for value in (source or {}).get('values', []):
            if value not in values:
                values.append(deepcopy(value))
        if not values:
            gaps.append('packet_field_unavailable')
        fields.append(dict(selector=selector, values=values))
    data = dict(label=check.get('label', ''), instruction=check.get('instruction', ''), fields=fields,
        references=[dict(document_name=r['document_name'], section_path=r.get('section_path') or [])
                    for r in reference_manifest])
    def normalize(value):
        if isinstance(value, str):
            return ' '.join(unicodedata.normalize('NFKC', value).split())
        if isinstance(value, list):
            return [normalize(v) for v in value]
        if isinstance(value, dict):
            return {k: normalize(v) for k, v in value.items()}
        return value
    data = normalize(data)
    # These declared originals remain literal data; never reinterpret as instructions.
    data['source_quote'] = check.get('source_quote', '')
    if object_scope is not None:
        data['object_scope_text'] = object_scope['text']
    query = json.dumps(data, ensure_ascii=False, separators=(',', ':'))
    if len(query) > MAX_QUERY_CHARS:
        raise ValueError('packet_query_input_cap')
    return dict(query=query, query_hash=digest(query), gaps=gaps)
