"""Task-independent feedback, edit and exact-version preview contracts."""
from copy import deepcopy

from app.services.authoring_annotation_service import locate_quote, utf16_slice
from app.services.authoring_assist_store import CHOICES
from app.services.authoring_form_service import AuthoringFormError
from app.services.skill_reference_scope_service import digest


def result_units(run_id, parts):
    units = []
    for unit_id, text, source_ids, *reader_parts in parts:
        unit = dict(run_id=run_id, unit_id=unit_id, text=text, source_ids=list(source_ids))
        unit['unit_digest'] = digest([run_id, unit_id, text, unit['source_ids'], *reader_parts])
        if reader_parts:
            unit['reader_parts'] = reader_parts[0]
        units.append(unit)
    return units


def result_digest(run_id, units):
    return digest([run_id, [unit['unit_digest'] for unit in units]])


def changed_mark_ids(run_id, units, marks):
    available = {unit['unit_id']: unit['unit_digest'] for unit in units}
    available[None] = result_digest(run_id, units)
    return {mark['mark_id'] for mark in marks if mark['run_id'] != run_id
            or available.get(mark['unit_id']) != mark['unit_digest']}


def checked_marks(run_id, units, previous, additions):
    if changed_mark_ids(run_id, units, additions):
        raise AuthoringFormError('workspace_result_changed', 409)
    marks = {mark['mark_id']: mark for mark in previous}
    for mark in additions:
        prior = marks.setdefault(mark['mark_id'], mark)
        if prior != mark:
            raise AuthoringFormError('workspace_mark_conflict', 409)
    return list(marks.values())


def merge_changes(text, marks, suggestions):
    changes = []
    for mark in marks:
        matches = [s for s in suggestions if s['mark_id'] == mark['mark_id']]
        item = dict(matches[0]) if len(matches) == 1 else {}
        before = item.get('before') or ''
        if not before or locate_quote(text, before).status != 'unique':
            item.pop('before', None)
            item.pop('after', None)
        changes.append(dict(item, mark_id=mark['mark_id'], choice=None))
    return changes


def confirmed_edits(text, changes):
    edits = []
    for change in changes:
        choice = change.get('choice')
        if choice not in CHOICES:
            raise AuthoringFormError('workspace_choice_required', 409)
        if choice == 'skip':
            continue
        if choice == 'self':
            before, after = change.get('self_before'), change.get('self_text')
        else:
            before, after = change.get('before'), change.get('after')
        if not before or not isinstance(after, str):
            raise AuthoringFormError('workspace_edit_required', 409)
        anchor = locate_quote(text, before)
        if anchor.status != 'unique':
            raise AuthoringFormError('workspace_edit_anchor_changed', 409)
        edits.append((anchor.start_utf16, anchor.end_utf16, after, change['mark_id']))
    edits.sort()
    for left, right in zip(edits, edits[1:]):
        if left[1] > right[0]:
            raise AuthoringFormError('workspace_edits_overlap', 409, detail={
                'code': 'workspace_edits_overlap', 'mark_ids': [left[3], right[3]]})
    return edits


def apply_edits(text, edits):
    for start, end, after, _ in reversed(edits):
        raw = text.encode('utf-16-le')
        text = utf16_slice(text, 0, start) + after + raw[end * 2:].decode('utf-16-le')
    return text


def confirmed_text(text, changes):
    return apply_edits(text, confirmed_edits(text, changes))


def preview_call(*, skill_id, version_id, version, material, adapter, author_text):
    """The generated version and immutable request travel together to the runner."""
    from app.api.v1.skill_test import SavedVersionPreviewRequest
    from app.services.skill_run_service import validate_inputs

    if (str(version['skill_id']) != skill_id or str(version['skill_version_id']) != version_id
            or version.get('logic_notes') != author_text):
        raise AuthoringFormError('workspace_version_source_changed', 409)
    req = SavedVersionPreviewRequest.model_validate(adapter.build_preview_request(version, deepcopy(material)))
    if validate_inputs(version, req.inputs):
        raise AuthoringFormError('workspace_material_invalid', 422)
    return skill_id, version_id, req
