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


def _edit_step(text, start_utf16, step_cuts):
    if step_cuts is not None:
        return 1 + sum(start_utf16 >= utf16_length(text[:cut]) for cut in step_cuts)
    return None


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


def quote_ranges(text, quotes):
    ranges = []
    for quote in filter(None, quotes):
        start = text.find(quote)
        if start >= 0 and text.find(quote, start + 1) < 0:
            ranges.append((start, start + len(quote)))
    return [span for span in sorted(set(ranges)) if not any(
        other != span and other[0] <= span[0] and span[1] <= other[1] for other in ranges)]


def edit_scope(label, ranges, *, step=None):
    return dict(label=label, ranges=ranges, step=step)


def check_instructions(version):
    from app.services.check_items_contract import declaration

    return {item['check_id']: (item['label'], item['instruction'])
            for item in (declaration(version) or {}).get('checks', [])}


def check_edit_scopes(text, checks, unit_id):
    check_id = unit_id.rsplit(':', 1)[-1] if unit_id is not None else None
    ranges_by_key = {key: quote_ranges(text, quotes) for key, _, quotes in checks}
    scopes = {}
    for key, label, _ in checks:
        if check_id is not None and check_id != key:
            continue
        ranges = [span for span in ranges_by_key[key] if not any(
            _overlap(span, other_span) for other, spans in ranges_by_key.items() if other != key
            for other_span in spans)]
        if ranges:
            scopes[key] = edit_scope(label, ranges)
    return scopes


def self_edit_anchors(text, key, scope):
    anchors = {}
    scope_text = [text[start:end] for start, end in scope['ranges']]
    for start, end in scope['ranges']:
        part = text[start:end]
        for quote, left, right in sentence_anchors(part).values():
            if sum(value.count(quote) for value in scope_text) == 1:
                offset = utf16_length(text[:start])
                anchors[digest([key, start, end, quote])] = (quote, left + offset, right + offset)
    return anchors


_LINE_BREAK = re.compile(r'\r\n|[\r\n]')
_SENTENCE_BREAK = re.compile(r'[。！？]+|\r\n|[\r\n]')
_EXAMPLE_HEADING = re.compile(
    r'(?:\A|(?<=[\r\n]))[ \t]*(?:#{1,6}[ \t]*)?(?:[【\[])?'
    r'(?:输出示例|参考示例|示例|例子|举例|样例)(?:[ \t]*[一二三四五六七八九十\d]+)?'
    r'(?:[】\]])?(?=[ \t]*(?:[：:]|[\r\n]|\Z))'
    r'|(?<=[。！？])[ \t]*(?:示例|例如|举例)[：:]')


def _legacy_anchor(text, target, scope, quote):
    if not isinstance(quote, str) or not quote.strip():
        return None
    matches = []
    for left, right in scope['ranges']:
        anchor = locate_quote(text[left:right], quote)
        if anchor.status == 'ambiguous' or (anchor.status == 'unique' and matches):
            raise AuthoringFormError('workspace_edit_anchor_changed', 409)
        if anchor.status == 'unique':
            offset = utf16_length(text[:left])
            matches.append((offset + anchor.start_utf16, offset + anchor.end_utf16))
    if matches:
        return digest([target, 'legacy', quote, matches[0]]), matches[0]
    return None


def plan_self_edit(text, scopes, choice, mark, version_id):
    operation = choice.get('operation') or 'replace'
    target, before = choice.get('target'), choice.get('before')
    anchor_id, placement = choice.get('anchor_id'), choice.get('placement')
    if not scopes:
        raise AuthoringFormError('workspace_self_edit_unsupported', 409)
    # A saved legacy binding carries its resolved target and a stable identifier for the exact span.
    legacy = not choice.get('operation') or choice.get('legacy_anchor') is True
    if legacy:
        matches = [(key, match) for key, scope in scopes.items()
                   if (target is None or target == key)
                   and (choice.get('step') is None or choice['step'] == scope['step'])
                   and (match := _legacy_anchor(text, key, scope, before))]
        if len(matches) != 1 or anchor_id not in (None, matches[0][1][0]):
            raise AuthoringFormError('workspace_edit_anchor_changed', 409)
        target, (anchor_id, (start, end)) = matches[0]
    if target not in scopes:
        raise AuthoringFormError('workspace_edit_target_mismatch', 409)
    scope = scopes[target]
    if choice.get('step') is not None and choice['step'] != scope['step']:
        raise AuthoringFormError('workspace_edit_target_mismatch', 409)
    new = (choice.get('self_text') or '').strip()
    if not new or '\x00' in new:
        raise AuthoringFormError('workspace_edit_required', 409)

    ranges = scope['ranges']
    # Workflow steps have their own physical lines even though revision offsets are concatenated.
    line_start, line_end = (ranges[0][0], ranges[-1][1]) if scope['step'] else (0, len(text))
    local_text = text[line_start:line_end]
    headings = [line_start + match.start() for match in _EXAMPLE_HEADING.finditer(local_text)]
    newline = next((match.group() for match in _LINE_BREAK.finditer(local_text)), '\n')
    if operation == 'insert':
        if mark['unit_id'] is not None or before is not None or anchor_id is not None or placement is not None:
            raise AuthoringFormError('workspace_edit_target_mismatch', 409)
        index = next((heading for heading in headings
                      if any(left <= heading < right for left, right in ranges)), ranges[-1][1])
        start = end = utf16_length(text[:index])
        prefix = newline if index > line_start and text[index - 1] not in '\r\n' else ''
        suffix = newline if index < line_end and text[index] not in '\r\n' else ''
        after = prefix + new + suffix
    else:
        if not legacy:
            anchors = self_edit_anchors(text, target, scope)
            if anchor_id not in anchors:
                raise AuthoringFormError('workspace_edit_anchor_changed', 409)
            quote, start, end = anchors[anchor_id]
            if before is not None and before != quote:
                raise AuthoringFormError('workspace_edit_anchor_changed', 409)
            before = quote
        index = len(utf16_slice(text, 0, start))
        end_index = index + len(before)
        if operation == 'append':
            if placement not in ('inline', 'line'):
                raise AuthoringFormError('workspace_edit_required', 409)
            prefix = before + (newline if placement == 'line' else '')
            suffix = newline if placement == 'line' and end_index < line_end and text[end_index] not in '\r\n' else ''
            after = prefix + new + suffix
        else:
            if placement is not None:
                raise AuthoringFormError('workspace_edit_required', 409)
            after = new

    # Only a replacement removes the original occurrence. The final amended text is also checked.
    if operation == 'replace':
        remaining = (text[:index], text[index + len(before):])
    else:
        remaining = (text,)
    if any(new in part for part in remaining):
        raise AuthoringFormError('workspace_edit_already_exists', 409)
    return dict(base_version_id=version_id, run_id=mark['run_id'], unit_id=mark['unit_id'],
                unit_digest=mark['unit_digest'], operation=operation, placement=placement, target=target,
                anchor_id=anchor_id, step=scope['step'], before=before, self_text=new, span=[start, end], after=after,
                **({'legacy_anchor': True} if legacy else {}))


def active_self_edits(changes):
    return [(change['mark_id'], change['self_edit']) for change in changes
            if change.get('choice') == 'self' and change.get('self_edit')]


def verify_self_edit_text(text, changes):
    for _, edit in active_self_edits(changes):
        quote = edit['self_text']
        start = text.find(quote)
        if start >= 0 and text.find(quote, start + 1) >= 0:
            raise AuthoringFormError('workspace_edit_already_exists', 409)


def self_edit_readback_plan(original, changes, edits, *, step_cuts=None, instruction_sources=None):
    bound = dict(active_self_edits(changes))
    if not bound:
        return []
    # Keep the same ordered edits as apply_edits, including adopted diagnostics.
    plan, shift = [], 0
    final = apply_edits(original, edits)
    ranges = _step_ranges(original, step_cuts) if step_cuts is not None else []
    step_shifts = [0] * len(ranges)
    for start, end, after, mark in edits:
        delta = utf16_length(after) - (end - start)
        if ranges:
            step = (_edit_step(original, start, step_cuts) if mark not in bound else bound[mark]['step'])
            if step is not None:
                step_shifts[step - 1] += delta
        if mark in bound:
            edit = bound[mark]
            quote = edit['self_text']
            index = after.rindex(quote)
            plan.append([mark, dict(edit, patch_start_utf16=start + shift, quote_offset=index)])
        shift += delta

    sources = instruction_sources(final, {edit['target'] for _, edit in plan}) if instruction_sources else None
    for _, edit in plan:
        fragment = edit['after']
        if sources is not None:
            part = sources.get(edit['target'], '')
            start = part.find(fragment)
            if start < 0:
                edit['instruction_fragment'] = ''
                continue
        elif ranges and edit['step'] is not None:
            step_index = edit['step'] - 1
            offset = utf16_length(original[:ranges[step_index][0]]) + sum(step_shifts[:step_index])
            limit = utf16_length(original[:ranges[step_index][1]]) + sum(step_shifts[:step_index + 1])
            part = utf16_slice(final, offset, limit)
            start = len(utf16_slice(final, offset, edit['patch_start_utf16']))
        else:
            part = final
            start = len(utf16_slice(final, 0, edit['patch_start_utf16']))
        index = start + edit['quote_offset']
        fragment_start = start
        if edit.get('legacy_anchor'):
            # Keep the surrounding sentence within the target's own source text.
            preceding = part[:start]
            following = part[start + len(fragment):]
            left = _SENTENCE_BREAK.split(preceding)[-1]
            boundary = _SENTENCE_BREAK.search(following)
            right = '' if fragment.endswith(tuple('。！？\r\n')) else following[:boundary.end() if boundary else None]
            fragment, fragment_start = left + fragment + right, start - len(left)
        leading = len(fragment) - len(fragment.lstrip())
        edit.update(instruction_fragment=fragment.strip(), instruction_quote_offset=index - fragment_start - leading,
                    in_example=any(match.start() < index for match in _EXAMPLE_HEADING.finditer(part)))
    return plan


def edit_readback(body, instructions, edits):
    def place(text, index, quote):
        left = utf16_length(text[:index])
        end = index + len(quote)
        return dict(start_utf16=left, end_utf16=left + utf16_length(quote), quote=quote,
                    context_before=text[max(0, index - 40):index], context_after=text[end:end + 40])

    def instruction_place(text, edit):
        fragment = edit.get('instruction_fragment')
        if not text or not fragment:
            return None
        headings = [match.start() for match in _EXAMPLE_HEADING.finditer(text)]
        hits = []
        for match in re.finditer('(?=' + re.escape(fragment) + ')', text):
            start, end = match.start(), match.start() + len(fragment)
            line_or_sentence_prefix = _SENTENCE_BREAK.split(text[:start])[-1]
            if line_or_sentence_prefix.strip() or (
                    end < len(text) and fragment[-1] not in '。！？' and text[end] not in '。！？\r\n'):
                continue
            quote_index = start + edit['instruction_quote_offset']
            if any(heading < quote_index for heading in headings) == edit['in_example']:
                hits.append(quote_index)
        return place(text, hits[0], edit['self_text']) if len(hits) == 1 else None

    places = []
    for mark_id, edit in edits:
        label, instruction = instructions.get(edit['target'], (None, ''))
        quote = edit['self_text']
        author_place = None
        if (start_utf16 := edit.get('patch_start_utf16')) is not None:
            try:
                start = len(utf16_slice(body, 0, start_utf16))
            except ValueError:
                start = len(body)
            if body.startswith(edit['after'], start):
                author_place = place(body, start + edit['quote_offset'], quote)
        target_place = instruction_place(instruction, edit)
        places.append(dict(mark_id=mark_id, text=quote, label=label, body=author_place,
                           instruction=target_place, landed=bool(author_place and target_place)))
    return places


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
            bound = change.get('self_edit') if choice == 'self' else None
            span = tuple(bound['span']) if bound else _edit_span(text, before, step, step_cuts)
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
    steps = {}
    for change in changes:
        choice = change.get('choice')
        if choice not in CHOICES:
            raise AuthoringFormError('workspace_choice_required', 409)
        if choice == 'skip':
            continue
        if choice == 'self':
            if bound := change.get('self_edit'):
                edits.append((*bound['span'], bound['after'], change['mark_id']))
                steps[change['mark_id']] = bound['step']
                continue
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
    edits.sort(key=lambda edit: (*edit[:2], steps.get(edit[3]) or 0))
    for left, right in zip(edits, edits[1:]):
        same_span = left[:2] == right[:2]
        distinct_steps = (left[0] == left[1] and steps.get(left[3]) is not None
                          and steps.get(right[3]) is not None and steps[left[3]] != steps[right[3]])
        if left[1] > right[0] or (same_span and not distinct_steps):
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
