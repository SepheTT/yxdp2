"""Task-independent feedback, edit and exact-version preview contracts."""
from copy import deepcopy
from dataclasses import dataclass
import re
from uuid import UUID

from app.services.authoring_annotation_service import locate_quote, utf16_length, utf16_slice
from app.services.authoring_assist_store import CHOICES
from app.services.authoring_form_service import AuthoringFormError
from app.services.skill_reference_scope_service import digest


@dataclass(frozen=True)
class IdentificationQuestion:
    key: str
    question: str
    source_quotes: tuple[str, ...] = ()
    entry_hint: str | None = None


def legacy_material_revision(material):
    try:
        return str(UUID(material['material_revision']))
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise AuthoringFormError('workspace_material_invalid', 422) from exc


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


def sentence_anchors(text, cuts=()):
    """Keep exact source slices and bind each identifier to the original snapshot.

    ``cuts`` are extra positions an adapter needs as edit boundaries, so no
    anchor straddles a span the adapter keeps separately.
    """
    prefix = digest(text)[:32]
    anchors = {}
    start = start_utf16 = 0
    boundaries = [(m.start(), m.end(), m.group()) for m in re.finditer(r'[。！？]+|\r\n|[\r\n]', text)]
    boundaries += [(cut, cut, '') for cut in sorted(set(cuts)) if 0 < cut < len(text)
                   and not any(begin < cut <= end for begin, end, _ in boundaries)]
    boundaries.sort()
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


def _step_ranges(text, step_cuts):
    edges = (0, *step_cuts, len(text))
    return list(zip(edges, edges[1:]))


def revision_sentences(text, cuts=(), *, step_cuts=None):
    if step_cuts is None:
        return {key: (quote, None) for key, (quote, _, _) in sentence_anchors(text, cuts).items()}
    return {f'{step}:{key}': (quote, step)
            for step, (start, end) in enumerate(_step_ranges(text, step_cuts), 1)
            for key, (quote, _, _) in sentence_anchors(text[start:end]).items()}


def _edit_span(text, before, step=None, step_cuts=None):
    if before:
        start, end = 0, len(text)
        if step is not None:
            if step_cuts is None or not 1 <= step <= len(step_cuts) + 1:
                return None
            start, end = _step_ranges(text, step_cuts)[step - 1]
        anchor = locate_quote(text[start:end], before)
        if anchor.status == 'unique':
            offset = utf16_length(text[:start])
            return offset + anchor.start_utf16, offset + anchor.end_utf16
    return None


def _overlap(left, right):
    return left[0] < right[1] and right[0] < left[1]


DIAGNOSIS_ISSUES = {
    'response_unusable': '这次没能给出修改建议。',
    'mark_unmatched': '这条意见这次没能给出改法。',
    'mark_conflict': '这条意见得到了几种不同的改法，没法自动选定。',
    'suggestion_unusable': '这条意见的改法不完整。',
    'sentence_missing': '这条改法没指明要改工作说明里的哪一句。',
    'sentence_unknown': '这条改法要改的句子在当前工作说明里找不到。',
    'replacement_invalid': '这条改法没有给出改后的句子。',
    'replacement_too_long': '这条改法给出的句子太长，没法保存。',
    'replacement_unchanged': '这条改法和原句一样，没有改动。',
    'span_invalid': '这条改法涉及的句子跨过了几处设置，没法直接替换。',
    'edit_overlap': '这条改法和另一条改法改的是同一处。',
}


def _diagnostic_edit(text, sentences, suggestion, validate_edit_span, step_cuts):
    item = dict(suggestion)
    if item.get('disposition') == 'edit' or 'sentence_id' in item:
        key = item.pop('sentence_id', None)
        replacement = item.pop('replacement', None)
        target = sentences.get(key) if isinstance(key, str) else None
        if target is None:
            return item, None, 'sentence_missing' if key is None or key == '' else 'sentence_unknown'
        item.update(before=target[0], after=replacement)
        if target[1] is not None:
            item['before_step'] = target[1]
    if 'before' not in item and 'after' not in item:
        return item, None, item.get('diagnosis_issue')
    span = _edit_span(text, item.get('before'), item.get('before_step'), step_cuts)
    if not span or (validate_edit_span is not None and not validate_edit_span(text, *span)):
        return item, None, 'span_invalid'
    replacement = item.get('after')
    if not isinstance(replacement, str) or not replacement.strip():
        return item, None, 'replacement_invalid'
    if len(replacement) > 8000:
        return item, None, 'replacement_too_long'
    if replacement == item['before']:
        return item, None, 'replacement_unchanged'
    return item, span, None


def merge_changes(text, marks, suggestions, *, old=(), validate_edit_span=None, cuts=(), step_cuts=None):
    sentences = revision_sentences(text, cuts, step_cuts=step_cuts)
    occupied = []
    for change in old:
        choice = change.get('choice')
        if choice != 'skip':
            if choice == 'self':
                before, step = change.get('self_before'), change.get('self_step')
            else:
                before, step = change.get('before'), change.get('before_step')
            span = _edit_span(text, before, step, step_cuts)
            if span:
                occupied.append(span)
    changes = []
    spans = {}
    for mark in marks:
        mark_id = mark['mark_id']
        matches = [_diagnostic_edit(text, sentences, suggestion, validate_edit_span, step_cuts)
                   for suggestion in suggestions if suggestion['mark_id'] == mark_id]
        edits = {(span, item['after']): item for item, span, issue in matches if span and not issue}
        if len(edits) == 1:
            ((span, _), item), = edits.items()
            spans[mark_id] = span
        elif len(matches) == 1:
            item, _, issue = matches[0]
            if issue:
                item['diagnosis_issue'] = issue
        else:
            item = dict(diagnosis_issue='mark_conflict' if matches else 'mark_unmatched')
        changes.append(dict(item, mark_id=mark_id, choice=None))
    for item in changes:
        mark_id = item['mark_id']
        span = spans.get(mark_id)
        if span and (any(_overlap(span, prior) for prior in occupied)
                or any(other != mark_id and _overlap(span, candidate) for other, candidate in spans.items())):
            item['diagnosis_issue'] = 'edit_overlap'
        if issue := item.get('diagnosis_issue'):
            item.pop('before', None)
            item.pop('before_step', None)
            item.pop('after', None)
            item['evidence'] = ' '.join(filter(None, (item.get('evidence'),
                DIAGNOSIS_ISSUES[issue], '可以在下面“填写自己的改法”里选一句来改，或选不采用。')))
    return changes


def confirmed_edits(text, changes, *, step_cuts=None):
    edits = []
    for change in changes:
        choice = change.get('choice')
        if choice not in CHOICES:
            raise AuthoringFormError('workspace_choice_required', 409)
        if choice == 'skip':
            continue
        if choice == 'self':
            before, after = change.get('self_before'), change.get('self_text')
            step = change.get('self_step')
        else:
            before, after = change.get('before'), change.get('after')
            step = change.get('before_step')
        if not before or not isinstance(after, str):
            raise AuthoringFormError('workspace_edit_required', 409)
        span = _edit_span(text, before, step, step_cuts)
        if span is None:
            raise AuthoringFormError('workspace_edit_anchor_changed', 409)
        edits.append((*span, after, change['mark_id']))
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
