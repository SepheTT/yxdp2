"""Authorized single report projections used by result detail and Word."""
import json
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from fastapi import HTTPException

from app.core.database import fetch_one, loads_json
from app.schemas.author_shape import _digest
from app.schemas.report_blueprint import SourceTable, from_version
from app.services.report_blueprint_service import (
    _source_label, coverage_objects, ledger_judgments, material_name, presentation_text, render, status,
)
from app.services.result_display import report_status_labels


def _table_rows(conn, run_id, parts, *, user_id, role):
    from app.services.table_review_service import item_source_table
    try:
        headers = {column.key for part in parts for column in part.columns}
        table = item_source_table(conn, run_id, 'current', user_id=user_id, role=role,
                                  additional_headers=headers).get('source_table')
    except HTTPException:
        return None
    if not table:
        return None
    fields = {column['field']: ' / '.join(level['text'] for level in column['levels'] if level['text'])
              for column in table['columns']}
    keys = {column['column']: column['field'] for column in table['columns']}
    rows = [{keys[cell['column']]: cell['text'] for cell in row['cells'] if not cell.get('unreadable_reason')}
            for row in table['rows']]
    return fields, rows


@lru_cache(maxsize=1)
def structured_choices():
    from app.services.patient_record_his_mapping import LABELS, structured_field_labels

    path = Path(__file__).resolve().parents[1] / 'assets' / 'record_source_description.json'
    catalog = json.loads(path.read_text())
    choices = {}
    for entry in catalog['entries']:
        if entry['representation'] == 'free_text':
            continue
        row_type, name = entry['data_type'], entry['name_field']
        title = catalog['source_labels'].get(row_type) or catalog['source_labels'].get(name)
        if not title:
            title = ' / '.join(entry['document_types'])
        fields = {'visit_date': '日期'}
        if name:
            fields[name] = next(iter(LABELS.get(name, [])), '名称')
        fields.update(structured_field_labels(row_type))
        fields.update({key: '资料类别' if key == 'data_source' else key
                       for key in catalog['source_field_projection'].get(row_type, {})})
        choices[row_type] = dict(key=row_type, title=title,
                                 columns=[dict(key=key, title=value) for key, value in fields.items()])
    return list(choices.values())


def _structured_rows(conn, run_id, parts, *, user_id, with_identity=False):
    from app.services.patient_record_run_access import bound_run_read_access
    from app.services.patient_record_run_context import load_user
    from app.services.patient_record_access import version
    from app.services.patient_record_runtime_source import snapshot_material
    from app.services.patient_record_snapshots import source_field_projection
    from app.services.packet_source_fields import project_row

    bound, error = bound_run_read_access(conn, run_id, user_id)
    if error or not bound:
        return {}
    binding = fetch_one(conn, 'SELECT version_id FROM encounter_run_bindings WHERE run_id=%s', (run_id,))
    if not binding:
        return {}
    try:
        record = version(conn, binding['version_id'], load_user(conn, user_id))
        if record.get('source_kind') != 'mda_medcase':
            return {}
        snapshot, _ = snapshot_material(conn, record)
    except (HTTPException, OSError, ValueError, TypeError, KeyError):
        return {}
    if not snapshot:
        return {}
    payload = snapshot['payload']
    matches = {part.row_type for part in parts}
    locations = {unit['source']['locator'].get('detail_id') for unit in snapshot['units']}
    tables = {}
    projection = source_field_projection(matches)
    catalog = {choice['key']: choice['columns'] for choice in structured_choices()}
    for part in parts:
        fields = ({column.key: column.title for column in part.columns} or
                  {column['key']: column['title'] for column in catalog.get(part.row_type, [])})
        previous, rows = tables.setdefault(('structured', part.row_type), ({}, []))
        previous.update(fields)
    for detail in payload.data:
        if detail['data_type'] not in matches:
            continue
        fields, rows = tables['structured', detail['data_type']]
        raw = detail.get('data_json')
        row = {}
        if detail['id'] in locations and detail.get('decode_status') == 'decoded_object' and isinstance(raw, dict):
            row = {key: raw[key] for key in fields if key in raw}
            if 'visit_date' in fields:
                row['visit_date'] = detail.get('visit_date')
            if projection:
                projected = project_row(detail, payload.raw['data'][detail['source_order']], projection)
                if projected:
                    row.update({key: value.get('value') for key, value in projected['fields'].items()
                                if key in fields})
        rows.append((detail['id'], row) if with_identity else row)
    return tables


def _safe_prose(report, prose, *, names=None, restricted_context=False):
    from app.services.author_result_service import materials

    if not prose:
        return {}
    material, refs = materials({'output_object': report})
    if refs is None:
        return {}
    digests = {ref_id: _digest(source) for ref_id, source in refs.sources.items()}
    available = {digests[ref_id]: _source_label(source) for ref_id, source in refs.sources.items()}
    by_source = defaultdict(list)
    for check in material['checks']:
        key = (check['object_id'], check['check_id'])
        for ref_id in check['refs']:
            by_source[digests[ref_id]].append(key)
    items = {(item.get('object_id'), item.get('check_id')): item for item in report.get('items', [])}
    labels = report_status_labels(report)
    if names is None:
        objects = coverage_objects(report)
        names = {key[0]: material_name(item, objects.get(key[0])) for key, item in items.items()}
    multiple_objects = len({key[0] for key in items}) > 1
    records = {}
    for key, item in items.items():
        label = item.get('check_label') or item.get('check_id') or '检查项'
        if multiple_objects:
            label = names[key[0]] + ' · ' + label
        code = status(item)
        records[key] = code, f'{label}：{labels[code]}'
    result = {}
    for part_id, part in prose.items():
        sentences = []
        for sentence in part['sentences']:
            if restricted_context or any(ref not in available for ref in sentence['refs']):
                sentences.append(dict(text='这句话的出处无法读取，待核对。', note='出处待核对', refs=[]))
                continue
            view = {key: sentence.get(key) for key in ('text', 'note')}
            view['text'] = presentation_text(view['text'])
            view['refs'] = list(dict.fromkeys(available[ref] for ref in sentence['refs'] if available[ref]))
            judgments = sentence.get('judgments')
            cited_keys = [key for ref in sentence['refs'] for key in by_source[ref]]
            claims = None if judgments is None else [
                ((claim.get('object_id'), claim.get('check_id')), claim.get('status')) for claim in judgments]
            checks, warning = ledger_judgments(records, claims, cited_keys=cited_keys)
            if checks:
                view['checks'] = checks
            if warning:
                view['note'] = ' · '.join(filter(None, (view['note'], warning)))
            sentences.append(view)
        result[part_id] = {**part, 'sentences': sentences}
    return result


def render_for_run(conn, run, report, *, user_id, role, blueprint=None, prose=None):
    """Call only after the saved run and its bound material have passed readback."""
    from app.services.skill_result_view_service import member_result_view
    from app.services.reference_lookup import reader_item, reference_viewer

    if not isinstance(report, dict) or report.get('schema_version') != 'check_items/v1' or run.get('status') != 'success':
        return None
    if blueprint is None:
        snapshot = loads_json(run.get('skill_version_snapshot_json'), {}) or {}
        blueprint = from_version(snapshot)
        if blueprint is None:
            return None
    if prose is None:
        saved = loads_json(run.get('author_result_json'), {}) or {}
        prose = saved.get('prose') or {}
    with reference_viewer(conn, user_id=user_id, is_admin=role == 'admin'):
        # The single model request receives the whole report, so even a sentence
        # without a citation may have copied an original hidden from this reader.
        restricted_context = bool(prose and any(reader_item(item) is not item for item in report.get('items') or []))
        report = member_result_view(report)
    source_parts = [part for part in blueprint.single.parts if isinstance(part, SourceTable)]
    sources = _structured_rows(conn, run['run_id'], [part for part in source_parts if part.source == 'structured'],
                               user_id=user_id) if any(part.source == 'structured' for part in source_parts) else {}
    if table_parts := [part for part in source_parts if part.source == 'table']:
        table = _table_rows(conn, run['run_id'], table_parts, user_id=user_id, role=role)
        if table:
            sources['table', None] = table
    from app.services.patient_record_report_presentation import record_identity

    objects = coverage_objects(report)
    binding = fetch_one(conn, 'SELECT version_id FROM encounter_run_bindings WHERE run_id=%s', (run['run_id'],))
    fallback = record_identity(conn, binding['version_id'])['label'] if binding else '资料'
    names = {item.get('object_id'): material_name(item, objects.get(item.get('object_id')), fallback=fallback)
             for item in report.get('items') or []}
    return render(blueprint, report, sources=sources, names=names,
                  prose=_safe_prose(report, prose, names=names, restricted_context=restricted_context))
