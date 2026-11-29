"""Declared literal row metadata, separate from citable source text."""
from copy import deepcopy

from app.services.check_items_contract import ItemIdentityError, digest

SCHEMA = 'source-fields/v1'
INSTRUCTIONS = 'source_fields是按声明复制的原始来源字段；container标明原始容器，present=false表示字段缺失。它们是元数据，不是text原句，不能用作basis.quote。'


def validate_projection(projection):
    if (not isinstance(projection, dict)
            or set(projection) != {'schema_version', 'description_sha256', 'bindings'}
            or projection['schema_version'] != SCHEMA
            or not isinstance(projection['description_sha256'], str)
            or len(projection['description_sha256']) != 64
            or any(c not in '0123456789abcdef' for c in projection['description_sha256'])
            or not isinstance(projection['bindings'], dict) or not projection['bindings']):
        raise ItemIdentityError('packet_source_field_projection_invalid')
    for data_type, fields in projection['bindings'].items():
        if not isinstance(data_type, str) or not data_type or not isinstance(fields, dict) or not fields:
            raise ItemIdentityError('packet_source_field_projection_invalid')
        for alias, binding in fields.items():
            if (not isinstance(alias, str) or not alias or not isinstance(binding, dict)
                    or set(binding) != {'container', 'field'}
                    or binding['container'] not in ('envelope', 'data_json')
                    or not isinstance(binding['field'], str) or not binding['field']):
                raise ItemIdentityError('packet_source_field_projection_invalid')


def project_row(detail, envelope, projection):
    """Read the declared container only; never resolve same-name conflicts."""
    validate_projection(projection)
    bindings = projection['bindings'].get(detail['data_type'])
    if not bindings:
        return None
    if not isinstance(envelope, dict) or str(envelope.get('id')) != detail['id']:
        raise ItemIdentityError('packet_source_field_row_mismatch')
    fields = {}
    for alias, binding in bindings.items():
        container = envelope if binding['container'] == 'envelope' else detail.get('data_json')
        present = isinstance(container, dict) and binding['field'] in container
        value = dict(deepcopy(binding), present=present)
        if present:
            value['value'] = deepcopy(container[binding['field']])
        fields[alias] = value
    return dict(data_type=detail['data_type'], detail_id=detail['id'], fields=fields)


def validate_row(value, projection, *, detail_id=None):
    validate_projection(projection)
    if (not isinstance(value, dict) or set(value) != {'data_type', 'detail_id', 'fields'}
            or not isinstance(value['detail_id'], str) or not value['detail_id']
            or detail_id is not None and value['detail_id'] != detail_id
            or not isinstance(value['data_type'], str)):
        raise ItemIdentityError('packet_source_field_row_mismatch')
    bindings = projection['bindings'].get(value['data_type'])
    if not bindings or not isinstance(value['fields'], dict) or set(value['fields']) != set(bindings):
        raise ItemIdentityError('packet_source_field_row_mismatch')
    for alias, binding in bindings.items():
        field = value['fields'][alias]
        if (not isinstance(field, dict) or type(field.get('present')) is not bool
                or set(field) != {'container', 'field', 'present'} | ({'value'} if field['present'] else set())
                or any(field.get(k) != v for k, v in binding.items())):
            raise ItemIdentityError('packet_source_field_row_mismatch')


def public_fields(material):
    """The same original metadata is reconstructed for send and every codec."""
    return {key: deepcopy(material[key]) for key in
        ('check_ids', 'column_id', 'column_ids', 'annotations', 'source_fields', 'recorded_time') if material.get(key)}


def validate_source_row(row, projection):
    value = row.get('source_fields')
    declared = projection is not None and row['data_type'] in projection['bindings']
    if declared:
        validate_row(value, projection, detail_id=row['detail_id'])
        if value['data_type'] != row['data_type']:
            raise ItemIdentityError('packet_source_field_row_mismatch')
    elif value is not None:
        raise ItemIdentityError('packet_source_field_projection_invalid')


def validate_materials(projection, materials, snapshot=None, rows=None, *, fixed=False):
    if projection is not None:
        validate_projection(projection)
    members = {member['row_id']: member for obj in (snapshot or {}).get('objects', [])
        for member in obj.get('members', [])}
    for member in members.values():
        validate_source_row(member, projection)
    if rows is not None:
        if projection is None or not isinstance(rows, dict):
            raise ItemIdentityError('packet_source_field_projection_invalid')
        for value in rows.values():
            validate_row(value, projection)
    from app.services.packet_v2_required_sources import material_row_ids
    for material in materials:
        value = material.get('source_fields')
        identity = material.get('source_row_identity')
        row_ids = material_row_ids(material, fixed=fixed)
        if fixed and material['kind'] == 'source_row' and not isinstance(identity, dict):
            raise ItemIdentityError('packet_source_field_row_mismatch')
        if (projection is not None or fixed) and material['kind'] == 'source_row':
            locator = (material.get('source') or {}).get('locator') or {}
            if (not isinstance(identity, dict) or set(identity) != {'data_type', 'detail_id'}
                    or not all(isinstance(v, str) and v for v in identity.values())):
                raise ItemIdentityError('packet_source_field_row_mismatch')
            declared = projection is not None and identity['data_type'] in projection['bindings']
            if (declared or fixed) and identity['detail_id'] != locator.get('detail_id'):
                raise ItemIdentityError('packet_source_field_row_mismatch')
            if declared != (value is not None):
                raise ItemIdentityError('packet_source_field_row_mismatch')
            for oid in row_ids:
                if oid in members and any(members[oid][k] != v for k, v in identity.items()):
                    raise ItemIdentityError('packet_source_field_row_mismatch')
        elif identity is not None:
            raise ItemIdentityError('packet_source_field_projection_invalid')
        for oid in row_ids:
            if rows is not None and (oid in rows or value is not None) and digest(rows.get(oid)) != digest(value):
                raise ItemIdentityError('packet_source_field_row_mismatch')
        if value is None:
            if any('source_fields' in members.get(oid, {}) for oid in row_ids):
                raise ItemIdentityError('packet_source_field_row_mismatch')
            continue
        if projection is None or material['kind'] != 'source_row':
            raise ItemIdentityError('packet_source_field_projection_invalid')
        locator = (material.get('source') or {}).get('locator') or {}
        if not locator.get('detail_id'):
            raise ItemIdentityError('packet_source_field_row_mismatch')
        validate_row(value, projection, detail_id=locator.get('detail_id'))
        if value['data_type'] != identity['data_type']:
            raise ItemIdentityError('packet_source_field_row_mismatch')
        for oid in row_ids:
            if oid in members and digest(members[oid].get('source_fields')) != digest(value):
                raise ItemIdentityError('packet_source_field_row_mismatch')
