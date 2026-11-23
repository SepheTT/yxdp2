"""Small read-only projection of visit facts from the selected, authorized versions."""
from __future__ import annotations

import re

from app.core.database import fetch_all, loads_json
from app.services.patient_record_his_structured import MISSING, cover_diagnosis_bindings, json_field, labelled
from app.services.patient_record_identity import parse_admission_date
from app.services.patient_record_snapshots import visit_calendar_date


_HIS_LITERAL_FIELDS = {'主要诊断': 'primary_diagnosis', '手术名称': 'surgery', '手术情况': 'surgery'}
_LITERAL_FIELDS = {'diagnosis', 'cover_surgery', *_HIS_LITERAL_FIELDS.values()}
_COVER_PROCEDURE_HEADING = re.compile(r'^手术及操作名称(?:[ \t]|$)')
_COVER_PROCEDURE_ROW = re.compile(r'^(20[0-9]{2}-[0-9]{2}-[0-9]{2})[ \t]+(.+)$')
_COVER_PROCEDURE_TYPE = re.compile(r'(?:^|[ \t]+)(手术|操作)$')
_COVER_PROCEDURE_METADATA = re.compile(r'[ \t]+(?:[一二三四ⅠⅡⅢⅣ1-4]级|择期|急诊)(?=[ \t]|$)')


def _collect(result, version_id, key, value, **source):
    if not isinstance(value, str) or (len(value) > 160 and key != 'cover_surgery'):
        return
    if key not in _LITERAL_FIELDS:
        value = value.strip()
    if not value.strip() or (key not in _LITERAL_FIELDS and value in MISSING):
        return
    if key == 'admission_date':
        distinct = parse_admission_date(value)
    elif key == 'discharge_date':
        distinct = visit_calendar_date(value)
    else:
        distinct = value
    if distinct is None:
        return
    values = result[version_id].setdefault(key, {})
    values.setdefault(distinct, dict(value=value, **source))


def _cover_surgery_fields(text):
    # Each dated row can carry its type on the same or the next non-empty line.
    lines = []
    for line in re.finditer(r'[^\r\n]+', text):
        value = line[0].strip(' #\t')
        if value:
            lines.append((line.start() + len(line[0]) - len(line[0].lstrip(' #\t')), value))
    heading = next((i for i, (_, line) in enumerate(lines) if _COVER_PROCEDURE_HEADING.match(line)), None)
    if heading is None:
        return
    index = heading + 1
    while index < len(lines) and lines[index][1] in {'日期', '手术日期', '手术及操作日期'}:
        index += 1
    while index < len(lines):
        offset, line = lines[index]
        row = _COVER_PROCEDURE_ROW.fullmatch(line)
        if not row:
            break  # A non-table line closes the section.
        index += 1
        cells = row[2]
        kind = _COVER_PROCEDURE_TYPE.search(cells)
        continuation = ''
        if kind is not None:
            cells = cells[:kind.start()]
        elif index < len(lines):
            following = lines[index][1]
            follow_kind = _COVER_PROCEDURE_TYPE.search(following)
            if follow_kind and not re.search(r'[:：]', following) and not _COVER_PROCEDURE_ROW.fullmatch(following):
                kind = follow_kind
                continuation = following[:kind.start()].rstrip()
                index += 1
        if kind is None or kind[1] != '手术' or visit_calendar_date(row[1]) is None:
            continue
        name = _COVER_PROCEDURE_METADATA.split(cells, maxsplit=1)[0].rstrip()
        if name in MISSING:
            continue
        start = offset + row.start(2)
        yield name + continuation, start, start + len(name)


def _cover_text(row, locator):
    parts = loads_json(row.get('cover_units'), []) or []
    if not parts:
        return row['full_text'], [locator]
    texts, locators = [], []
    end = locator['detail_start']
    for part in parts:
        text, part_locator = part['full_text'], part['locator']
        if (part_locator['detail_start'] != end or part_locator['detail_id'] != locator['detail_id']
                or part_locator['detail_end'] - end != len(text)):
            break
        texts.append(text)
        locators.append(part_locator)
        end = part_locator['detail_end']
    return (''.join(texts), locators) if texts else (row['full_text'], [locator])


def _his_item(result, row):
    detail = dict(data_source=row['source_code'], data_type=row['data_type'], data_content=row['full_text'],
                  data_json=loads_json(row['data_json'], {}))
    locator = loads_json(row['locator'], {})
    origin = dict(detail_id=locator['detail_id'], unit_id=locator['unit_id'])
    identity = row['version_id']
    if row['source_code'] == 'SUMMARY':
        fields = {
            'admission_date': ('admission_date', '入院日期', ('入院日期', '入院时间')),
            'discharge_date': ('discharge_date', '出院日期', ('出院日期', '出院时间')),
            'department': ('department', '科室', ('科室', '入院科室')),
            'diagnosis': ('diagnosis', '摘要诊断', ('诊断', '出院诊断')),
        }
        for key, (raw_key, label, aliases) in fields.items():
            item = json_field(detail, raw_key, aliases, keep_placeholders=key in _LITERAL_FIELDS)
            if not item:
                continue
            value, span = item
            _collect(result, identity, key, value, label=label, **origin,
                     start=locator['detail_start'] + span['detail_start'],
                     end=locator['detail_start'] + span['detail_end'])
    else:
        for label, key in _HIS_LITERAL_FIELDS.items():
            bound = labelled(detail, label, keep_placeholders=True)
            if not bound:
                continue
            value, field_span = bound
            # A packed label without whitespace cannot be bounded by the
            # common parser. Do not publish any part of that ambiguous field.
            if re.search(r'[:：]', value):
                continue
            if row['source_code'] == 'CASE_COVER' and key == 'primary_diagnosis':
                bindings = cover_diagnosis_bindings(detail['data_content'], field_span['detail_start'],
                                                     field_span['detail_end'], keep_placeholders=True)
                if not bindings:
                    continue
                value, field_span = bindings['name']
            _collect(result, identity, key, value, label=label, **origin,
                     start=locator['detail_start'] + field_span['detail_start'],
                     end=locator['detail_start'] + field_span['detail_end'])
        if row['source_code'] == 'CASE_COVER':
            text, locators = _cover_text(row, locator)
            base = locators[0]['detail_start']
            for name, start, end in _cover_surgery_fields(text):
                start, end = base + start, base + end
                anchor = next(part for part in locators if start < part.get('detail_end', end))
                # The outline links to the first literal fragment in the original detail.
                _collect(result, identity, 'cover_surgery', name, label='手术名称',
                         detail_id=anchor['detail_id'], unit_id=anchor['unit_id'], start=start, end=end)


def for_versions(conn, version_ids):
    """Use canonical sources after ACL selection, keeping work bounded to the returned page."""
    ids = list(dict.fromkeys(identity for identity in version_ids if identity))
    if not ids:
        return {}
    result = {identity: {} for identity in ids}
    his = fetch_all(conn, """SELECT v.version_id,detail.*
        FROM encounter_versions v
        JOIN document_parse_runs r ON r.parse_run_id=v.parse_run_id AND r.parse_status='success'
        JOIN LATERAL (
            SELECT result_json FROM patient_record_structures dir
            WHERE dir.version_id=v.version_id AND dir.parse_run_id=v.parse_run_id AND dir.status='complete'
            ORDER BY dir.updated_at DESC, dir.structure_id LIMIT 1
        ) dir ON TRUE
        JOIN LATERAL (
            SELECT items.item_order, u.full_text, cover.cover_units, u.content_json::jsonb->>'data_source' AS source_code,
                   u.content_json::jsonb->>'data_type' AS data_type,
                   u.content_json::jsonb->'data_json' AS data_json,
                   u.source_json::jsonb->'locator' AS locator
            FROM jsonb_array_elements(dir.result_json::jsonb->'items') WITH ORDINALITY AS items(item, item_order)
            JOIN document_content_units u ON u.parse_run_id=v.parse_run_id AND u.unit_id=item->>'start_unit_id'
            LEFT JOIN LATERAL (
                SELECT jsonb_agg(jsonb_build_object('full_text', part.full_text, 'locator',
                    part.source_json::jsonb->'locator') ORDER BY members.unit_order) AS cover_units
                FROM jsonb_array_elements_text(item->'unit_ids') WITH ORDINALITY AS members(unit_id, unit_order)
                JOIN document_content_units part ON part.parse_run_id=v.parse_run_id AND part.unit_id=members.unit_id
                WHERE item->>'source_code'='CASE_COVER'
                    AND part.source_json::jsonb#>>'{locator,detail_id}'=u.source_json::jsonb#>>'{locator,detail_id}'
                    AND part.source_json::jsonb#>>'{locator,version_id}'=v.version_id
                    AND part.source_json::jsonb#>>'{locator,snapshot_sha256}'=v.file_sha256
                    AND part.source_json::jsonb#>>'{locator,manifest_sha256}'=r.artifact_paths_json::jsonb#>>'{manifest,sha256}'
            ) cover ON u.content_json::jsonb->>'data_source'='CASE_COVER'
            WHERE item->>'source_code' IN ('SUMMARY','CASE_COVER','DISCHARGE_RECORD')
              AND ((u.content_json::jsonb->>'data_source' = 'SUMMARY' AND u.content_json::jsonb->>'data_type'='CASE_INFO')
                   OR u.content_json::jsonb->>'data_source' = 'CASE_COVER'
                   OR (u.content_json::jsonb->>'data_source' <> 'SUMMARY'
                       AND u.full_text ~ '(主要诊断|手术名称|手术情况)[[:space:]]*[:：]'))
              AND u.source_json::jsonb#>>'{locator,version_id}'=v.version_id
              AND u.source_json::jsonb#>>'{locator,snapshot_sha256}'=v.file_sha256
              AND u.source_json::jsonb#>>'{locator,manifest_sha256}'=r.artifact_paths_json::jsonb#>>'{manifest,sha256}'
        ) detail ON TRUE
        WHERE v.version_id=ANY(%s) AND v.source_kind='mda_medcase'
        ORDER BY v.version_id, detail.item_order""",
        (ids,))
    for row in his:
        _his_item(result, row)

    pdf = fetch_all(conn, """SELECT v.version_id,f.dimension,f.payload_json,s.page_no,s.unit_id,
                s.payload_json::jsonb->>'excerpt' AS excerpt
        FROM encounter_versions v
        JOIN encounter_fact_generations g ON g.generation_id=v.current_fact_generation_id
            AND g.version_id=v.version_id AND g.parse_run_id=v.parse_run_id AND g.status='published'
        JOIN patient_record_structures dir ON dir.structure_id=g.structure_id
            AND dir.version_id=v.version_id AND dir.parse_run_id=v.parse_run_id AND dir.status='complete'
        JOIN LATERAL (
            SELECT fact.* FROM encounter_facts fact WHERE fact.generation_id=g.generation_id
                AND fact.quality='confirmed' AND (
                    (fact.dimension='diagnosis' AND fact.payload_json::jsonb#>>'{fields,category}' IN ('主要诊断','摘要诊断','出院诊断')) OR
                    (fact.dimension='basic_info' AND fact.payload_json::jsonb#>>'{fields,name}' IN ('入院日期','出院日期','科室','入院科室')))
        ) f ON TRUE
        JOIN encounter_fact_sources s ON s.generation_id=f.generation_id AND s.occurrence_id=f.occurrence_id
            AND s.source_index=0 AND s.page_no IS NOT NULL
        WHERE v.version_id=ANY(%s) AND v.source_kind='pdf'""", (ids,))
    for row in pdf:
        fields = (loads_json(row['payload_json'], {}) or {}).get('fields', {})
        label, value, key = None, None, None
        if row['dimension'] == 'diagnosis' and fields.get('category') in {'主要诊断', '摘要诊断', '出院诊断'}:
            label, value = fields['category'], fields.get('name')
            key = 'primary_diagnosis' if label == '主要诊断' else 'diagnosis'
        elif row['dimension'] == 'basic_info' and fields.get('name') in {'入院日期', '出院日期', '科室', '入院科室'}:
            label, value = fields['name'], fields.get('value')
            key = {'入院日期': 'admission_date', '出院日期': 'discharge_date'}.get(label, 'department')
        if key and isinstance(value, str) and value in (row['excerpt'] or ''):
            _collect(result, row['version_id'], key, value, label=label, page=row['page_no'], unit_id=row['unit_id'])

    confirmed_dates = fetch_all(conn, """SELECT v.version_id,i.raw_value,i.source_ref_json
        FROM encounter_versions v JOIN encounter_identifiers i ON i.source_version_id=v.version_id
        WHERE v.version_id=ANY(%s) AND v.source_kind='pdf'
          AND i.identifier_type='admission_date' AND i.source='candidate'""", (ids,))
    for row in confirmed_dates:
        source = loads_json(row['source_ref_json'], {}) or {}
        value, page = row['raw_value'], source.get('page_no')
        if (source.get('field') == 'admission_date' and source.get('value') == value
                and type(page) is int and page > 0 and value in (source.get('snippet') or '')):
            _collect(result, row['version_id'], 'admission_date', value, label='入院日期', page=page)

    summaries = {}
    for identity, candidates in result.items():
        surgeries = candidates.pop('cover_surgery', {})
        summary = {key: next(iter(values.values())) for key, values in candidates.items() if len(values) == 1}
        if 'primary_diagnosis' in candidates:
            summary.pop('diagnosis', None)
            if primary := summary.pop('primary_diagnosis', None):
                summary['diagnosis'] = primary
        if surgeries:
            summary['surgery'] = {**next(iter(surgeries.values())), 'value': '；'.join(surgeries)}
        summaries[identity] = summary
    return summaries
