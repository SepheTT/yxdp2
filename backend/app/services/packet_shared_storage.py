"""Lossless ordinals shared by packet preparation and its physical receipts."""

from base64 import b64decode, b64encode
from copy import deepcopy
from uuid import UUID

from app.core.database import dumps_json
from app.services.packet_required_storage import PAIR_SCHEMA, pack_required_sources
from app.services.packet_source_storage import BATCH_SIZE, MATERIAL_REF, RECORD_KIND
from app.services.packet_v2_required_sources import PAIR_VERSION, VERSION as REQUIRED_VERSION

FORMAT = 'packet-shared-ordinals/v1'
PAIR_FORMAT = 'packet-shared-ordinals/v2'
MIN_ROWS = 256
LOCATION = '$packet_receipt_ordinal_v1'
ROW_FIELDS = ('expected_source_rows', 'read_source_rows', 'missing_source_rows')
MATERIAL_FIELDS = ('kind', 'text', 'source', 'object_ids', 'check_ids')


def _pack_identifiers(values, *, prefix):
    binary = bytearray()
    other = {}
    for index, value in enumerate(values):
        text = value.removeprefix(prefix) if prefix else value.replace('-', '')
        try:
            encoded = bytes.fromhex(text)
        except ValueError:
            encoded = b''
        if len(encoded) != 16 or _identifier(encoded, prefix) != value:
            other[str(index)] = value
            encoded = bytes(16)
        binary.extend(encoded)
    return dict(binary=b64encode(binary).decode('ascii'), other=other)


def _identifier(binary, prefix):
    return prefix + binary.hex() if prefix else str(UUID(bytes=binary))


def _unpack_identifiers(packed, *, prefix):
    binary = b64decode(packed['binary'], validate=True)
    if len(binary) % 16:
        raise ValueError('packet_shared_identifiers_invalid')
    other = {int(index): value for index, value in packed['other'].items()}
    if any(not 0 <= index < len(binary) // 16 for index in other):
        raise ValueError('packet_shared_identifiers_invalid')
    return [other[index] if index in other else _identifier(binary[begin:begin + 16], prefix)
            for index, begin in enumerate(range(0, len(binary), 16))]


def _template(templates, indices, value):
    key = dumps_json(value)
    if key not in indices:
        indices[key] = len(templates)
        templates.append(value)
    return indices[key]


def pack_physical(physical, *, check=None):
    if 'records' not in physical or len(physical['records']) < MIN_ROWS:
        return physical
    if not any(RECORD_KIND in record for record in physical['records']):
        return physical
    identities, record_layouts, layout_indices, records = [], [], {}, []
    for index, record in enumerate(physical['records']):
        if check is not None and index % BATCH_SIZE == 0:
            check()
        if tuple(record) != (RECORD_KIND,):
            records.append(record)
            continue
        ref, *fields = record[RECORD_KIND]
        identities.append(ref)
        records.append(_template(record_layouts, layout_indices, fields))
    return {**physical, 'records': records, 'record_identifiers': _pack_identifiers(identities, prefix=''),
            'record_layouts': record_layouts}


def unpack_physical(physical):
    if 'record_identifiers' not in physical:
        return physical
    refs = _unpack_identifiers(physical['record_identifiers'], prefix='')
    record_layouts = physical['record_layouts']
    records = physical['records']
    if len(refs) != sum(type(record) is int for record in records):
        raise ValueError('packet_shared_physical_count_invalid')
    identities = iter(refs)
    restored = [{RECORD_KIND:[next(identities), *_at(record_layouts, record)]}
                if type(record) is int else record for record in records]
    return {key: restored if key == 'records' else value for key, value in physical.items()
            if key not in ('record_identifiers', 'record_layouts')}


def _at(values, index):
    if type(index) is not int or not 0 <= index < len(values):
        raise ValueError('packet_shared_ordinal_invalid')
    return values[index]


def _location(window):
    source = window['source']
    loc = source.get('locator') or {}
    if (not isinstance(loc, dict) or loc.get('kind') != 'snapshot_detail' or window['start'] != 0
            or window['end'] != loc.get('end') or source.get('representation') != 'full_text'
            or source.get('page_no') is not None or not source.get('unit_id') or not loc.get('detail_id')):
        return None
    return dict(page_no=source.get('page_no'), unit_id=source['unit_id'],
        char_start=window['start'], char_end=window['end'], locator=dict(loc), detail_id=loc['detail_id'],
        source_date=source.get('source_date'), citation_eligible=False)


def _pack_locations(required, windows, physical, check):
    by_unit = {}
    for index, (window, record) in enumerate(zip(windows, physical['records'], strict=True)):
        if check is not None and index % BATCH_SIZE == 0:
            check()
        if RECORD_KIND in record and (candidate := _location(window)) is not None:
            by_unit[candidate['unit_id']] = (index, candidate)
    result = {}
    for index, (row_id, locations) in enumerate(required['rows'].items()):
        if check is not None and index % BATCH_SIZE == 0:
            check()
        compact = []
        for location in locations:
            match = by_unit.get(location.get('unit_id'))
            if match is not None and location == match[1] and dumps_json(location) == dumps_json(match[1]):
                compact.append({LOCATION:match[0]})
            else:
                compact.append(location)
        result[row_id] = compact
    return {**required, 'rows':result}


def restore_locations(required, windows):
    restored = {}
    for row_id, locations in required['rows'].items():
        full = []
        for location in locations:
            if tuple(location) != (LOCATION,):
                full.append(location)
                continue
            source_location = _location(_at(windows, location[LOCATION]))
            if source_location is None:
                raise ValueError('packet_shared_location_invalid')
            full.append(source_location)
        restored[row_id] = full
    return {**required, 'rows':restored}


def _row_value(value, identities):
    return _at(identities, value) if type(value) is int else value


def _pack_coverage(coverage, positions):
    originals = coverage.get('originals')
    if isinstance(originals, dict):
        packed = {}
        for key, value in originals.items():
            if key == 'read_source_rows' and isinstance(value, list) and value == originals.get('expected_source_rows'):
                packed[key] = {'same_as_expected':True}
            elif key in ROW_FIELDS and isinstance(value, list):
                packed[key] = [positions.get(row_id, row_id) for row_id in value]
            else:
                packed[key] = value
        coverage = {**coverage, 'originals':packed}
    if 'source_sets' not in coverage:
        return coverage
    sets = {}
    for name, source_set in coverage['source_sets'].items():
        if 'members' not in source_set:
            sets[name] = source_set
            continue
        templates, indices, members = [], {}, []
        for member in source_set['members']:
            if next(iter(member), None) != 'row_id':
                members.append(member)
                continue
            row_id = member['row_id']
            state = _template(templates, indices, {key: value for key,value in member.items() if key != 'row_id'})
            position = positions.get(row_id, row_id)
            members.append(position if state == 0 else [position, state])
        sets[name] = {**source_set, 'members':{'rows':members, 'states':templates}}
    return {**coverage, 'source_sets':sets}


def _restore_coverage(coverage, identities):
    originals = coverage.get('originals')
    if isinstance(originals, dict):
        restored = {}
        for key, value in originals.items():
            if key == 'read_source_rows' and value == {'same_as_expected':True}:
                expected = originals['expected_source_rows']
                restored[key] = [_row_value(row, identities) for row in expected]
            elif key in ROW_FIELDS and isinstance(value, list):
                restored[key] = [_row_value(row, identities) for row in value]
            else:
                restored[key] = value
        coverage = {**coverage, 'originals':restored}
    if 'source_sets' not in coverage:
        return coverage
    sets = {}
    for name, source_set in coverage['source_sets'].items():
        if 'members' not in source_set:
            sets[name] = source_set
            continue
        members = []
        for value in source_set['members']['rows']:
            if isinstance(value, dict):
                members.append(value)
                continue
            ref, state = value if isinstance(value, list) else (value, 0)
            members.append(dict(row_id=_row_value(ref, identities),
                **deepcopy(_at(source_set['members']['states'], state))))
        sets[name] = {**source_set, 'members':members}
    return {**coverage, 'source_sets':sets}


def _pack_materials(materials, windows, positions):
    packed = []
    for material in materials:
        ref = (material.get('source') or {}).get(MATERIAL_REF)
        if (ref is None or tuple(material) != MATERIAL_FIELDS or material['kind'] != 'source_row'
                or len(material['object_ids']) != 1 or material['check_ids'] or material['text'] is not None):
            packed.append(material)
            continue
        index, start, end, changes = ref
        if changes or start != windows[index]['start'] or end != windows[index]['end']:
            packed.append(material)
            continue
        row = material['object_ids'][0]
        packed.append([index, positions.get(row, row)])
    return packed


def _restore_materials(materials, windows, identities):
    restored = []
    for value in materials:
        if isinstance(value, dict):
            restored.append(value)
            continue
        index, row_ref = value
        window = _at(windows, index)
        start, end = window['start'], window['end']
        restored.append(dict(kind='source_row', text=None, source={MATERIAL_REF:[index, start, end, {}]},
                             object_ids=[_row_value(row_ref, identities)], check_ids=[]))
    return restored


def _pack_pair_materials(materials, positions):
    templates, indices, packed = [], {}, []
    for material in materials:
        source = material.get('source') or {}
        rid = material.get('row_id')
        if (material['kind'] != 'source_row' or MATERIAL_REF not in source or rid not in positions
                or material['text'] is not None):
            packed.append(material)
            continue
        template = {key: None if key in ('source', 'row_id') else value for key, value in material.items()}
        index = _template(templates, indices, template)
        packed.append([*source[MATERIAL_REF], positions[rid], index])
    return dict(rows=packed, templates=templates)


def _restore_pair_materials(materials, windows, identities):
    restored = []
    for material in materials['rows']:
        if isinstance(material, dict):
            restored.append(material)
            continue
        index, start, end, changes, row, template = material
        _at(windows, index)
        value = deepcopy(_at(materials['templates'], template))
        value.update(source={MATERIAL_REF: [index, start, end, changes]}, row_id=_at(identities, row))
        restored.append(value)
    return restored


def supports(required, physical):
    return (isinstance(required, dict) and required.get('schema_version') in (REQUIRED_VERSION, PAIR_VERSION)
            and len(required['rows']) >= MIN_ROWS and bool(physical))


def pack(preparation, windows, physical, *, check=None):
    required = preparation['required_sources']
    identities = list(required['rows'])
    positions = {identity: index for index, identity in enumerate(identities)}
    required = pack_required_sources(_pack_locations(required, windows, physical, check))
    if 'coverage' in preparation:
        preparation = {**preparation, 'coverage':_pack_coverage(preparation['coverage'], positions)}
    if 'materials' in preparation:
        materials = (_pack_pair_materials(preparation['materials'], positions) if required['schema_version'] == PAIR_SCHEMA
                     else _pack_materials(preparation['materials'], windows, positions))
        preparation = {**preparation, 'materials':materials}
    required = {**required, 'rows':[locations for _, locations in required['rows']],
                'row_identifiers':_pack_identifiers(identities, prefix='rs_')}
    return {**preparation, 'required_sources':required}


def unpack(preparation, windows):
    required = preparation['required_sources']
    identities = _unpack_identifiers(required['row_identifiers'], prefix='rs_')
    rows = [[row_id, locations] for row_id, locations in zip(identities, required['rows'], strict=True)]
    if 'coverage' in preparation:
        preparation = {**preparation, 'coverage':_restore_coverage(preparation['coverage'], identities)}
    if 'materials' in preparation:
        materials = (_restore_pair_materials(preparation['materials'], windows, identities) if required['schema_version'] == PAIR_SCHEMA
                     else _restore_materials(preparation['materials'], windows, identities))
        preparation = {**preparation, 'materials':materials}
    required = {key: rows if key == 'rows' else value for key,value in required.items() if key != 'row_identifiers'}
    return {**preparation, 'required_sources':required}
