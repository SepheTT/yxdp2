"""Private, deterministic snapshot of adopted results for the two batch profiles."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from io import BytesIO
import re

from app.core.database import fetch_all, loads_json
from app.services import check_result_completion as completion, workflow_v2_iteration_store as store
from app.services.batch_export_presentation import append_row, finish_workbook
from app.services.check_items_contract import SCHEMA, TABLE_MARKER, digest, validate_saved
from app.services.common_result_exit_service import verify_submission
from app.services.result_display import object_label, reader_text, status_labels
from app.services.runtime_limits import item_failure_codes, pending_reason
from app.services.skill_result_view_service import ResultViewError, _child_matches, _frozen_child_versions

HEADERS = ('资料', '对象', '方面', '结论', '理由', '建议', '出处')
WORD_LIMIT = 50
DETAIL_CODES = ('issue', 'manual_required', 'not_checked')
REFERENCE_REVIEW = ('reference_review', '参考资料待核对')
INVALID_RESULT = '这份检查结果未能核对，请查看单份结果。'
MISSING_RESULT = '这份检查没有可用结果，请查看单份结果。'
GROUP_GAP = '原表行缺少分组号，检查范围未判定。'
MANUAL_PLACEHOLDERS = {'需要人工核对，原因见该项', '模型判为需人工，理由见该项'}
# Match the evidence-number boundaries and ranges in packet-result-model.ts.
EVIDENCE_RANGE = re.compile(r'(?<![A-Za-z0-9_])E[0-9]{3,6}\s*(?:-|~|～|—|–|至|到)\s*E?[0-9]{3,6}(?![0-9])')
EVIDENCE_REF = re.compile(r'(?<![A-Za-z0-9_])E[0-9]{3,6}(?![0-9])')
EVIDENCE_MENTION = re.compile(f'{EVIDENCE_RANGE.pattern}|{EVIDENCE_REF.pattern}')
# "依据规则E0172及E0173": rule handles named in prose but not cited as basis.
RULE_REFS = re.compile(r'规则\s*E[0-9]{3,6}(?![0-9])(?:\s*(?:及|和|与|、|，|,)\s*E[0-9]{3,6}(?![0-9]))*')


@dataclass
class Summary:
    objects: list[tuple[str, str, str]]
    aspects: list[list[str | int]]
    details: dict[str, list[tuple[str, ...]]]
    counts: Counter[str]
    whole_missing: int
    child_versions: list[tuple]
    object_flags: list[tuple[str, ...]] | None = None
    labels: dict[str, str] | None = None
    members: list | None = None
    member_details: dict[tuple[int, int], tuple[str, ...]] | None = None

    @property
    def snapshot_hash(self):
        # Human-readable cells can stay the same after a child is continued.
        # Bind both the projected content and the exact child revisions.
        legacy = (self.objects, self.aspects, self.details, self.counts, self.whole_missing, self.child_versions)
        return digest(legacy if self.object_flags is None else (*legacy, self.object_flags))

    @property
    def word_truncated(self):
        return any(len(rows) > WORD_LIMIT for rows in self.details.values())

    def aspect_note(self):
        return f'另有 {self.whole_missing} 份资料整份未完成，未计入上表项数。' if self.whole_missing else ''

    def delivery_scope(self):
        c = self.counts
        return dict(check=f'共 {len(self.objects)} 份资料，{c["unfinished"]} 份未完成或覆盖待核对。',
                    summary='汇总报告已生成。',
                    verification='理由与原文见对应的单份结果。')


def _readable(value):
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    return ILLEGAL_CHARACTERS_RE.sub('', reader_text(value))


def _child_id(item, saved):
    if not isinstance(saved, dict):
        raise ResultViewError('batch_report_ledger_invalid', 409)
    adopted = saved.get('result')
    child = saved.get('child_run')
    if any(value is not None and not isinstance(value, dict) for value in (adopted, child)):
        raise ResultViewError('batch_report_ledger_invalid', 409)
    references = (item['child_run_id'], (adopted or {}).get('child_run_id'), (child or {}).get('run_id'))
    if any(value is not None and not isinstance(value, str) for value in references):
        raise ResultViewError('batch_report_ledger_invalid', 409)
    ids = {key for key in references if key}
    if len(ids) > 1:
        raise ResultViewError('batch_report_ledger_invalid', 409)
    return next(iter(ids), None)


def _verified_report(item, child, frozen_input, adopted, check_ids):
    if not child or child['status'] != 'success':
        return None, MISSING_RESULT
    is_table = item['profile'] == 'user_table_review/v1'
    report = loads_json(child['output_object_json'], {})
    if is_table and not adopted.get('check_items_report'):
        return None, MISSING_RESULT
    if not isinstance(report, dict) or report.get('schema_version') != SCHEMA:
        return None, INVALID_RESULT
    if is_table:
        ref = report.get('table_ref')
        if not isinstance(ref, dict):
            return None, INVALID_RESULT
        from app.services.table_prescription_material import frozen_source_identity
        try:
            identity = frozen_source_identity(frozen_input)
        except (KeyError, TypeError, ValueError):
            return None, INVALID_RESULT
        if (report.get('table_review_contract') != TABLE_MARKER or adopted['check_items_report'] != report
                or ref.get('item_key') != item['item_key'] or ref.get('row_indices') != frozen_input.get('row_indices')
                or any(ref.get(key) != value for key, value in identity.items())):
            return None, INVALID_RESULT
    elif report.get('encounter_ref') != {key: item[key] for key in ('encounter_id', 'version_id')}:
        return None, INVALID_RESULT
    trace = child['trace_json']
    try:
        if (not report.get('evidence_floor')
                or report['evidence_floor'] != trace.get('agent_trace', trace).get('evidence_floor')
                or not verify_submission(dict(output=child['output'] or '', output_object=report, trace=trace),
                    run_id=child['run_id'], version_id=child['skill_version_id'],
                    original_input=loads_json(child['inputs_json'], None), check_input=True)):
            return None, INVALID_RESULT
        report = validate_saved(report)
        coverage = report['coverage_snapshot']
        reference_key = 'table_ref' if is_table else 'encounter_ref'
        if (coverage.get('run_id') != child['run_id'] or coverage.get('skill_version_id') != child['skill_version_id']
                or coverage.get(reference_key) != report[reference_key]
                or len(coverage['check_ids']) != len(check_ids) or set(coverage['check_ids']) != check_ids
                or len(coverage['checks']) != len(check_ids)
                or {check['check_id'] for check in coverage['checks']} != check_ids
                or any(result['check_id'] not in check_ids for result in report['items'])):
            return None, INVALID_RESULT
        return report, ''
    except (ValueError, TypeError, KeyError, AttributeError):
        return None, INVALID_RESULT


def with_decoded_trace(child):
    trace = loads_json(child['trace_json'], {})
    return {**child, 'trace_json': trace if isinstance(trace, dict) else {}}


def _item_status(item, layered):
    """Same precedence as check_result_completion.derive for a verified report."""
    code = item.get('conclusion_code')
    if layered and item.get('adoption_status') != 'adopted':
        return 'not_checked'
    if layered and item.get('origin') == 'host_scope' and code == 'not_applicable':
        return 'out_of_scope'
    if code == 'not_checked' or item.get('completion_state') == 'not_checked' or item.get('origin') == 'host_missing':
        return 'not_checked'
    if code == 'manual_required' or item.get('completion_state') == 'manual_required' or item.get('gap_reasons'):
        return 'manual_required'
    if code in ('not_applicable', 'out_of_scope'):
        return 'out_of_scope'
    return code


def _rule_name(source, skill_rules):
    return '技能规则' if skill_rules or source.get('rule_origin') == 'skill_check' else '本院规则'


def _evidence_labels(item, skill_rules):
    basis = item.get('basis') or []
    bases = []
    number = 0
    for source in basis:
        role = source.get('role')
        name = _readable(source.get('document_name'))
        if role != 'object_original':
            number += 1
        if role == 'object_original':
            label = '本条原文'
        elif role == 'local_rule_original':
            label = _rule_name(source, skill_rules) + '原文'
        elif role == 'reference_original' and isinstance(source.get('reference_lookup'), dict):
            # Per-object standard: the package entry's own title and the section read.
            meta = source['reference_lookup']
            label = ' · '.join(x for x in (_readable(meta.get('title')) or '参考数据包', meta.get('section')) if x)
        elif role == 'reference_original' and name:
            label = f'依据资料《{name}》'
        else:
            quote = source.get('quote')
            if not name and role == 'background' and isinstance(quote, str):
                # Match the detail page's first 24 UTF-16 units without emitting a partial surrogate.
                first_line = quote.split('\n', 1)[0]
                name = _readable(first_line.encode('utf-16-le')[:48].decode('utf-16-le', errors='ignore'))
            label = f'依据原文第{number}条' + (f' · {name}' if name else '')
        bases.append(label)

    counts, seen = Counter(bases), Counter()
    by_ref = {}
    for source, label in zip(basis, bases):
        seen[label] += 1
        ref = source.get('wire_ref')
        if ref:
            ordinals = by_ref.setdefault(ref, {}).setdefault(label, [])
            if counts[label] > 1:
                ordinals.append(str(seen[label]))
    return {ref: '、'.join(label + (f'（{"、".join(ordinals)}）' if ordinals else '')
                          for label, ordinals in labels.items()) for ref, labels in by_ref.items()}


def _display_rule_refs(text, labels):
    def replace(group):
        refs = EVIDENCE_REF.findall(group[0])
        if all(ref in labels for ref in refs):
            return EVIDENCE_REF.sub(lambda match: labels[match[0]], group[0])
        present = [labels[ref] for ref in refs if ref in labels]
        return '、'.join([*present, '技能规则（此条依据未核实）'])

    return RULE_REFS.sub(replace, text)


def _display_prose(text, labels):
    from app.services.report_blueprint_service import reader_refs

    return reader_refs(_display_rule_refs(text, labels), labels)


def _manual_reason(item, reason):
    punctuation = '。；！？，.;!?, \t\r\n'
    key = reason.strip(punctuation)
    if not key or key in MANUAL_PLACEHOLDERS:
        reason = ''
    existing = {key, *(part.strip(punctuation) for part in re.split(r'[。；！？\n]', reason))}
    distinct = {}
    for part in item.get('review_reasons') or pending_reason(item).split('；'):
        note = _readable(part).rstrip('；;')
        key = note.strip(punctuation)
        if key and key not in MANUAL_PLACEHOLDERS and key not in existing:
            distinct.setdefault(key, note)
    if not distinct:
        return reason or '需要人工核对。'
    notes = ([reason.rstrip('；;')] if reason else []) + list(distinct.values())
    return ''.join(note if note.endswith(('。', '！', '？', '.', '!', '?')) else f'{note}。' for note in notes)


def _locations(item, number, skill_rules):
    positions = []
    for source in item.get('basis') or []:
        position = source.get('location') or {}
        name = _readable(source.get('document_name')) or _readable(position.get('sheet'))
        page = source.get('page_no')
        row = source.get('row_no') or source.get('row') or position.get('row')
        rule = _readable(source.get('rule_name'))
        if not name and not rule and source.get('role') == 'local_rule_original':
            rule = _rule_name(source, skill_rules)
        label = ' · '.join(_readable(value) for value in (
            name, f'第 {page} 页' if type(page) is int else '',
            f'第 {row} 行' if type(row) is int else '', rule,
        ) if value)
        if label:
            positions.append(label)
    pointer = f'理由与原文见第 {number} 份单份结果。'
    return f'依据：{"、".join(dict.fromkeys(positions))}。{pointer}' if positions else pointer


def _review_link(entry):
    return f"{entry['label']} {entry['href']}"


def _detail(item, number, name, aspect, status, *, display_packet_refs=False, skill_rules=False, labels=None, notes=(), report_member=None):
    from app.services.reference_lookup import UNAVAILABLE, reader_item
    from app.services.report_blueprint_service import presentation_text, recommendation_text, source_labels

    item = reader_item(item)
    label = status_labels(labels)[status]
    notices = ' '.join(dict.fromkeys(note['notice'] for note in notes))
    entries = [note.get('review_entry') for note in notes]
    entries.extend((basis.get('reference_lookup') or {}).get('review_entry') for basis in item.get('basis') or [])
    links = '\n'.join(dict.fromkeys(_review_link(entry) for entry in entries if entry))
    if status == 'not_checked':
        codes = item_failure_codes(item)
        pending = pending_reason(dict(conclusion_code='not_checked', gap_reasons=codes)) if not notices or set(codes) - {UNAVAILABLE} else ''
        reason = ' '.join(filter(None, [notices, pending]))
        return (report_member or f'第 {number} 份', name, aspect, label, reason, '', links)
    reason = _readable(item.get('reason'))
    if status == 'manual_required':
        reason = _manual_reason(item, reason)
    if report_member:
        reason = presentation_text(reason, item, verdict=label)
        recommendation = recommendation_text(item, labels)
        locations = '\n'.join([*source_labels(item, include_quote=False),
                               f'理由与原文见第 {number} 份单份结果。', *filter(None, (links,))])
        return (report_member, name, aspect, label, ' '.join(filter(None, [reason, notices])), recommendation, locations)
    evidence_labels = _evidence_labels(item, skill_rules)
    render_prose = _display_prose if display_packet_refs else _display_rule_refs
    reason = render_prose(reason, evidence_labels)
    recommendation = recommendation_text(item, labels, render=lambda value: render_prose(_readable(value), evidence_labels))
    locations = '\n'.join(filter(None, [_locations(item, number, skill_rules), links]))
    return (f'第 {number} 份', name, aspect, label,
            ' '.join(filter(None, [reason, notices])), recommendation, locations)


def _object_result(report, child, composition_gap, group_gap):
    trace = completion.saved_trace(child)
    version = loads_json(child.get('skill_version_snapshot_json'), {})
    from app.services.runtime_limit_visibility import safe_build_visibility

    state = completion.derive(report, status=child['status'], trace=trace, version=version,
                              reason=GROUP_GAP if group_gap else None)
    limits = safe_build_visibility(report=report, status=child['status'], trace=trace, completion=state,
                                   version=version, frozen=(version or {}).get('_runtime_limits'))
    state = limits.get('result_completion') or state
    limits_text = list(state.get('stop_reasons') or [])
    if not state['coverage_known']:
        limits_text.append('检查覆盖范围待核对。')
    # Individual pending/manual lines already appear in the matching sheet.
    item_labels = {f"{i.get('object_name') or ''} · {i.get('check_label') or '检查项'}" for i in report['items']}
    limits_text.extend(p['reason'] for p in (*state['pending'], *state['manual']) if p['label'] not in item_labels)
    if group_gap:
        limits_text.append(GROUP_GAP)
    if composition_gap:
        limits_text.append('原表字段或组合资料不完整，需要人工核对。')
    if any(i.get('evidence_warnings') for i in report['items'] if i.get('adoption_status') == 'adopted'):
        limits_text.append('部分出处仍需核对，详见单份结果。')
    if limits.get('hits') and limits.get('message'):
        limits_text.append(limits['message'])
    return state, limits_text


def _preallocated_table_child(item, saved):
    # The executor can save its reserved ID after an admission error, before
    # any general_runs row exists. It has no authoritative child/result link.
    return (item['profile'] == 'user_table_review/v1' and item['status'] == 'failed'
            and not item['child_run_id'] and not saved.get('result')
            and (saved.get('child_run') or {}).get('status') == 'running')


def read_summary(conn, parent, contract, profile, *, user_id, lock_children=False, item_indices=None, retain_members=False, blueprint_display=False):
    run_id = parent['run_id']
    inputs = loads_json(parent['inputs_json'], {}) or {}
    is_table = profile == 'user_table_review/v1'
    marker = inputs.get('_table_review' if is_table else '_batch_check') or {}
    frozen_records = (marker.get('inputs') or {}).get('encounters')
    expected = marker.get('item_count') if is_table else len(frozen_records) if isinstance(frozen_records, list) else None
    items = store.items(conn, run_id)
    if (type(expected) is not int or expected < (0 if retain_members else 1) or len(items) != expected
            or any(item['profile'] != profile or item['item_index'] != index for index, item in enumerate(items))):
        raise ResultViewError('batch_report_ledger_invalid', 409)
    if not is_table and any(any(item[k] != record.get(k) for k in ('encounter_id', 'version_id'))
                            for item, record in zip(items, frozen_records)):
        raise ResultViewError('batch_report_ledger_invalid', 409)

    saved = [loads_json(item['result_json'], {}) or {} for item in items]
    ids = [_child_id(item, result) for item, result in zip(items, saved)]
    requested = [run for run in ids if run]
    child_sql = """SELECT run_id,parent_run_id,skill_version_id,status,ended_at,
        output,output_object_json,inputs_json,trace_json,skill_version_snapshot_json,options_json,cancel_requested_at,
        options_json::json->'_table_object_binding'->>'item_key' AS bound_item_key,
        options_json::json->'_table_object_binding'->>'parent_run_id' AS bound_parent_run_id
        FROM general_runs WHERE run_id = ANY(%s) ORDER BY run_id"""
    if lock_children:
        child_sql += ' FOR SHARE'
    children = {r['run_id']: r for r in fetch_all(conn, child_sql, (requested,))} if requested else {}
    bound = {r['run_id']: r for r in fetch_all(conn, """SELECT run_id,encounter_id,version_id
        FROM encounter_run_bindings WHERE run_id = ANY(%s)""", (requested,))} if requested and not is_table else {}
    version = _frozen_child_versions(conn, run_id).get(profile)
    if len(set(requested)) != len(requested):
        raise ResultViewError('batch_report_ledger_invalid', 409)
    for item, saved_result, cid in zip(items, saved, ids):
        if not cid:
            continue
        child = children.get(cid)
        if child is None and _preallocated_table_child(item, saved_result):
            continue
        binding = bound.get(cid, {})
        if (child is None or not _child_matches(item, child, binding.get('version_id'), run_id, version)
                or not is_table and binding.get('encounter_id') != item['encounter_id']):
            raise ResultViewError('batch_report_ledger_invalid', 409)
    if any(child['status'] in completion.ACTIVE for child in children.values()):
        raise ResultViewError('batch_report_children_running', 409)
    if is_table:
        from app.services.table_review_service import read_access
    else:
        from app.services.batch_check_service import batch_read_access as read_access
    authorized, error = read_access(conn, run_id, user_id)
    if not authorized or error:
        raise ResultViewError('access_denied', 403)

    children = {cid: with_decoded_trace(child) for cid, child in children.items()}
    entries = zip(items, saved, ids, (children.get(cid) for cid in ids))
    if item_indices is not None:
        entries = (entry for entry in entries if entry[0]['item_index'] in item_indices)
    record_names = None
    if blueprint_display:
        from app.services.patient_record_report_presentation import record_identity

        record_names = {} if is_table else {
            item['item_index']: record_identity(conn, item['version_id'])['label'] for item in items
        }
    return _summarize(contract, entries, table_material=bool(marker.get('batch_execution_settings')) and is_table,
                      retain_members=retain_members, record_names=record_names)


def table_summary(conn, run_id, *, user_id, item_indices=None, blueprint_display=False):
    from app.services.batch_report_service import _parent
    from app.services.patient_record_run_context import load_user

    actor = load_user(conn, user_id)
    parent, schema, profile = _parent(conn, run_id, user_id=user_id, role=actor.role)
    contract = schema.get('result_contract') or {}
    if (profile != 'user_table_review/v1' or contract.get('schema_version') != 'check_items/v1'
            or contract.get('kind') != 'table_review_report'):
        raise ResultViewError('batch_report_ledger_invalid', 409)
    return read_summary(conn, parent, contract, profile, user_id=user_id, item_indices=item_indices,
                        blueprint_display=blueprint_display)


def _summarize(contract, entries, *, table_material=False, retain_members=False, record_names=None):
    from app.services.reference_lookup import gap_notes
    from app.services.report_blueprint_service import (
        batch_material_name, coverage_objects, material_name, presentation_text,
    )

    blueprint_display = record_names is not None

    aspects = {check['check_id']: [_readable(check['label']), 0, 0, 0, 0] for check in contract.get('checks') or []}
    details = {status: [] for status in DETAIL_CODES}
    counts = Counter()
    objects = []
    child_versions = []
    whole_missing = 0
    coverage_flags = []
    use_material_facts = table_material
    labels = (contract.get('display') or {}).get('labels')
    check_ids = set(aspects)
    members = [] if retain_members else None
    member_details = {} if retain_members else None
    for number, (item, saved, cid, child) in enumerate(entries, 1):
        obj = loads_json(item['frozen_input_json'], {}) or {}
        adopted = saved.get('result') or {}
        gaps = obj.get('gaps') or []
        new_material = 'unreadable_cells' in obj
        use_material_facts |= new_material
        material = completion.table_material_coverage(obj)
        scope_unknown = material['scope_unknown']
        if new_material:
            counts['physical_rows'] += len(obj['row_indices'])
            if scope_unknown:
                counts['scope_unconfirmed'] += 1
                counts['scope_unconfirmed_rows'] += len(obj['row_indices'])
            else:
                counts['expected_checks'] += len(check_ids)
        report, why = (None, GROUP_GAP) if scope_unknown else _verified_report(item, child, obj, adopted, check_ids)
        if child:
            trace = child['trace_json']
            receipt = (trace.get('agent_trace') or trace).get('result_submission') if report else None
            child_versions.append((cid, item['attempt'], child['status'], child['ended_at'], (receipt or {}).get('seal')))
        else:
            child_versions.append((cid, item['attempt']))
        composition = (adopted.get('composition_gaps') or []) if report is not None else []
        group_gap = 'group_key_missing' in composition or any(g.get('reason') == 'group_key_missing' for g in gaps)
        composition_gap = bool(gaps or composition)
        number = item.get('item_index', number - 1) + 1
        label = f'第 {number} 份'
        if blueprint_display and (table_material or new_material or number - 1 in record_names):
            label = batch_material_name(obj, record_names.get(number - 1, label))
        flags = []
        limits = []
        reference_limits = []
        if composition_gap:
            flags.append('manual')
        if report is None:
            whole_missing += not scope_unknown
            flags.append('unfinished')
            limits.append(why)
            if group_gap:
                limits.append(GROUP_GAP)
            if composition_gap:
                limits.append('原表字段或组合资料不完整，需要人工核对。')
        else:
            states = Counter()
            problem_aspects = set()
            layered = report.get('evidence_policy') == 'layered_evidence/v1'
            coverage = report['coverage_snapshot']
            # Same display gate as isLayeredReport. Keep adoption classification on its own contract.
            display_packet_refs = layered or isinstance(coverage.get('packet_v2'), dict)
            rule_marker = (coverage.get('local_rule_snapshot') or {}).get('skill_rule_basis')
            skill_rules = rule_marker in ('author_check_quote/v1', 'author_check_quote/v2')
            names = {key: index for index, key in enumerate(coverage['object_ids'], 1)}
            targets = coverage_objects(report) if blueprint_display else {}
            reference_notes = gap_notes((report.get('preparation_coverage') or {}).get('reference_lookups') or [])
            for position, found in enumerate(report['items']):
                key = found['check_id']
                aspect = aspects[key]
                status = _item_status(found, layered)
                states[status] += 1
                if new_material and not scope_unknown:
                    counts['addressed_checks'] += status != 'not_checked'
                    counts['automatic_checks'] += status in ('issue', 'no_concern')
                    counts['out_of_scope_checks'] += status == 'out_of_scope'
                notes = reference_notes.get((found['object_id'], key), ())
                for note in notes:
                    reference_limits.append(note['notice'])
                    if review_entry := note.get('review_entry'):
                        reference_limits.append(_review_link(review_entry))
                section = status if status in details else REFERENCE_REVIEW[0] if notes else None
                if section:
                    name = _readable(object_label(found['object_name'], names[found['object_id']]))
                    if blueprint_display:
                        name = obj.get('group_key') or material_name(found, targets.get(found['object_id']),
                                                                     table_rows=obj.get('row_indices', ()), fallback=label)
                    detail = _detail(found, number, name, aspect[0], status,
                        display_packet_refs=display_packet_refs, skill_rules=skill_rules,
                        labels=labels or (report.get('display') or {}).get('labels'),
                        notes=notes, report_member=label if blueprint_display else None)
                    details.setdefault(section, []).append(detail)
                    if member_details is not None:
                        member_details[number - 1, position] = detail
                if status == 'issue':
                    aspect[2] += 1
                    problem_aspects.add(key)
                elif status == 'manual_required':
                    aspect[3] += 1
                elif status == 'not_checked':
                    aspect[4] += 1
            for key in problem_aspects:
                aspects[key][1] += 1
            state, limits = _object_result(report, child, composition_gap, group_gap)
            if states['issue']:
                flags.append('issue')
            if (states['manual_required'] or state['manual_count']) and 'manual' not in flags:
                flags.append('manual')
            if states['not_checked'] or state['state'] != 'complete' or not state['coverage_known']:
                flags.append('unfinished')
            if not report['items'] and (not new_material or not flags and state['coverage_known']):
                flags.append('empty')
            elif report['items'] and states['out_of_scope'] == len(report['items']) and (not new_material or not flags):
                flags.append('out_of_scope')
            elif not flags and states['no_concern']:
                flags.append('clear')
            if reference_limits:
                counts['reference_review'] += 1
                limits.extend(reference_limits)
        if notes := completion.material_gap_notes(material['gaps'], scope_unknown=scope_unknown):
            limits.extend(notes)
            flags = list(dict.fromkeys([*flags, 'manual', 'unfinished']))
        coverage_flags.append(tuple(flags))
        counts.update(flags)
        words = _object_labels(labels)
        verdict = '、'.join(words[f] for f in flags)
        if reference_limits and 'clear' in flags:
            verdict = '已检查项中' + words['clear']
        detail_text = presentation_text if blueprint_display else _readable
        objects.append((label, verdict, '；'.join(dict.fromkeys(map(detail_text, limits)))))
        if members is not None:
            members.append((item, obj, child, report, scope_unknown))
    return Summary(objects, list(aspects.values()), details, counts, whole_missing, child_versions,
                   coverage_flags if use_material_facts else None, labels, members, member_details)


def _headline(summary):
    c = summary.counts
    labels = _object_labels(summary.labels)
    headline = f'共 {len(summary.objects)} 份资料。'
    results = [f'{labels[key]} {c[key]} 份' for key in ('issue', 'manual', 'unfinished', 'clear') if c[key]]
    other = [f'{labels[key]} {c[key]} 份' for key in ('empty', 'out_of_scope') if c[key]]
    breakdown = '，'.join(results)
    if other:
        breakdown += '（另计' + '、'.join(other) + '）' if results else '、'.join(other)
    if breakdown:
        headline += breakdown + '。'
    headline += '同一份资料可能涉及多项情况。'
    if c['reference_review']:
        headline += f'有 {c["reference_review"]} 份资料存在参考资料缺口，见逐份检查限制与对应明细。'
    if summary.object_flags is not None:
        headline += f'原表 {c["physical_rows"]} 行'
        unresolved = [f'{c[key]} {unit}' for key, unit in
                      (('scope_unconfirmed', '组'), ('scope_unconfirmed_rows', '行')) if c[key]]
        if unresolved:
            headline += '，其中 ' + '、'.join(unresolved) + '归属待核，未纳入应查项数'
        headline += '。'
        progress = [f'{label} {c[key]} 项' for key, label in
                    (('expected_checks', '应查'), ('addressed_checks', '已有结果'),
                     ('automatic_checks', '自动判定'), ('out_of_scope_checks', '确认不涉及')) if c[key]]
        if progress:
            headline += '，'.join(progress) + '。'
    return headline


def _object_labels(labels):
    words = status_labels(labels)
    return dict(issue=words['issue'], manual=words['manual_required'], unfinished=words['not_checked'],
                clear=words['no_concern'], empty='无适用对象', out_of_scope=words['out_of_scope'])


def _detail_titles(summary):
    labels = status_labels(summary.labels)
    return [('issue', '发现的问题'), ('manual_required', labels['manual_required']),
            ('not_checked', labels['not_checked'] + '的检查项'), REFERENCE_REVIEW]


def _aspect_headers(summary):
    labels = status_labels(summary.labels)
    return ('方面', labels['issue'] + '份数', '问题项数', labels['manual_required'] + '项数',
            '已知' + labels['not_checked'] + '项数')


def workbook(summary):
    from openpyxl import Workbook
    from app.services.report_blueprint_batch import _sheet_title

    book = Workbook()
    book.active.title = '本次检查'
    append_row(book.active, (_headline(summary),))
    overview = book.create_sheet('逐份结论')
    append_row(overview, ('资料', '结论', '检查限制'))
    for row in summary.objects:
        append_row(overview, row)
    aspects = book.create_sheet('按方面汇总')
    append_row(aspects, _aspect_headers(summary))
    for row in summary.aspects:
        append_row(aspects, row)
    if summary.aspect_note():
        append_row(aspects, (summary.aspect_note(),))
    used = {name.casefold() for name in book.sheetnames}
    for status, title in _detail_titles(summary):
        if status not in summary.details:
            continue
        sheet = book.create_sheet(_sheet_title(title, used))
        append_row(sheet, HEADERS)
        for row in summary.details[status]:
            append_row(sheet, row)
    return finish_workbook(book)


def document(summary):
    from docx import Document

    doc = Document()
    doc.add_heading('批量检查汇总报告', 0)
    doc.add_paragraph(_headline(summary))
    doc.add_heading('按方面汇总', 1)
    headers = _aspect_headers(summary)
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = 'Table Grid'
    for cell, value in zip(table.rows[0].cells, headers):
        cell.text = value
    for row in summary.aspects:
        for cell, value in zip(table.add_row().cells, row):
            cell.text = str(value)
    if summary.aspect_note():
        doc.add_paragraph(summary.aspect_note())
    for status, title in _detail_titles(summary):
        rows = summary.details.get(status)
        if not rows:
            continue
        doc.add_heading(title, 1)
        for label, name, aspect, verdict, reason, suggestion, location in rows[:WORD_LIMIT]:
            doc.add_paragraph(' · '.join((label, name, aspect, verdict)))
            for text in (reason, f'建议：{suggestion}' if suggestion else '', location):
                if text:
                    doc.add_paragraph(text)
        if len(rows) > WORD_LIMIT:
            doc.add_paragraph(f'共 {len(rows)} 项，此处列出前 {WORD_LIMIT} 项，完整清单见汇总明细 Excel。')
    words = _object_labels(summary.labels)
    count_only = {words[key] for key in ('clear', 'empty', 'out_of_scope')}
    notable = [row for row in summary.objects if row[2] or row[1] not in count_only]
    if notable:
        doc.add_heading('逐份结论与检查限制', 1)
        for row in notable:
            doc.add_paragraph(' · '.join(filter(None, row)))
    stream = BytesIO()
    doc.save(stream)
    return stream.getvalue()
