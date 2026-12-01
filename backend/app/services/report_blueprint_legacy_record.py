"""Read-only projection of the saved record report that predates check_items."""
from enum import Enum

from fastapi import HTTPException

from app.core.database import loads_json
from app.services.check_result_completion import is_published_record_issue, saved_trace
from app.services.patient_record_report_presentation import FIELDS, gap_detail
from app.services.result_display import STATUS_LABELS, item_status, reader_text

CHECK = 'saved_check'
LABEL = '已保存检查结果'


class SourcePresence(Enum):
    PRESENT = 'present'
    MISSING = 'missing'
    UNKNOWN = 'unknown'


def _whole_searches(child, item):
    trace = saved_trace(child)
    return [step for step in (trace.get('agent_trace') or trace).get('steps', [])
            if step.get('step') == 'search_mention_delivery'
            and step.get('tool') == 'patient_record_search' and step.get('payload_hash')
            and step.get('general_run_id') == child['run_id']
            and child.get('parse_run_id') and step.get('parse_run_id') == child['parse_run_id']
            and all(step.get(key) == item[key] for key in ('encounter_id', 'version_id'))
            and step.get('search_scope') == {
                'kind': 'whole_record', 'document_types': [], 'record_document_ids': []}]


def _catalogue_presence(catalogue, source_role):
    expected = catalogue.get('expected_page_count')
    pages = catalogue.get('pages') or []
    if (type(expected) is not int or expected <= 0 or len(pages) != expected
            or any(page.get('page_no') != i or page.get('read') is not True
                   or any(page.get(risk) is not False for risk in ('failed', 'scan_risk', 'handwriting_risk',
                                                                  'catalogue_type_mismatch', 'unrecognised_document'))
                   for i, page in enumerate(pages, 1))):
        return SourcePresence.UNKNOWN
    source = (catalogue.get('sources') or {}).get(source_role) or {}
    if source.get('status') == 'partial' and source.get('expected_pages'):
        return SourcePresence.PRESENT
    if (source.get('status') == 'not_found_in_catalogue'
            and source.get('completeness') == 'absence_not_verified_by_catalogue_alone'
            and source.get('returned_items') == 0):
        return SourcePresence.MISSING
    return SourcePresence.UNKNOWN


def _source_presence(conn, item, child, source_delivered):
    from app.services.patient_record_medication_tool import load_list
    from app.services.patient_record_run_context import start_run_context

    # The saved report has delivery counts. The existing catalogue service owns
    # page and source coverage and reads the run's fixed generation.
    parse_run_id = child.get('parse_run_id')
    if not parse_run_id or not source_delivered:
        return SourcePresence.UNKNOWN
    try:
        context, _, _ = start_run_context(conn, child['run_id'])
        if (context.get('source_kind') == 'mda_medcase' or context.get('parse_run_id') != parse_run_id
                or any(context.get(key) != item[key] for key in ('version_id', 'encounter_id'))):
            return SourcePresence.UNKNOWN
        catalogue = load_list(context)['coverage']
        return _catalogue_presence(catalogue, 'order')
    except (HTTPException, KeyError, OSError, ValueError):
        return SourcePresence.UNKNOWN  # Historical bindings can be unavailable or superseded.


def project(conn, item, child, *, coverage_notes=None):
    from app.services.batch_check_service import project_item

    report = loads_json(child.get('output_object_json'), None)
    if (not isinstance(report, dict) or report.get('schema_version') or report.get('decision')
            or report.get('record_writing') or not isinstance(report.get('issues'), list)):
        return None
    # The batch row already checked the bound child. Reuse the record report's
    # identity, submission receipt, evidence adjudication and display fields.
    try:
        record = project_item({**item, 'child_run_id': child['run_id']}, child, report)
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    if not record['report_url']:
        return None

    entries = []

    def add(status, name='', reason='', recommendation='', basis=''):
        index = len(entries)
        entries.append(dict(id=index, row=index, check=CHECK, status=status, name=reader_text(name),
            conclusion=STATUS_LABELS[status], reason=reader_text(reason), recommendation=reader_text(recommendation),
            basis=basis))

    for issue in record['issues']:
        if issue['record_evidence_status'] == 'blocked':
            continue
        published = is_published_record_issue(issue)
        reasons = [issue.get(key) for key in FIELDS[1:3]]
        if not published:
            reasons.extend(issue.get('evidence_floor_reasons') or ['问题的部分出处尚未核实'])
        links = [ref.get('original_source_url') or ref.get('original_page_url')
                 for ref in issue['original_sources'] if ref.get('source_kind') == 'record'
                 and ref.get('record_evidence_status') == 'verified' and ref.get('version_id') == item['version_id']]
        add('issue' if published else 'manual_required', issue.get('problem'),
            '；'.join(filter(None, reasons)), issue.get('recommendation'), '\n'.join(dict.fromkeys(filter(None, links))))

    for entry in report.get('ledger') or []:
        status = item_status(entry)
        if status in STATUS_LABELS and status != 'issue':
            add(status, entry.get('name'), entry.get('reason'))
    for entry in report.get('ledger_missing_entries') or []:
        add('not_checked', entry.get('name'), '未提交检查结论。')
    for gap in report.get('gaps') or []:
        if gap.get('code') in ('record_evidence_missing', 'basis_not_found', 'recognition_uncertain'):
            add('manual_required', reason=gap_detail(gap) or '部分依据需人工核对。')

    coverage = report.get('material_coverage') or {}
    searches = _whole_searches(child, item)
    expected = coverage.get('expected_count')
    unknown = (coverage.get('question_scoped') is not False or coverage.get('expected_complete') is not True
               or type(expected) is not int or expected <= 0)
    pending = coverage.get('pending_count')
    incomplete = (report.get('analysis_completion') in ('partial', 'not_completed')
                  or coverage.get('interrupted') is True or (not unknown and pending != 0))
    originals = coverage.get('original_read_count')
    originals_delivered = (not unknown and not incomplete and pending == 0
                           and coverage.get('delivered_count') == expected
                           and type(originals) is int and originals > 0)
    source_delivered = any(block.get('block_id') == 'record.medications' and block.get('withheld') is False
                           for block in coverage.get('blocks', []))
    reasons = []
    presence = _source_presence(conn, item, child, source_delivered)
    if presence is SourcePresence.MISSING:
        notice = coverage_notes.missing_source if coverage_notes else '缺少所需资料。已核范围内未找到，需人工核对。'
        reasons.append(notice)
        add('manual_required', reason=notice)
    elif presence is SourcePresence.UNKNOWN and (source_delivered or searches or coverage_notes):
        notice = '无法核对资料目录，需人工核对。'
        reasons.append(notice)
        add('manual_required', reason=notice)
    elif presence is SourcePresence.PRESENT and originals_delivered and searches:
        reasons.append('全文检索范围已核对。')
        zero_words = {word for step in searches if step.get('zero_hits') is True for word in step.get('keywords', [])}
        hit_words = {word for step in searches if step.get('zero_hits') is False for word in step.get('keywords', [])}
        notes = {note['text'] for note in report.get('summary_notes') or [] if not note.get('unverified_fact_ids')}
        verified_notes = {word: f'在整份病历范围内，未检索到“{word}”的记录。' for word in zero_words - hit_words}
        verified = {word for word, note in verified_notes.items() if note in notes}
        if coverage_notes and set(coverage_notes.search_terms) <= verified:
            reasons.append(coverage_notes.not_found)
        else:
            reasons.extend(verified_notes[word] for word in sorted(verified))
    if unknown:
        reasons.append('应查范围待核对。')
    elif pending != 0:
        reasons.append('部分所需原文未交付。')
    return entries, unknown, reasons, incomplete
