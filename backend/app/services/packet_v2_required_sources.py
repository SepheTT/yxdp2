"""One frozen membership result for reads, page unions and missing-input owners."""
from copy import deepcopy

from app.services.check_items_contract import ItemIdentityError

VERSION = 'required-source-rows/v1'


def select(snapshot, sets):
    # Source sets declare confirmed existing material, not optional candidates.
    # Association fields are for computations/shape proofs, never a substitute
    # for a whole-category background declaration. Their operands/witnesses are
    # members of these same sets, so this union retains all dependencies too.
    background = {}
    rows = {}
    for key, prepared in sets.items():
        for member in prepared['members']:
            rid = member['row_id']
            rows[rid] = deepcopy(member['sources'])
            background.setdefault(rid, []).append('source_set:'+key)
    by_object = {}
    for obj in snapshot['objects']:
        reasons = deepcopy(background)
        for member in obj['members']:
            rid = member['row_id']
            rows[rid] = deepcopy(member['sources'])
            reasons.setdefault(rid, []).append('object_original')
        by_object[obj['object_id']] = dict(row_ids=sorted(reasons), reasons=reasons)
    return dict(schema_version=VERSION, by_object=by_object, rows=rows)


def page_scope(required, object_ids):
    if required.get('schema_version') != VERSION or not set(object_ids) <= set(required['by_object']):
        raise ItemIdentityError('packet_required_sources_invalid')
    bindings = {oid:deepcopy(required['by_object'][oid]) for oid in object_ids}
    wanted = {rid for binding in bindings.values() for rid in binding['row_ids']}
    return dict(schema_version=VERSION, by_object=bindings,
        rows={rid:deepcopy(required['rows'][rid]) for rid in sorted(wanted)})


def validate_delivery(required, mapping):
    """Prove every required source interval, rather than only a row's presence."""
    if required.get('schema_version') != VERSION:
        raise ItemIdentityError('packet_required_sources_invalid')
    if any(b.get('complete') is False for b in required['by_object'].values()):
        raise ItemIdentityError('packet_required_source_not_delivered')
    wanted = {rid for b in required['by_object'].values() for rid in b['row_ids']}
    if wanted != set(required['rows']):
        raise ItemIdentityError('packet_required_sources_invalid')
    delivered = {}
    for material in mapping.values():
        if material['kind'] == 'source_row':
            for rid in material['object_ids']:
                delivered.setdefault(rid, []).append(material)
    for rid, locations in required['rows'].items():
        if not locations:
            raise ItemIdentityError('packet_required_source_not_delivered')
        for loc in locations:
            intervals = []
            for material in delivered.get(rid, []):
                source = material.get('source') or {}
                if (source.get('unit_id') == loc['unit_id'] and source.get('citation_eligible') is not False
                        and source['end']-source['start'] == len(material['text'])):
                    intervals.append((source['start'],source['end']))
            end = loc['char_start']
            for lo,hi in sorted(intervals):
                if lo > end:
                    break
                end = max(end,hi)
            if end < loc['char_end']:
                raise ItemIdentityError('packet_required_source_not_delivered')
