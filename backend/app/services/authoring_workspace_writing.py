"""Translate the short record-writing entry to the existing writing track."""
import re
from difflib import SequenceMatcher

from pydantic import TypeAdapter, ValidationError

from app.schemas.author_shape import AuthorShape
from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
from app.schemas.authoring_workspace import WorkspaceSection
from app.services.authoring_annotation_service import locate_quote, utf16_slice
from app.services.authoring_form_service import AuthoringFormError
from app.services.authoring_workspace_core import apply_edits, result_units
from app.services.material_blocks.templates import assert_template_selection

KEY = 'record-writing'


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
        if not section['source_quotes']:
            raise AuthoringFormError('workspace_sections_required', 409)
        ranges = []
        for quote in section['source_quotes']:
            anchor = locate_quote(original, quote, platform=True)
            if anchor.status != 'unique':
                raise AuthoringFormError('workspace_section_quote_changed', 409, detail={
                    'code': 'workspace_section_quote_changed', 'section': section['title']})
            ranges.append((anchor.start_utf16, anchor.end_utf16))
        requirements[key] = '\n'.join(utf16_slice(original, start, end) for start, end in sorted(set(ranges)))
        shape_sections.append(dict(key=key, title=section['title'], cited=True))
    try:
        shape = AuthorShape(kind='sections', sections=shape_sections)
    except ValidationError as exc:
        raise AuthoringFormError('workspace_sections_required', 409) from exc
    data = form.model_dump()
    data.update(authoring_entry=AuthoringEntry(original_text=original, route='encounter').model_dump(),
        author_shape=shape.model_dump(), creation_intent=dict(kind='writing'),
        purpose=original, writing_section_requirements=requirements, author_shape_confirmation=None)
    return AuthoringFormInput.model_validate(data), {'sections': sections}


def resolve_material(conn, material, *, user_id):
    from app.services.patient_record_run_context import authorized_version, load_user
    if material.get('adapter_key') != KEY:
        raise AuthoringFormError('workspace_material_invalid')
    version, parse = authorized_version(conn, material['material_id'], material['material_revision'],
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
    from app.services.author_result_service import prose_source_ids
    refs = view.get('refs') or {}
    parts = []
    for section in (view.get('sections') or []) + (view.get('supplementary_sections') or []):
        # Reader parts already apply the saved-result presentation and evidence checks.
        text = ''.join(part['text'] for part in (section.get('reader_parts') or [])) or section.get('text') or ''
        for index, paragraph in enumerate(re.split(r'\n[ \t]*\n|\n(?=\s*(?:[-*+] |\d+[.)] ))', text)):
            if paragraph.strip():
                sources = prose_source_ids(paragraph, refs)
                parts.append((f"{section['key']}:{index}", paragraph, sorted(sources)))
    return result_units(run_id, parts)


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
                                 changed=change != 'equal')
                            for old_unit, new_unit in zip(left[a:b], right[c:d]))
            else:
                rows.append(dict(before=[unit['unit_id'] for unit in left[a:b]],
                                 after=[unit['unit_id'] for unit in right[c:d]], changed=True))
        groups.append(dict(key=key, rows=rows))
    return groups


def assess_run(preview):
    completion = preview.get('result_completion') or {}
    return preview['status'] == 'success' and completion.get('state') == 'complete'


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


def revise_form(form, shape, text, edits, file_ids):
    original = form.authoring_entry.original_text
    updated_sections = []
    for section in shape['sections']:
        quotes = []
        for quote in section['source_quotes']:
            anchor = locate_quote(original, quote)
            if anchor.status != 'unique':
                raise AuthoringFormError('workspace_section_quote_changed', 409)
            start, end = anchor.start_utf16, anchor.end_utf16
            contained = []
            for a, b, after, mark_id in edits:
                if a < end and b > start:
                    if a < start or b > end:
                        raise AuthoringFormError('workspace_section_quote_changed', 409)
                    contained.append((a - start, b - start, after, mark_id))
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
