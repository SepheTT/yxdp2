"""Translate the short record-writing entry to the existing writing track."""
import logging
import re
from difflib import SequenceMatcher

from pydantic import TypeAdapter, ValidationError

from app.schemas.author_shape import AuthorShape
from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
from app.schemas.authoring_workspace import WorkspaceSection
from app.services.authoring_annotation_service import locate_quote, utf16_slice
from app.services.authoring_form_service import AuthoringFormError
from app.services.authoring_workspace_core import apply_edits, legacy_material_revision, result_units
from app.services.material_blocks.templates import assert_template_selection

KEY = 'record-writing'
# Questions the author asks the user before each run (services/run_fields.py).
RUN_FIELDS = True
LEGACY_SOURCE_CAN_CHANGE_FORM = True
# The parts come from identification, so an edited description is understood again.
REIDENTIFY_AFTER_DESCRIPTION_EDIT = True
LEGACY_FORM_ERROR = dict(code='legacy_writing_read_only', message='旧写作草稿可查看。请复制原话去新建报告。')
PARAGRAPH_BREAK = re.compile(r'\n[ \t]*\n|\n(?=\s*(?:[-*+] |\d+[.)] ))')
SOURCE_MARK = re.compile(r'【出处[：:][^】\n]*】')
LABEL = re.compile(r'[^\r\n\x00]{1,30}')
logger = logging.getLogger(__name__)
# Self-edit target for description text outside every section (开头总述、末尾说明).
OVERVIEW_KEY = '_overview'
OVERVIEW_LABEL = '开头和其余说明'


def identify(form, suggestion):
    if (suggestion.get('batch_plan') or {}).get('object_kind') == 'encounter':
        return None
    intent = suggestion.get('task_intent') or {}
    if (suggestion['processing'] != 'encounter' or suggestion['multi_step']
            or intent.get('kind') != 'writing'):
        return None
    selected = form.model_copy(update=dict(processing='encounter', name=suggestion['name'] or form.name))
    sections = [{key: value for key, value in section.items()
        if key in ('title', 'source_quotes', 'priority_sources') and value is not None}
        for section in suggestion['writing_sections']]
    questions = run_questions(form.authoring_entry.original_text if form.authoring_entry else '',
                              suggestion.get('run_questions'), [section['title'] for section in sections])
    return editable_form(selected), dict(adapter_draft={'sections': sections,
                                                        **({'run_questions': questions} if questions else {})})


def run_questions(text, raw, titles):
    """Run-time questions the text itself asks for, each bound to one unique quote; never issued a key here.

    The author adopts (and may edit) a suggestion, and only then it is saved as a run field.
    """
    from app.schemas.authoring_form import RUN_FIELD_LIMIT
    result, dropped = [], 0
    for item in raw if isinstance(raw, list) else []:
        item = item if isinstance(item, dict) else {}
        label, quote = str(item.get('label') or '').strip(), item.get('source_quote')
        name_list = item.get('name_list') is True
        if (not LABEL.fullmatch(label) or not isinstance(quote, str) or not quote
                or locate_quote(text, quote).status != 'unique'
                or any(other['label'] == label for other in result)
                or name_list and any(other['name_list'] for other in result)
                or len(result) >= RUN_FIELD_LIMIT):
            dropped += 1
            continue
        section = str(item.get('list_section') or '').strip()
        # A list stays a list; when its section is not exactly one report part the author picks one.
        result.append(dict(label=label, source_quote=quote, name_list=name_list,
                           list_section=section if name_list and titles.count(section) == 1 else ''))
    if dropped:
        logger.info('run_question_suggestions_dropped count=%s kept=%s', dropped, len(result))
    return result


def creation_seed(form):
    entry = form.authoring_entry
    if not entry or not entry.suggestion:
        return {}
    details = entry.suggestion.model_dump()
    details['task_intent'] = details.get('task_intent') or {}
    details.setdefault('writing_sections', [])
    sections = [section for section in details['writing_sections']
        if all(locate_quote(entry.original_text, quote).status == 'unique' for quote in section['source_quotes'])]
    candidate = identify(form, dict(details, processing=form.processing, writing_sections=sections))
    return candidate[1] if candidate else {}


def retires_form(form, *, assist=None):
    return form.get('processing') == 'encounter' and (form.get('creation_intent') or {}).get('kind') == 'writing'


def editable_form(form):
    if (not isinstance(form, AuthoringFormInput) or form.authoring_questions is not None or
            form.processing != 'encounter' or form.operation or form.decision or form.body is not None):
        raise AuthoringFormError('workspace_entry_unsupported')
    if not form.authoring_entry or not form.authoring_entry.original_text.strip():
        raise AuthoringFormError('form_describe_text_empty')
    return AuthoringFormInput(
        processing='encounter', name=form.name,
        authoring_entry=AuthoringEntry(original_text=form.authoring_entry.original_text, route='encounter'),
        basis_file_ids=form.basis_file_ids, assets=form.assets,
    )


def check_entry(*, is_admin):
    assert_template_selection({'template': {
        'id': 'check_one_record', 'version': 1, 'variant': 'general_record_check',
    }}, privileged=is_admin)


def project_workspace(conn, row, ws, **actor):
    draft = ws.get('adapter_draft')
    if not draft or not draft.get('run_questions'):
        return draft
    # A suggestion the author already has (same question, or a second list) is not offered again.
    fields = ws.get('run_fields') or []
    labels = {field['label'] for field in fields}
    has_list = any(field.get('name_list') for field in fields)
    pending = [question for question in draft['run_questions']
               if question['label'] not in labels and not (question['name_list'] and has_list)]
    return dict(draft, run_questions=pending)


def settle_run_questions(ws, labels):
    """The author adopted or declined these suggestions; they are not offered again."""
    draft = ws.get('adapter_draft') or {}
    if draft.get('run_questions'):
        draft['run_questions'] = [question for question in draft['run_questions'] if question['label'] not in labels]


def prepare_version(conn, source, *, user_id, is_admin):
    from app.services import authoring_form_compile_service as compile_form
    from app.services.authoring_assist_service import confirm_form_shape

    form = AuthoringFormInput.model_validate(source['form_json'])
    source_id = str(source['form_draft_id'])
    revision = source['revision']
    if not form.author_shape_confirmation:
        confirmed = confirm_form_shape(conn, form_draft_id=source_id, expected_revision=revision,
            shape=form.author_shape, user_id=user_id, is_admin=is_admin, _workspace=True)
        revision = confirmed['revision']
    actor = dict(form_draft_id=source_id, expected_revision=revision, user_id=user_id, is_admin=is_admin, _workspace=True)
    prepared = compile_form.prepare_form(conn, **actor)
    if prepared.get('issues') or not prepared.get('prepared_hash'):
        raise AuthoringFormError('workspace_prepare_failed', detail=prepared.get('issues') or 'workspace_prepare_failed')
    return compile_form.generate_form(conn, prepared_hash=prepared['prepared_hash'],
        checks_review_hash=prepared['checks_review_hash'], **actor)


def verify_version_source(version, source, row, generation, form):
    return version.get('logic_notes') == form.authoring_entry.original_text


def project_preview(run_id, preview):
    return project_result(run_id, preview.get('result_view') or {})


def _section_requirement(original, section):
    if not section['source_quotes']:
        raise AuthoringFormError('workspace_sections_required', 409)
    ranges = []
    for quote in section['source_quotes']:
        anchor = locate_quote(original, quote, platform=True)
        if anchor.status != 'unique':
            raise AuthoringFormError('workspace_section_quote_changed', 409, detail={
                'code': 'workspace_section_quote_changed', 'section': section['title']})
        ranges.append((anchor.start_utf16, anchor.end_utf16))
    return '\n'.join(utf16_slice(original, start, end) for start, end in sorted(set(ranges)))


def prepare_form(form, shape):
    original = form.authoring_entry.original_text
    try:
        sections = TypeAdapter(list[WorkspaceSection]).validate_python((shape or {}).get('sections'))
    except ValidationError as exc:
        raise AuthoringFormError('workspace_sections_required', 409) from exc
    if not 1 <= len(sections) <= 20:
        raise AuthoringFormError('workspace_sections_required', 409)
    sections = [section.model_dump() for section in sections]
    requirements = {}
    shape_sections = []
    for index, section in enumerate(sections, 1):
        key = section['key'] = section.get('key') or f'section_{index}'
        requirements[key] = _section_requirement(original, section)
        shape_sections.append(dict(key=key, title=section['title'], cited=True))
    try:
        shape = AuthorShape(kind='sections', sections=shape_sections)
    except ValidationError as exc:
        raise AuthoringFormError('workspace_sections_required', 409) from exc
    data = form.model_dump()
    data.update(authoring_entry=AuthoringEntry(original_text=original, route='encounter').model_dump(),
        author_shape=shape.model_dump(), creation_intent=dict(kind='writing'),
        purpose=original, writing_section_requirements=requirements, author_shape_confirmation=None,
        writing_section_source_priorities={s['key']: s['priority_sources'] for s in sections if s['priority_sources']},
        writing_section_date_slices={s['key']: s['date_slices'] for s in sections if s['date_slices']} or None)
    prepared = AuthoringFormInput.model_validate(data)
    slices = prepared.writing_section_date_slices or {}
    for section in sections:
        # The page shows the declaration as checked and normalised, the same the confirmation binds.
        section['date_slices'] = slices.get(section['key'], [])
        for key in ('priority_sources', 'date_slices'):
            if not section[key]:
                section.pop(key)
    return prepared, {'sections': sections}


def revision_material(ws, previous):
    """A revision runs on the record the page shows as chosen; with none chosen, the base trial's record."""
    return ws['materials'].get('primary') or previous['material']


def resolve_material(conn, material, *, user_id):
    from app.services.patient_record_run_context import authorized_version, load_user
    if material.get('adapter_key') != KEY:
        raise AuthoringFormError('workspace_material_invalid')
    version, parse = authorized_version(conn, material['material_id'], legacy_material_revision(material),
                                        load_user(conn, user_id))
    parse_id = str(parse['parse_run_id'])
    if material.get('source_revision') not in (None, parse_id):
        raise AuthoringFormError('workspace_material_changed', 409)
    return dict(adapter_key=KEY, material_id=material['material_id'], material_revision=str(version['version_id']),
                source_revision=parse_id)


def build_preview_request(version, material):
    from app.services.patient_record_skill_input import schema_fields
    fields = [field for field in schema_fields(version) if field.get('type') == 'encounter']
    if len(fields) != 1:
        raise AuthoringFormError('workspace_material_invalid')
    return dict(inputs={fields[0]['key']: dict(encounter_id=material['material_id'],
                                               version_id=material['material_revision'])})


def project_result(run_id, view):
    refs = view.get('refs') or {}
    units = []
    for section in (view.get('sections') or []) + (view.get('supplementary_sections') or []):
        # Only the projection's final, host-appended group may become a link.
        pieces = []
        for part in section.get('reader_parts') or [{'text': section.get('text') or ''}]:
            text = part['text']
            issued = part.get('source_ids') or []
            suffix = f"【出处：{'、'.join(issued)}】" if issued else ''
            attached = suffix and text.endswith(suffix) and all(ref in refs for ref in issued)
            body = text[:-len(suffix)] if attached else text
            body = SOURCE_MARK.sub('（出处未核实）', body)
            pieces.append((body + (suffix if attached else ''), part.get('reason'), issued if attached else []))
        text = ''.join(body for body, _, _ in pieces)
        breaks = list(PARAGRAPH_BREAK.finditer(text))
        starts = [0, *(match.end() for match in breaks)]
        ends = [*(match.start() for match in breaks), len(text)]
        pos = 0
        remaining = iter(pieces)
        piece = next(remaining, None)
        for index, (start, end) in enumerate(zip(starts, ends)):
            paragraph = text[start:end]
            reader_parts = []
            while piece is not None and pos < end:
                body, reason, source_ids = piece
                stop = pos + len(body)
                if stop > start:
                    reader_parts.append(dict(text=body[max(0, start - pos):end - pos],
                        **({'reason': reason} if reason and stop <= end else {}),
                        **({'source_ids': source_ids} if source_ids and stop <= end else {})))
                if stop > end:
                    break
                pos = stop
                piece = next(remaining, None)
            if paragraph.strip():
                sources = list(dict.fromkeys(ref for part in reader_parts for ref in part.get('source_ids', [])))
                units.append((f"{section['key']}:{index}", paragraph, sources, reader_parts))
    return result_units(run_id, units)


def compare_results(before, after):
    def by_section(units):
        groups = {}
        for unit in units:
            groups.setdefault(unit['unit_id'].rsplit(':', 1)[0], []).append(unit)
        return groups

    old, new = by_section(before), by_section(after)
    groups = []
    for key in dict.fromkeys([*new, *old]):
        left, right = old.get(key, []), new.get(key, [])
        matcher = SequenceMatcher(None, [unit['text'] for unit in left],
                                  [unit['text'] for unit in right], autojunk=False)
        rows = []
        for change, a, b, c, d in matcher.get_opcodes():
            if b - a == d - c:
                rows.extend(dict(before=[old_unit['unit_id']], after=[new_unit['unit_id']],
                                 changed=change != 'equal' or old_unit.get('reader_parts') != new_unit.get('reader_parts'))
                            for old_unit, new_unit in zip(left[a:b], right[c:d]))
            else:
                rows.append(dict(before=[unit['unit_id'] for unit in left[a:b]],
                                 after=[unit['unit_id'] for unit in right[c:d]], changed=True))
        groups.append(dict(key=key, rows=rows))
    return groups


def assess_run(preview):
    completion = preview.get('result_completion') or {}
    return preview['status'] == 'success' and completion.get('state') == 'complete'


def assess_progress(conn, preview, revising):
    # An incomplete revision of the current version with an audited body becomes
    # the current one, so "run again" uses it; review still requires assess_run and trial_proof.
    return assess_run(preview) or (revising and assess_revision_base(conn, preview))


def assess_revision_base(conn, preview):
    if (not preview or preview['status'] != 'success' or preview.get('cancel_requested_at')
            or not preview.get('result_view')
            or (preview.get('result_completion') or {}).get('state') not in ('complete', 'incomplete')):
        return False
    from app.core.database import fetch_one, loads_json
    from app.services.check_result_completion import record_writing_parts, writing_has_audited_body
    from app.services.patient_record_access import saved_writing_excerpt_reader

    # The caller has already authorized the preview. The reader-facing projection
    # omits audit receipts and can contain section headings and failure placeholders.
    run = fetch_one(conn, '''SELECT output_object_json,skill_version_snapshot_json,user_id
        FROM general_runs WHERE run_id=%s AND skill_version_id=%s''',
        (preview['run_id'], preview['skill_version_id']))
    if not run:
        return False
    report = loads_json(run['output_object_json'], {})
    if not isinstance(report, dict) or not isinstance(report.get('record_writing'), dict):
        return False
    snapshot = loads_json(run['skill_version_snapshot_json'], {})
    return writing_has_audited_body(record_writing_parts(report, snapshot,
        run_id=preview['run_id'], version_id=preview['skill_version_id'],
        read_writing_excerpt=saved_writing_excerpt_reader(conn, str(run['user_id']), report)))


def _section_quote_span(original, quote):
    anchor = locate_quote(original, quote)
    if anchor.status != 'unique':
        raise AuthoringFormError('workspace_section_quote_changed', 409)
    return anchor.start_utf16, anchor.end_utf16


def _crosses_quote(start, end, quote_start, quote_end):
    return start < quote_end and end > quote_start and (start < quote_start or end > quote_end)


def self_edit_scopes(_version, shape, text, unit_id):
    from app.services.authoring_workspace_core import edit_scope, quote_ranges

    section_key = unit_id.rsplit(':', 1)[0] if unit_id is not None else None
    sections = shape['sections']
    ranges_by_key = {section['key']: quote_ranges(text, section['source_quotes']) for section in sections}
    scopes = {}
    for section in sections:
        key = section['key']
        if section_key is not None and section_key != key:
            continue
        ranges = [span for span in ranges_by_key[key] if not any(
            span[0] < right and left < span[1] for other, ranges in ranges_by_key.items() if other != key
            for left, right in ranges)]
        if ranges:
            scopes[key] = edit_scope(section['title'], ranges)
    # Text outside every section quote (an opening summary, closing notes) is still part of the purpose
    # the run reads; offer it as its own target whichever section was marked.
    outside = _outside_ranges(text, [quote for section in sections for quote in section['source_quotes']])
    if outside:
        scopes[OVERVIEW_KEY] = edit_scope(OVERVIEW_LABEL, outside)
    return scopes


def _outside_ranges(text, pieces, *, trim=True):
    """Non-blank stretches of text not covered by any piece found exactly once.

    Edit scopes trim the edges; readback keeps them so a line added after the last sentence before a
    section (``总述。\n补充。\n节要求。``) is still found whole.
    """
    covered = []
    for piece in dict.fromkeys(filter(None, pieces)):
        start = text.find(piece)
        if start >= 0 and text.find(piece, start + 1) < 0:
            covered.append((start, start + len(piece)))
    ranges, cursor = [], 0
    for start, end in [*sorted(covered), (len(text), len(text))]:
        left, right = cursor, start
        if trim:
            while left < right and text[left].isspace():
                left += 1
            while right > left and text[right - 1].isspace():
                right -= 1
        if text[left:right].strip():
            ranges.append((left, right))
        cursor = max(cursor, end)
    return ranges


def _outside_text(text, sections):
    quotes = [quote for section in sections for quote in section['source_quotes']]
    return '\n'.join(text[start:end] for start, end in _outside_ranges(text, quotes, trim=False))


def self_edit_instruction_sources(shape, text, targets):
    sources = {section['key']: _section_requirement(text, section)
               for section in shape['sections'] if section['key'] in targets}
    if OVERVIEW_KEY in targets:
        sources[OVERVIEW_KEY] = _outside_text(text, shape['sections'])
    return sources


def self_edit_instructions(_conn, version, _targets):
    from app.core.database import loads_json
    from app.services.material_blocks.skill_input import config

    requirements = config(version).get('writing_section_requirements') or {}
    raw = loads_json(version.get('output_schema_json'), {}) or {}
    sections = (raw.get('author_shape') or {}).get('sections', [])
    return {section['key']: (section['title'], requirements.get(section['key'], '')) for section in sections}


def self_edit_overview(version, shape):
    """Readback of 「开头和其余说明」: the saved description outside the revised shape's own section quotes.

    The saved version keeps only each section's joined quotes, so the shape must reproduce exactly those
    requirements on the saved description; otherwise nothing is offered and the edit reads as not landed.
    """
    from app.services.material_blocks.skill_input import config

    requirements = config(version).get('writing_section_requirements') or {}
    text = version.get('logic_notes') or ''
    sections = (shape or {}).get('sections') or []
    try:
        if not sections or set(requirements) != {section.get('key') for section in sections} or any(
                requirements[section['key']] != _section_requirement(text, section) for section in sections):
            return {}
    except (AuthoringFormError, KeyError, TypeError):
        return {}
    overview = _outside_text(text, sections)
    return {OVERVIEW_KEY: (OVERVIEW_LABEL, overview)} if overview else {}


def revise_form(form, shape, text, edits, file_ids, *, feedback=None):
    from app.services.authoring_workspace_core import active_self_edits

    original = form.authoring_entry.original_text
    targets = {mark: edit['target'] for mark, edit in active_self_edits((feedback or {}).get('changes', []))}
    updated_sections = []
    for section in shape['sections']:
        quotes = []
        inserted = set()
        for quote in section['source_quotes']:
            start, end = _section_quote_span(original, quote)
            contained = []
            for a, b, after, mark_id in edits:
                insertion = a == b and start <= a <= end and targets.get(mark_id) == section['key']
                if a < end and b > start or (insertion and mark_id not in inserted):
                    if _crosses_quote(a, b, start, end):
                        raise AuthoringFormError('workspace_section_quote_changed', 409)
                    contained.append((a - start, b - start, after, mark_id))
                    if insertion:
                        inserted.add(mark_id)
            revised_quote = apply_edits(quote, contained)
            if revised_quote.strip():
                quotes.append(revised_quote)
        updated_sections.append(dict(section, source_quotes=quotes))
    form = form.model_copy(update=dict(basis_file_ids=file_ids,
        authoring_entry=AuthoringEntry(original_text=text, route='encounter')))
    return prepare_form(form, {'sections': updated_sections})


def assess_review(conn, skill_id, version_id, run_id):
    from app.services.patient_record_publish_service import trial_proof
    from fastapi import HTTPException
    try:
        trial_proof(conn, skill_id, version_id, run_id, lock=False)
    except (HTTPException, ValueError):
        return False
    return True
