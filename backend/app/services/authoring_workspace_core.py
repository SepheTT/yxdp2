"""Task-independent feedback, edit and exact-version preview contracts."""
from copy import deepcopy
import re

from app.services.authoring_annotation_service import locate_quote, utf16_length, utf16_slice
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


def sentence_anchors(text):
    """Keep exact source slices and bind each identifier to the original snapshot."""
    prefix = digest(text)[:32]
    anchors = {}
    start = start_utf16 = 0
    boundaries = [(m.start(), m.end(), m.group()) for m in re.finditer(r'[。！？]+|\r\n|[\r\n]', text)]
    boundaries.append((len(text), len(text), ''))
    for index, (boundary, next_start, delimiter) in enumerate(boundaries, 1):
        start_index = start
        end = boundary if delimiter.startswith(('\r', '\n')) else next_start
        quote = text[start:end]
        end_utf16 = start_utf16 + utf16_length(quote)
        position = (start_utf16, end_utf16)
        start_utf16 = end_utf16 + utf16_length(text[end:next_start])
        start = next_start
        if not quote.strip() or text.find(quote) != start_index or text.find(quote, start_index + 1) != -1:
            continue
        anchor = locate_quote(text, quote)
        if anchor.status == 'unique' and position == (anchor.start_utf16, anchor.end_utf16):
            anchors[f'{prefix}:{index}'] = (quote, *position)
    return anchors


def _edit_span(text, before):
    if before:
        anchor = locate_quote(text, before)
        if anchor.status == 'unique':
            return anchor.start_utf16, anchor.end_utf16
    return None


def _overlap(left, right):
    return left[0] < right[1] and right[0] < left[1]


def merge_changes(text, marks, suggestions, *, old=(), validate_edit_span=None):
    sentences = sentence_anchors(text)
    occupied = []
    for change in old:
        choice = change.get('choice')
        if choice != 'skip':
            span = _edit_span(text, change.get('self_before' if choice == 'self' else 'before'))
            if span:
                occupied.append(span)
    changes = []
    spans = {}
    for mark in marks:
        mark_id = mark['mark_id']
        matches = [s for s in suggestions if s['mark_id'] == mark_id]
        item = dict(matches[0]) if len(matches) == 1 else {}
        if 'sentence_id' in item:
            target = sentences.get(item.pop('sentence_id'))
            replacement = item.pop('replacement', None)
            if target:
                item.update(before=target[0], after=replacement)
        span = _edit_span(text, item.get('before'))
        if span and isinstance(item.get('after'), str) and (
                validate_edit_span is None or validate_edit_span(text, *span)):
            spans[mark_id] = span
        changes.append(dict(item, mark_id=mark_id, choice=None))
    for item in changes:
        mark_id = item['mark_id']
        span = spans.get(mark_id)
        if (not span or any(_overlap(span, prior) for prior in occupied)
                or any(other != mark_id and _overlap(span, candidate) for other, candidate in spans.items())):
            item.pop('before', None)
            item.pop('after', None)
            if item.get('disposition') == 'edit':
                item['evidence'] = ' '.join(filter(None, (item.get('evidence'),
                    '这条建议无法定位到一处可修改的原话，请自己改或跳过。')))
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

    matches = getattr(adapter, 'matches_preview_source', None)
    if (str(version['skill_id']) != skill_id or str(version['skill_version_id']) != version_id
            or not (matches(version, author_text) if matches else version.get('logic_notes') == author_text)):
        raise AuthoringFormError('workspace_version_source_changed', 409)
    req = SavedVersionPreviewRequest.model_validate(adapter.build_preview_request(version, deepcopy(material)))
    if validate_inputs(version, req.inputs):
        raise AuthoringFormError('workspace_material_invalid', 422)
    return skill_id, version_id, req
