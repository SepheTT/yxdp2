"""Batch report projection and exports, backed by the adopted member snapshot."""
from collections import Counter
from dataclasses import dataclass, replace
from io import BytesIO
import re

from app.core.database import fetch_all, fetch_one, loads_json
from app.schemas.author_shape import _digest
from app.schemas.report_blueprint import (
    BatchOverview, BatchVerdict, Count, FixedText, Ledger, MetricGroup, MetricQuery, Prose, SourceColumn, SourceTable,
    blueprint_hash, default_batch_parts,
)
from app.services import check_items_batch_report as ledger
from app.services.batch_export_presentation import append_row, finish_workbook
from app.services.report_blueprint_metrics import UNLOCATED, automatic_rate, metric, relation, source_field, validate_query
from app.services.report_blueprint_service import (
    PROSE_GAP, batch_material_name, coverage_objects, material_name, presentation_text, recommendation_text,
)
from app.services.result_display import status_labels
from app.services.skill_result_view_service import (
    WRITING_BUCKET_LABELS, ResultViewError, completion_reason_summary, first_completion_reason, writing_section_text,
    writing_source_labels,
)

RECORD_CONTEXT_SOURCE = 'CASE_INFO'


@dataclass
class BatchSnapshot:
    summary: ledger.Summary
    members: list
    fields: dict
    checks: dict
    writing: bool = False
    base_excel: bytes | None = None
    decision: dict | None = None
    deliveries: list | None = None

    @property
    def labels(self):
        return status_labels(self.summary.labels)

    @property
    def digest(self):
        contents = [self.summary.snapshot_hash, self.members, self.fields, self.checks,
                    self.writing, self.base_excel and cells_hash(self.base_excel), self.decision]
        if self.deliveries is not None:
            contents.append(self.deliveries)
        return _digest(contents)


def member_name(member):
    return member.get('name') or f"第 {member['id'] + 1} 份"


def cells_hash(data):
    from app.services.batch_report_service import cells_hash

    return cells_hash(data)


def inputs_for(parent, profile):
    marker = loads_json(parent.get('inputs_json'), {}) or {}
    return marker.get('_table_review' if profile == 'user_table_review/v1' else '_batch_check') or {}


def check_access(conn, parent, profile, *, user_id, role, redact_unreadable_records=False, describe_source_denial=False):
    from app.services.workspace_material_binding import WORKSPACE_STEP_UNAVAILABLE

    if profile == 'user_table_review/v1':
        from app.services.table_review_service import _require_original_table, read_access
        from fastapi import HTTPException

        try:
            path = _require_original_table(conn, inputs_for(parent, profile), user_id=user_id, role=role)
        except (HTTPException, IndexError) as exc:
            code = 'batch_report_table_unavailable' if describe_source_denial else 'access_denied'
            raise ResultViewError(code, 403) from exc
        allowed, error = read_access(conn, parent['run_id'], user_id)
    else:
        from app.services.batch_check_service import batch_read_access

        options = {'describe_record_denial': True} if describe_source_denial and profile == 'encounter_batch_v1' else {}
        allowed, error = batch_read_access(conn, parent['run_id'], user_id,
                                          redact_unreadable_records=redact_unreadable_records, **options)
    if allowed and error == WORKSPACE_STEP_UNAVAILABLE:
        raise ResultViewError('result_not_found', 404)
    if allowed and error == 'BATCH_PREPARATION_INCOMPLETE':
        raise ResultViewError('batch_report_batch_running', 409)
    if error == 'BATCH_RECORD_MEMBER_UNAVAILABLE':
        raise ResultViewError('batch_report_records_unavailable', 403)
    if not allowed or error:
        raise ResultViewError('access_denied', 403)
    if profile == 'user_table_review/v1':
        try:
            with path.open('rb'):
                pass
        except OSError as exc:
            raise ResultViewError('batch_report_table_missing', 409) from exc


def needed_sources(blueprint):
    result = {}
    for part in blueprint.batch.parts:
        if isinstance(part, SourceTable) and part.source != 'document':
            columns = result.setdefault((part.source, part.row_type), {})
            columns.update((column.key, column.title) for column in part.columns)
        if isinstance(part, Count) and part.query:
            for entry in [*part.query.group_by, *part.query.filters, *part.query.numerator, *part.query.denominator]:
                if source := relation(entry.field):
                    key = entry.field.partition(':')[2]
                    result.setdefault(('table', None) if source == 'table' else ('structured', source), {})[key] = ''
    return result


def _table_sources(conn, marker, frozen, requested, *, user_id, role):
    from app.services.table_review_entry_service import frozen_source_table
    from app.services.table_submission_codec import table_cells

    table = frozen_source_table(conn, marker, frozen, user_id=user_id, is_admin=role == 'admin',
                                additional_headers=requested, all_report_headers=True)
    if not table:
        return {}, []
    aliases = {}
    for cell in table_cells(frozen):
        aliases.setdefault(cell['row'], []).append(cell.get('cell_ref'))
    columns = {column['column']: column['field'] for column in table['columns']}
    titles = {column['field']: ' / '.join(level['text'] for level in column['levels'] if level['text'])
              for column in table['columns']}
    rows = []
    item_key = frozen.get('item_key') if len(table['rows']) == 1 else None
    for row in table['rows']:
        number = row['row']
        values = {source_field('table', columns[cell['column']]): cell['text']
                  for cell in row['cells'] if not cell.get('unreadable_reason')}
        rows.append(dict(identities=[str(number), *filter(None, [item_key, *aliases.get(number, [])])],
                         fields=values, row=number))
    return {source_field('table', key): title or key for key, title in titles.items()}, rows


def _record_sources(conn, child, requested, *, user_id):
    from app.services.report_blueprint_read import _structured_rows, structured_choices

    catalog = {item['key']: {column['key']: column['title'] for column in item['columns']}
               for item in structured_choices()}
    parts = []
    for kind, fields in catalog.items():
        selected = {**fields, **requested.get(('structured', kind), {})}
        parts.append(SourceTable(kind='source_table', id=kind, title=kind, source='structured', row_type=kind,
            columns=[SourceColumn(key=key, title=title or fields.get(key) or key)
                     for key, title in selected.items() if key in fields]))
    return _structured_rows(conn, child['run_id'], parts, user_id=user_id, with_identity=True) if child and parts else {}


def check_members(conn, summary, marker, contract, requested, *, user_id, role, table=False):
    from app.services.reference_lookup import reader_item, reference_viewer

    checks = {item['check_id']: item['label'] for item in contract.get('checks', [])}
    fields = {}
    members = []
    with reference_viewer(conn, user_id=user_id, is_admin=role == 'admin'):
        for item, frozen, child, report, unknown in summary.members:
            index = item['item_index']
            fallback = (summary.objects[index][0] if index < len(summary.objects)
                        else batch_material_name(frozen, f'第 {index + 1} 份'))
            sources = {}
            if table:
                titles, sources['table'] = _table_sources(conn, marker, frozen, requested.get(('table', None), {}),
                                                          user_id=user_id, role=role)
                fields.update(titles)
            else:
                for (_, kind), (titles, rows) in _record_sources(conn, child, requested, user_id=user_id).items():
                    fields.update({source_field(kind, key): title for key, title in titles.items()})
                    sources[kind] = [dict(identities=[row_id], fields={source_field(kind, key): value
                                                                    for key, value in values.items()})
                                     for row_id, values in rows]
                context = sources.get(RECORD_CONTEXT_SOURCE, [])
                if len(context) == 1:
                    context[0]['scope'] = 'member'
            entries = []
            if report:
                layered = report.get('evidence_policy') == 'layered_evidence/v1'
                coverage = report.get('coverage_snapshot') or {}
                objects_by_id = coverage_objects(report)
                for pos, entry in enumerate(report['items']):
                    # Project for this reader before hashing. A restriction change
                    # invalidates the saved package without blocking a new safe one.
                    projected = reader_item(entry)
                    restricted = projected is not entry
                    entry = projected
                    status = ledger._item_status(entry, layered)
                    if status == 'out_of_scope' and entry.get('conclusion_code') == 'not_applicable':
                        status = 'not_applicable'
                    target = objects_by_id.get(entry['object_id'], {})
                    cited_originals = [basis for basis in entry.get('basis', []) if basis.get('role') == 'object_original']
                    links_only = False
                    if table:
                        cited = {basis['source_ref'] for basis in cited_originals if basis.get('source_ref')}
                        identities = {str(source['row_no']) for source in target.get('sources') or []
                                      if source.get('unit_id') in cited and source.get('row_no') is not None}
                    else:
                        target_rows = {str(member['detail_id']) for member in target.get('members', [])
                                       if member.get('detail_id')}
                        links_only = len(target_rows) > 1
                        cited_rows = {str((basis.get('locator') or {}).get('detail_id')) for basis in cited_originals}
                        identities = target_rows & cited_rows if len(target_rows) > 1 else target_rows
                    detail = (summary.member_details or {}).get((index, pos))
                    if detail is None:
                        name = material_name(entry, target, table_rows=frozen.get('row_indices', ()), fallback=fallback)
                        detail = ledger._detail(entry, index + 1, name, checks.get(entry['check_id'], ''), status,
                                                labels=summary.labels, report_member=fallback)
                    entries.append(dict(id=pos, check=entry['check_id'], status=status, row=entry['object_id'],
                        links_only=links_only,
                        links=sorted(identities), reason=detail[4], conclusion=detail[3],
                        recommendation=detail[5], name=detail[1], basis=detail[6]))
                    if restricted:
                        entries[-1]['reference_restricted'] = True
                unknown |= not coverage.get('object_ids') and not entries
            elif table and checks and not unknown:
                entries = [dict(id=pos, check=check, status='not_checked', row=frozen.get('item_key'))
                           for pos, check in enumerate(checks)]
            else:
                unknown = True
            members.append(dict(id=index, name=fallback, sources=sources, entries=entries, unknown=bool(unknown)))
    return members, fields, checks


def _verify_manifest(conn, parent, profile, marker, *, lock_children):
    from app.services import workflow_v2_iteration_store as store
    from app.services.check_items_batch_report import _child_id

    items = store.items(conn, parent['run_id'])
    expected = marker.get('item_count')
    records = None
    if profile == 'encounter_batch_v1':
        records = (marker.get('inputs') or {}).get('encounters')
        expected = len(records) if isinstance(records, list) else None
    if (len(items) != expected or any(item['profile'] != profile or item['item_index'] != i
            or (records is not None and any(item[key] != records[i].get(key) for key in ('encounter_id', 'version_id')))
            for i, item in enumerate(items))):
        raise ResultViewError('batch_report_ledger_invalid', 409)
    ids = [cid for item in items if (cid := _child_id(item, loads_json(item['result_json'], {}) or {}))]
    if len(ids) != len(set(ids)):
        raise ResultViewError('batch_report_ledger_invalid', 409)
    sql = 'SELECT run_id,skill_version_id,status,ended_at,output_object_json FROM general_runs WHERE run_id=ANY(%s) ORDER BY run_id'
    children = fetch_all(conn, sql + (' FOR SHARE' if lock_children else ''), (ids,)) if ids else []
    if any(child['status'] in ('queued', 'running', 'cancel_requested') for child in children):
        raise ResultViewError('batch_report_children_running', 409)
    revisions = [(child['run_id'], child['skill_version_id'], child['status'], child['ended_at'],
                  _digest(loads_json(child['output_object_json'], {}))) for child in children]
    return items, revisions


def _writing_paragraph(section, refs, source_labels):
    def source(match):
        labels = {}
        for ref in re.split(r'\s*[、,，;；]\s*', match[1].strip()):
            if value := refs.get(ref):
                name = source_labels.get(ref) or value.get('document_name') or '资料出处'
                loc = value.get('locator') or {}
                page = value.get('page_no') or loc.get('page_no')
                row = value.get('row_no', loc.get('row_no'))
                place = [name, f'第{page}页' if page else '', f'第{row + 1}行' if type(row) is int and row >= 0 else '']
                labels[' · '.join(filter(None, place))] = None
        names = '；'.join(filter(None, labels))
        return f'（出处：{names}）' if names else ''

    text = writing_section_text(section)
    if not text:
        return ''
    if parts := section.get('reader_parts'):
        text = ''.join(part['text'] + ('（待核）' if part.get('reason') else '') for part in parts)
    else:
        text = re.sub(r'（待核：[^\n]*?）', '（待核）', text)
    text = re.sub(r'【出处[：:]([PBRFS0-9、,，;； \t]+)】', source, text)
    text = re.sub(r'(?m)^[ \t]{0,3}#{1,6}[ \t]+', '', text)
    text = re.sub(r'(?m)^([ \t]*)[-*+][ \t]+', r'\1• ', text)
    text = re.sub(r'(\*\*|__)([^\n]+?)\1', r'\2', text)
    return f"{section['title']}\n{text.strip()}"


def _member_delivery(row, label, status, explanation):
    view = row.get('view') or {}
    sections = [*(view.get('sections') or []), *(view.get('supplementary_sections') or [])]
    position = f"第 {row['item_index'] + 1} 份"
    title = f'{position} · {label}' if label != position else position
    block = dict(id=f"batch-member-{row['item_index']}", kind='text', title=title)
    if row.get('result_kind') == 'writing':
        refs = view.get('refs') or {}
        labels = writing_source_labels(refs)
        paragraphs = [text for section in sections if (text := _writing_paragraph(section, refs, labels))]
        notes = [WRITING_BUCKET_LABELS[status] + '。']
        if status == 'failed' or not paragraphs:
            if row.get('summary'):
                notes.append(row['summary'])
            if not paragraphs:
                notes.append('未生成正文。')
        else:
            if missing := len(sections) - len(paragraphs):
                notes.append(f'有 {missing} 节正文未生成。')
            if explanation:
                notes.append(explanation)
            notes.extend(view.get('supplementary_notes') or [])
            notes.extend(message['text'] for message in (view.get('attention') or [])
                         if message['group'] in ('coverage', 'manual')
                         and not re.fullmatch(r'有 \d+ 节正文尚未写完。', message['text']))
        return dict(block, text='\n\n'.join(paragraphs), note=' '.join(dict.fromkeys(notes)), state=status)
    paragraphs = [f"{section['title']}\n{section['text']}" for section in sections if section.get('text')]
    conclusion = view.get('conclusion') or {}
    if conclusion.get('value'):
        paragraphs.insert(0, f"{conclusion['label']}：{conclusion['display']}")
    elif row.get('state') == 'legacy' and row.get('result_kind') != 'writing' and row.get('summary'):
        paragraphs.append(presentation_text(row['summary']))
    completion = row.get('result_completion') or {}
    if row['execution_status'] == 'failed':
        status = 'failed'
    elif row['execution_status'] != 'success':
        status = 'not_finished'
    elif status in ('problem', 'manual') and paragraphs:
        status = 'clear' if completion.get('state') == 'complete' else 'partial'
    elif status not in ('clear', 'partial'):
        status = 'not_finished'
    reasons = [explanation, *(row.get('reasons') or []), *(view.get('supplementary_notes') or [])]
    reasons.extend(message['text'] for message in (view.get('attention') or [])
                   if message['group'] in ('coverage', 'manual'))
    if status != 'clear' and not any(reasons):
        reasons.append(completion_reason_summary(first_completion_reason(completion)))
    reasons = ['这次没能整理成报告，请查看原始结果。' if reason.startswith('没能整理成作者的结果样子') else reason
               for reason in reasons if reason]
    labels = {'partial': '部分完成。', 'failed': '本份处理失败。', 'not_finished': '本份尚未完成。'}
    if not paragraphs and status in ('clear', 'partial'):
        reasons.append('本份没有可展示的正文。')
    note = ' '.join(dict.fromkeys(map(presentation_text, reasons)))
    return dict(block, text='\n\n'.join(paragraphs), note=' '.join(filter(None, (labels.get(status), note))), state=status)


def _other_snapshot(conn, parent, profile, marker, schema, requested, *, user_id, role, lock_children,
                    coverage_notes=None, include_delivery=False):
    from app.services import report_blueprint_legacy_record as legacy_record
    from app.services.check_result_completion import writing_table_gap_notice
    from app.services.skill_result_view_service import attention_explanation, author_rows_xlsx, batch_rows, row_bucket

    labels = status_labels(((schema.get('result_contract') or {}).get('display') or {}).get('labels'))
    items, revisions = _verify_manifest(conn, parent, profile, marker, lock_children=lock_children)
    rows, shape = batch_rows(conn, parent['run_id'], user_id=user_id, role=role, reader=True,
                             writing_sources=include_delivery)
    if len(rows) != len(items):
        raise ResultViewError('batch_report_ledger_invalid', 409)
    decision = any(row.get('decision') or row.get('decision_batch') for row in rows)
    writing = bool(rows) and all(row.get('result_kind') == 'writing' for row in rows)
    legacy = (profile == 'encounter_batch_v1' and not writing and not decision
              and (schema.get('result_contract') or {}).get('kind') == 'patient_record_report')
    ids = [row['child_run_id'] for row in rows if legacy and row.get('child_run_id') and not row.get('result_unverified')]
    sql = """SELECT gr.run_id, gr.status, gr.output_object_json, gr.trace_json, gr.agent_trace_json, gr.output,
                    gr.skill_version_id, v.parse_run_id
             FROM general_runs gr JOIN encounter_run_bindings b ON b.run_id=gr.run_id
             JOIN encounter_versions v ON v.version_id=b.version_id WHERE gr.run_id=ANY(%s)"""
    children = {child['run_id']: child for child in fetch_all(
        conn, sql + (' FOR SHARE OF gr' if lock_children else ''), (ids,))} if ids else {}
    counts = Counter(not_finished=0)
    records = Counter()
    details = {}
    objects = []
    members = []
    fields = {}
    deliveries = [] if include_delivery and not decision else None
    for row, item in zip(rows, items):
        status = row['bucket'] if writing else row_bucket(row)
        completion = (row.get('result_completion') or {}).get('record_writing') or {}
        label = row.get('label') or f"第 {row['item_index'] + 1} 份"
        reasons = row.get('reasons') or []
        display = row.get('display') or '未完成'
        explanation = (writing_table_gap_notice(completion.get('reading') or {}) if writing
                       else attention_explanation(row.get('view') or {}))
        if writing and status not in ('clear', 'partial'):
            reasons = [row['summary']] if row['summary'] else []
        elif explanation:
            reasons = [explanation, *reasons]
        elif writing and row.get('summary'):
            reasons = [row['summary'], *reasons]
        sources = {}
        entries, unknown = [], not writing
        if legacy:
            child = children.get(row.get('child_run_id'))
            projected = (legacy_record.project(conn, item, child, coverage_notes=coverage_notes)
                         if child and child['status'] == 'success' else None)
            if projected is not None:
                entries, unknown, limits, incomplete = projected
                reasons = [*reasons, *limits]
                statuses = Counter(entry['status'] for entry in entries)
                records.update(statuses)
                if statuses['issue']:
                    status, display = 'problem', labels['issue']
                elif statuses['manual_required']:
                    status, display = 'manual', labels['manual_required']
                elif statuses['not_checked'] or incomplete or status == 'not_finished':
                    status, display = 'not_finished', labels['not_checked']
                elif unknown:
                    status, display = 'manual', labels['manual_required']
                else:
                    status, display = 'clear', labels['no_concern']
                for entry in entries:
                    if entry['status'] in ('issue', 'manual_required', 'not_checked'):
                        details.setdefault(entry['status'], []).append(
                            (label, entry['name'], legacy_record.LABEL, labels[entry['status']],
                             *[presentation_text(entry[key]) for key in ('reason', 'recommendation', 'basis')]))
            else:
                status, display = 'not_finished', labels['not_checked']
                reasons = [*reasons, '保存的检查结果或来源无法核对。']
        if profile == 'user_table_review/v1':
            frozen = loads_json(item['frozen_input_json'], {}) or {}
            label = batch_material_name(frozen, label)
            titles, sources['table'] = _table_sources(conn, marker, frozen,
                requested.get(('table', None), {}), user_id=user_id, role=role)
            fields.update(titles)
        if not writing and not decision and not legacy:
            code = {'problem': 'issue', 'manual': 'manual_required', 'not_finished': 'not_checked',
                    'clear': 'no_concern'}.get(status)
            if code:
                display = labels[code]
        counts[status] += 1
        objects.append((label, display, '；'.join(dict.fromkeys(map(presentation_text, reasons)))))
        members.append(dict(id=row['item_index'], name=label, sources=sources, entries=entries, unknown=unknown,
                            state=status))
        if deliveries is not None:
            deliveries.append(_member_delivery(row, label, status, explanation if writing else ''))
    projection = None
    if decision:
        from app.services.decision_result_presentation import batch_rules, decision_xlsx
        from app.services.decision_runtime_service import batch_projection

        rules = batch_rules(conn, parent['run_id'], rows)
        projection = batch_projection(rows, rules=rules)
        base_excel = decision_xlsx(rows, rules=rules)
    else:
        shape = schema.get('author_shape') or shape
        base_excel = author_rows_xlsx(shape, rows) if shape else None
    aspects = [[legacy_record.LABEL, counts['problem'], records['issue'],
                records['manual_required'], records['not_checked']]] if records else []
    summary = ledger.Summary(objects, aspects, details, counts, counts['not_finished'], revisions, labels=labels)
    checks = {legacy_record.CHECK: legacy_record.LABEL} if records else {}
    return BatchSnapshot(summary, members, fields, checks, writing, base_excel, projection,
                         deliveries=None if checks else deliveries)


def read_snapshot(conn, parent, schema, profile, blueprint, *, user_id, role, lock_children=False):
    from app.services.reference_lookup import reference_viewer

    check_access(conn, parent, profile, user_id=user_id, role=role)
    marker = inputs_for(parent, profile)
    requested = needed_sources(blueprint)
    contract = schema.get('result_contract') or {}
    if contract.get('schema_version') != 'check_items/v1':
        notes = next((part.coverage_notes for part in blueprint.batch.parts
                      if isinstance(part, BatchOverview) and part.coverage_notes), None)
        return _other_snapshot(conn, parent, profile, marker, schema, requested, user_id=user_id, role=role,
                               lock_children=lock_children, coverage_notes=notes, include_delivery=not blueprint.batch.parts)
    with reference_viewer(conn, user_id=user_id, is_admin=role == 'admin'):
        summary = ledger.read_summary(conn, parent, contract, profile, user_id=user_id,
                                      lock_children=lock_children, retain_members=True, blueprint_display=True)
    members, fields, checks = check_members(conn, summary, marker, contract, requested, user_id=user_id, role=role,
                                           table=profile == 'user_table_review/v1')
    return BatchSnapshot(summary, members, fields, checks)


def _delivery(snapshot):
    counts = snapshot.summary.counts.copy()
    counts['issue'] = max(counts['issue'], counts['problem'])
    total = len(snapshot.members)
    if snapshot.writing:
        phrases = [f'{label} {counts[key]} 份' for key, label in WRITING_BUCKET_LABELS.items() if counts[key]]
        return '，'.join([f'共 {total} 份', *phrases]) + '。'
    labels = snapshot.labels
    if 'not_finished' not in counts:
        return ledger._headline(replace(snapshot.summary, counts=counts, labels=labels))
    categories = {'issue': labels['issue'], 'manual': labels['manual_required'], 'running': '运行中',
                  'not_finished': labels['not_checked'], 'clear': labels['no_concern']}
    phrases = [f'{label} {counts[key]} 份' for key, label in categories.items() if counts[key]]
    return '，'.join([f'共 {total} 份', *phrases]) + '。详见逐份结果。'


def _overview(snapshot):
    text = _delivery(snapshot)
    if snapshot.writing:
        return text
    rate = automatic_rate([entry for member in snapshot.members for entry in member['entries']],
                          sum(member['unknown'] for member in snapshot.members))
    return text + f' 自动结论率 {rate}。'


def _delivery_overview(deliveries):
    counts = Counter(delivery['state'] for delivery in deliveries)
    phrases = [f'{label} {counts[key]} 份' for key, label in WRITING_BUCKET_LABELS.items() if counts[key]]
    return '，'.join([f'共 {len(deliveries)} 份', *phrases]) + '。'


def _ledger_block(part, snapshot):
    mapping = dict(zip(('object', 'check', 'status', 'conclusion', 'reason', 'recommendation', 'basis'),
                       ('对象', '检查项', '状态', '结论', '理由', '建议', '出处')))
    labels = status_labels(snapshot.labels, part.labels)
    statuses = part.statuses or ['issue', 'manual_required', 'not_checked']
    rows = []
    for member in snapshot.members:
        for entry in member['entries']:
            if entry['status'] not in statuses or part.check_ids and entry['check'] not in part.check_ids:
                continue
            name = entry.get('name') or member_name(member)
            verdict = labels[entry['status']]
            value = dict(entry, object=name, check=snapshot.checks.get(entry['check'], entry['check']),
                         status=verdict, conclusion=verdict,
                         reason=presentation_text(entry.get('reason'), verdict=verdict),
                         recommendation=recommendation_text(entry, labels),
                         basis=presentation_text(entry.get('basis')))
            bound = [next((e for e in member['entries'] if e['check'] == col.key and e['row'] == entry['row']), {})
                     for col in part.judgment_columns]
            rows.append([value.get(k, '') for k in part.columns] +
                        [labels.get(e.get('status'), '未记录') for e in bound])
    return dict(columns=[mapping[k] for k in part.columns] + [col.title for col in part.judgment_columns], rows=rows)


def _source_block(part, snapshot):
    origin = part.row_type or part.source
    fields = [(source_field(origin, column.key), column.title) for column in part.columns] or [
        (key, title) for key, title in snapshot.fields.items() if relation(key) == origin]
    rows = [[member_name(member), *[source['fields'].get(key, '未记录') for key, _ in fields]]
            for member in snapshot.members for source in member['sources'].get(origin, [])]
    return dict(columns=['资料', *[title for _, title in fields]] if fields else [], rows=rows,
                note='' if rows else '没有可核对的原始行，请人工确认。')


def render(blueprint, snapshot, *, analysis=None, limit=None, sample=None, preview=False, for_workbook=False):
    parts = batch_parts(blueprint, snapshot.labels)
    use_default = not blueprint.batch.parts and not for_workbook
    if use_default and snapshot.deliveries is not None:
        overview = dict(id=parts[0].id, kind='overview', title=parts[0].title,
                        text=_delivery(snapshot) if snapshot.writing else _delivery_overview(snapshot.deliveries))
        blocks = [overview, *[{key: value for key, value in delivery.items() if key != 'state'}
                              for delivery in snapshot.deliveries]]
        return dict(schema_version='report_blueprint/v1', blueprint_hash=blueprint_hash(blueprint), blocks=blocks, note=sample)
    blocks = []
    if not any(isinstance(part, BatchOverview) and part.kind == 'overview' for part in parts):
        parts = [*parts, BatchOverview(kind='overview', id='batch-required-overview', title='批量概况')]
    if not any(isinstance(part, BatchOverview) and part.kind == 'delivery' for part in parts):
        parts = [*parts, BatchOverview(kind='delivery', id='batch-required-delivery', title='逐份结论与限制')]
    if snapshot.decision:
        from app.services.decision_result_presentation import decision_report_blocks

        blocks.extend(block for block in decision_report_blocks(snapshot.decision)
                      if not use_default or not block.get('columns') or block['rows'])
    reference_details = snapshot.summary.details.get(ledger.REFERENCE_REVIEW[0], [])
    for part in parts:
        block = dict(id=part.id, kind=part.kind, title=part.title)
        if isinstance(part, FixedText):
            block['text'] = part.text
        elif isinstance(part, Count):
            query = part.query or MetricQuery(group_by=[MetricGroup(field='status')])
            try:
                if preview:
                    validate_query(query, snapshot.fields, snapshot.checks, snapshot.members,
                                   selected_checks=part.check_ids, selected_statuses=part.statuses)
                block.update(metric(part.model_copy(update={'query': query}), snapshot.members, snapshot.fields, snapshot.checks, labels=snapshot.labels))
                missing_columns = [column.field.partition(':')[2] for column in query.group_by
                                   if relation(column.field) and column.field not in snapshot.fields]
                if missing_columns:
                    names = '、'.join(missing_columns)
                    block['note'] = ' '.join(filter(None, (block.get('note'),
                        f'原始资料缺少可核对的字段：{names}。',
                        f'无法对应原始行的结果归入{UNLOCATED}。'
                        if any(UNLOCATED in row for row in block.get('rows', ())) else '')))
            except ValueError as exc:
                block['note'] = str(exc)
        elif isinstance(part, Ledger):
            block.update(_ledger_block(part, snapshot))
            block['uses_full_ledger'] = (
                not (part.check_ids or part.labels or part.judgment_columns)
                and part.id in ('batch-issues', 'batch-manual', 'batch-pending')
                and part.statuses == {'batch-issues': ['issue'], 'batch-manual': ['manual_required'],
                                      'batch-pending': ['not_checked']}[part.id]
                and part.columns == Ledger.model_fields['columns'].get_default(call_default_factory=True))
        elif isinstance(part, SourceTable):
            block.update(_source_block(part, snapshot))
        elif isinstance(part, Prose):
            block.update(analysis or dict(note=PROSE_GAP))
        elif isinstance(part, BatchVerdict):
            selected = []
            for member in snapshot.members:
                statuses = [entry['status'] in (part.statuses or ['issue']) for entry in member['entries']
                            if not part.check_ids or entry['check'] in part.check_ids]
                if statuses and (all(statuses) if part.match == 'all' else any(statuses)):
                    selected.append([member_name(member), part.label])
            block.update(columns=['资料', '汇总结论'], rows=selected)
        elif part.kind == 'overview':
            block['text'] = _overview(snapshot)
        elif part.kind == 'aspects':
            block.update(columns=list(ledger._aspect_headers(snapshot.summary)), rows=snapshot.summary.aspects,
                         note=snapshot.summary.aspect_note())
        else:
            block.update(columns=['资料', '结论', '限制'], rows=snapshot.summary.objects)
        if snapshot.writing and for_workbook and block.get('columns') and not block['rows'] and isinstance(part, (Ledger, BatchOverview)):
            continue
        if (use_default or (blueprint.batch.parts and isinstance(part, Ledger))) and block.get('columns') and not block['rows']:
            block.pop('columns')
            empty_note = {
                'batch-issues': '本批暂无已记录的问题。',
                'batch-manual': f'本批没有标记为“{part.title}”的检查项。',
                'batch-pending': '本批没有已记录的未完成检查项。',
                'batch-aspects': '本批没有可汇总的检查项。',
            }.get(part.id) if use_default else '本批没有符合本节条件的检查项。'
            if empty_note:
                if part.id == 'batch-aspects' and snapshot.summary.whole_missing:
                    block['note'] = f'另有 {snapshot.summary.whole_missing} 份资料整份未完成。'
                block['note'] = ' '.join(filter(None, (empty_note, block.get('note'))))
            elif not block.get('note'):
                continue
        if limit and len(block.get('rows', ())) > limit:
            count = len(block['rows'])
            block['rows'] = block['rows'][:limit]
            block['note'] = ' '.join(filter(None, (block.get('note'),
                f'共 {count} 条，Word 显示前 {limit} 条，完整内容见明细 Excel。')))
            block['truncated'] = True
        blocks.append(block)
    if reference_details:
        rows = reference_details[:limit]
        note = f'共 {len(reference_details)} 条，Word 显示前 {limit} 条，完整内容见明细 Excel。' if len(rows) < len(reference_details) else ''
        blocks.append(dict(id='batch-reference-review', kind='ledger', title=ledger.REFERENCE_REVIEW[1],
                           columns=['资料', '对象', '检查项', '结论', '理由', '建议', '出处'], rows=rows,
                           note=note, truncated=bool(note)))
    return dict(schema_version='report_blueprint/v1', blueprint_hash=blueprint_hash(blueprint), blocks=blocks, note=sample)


def batch_parts(blueprint, labels):
    defaults = {part.id: part for part in default_batch_parts(labels)}
    if not blueprint.batch.parts:
        return list(defaults.values())
    default_words = status_labels()
    old_titles = {'batch-manual': {'需人工确认', default_words['manual_required']},
                  'batch-pending': {default_words['not_checked'] + '的检查项'}}
    return [part.model_copy(update={'title': defaults[part.id].title})
            if part.title in old_titles.get(part.id, ()) else part for part in blueprint.batch.parts]


def _sheet_title(title, used):
    base = re.sub(r'[\\/*?:\[\]]', ' ', title).strip(" '") or '报告内容'
    candidate = base[:31].rstrip(" '")
    suffix = 2
    while candidate.casefold() in used:
        ending = f' ({suffix})'
        candidate = base[:31 - len(ending)].rstrip(" '") + ending
        suffix += 1
    used.add(candidate.casefold())
    return candidate


def workbook(snapshot, view):
    from openpyxl import Workbook, load_workbook

    if snapshot.writing and not snapshot.base_excel:
        book = Workbook()
        book.active.title = '本次检查'
    else:
        book = load_workbook(BytesIO(snapshot.base_excel or ledger.workbook(snapshot.summary)))
    overview = book.create_sheet('本次检查', 0) if snapshot.base_excel else book.worksheets[0]
    book.active = overview
    overview['A1'] = _overview(snapshot)
    if not snapshot.writing or any(member['entries'] for member in snapshot.members):
        full = book.create_sheet('完整检查明细')
        append_row(full, ['资料', '对象', '检查项', '状态', '结论', '理由', '建议', '出处'])
    labels = snapshot.labels
    for member in snapshot.members:
        for entry in member['entries']:
            verdict = labels[entry['status']]
            append_row(full, [member_name(member), entry.get('name') or member_name(member),
                snapshot.checks.get(entry['check']), verdict, verdict,
                presentation_text(entry.get('reason'), verdict=verdict),
                recommendation_text(entry, labels), presentation_text(entry.get('basis'))])
    if snapshot.fields:
        source = book.create_sheet('原始资料明细')
        append_row(source, ['资料', '原行', *snapshot.fields.values()])
        for member in snapshot.members:
            for rows in member['sources'].values():
                for row in rows:
                    append_row(source, [member_name(member), row.get('row'),
                                        *[row['fields'].get(key) for key in snapshot.fields]])
    used = {name.casefold() for name in book.sheetnames}
    standard = {part.id: part.title for part in default_batch_parts(snapshot.labels)}
    standard['batch-reference-review'] = ledger.REFERENCE_REVIEW[1]
    detail_sheets = dict(ledger._detail_titles(snapshot.summary))
    base_sheets = {
        'batch-aspects': '按方面汇总', 'batch-delivery': '逐份结论', 'batch-required-delivery': '逐份结论',
        'batch-issues': detail_sheets['issue'], 'batch-manual': detail_sheets['manual_required'],
        'batch-pending': detail_sheets['not_checked'], 'batch-reference-review': detail_sheets['reference_review'],
    } if not snapshot.base_excel else {}
    for block in view['blocks']:
        if block['kind'] == 'prose' or block['id'] in ('batch-overview', 'batch-required-overview'):
            continue
        standard_title = standard.get(block['id'], '逐份结论与限制')
        base_sheet = base_sheets.get(block['id'])
        if (base_sheet in book.sheetnames and block['title'] == standard_title
                and block.get('uses_full_ledger', True)):
            if block.get('note') and not block.get('columns') and book[base_sheet].max_row == 1:
                book[base_sheet].delete_rows(1)
                append_row(book[base_sheet], [block['note']])
            continue
        sheet = book.create_sheet(_sheet_title(block['title'], used))
        if not block.get('columns'):
            append_row(sheet, [block['title']])
        if block.get('text'):
            append_row(sheet, [block['text']])
        if block.get('columns'):
            append_row(sheet, block['columns'])
        for row in block.get('rows', []):
            append_row(sheet, row)
        if block.get('note'):
            append_row(sheet, [block['note']])
    return finish_workbook(book)


def delivery_scope(snapshot, *, analysis_failed=False):
    check = (_delivery_overview(snapshot.deliveries) if snapshot.deliveries is not None and not snapshot.writing
             else _delivery(snapshot))
    return dict(check=check, summary='汇总报告已生成。' + ('分析未生成，可重新生成。' if analysis_failed else ''),
                verification='理由与原文见对应的单份结果。')


def snapshot_digest(blueprint, snapshot):
    # Cached previews and attachments from an older projection must be regenerated.
    return _digest((7, blueprint_hash(blueprint), snapshot.digest))


def word(conn, parent, profile, blueprint, view, *, template_version=None):
    from app.services.report_blueprint_word import render_word
    from app.services.skill_result_view_service import _frozen_child_versions

    stamp = str(parent.get('ended_at') or parent.get('created_at') or '')[:10]
    version_id = template_version or _frozen_child_versions(conn, parent['run_id']).get(profile)
    skill = fetch_one(conn, '''SELECT v.skill_id,s.skill_name FROM skill_versions v JOIN skills s ON s.skill_id=v.skill_id
                               WHERE v.skill_version_id=%s''', (version_id,)) if version_id else None
    kwargs = dict(generated_date=stamp, batch_id=parent['run_id'], skill_name=(skill or {}).get('skill_name') or '',
                  title='批量汇总报告')
    if not blueprint.batch.template:
        return render_word(view, **kwargs)
    from app.services.run_artifact_service import render_saved_report_word

    run = dict(skill_id=skill['skill_id'], skill_version_id=version_id, skill_version_snapshot_json={
        'output_schema': {'report_blueprint': blueprint.model_dump(mode='json')}})
    return render_saved_report_word(conn, run, view, outline='batch', **kwargs)
