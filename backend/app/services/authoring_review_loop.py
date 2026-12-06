"""The author's feedback and the administrator's handoff, scoped to verified trials."""
from app.services import authoring_review_compare as comparison
from app.services import authoring_review_facts as facts
from app.services.authoring_examples_service import workspace_expectations
from app.services.authoring_form_service import AuthoringFormError
from app.services.skill_reference_scope_service import digest

RUNNING = ('pending', 'queued', 'running')
TABLE_LIMIT = '表格的试跑方式和正式运行还不完全一样，结果仅供参考'
REFERENCE_LIMIT = '补充的参考资料是否被逐章看到和引用，系统暂时还核对不了'


def complete(adapter, preview):
    completion = preview.get('result_completion') or {}
    return bool(adapter.assess_run(preview) and completion.get('state') != 'incomplete')


def _example_args(ws, attempt, user_id):
    return dict(root_id=ws['root_id'], skill_id=attempt['skill_id'], user_id=user_id,
                material=attempt['material'])


def _paragraph_anchor(item, section):
    body = comparison.writing_body(item)
    return dict(unit_id=item['unit_id'], body_hash=digest(body), unique=sum(
        comparison.writing_body(part) == body for part in section['paragraphs']) == 1)


def save_choice(conn, ws, adapter, attempt, preview, units, feedback, choice, stale, *, user_id):
    mark_id = choice['mark_id']
    mark = next((mark for mark in feedback['marks'] if mark['mark_id'] == mark_id), None)
    if not mark or mark_id in stale:
        raise AuthoringFormError('workspace_result_changed', 409)
    visible = getattr(adapter, 'feedback_scope', None)
    if visible and mark['unit_id'] not in visible(preview, units):
        raise AuthoringFormError('workspace_result_changed', 409)
    selected = choice.get('item_key')
    projected = facts.run_facts(conn, adapter, attempt, preview, units, user_id=user_id)
    candidates = dict(facts.selected_items(projected, mark['unit_id']))
    if not selected and mark['unit_id'] is not None and len(candidates) == 1:
        selected = next(iter(candidates))
    item = candidates.get(selected)
    if selected and not item:
        raise AuthoringFormError('workspace_result_changed', 409)
    expected = choice.get('expectation') or {}
    for name in ('contains', 'excludes', 'allowed_sources', 'match'):
        expected[name] = list(dict.fromkeys(text.strip() for text in expected.get(name, ()) if text.strip()))
        if any(len(text) > 2000 for text in expected[name]):
            raise AuthoringFormError('workspace_expectation_invalid', 422)
    routes = feedback.setdefault('review_choices', {})
    previous = routes.get(mark_id) or {}
    scope = item['scope'] if item else None
    key = comparison.expectation_key(scope, attempt['run_id'], mark_id)
    label = item['label'] if item else mark['text']
    if expected['match']:
        label = f"{label} · {expected['match'][0]}"
    entry = dict(expected, scope=scope, label=label, target=choice['route'] in ('requirements', 'execution'),
                 mark_id=mark_id, run_id=attempt['run_id'], route=choice['route'])
    if item and selected != scope and adapter.KEY == 'record-writing':
        paragraphs = projected[scope]['paragraphs']
        selectors = expected['match']
        if selectors:
            matches = [(part['unit_id'], claim) for part in paragraphs for claim in part['claims']
                       if all(text in claim['text'] for text in selectors)]
            if len(matches) != 1 or matches[0][0] != item['unit_id']:
                raise AuthoringFormError('workspace_expectation_invalid', 422)
        entry['paragraph'] = _paragraph_anchor(item, projected[scope])
    changes = {key: entry}
    if (old_key := previous.get('expectation_key')) and old_key != key:
        changes[old_key] = {'remove_mark_id': mark_id}
    if attempt.get('material'):
        workspace_expectations(conn, **_example_args(ws, attempt, user_id), run_id=attempt['run_id'], update=changes)
    routes[mark_id] = dict(route=choice['route'], item_key=selected, expectation_key=key, expectation=expected)
    note = choice.get('material_note') or {}
    if choice['route'] == 'materials' and (detail := (note.get('text') or '').strip()):
        routes[mark_id]['material_note'] = dict(action=note['action'], text=detail)
    if choice['route'] != 'requirements':
        feedback['changes'] = [change for change in feedback['changes'] if change['mark_id'] != mark_id]


def project(conn, ws, adapter, previews, views, feedback, *, user_id, review_ready, review_run_id=None):
    if not previews:
        return None
    history = sorted(ws['attempts'].values(), key=lambda attempt: attempt['sequence'])
    attempts = [attempt for attempt in history if attempt['run_id'] in previews]
    by_run = {attempt['run_id']: attempt for attempt in attempts}
    runs = {}
    def run(attempt):
        run_id = attempt['run_id']
        if run_id not in runs:
            units = views[run_id]['units']
            runs[run_id] = facts.run_facts(conn, adapter, attempt, previews[run_id], units, user_id=user_id)
        return runs[run_id]

    current_run = (ws.get('current') or {}).get('run_id')
    primary = by_run.get(current_run)
    if not primary:
        primary = next((attempt for attempt in reversed(attempts) if attempt['purpose'] not in ('secondary', 'repeat')
                        and previews[attempt['run_id']]['status'] == 'success'), None)
    if not primary:
        primary = next((attempt for attempt in reversed(attempts) if attempt['purpose'] not in ('secondary', 'repeat')), None)
    if not primary:
        return None
    current_trials = [attempt for attempt in attempts if attempt['version_id'] == primary['version_id']]
    version_numbers = {version: index for index, version in enumerate(dict.fromkeys(
        attempt['version_id'] for attempt in history if attempt.get('version_id')), 1)}
    run_id = primary['run_id']
    material = primary.get('material')
    base_run_id = (primary.get('base') or {}).get('run_id')
    base = by_run.get(base_run_id)
    same_material = bool(material and base and base.get('material') == material)
    visible = {(run_id, mark['mark_id']) for run_id, saved in feedback.items() for mark in saved.get('marks', [])
               if mark['mark_id'] not in saved.get('stale_mark_ids', []) and mark['mark_id'] in saved.get('review_choices', {})}
    expectations = {}

    def expectations_for(attempt):
        trial_id = attempt['run_id']
        if trial_id not in expectations:
            expectations[trial_id] = workspace_expectations(conn, **_example_args(ws, attempt, user_id), run_id=trial_id)
        return expectations[trial_id]

    saved_expectations = expectations_for(base) if same_material and visible else {}
    expected = {key: entry for key, entry in saved_expectations.items()
                if (entry['run_id'], entry.get('mark_id')) in visible}
    selected_run = review_run_id or (ws.get('review_target') or {}).get('run_id')
    repeats = [attempt for attempt in current_trials if attempt['purpose'] == 'repeat'
               and material and attempt.get('material') == material
               and (attempt.get('base') or {}).get('run_id') == run_id and attempt['sequence'] > primary['sequence']
               and previews[attempt['run_id']]['status'] not in RUNNING]
    after = [primary]
    if repeats:
        selected_repeat = next((attempt for attempt in repeats if attempt['run_id'] == selected_run), repeats[-1])
        after.append(selected_repeat)
    latest_trials = {}
    completed = {}
    for attempt in current_trials:
        run_id = attempt['run_id']
        preview = previews[run_id]
        if preview['status'] not in RUNNING:
            completed[run_id] = complete(adapter, preview)
            if (attempt.get('execution_scope') != 'partial'
                    and (attempt.get('material') == material or attempt['sequence'] > primary['sequence'])):
                latest_trials[digest(attempt.get('material'))] = attempt
    incomplete = []
    for attempt in latest_trials.values():
        run_id = attempt['run_id']
        preview = previews[run_id]
        if not completed[run_id]:
            completion = preview.get('result_completion') or {}
            parts = [part.get('title') or part.get('label') for part in completion.get('parts') or ()
                     if part.get('state') not in ('complete', 'completed')]
            if adapter.KEY == 'record-writing':
                parts.extend(item['label'] for item in run(attempt).values() if not item['delivered'])
            incomplete.append(dict(run_id=run_id, parts=list(dict.fromkeys(part for part in parts if part))))
    result = dict(rows=[], run_count=0,
                  complete=not incomplete and all(completed.get(attempt['run_id']) for attempt in after))
    other_trials = []
    if base and primary['purpose'] in ('revision', 'material'):
        other_trials = [attempt for attempt in repeats if attempt not in after and completed.get(attempt['run_id'])]
        other_runs = [comparison.with_expectations(run(attempt), expected, run_id=attempt['run_id'])
                      for attempt in other_trials]
        result = comparison.compare(comparison.with_expectations(run(base), expected, run_id=base['run_id']) if same_material else {},
            [comparison.with_expectations(run(attempt), expected, run_id=attempt['run_id']) for attempt in after],
            expected, complete=result['complete'], material_changed=not same_material, other_runs=other_runs)
    additional_changes = result.pop('additional_changes', {})
    state = {}
    marked = {}
    has_feedback = False
    for attempt in [base, *current_trials]:
        if not attempt:
            continue
        saved = feedback.get(attempt['run_id']) or {}
        stale = saved.get('stale_mark_ids') or []
        for mark in saved.get('marks', []):
            if mark['mark_id'] in stale:
                continue
            has_feedback = True
            choice = (saved.get('review_choices') or {}).get(mark['mark_id'])
            if not choice:
                continue
            key = choice['expectation_key']
            route = choice['route']
            status, reason = {
                'requirements': ('awaiting_write', '已保存修改方向，写入要求后再试。'),
                'execution': ('manual', '作者确认要求已写清，这次没有做到。'),
                'materials': ('awaiting_material', '请核对或补充资料，再试一次。'),
                'saved': ('saved', '已保存，等你再看。'),
            }[route]
            if route == 'materials' and (note := choice.get('material_note')):
                prompts = {'change': '要换的资料', 'missing': '缺少的原件', 'scope': '还要看的部分'}
                if prompt := prompts.get(note.get('action')):
                    reason = f"{prompt}：{note['text']}。补齐后再试。"
            if route == 'requirements' and any(change['mark_id'] == mark['mark_id'] and change.get('choice') == 'self'
                                               for change in saved.get('changes', [])):
                status, reason = 'awaiting_trial', '已保存你写的要求，请核对写入后再试。'
            item = dict(facts.selected_items(run(attempt), mark['unit_id'])).get(choice.get('item_key'))
            if material and attempt.get('material') == material:
                marked[key] = (attempt, item, choice)
            state[key] = dict(key=key, label=(item or {}).get('label') or mark['text'],
                              status=status, reason=reason, **_origin(attempt, version_numbers))
    for item in result['rows']:
        if item.get('manual'):
            existing = state.get(item['key']) or {}
            origin = {key: existing[key] for key in ('source_version', 'run_id', 'material_id', 'trial_number',
                      'trial_purpose') if key in existing}
            if not origin:
                affected = next((attempt for attempt, projected in zip(after, item['runs'])
                                 if projected is not None and not projected['delivered']), primary)
                origin = _origin(affected, version_numbers)
            state[item['key']] = dict(key=item['key'], label=item['label'], status='manual',
                                     reason=item['reason'], **origin)
        elif item['verdict'] == 'fixed':
            state[item['key']] = dict(key=item['key'], label=item['label'], status='fixed', reason=item['reason'])
    manual = [item for item in state.values() if item['status'] == 'manual']
    changed = {item['key']: item for item in pending_changes(result['rows'])}
    changed.update((key, review_evidence(item)) for key, item in additional_changes.items())
    # The decision group still drives the manual list and citation downgrades.
    result['rows'] = [additional_changes.get(item['key'], item) if item['verdict'] == 'kept' else item
                      for item in result['rows']]
    comparable = same_material and primary['purpose'] == 'revision'
    recheck_rows, scopes, paragraphs = _feedback_rows(marked, run, current_trials, completed,
                                                     expectations_for, version_numbers)
    if comparable:
        recheck_rows.extend(_other_recheck_rows(result['rows'], scopes, paragraphs, run, base, after,
                                               other_trials, complete=result['complete']))
    limits = [TABLE_LIMIT] if adapter.KEY == 'table-checking' else []
    revision = next((attempt for attempt in history if attempt.get('version_id') == primary['version_id']
                     and attempt['purpose'] == 'revision'), None)
    prior_revision_base = (revision.get('base') or {}).get('run_id') if revision else None
    prior = next((attempt for attempt in history if attempt['run_id'] == prior_revision_base), None)
    if (prior and prior['version_id'] != revision['version_id']
            and 'reference_readiness' in prior and 'reference_readiness' in revision
            and prior['reference_readiness'] != revision['reference_readiness']):
        limits.append(REFERENCE_LIMIT)
    review_ready = bool(review_ready and primary['version_id'] == (ws.get('current') or {}).get('version_id'))
    partial = not review_ready and any(attempt.get('execution_scope') == 'partial' for attempt in after)
    if not result['complete']:
        missing = '、'.join(dict.fromkeys(part for trial in incomplete for part in trial['parts']))
        detail = f'未交付：{missing}。' if missing else '还有内容未完成。'
        next_step = f'这一版未完成，暂时不能交给管理员。{detail}请补跑未交付的内容，补齐凭证。'
    elif partial:
        next_step = '暂时不能交给管理员。请用完整材料复跑全部内容，补齐凭证。'
    elif review_ready:
        next_step = '现在可以交给管理员核对。需人工和待你核对的项目会一并提交。'
    else:
        next_step = '暂时不能交给管理员。请完整试跑这一版，取得有效凭证。'
    return dict(version_id=primary['version_id'], version_number=version_numbers[primary['version_id']],
                before_version_number=version_numbers[base['version_id']] if base else None,
                trial_ids=[attempt['run_id'] for attempt in current_trials],
                run_id=primary['run_id'], **result, states=list(state.values()), manual_items=manual,
                changed_items=list(changed.values()),
                can_review=bool(review_ready and result['complete'] and not partial), next_step=next_step,
                incomplete_trials=incomplete,
                incomplete_trial_sequences=[attempt['sequence'] for attempt in current_trials
                    if attempt.get('execution_scope') != 'partial'
                    and completed.get(attempt['run_id']) is False],
                comparable=comparable, limits=limits, has_feedback=has_feedback, recheck_rows=recheck_rows)


def _feedback_rows(marked, run, trials, completed, expectations_for, version_numbers):
    rows = []
    scopes = set(marked)
    paragraphs = {}
    for key, (origin, item, choice) in marked.items():
        run_id = origin['run_id']
        entry = expectations_for(origin).get(key) or {}
        if not item and not entry:
            continue
        scope = item['scope'] if item else entry.get('scope')
        single_paragraph = False
        if item and item.get('writing') and choice['item_key'] != scope:
            section = run(origin)[scope]
            entry = dict(entry, scope=scope, run_id=run_id,
                         paragraph=entry.get('paragraph') or _paragraph_anchor(item, section),
                         match=(choice.get('expectation') or entry).get('match'))
            single_paragraph = len(section['paragraphs']) == 1
            paragraphs.setdefault(scope, {})[key] = dict(entry, single_paragraph=single_paragraph)
        elif scope:
            scopes.add(scope)

        def project(attempt):
            items = run(attempt)
            if entry:
                return comparison.with_expectations(items, {key: entry}, run_id=attempt['run_id']).get(key)
            return items.get(scope)

        later = [attempt for attempt in trials if attempt['sequence'] > origin['sequence']
                 and attempt.get('material') == origin['material'] and attempt['run_id'] in completed]
        left, right = project(origin), [project(attempt) for attempt in later]
        if later:
            outcome = comparison.compare_item(left, right, expected=entry,
                                              complete=all(completed[attempt['run_id']] for attempt in later))
        else:
            outcome = dict(verdict='insufficient', reason='改完后用同一份材料再试，这里会显示这一项前后对比')
        if single_paragraph:
            # The section's sole result belongs in this group even when the
            # saved anchor can no longer verify a paragraph match.
            for index, attempt in enumerate(later):
                parts = (run(attempt).get(scope) or {}).get('paragraphs') or []
                if right[index] is None and len(parts) == 1:
                    right[index] = parts[0]
        rows.append(dict(key=key, label=entry.get('label') or item['label'], target=True,
                         before_version_number=version_numbers[origin['version_id']], before=comparison._public(left or item),
                         runs=[comparison._public(part) for part in right], **outcome))
    return rows, scopes, paragraphs


def _other_recheck_rows(rows, scopes, paragraphs, run, base, after, other_trials, *, complete):
    def remaining(attempt):
        items = run(attempt)
        result = {}
        for scope, entries in paragraphs.items():
            section = items.get(scope)
            if not section:
                continue
            if len(section['paragraphs']) == 1 and any(entry['single_paragraph'] for entry in entries.values()):
                continue
            selected = comparison.with_expectations({scope: section}, entries, run_id=attempt['run_id'])
            excluded = {entry['paragraph']['unit_id'] if entry['run_id'] == attempt['run_id'] else
                        (selected.get(key) or {}).get('unit_id') for key, entry in entries.items()}
            parts = [part for part in section['paragraphs'] if part['unit_id'] not in excluded]
            if parts:
                basis = list({(source['key'], source['ref']): source
                              for part in parts for source in part['basis']}.values())
                result[scope] = dict(section, value='\n'.join(part['value'] for part in parts), basis=basis,
                                     evidence_ok=bool(basis), claims=[claim for part in parts for claim in part['claims']])
        return result

    replacements = {}
    if paragraphs:
        narrowed = comparison.compare(remaining(base), [remaining(attempt) for attempt in after], {},
                                      complete=complete, other_runs=[remaining(attempt) for attempt in other_trials])
        replacements = {row['key']: narrowed['additional_changes'].get(row['key'], row)
                        if row['verdict'] == 'kept' else row for row in narrowed['rows']}
    return [replacements.get(row['key'], row) for row in rows if not row['target'] and row['key'] not in scopes
            and (row['key'] not in paragraphs or row['key'] in replacements)]


def _origin(attempt, version_numbers):
    return dict(source_version=version_numbers[attempt['version_id']], run_id=attempt['run_id'],
                material_id=(attempt.get('material') or {}).get('material_id'), trial_number=attempt['sequence'],
                trial_purpose=attempt['purpose'])


def review_evidence(row):
    def result(item):
        return {key: item[key] for key in ('label', 'value', 'basis')} if item else None

    return dict(row, before=result(row['before']), runs=[result(item) for item in row['runs']])


def pending_changes(rows):
    return [review_evidence(row) for row in rows if row['verdict'] == 'changed']


def effective_target(target, loop, eligible, *, submitted_incomplete_trials=None, submitted_sequence=None):
    if not target:
        return None
    if not loop or target['version_id'] != loop['version_id']:
        return None
    manual_changed = (target.get('manual_items') or []) != loop['manual_items']
    changed = loop.get('changed_items') or []
    pending_changed = target.get('changed_items_digest') != (digest(changed) if changed else None)
    incomplete = loop['incomplete_trial_sequences']
    if submitted_incomplete_trials is None:
        had_incomplete = submitted_sequence is not None and any(sequence > submitted_sequence for sequence in incomplete)
    else:
        had_incomplete = bool(set(incomplete).difference(submitted_incomplete_trials))
    if not loop['can_review'] or target['run_id'] not in eligible or manual_changed or pending_changed or had_incomplete:
        reason = loop['next_step']
        if loop['can_review']:
            if manual_changed:
                reason = '待人工核对的项目有变化，请重新提交。'
            elif pending_changed:
                reason = '待你核对的项目有变化，请重新提交。'
            elif target['run_id'] not in eligible:
                reason = '原试跑凭证无法核对，请选择一次完整试跑重新提交。'
            else:
                reason = '补跑已完成，请重新提交凭证。'
        return dict(target, status='needs_update', message=f'交审待更新。{reason}')
    return target
