"""The author's feedback and the administrator's handoff, scoped to verified trials."""
from app.services import authoring_review_compare as comparison
from app.services import authoring_review_facts as facts
from app.services.authoring_form_service import AuthoringFormError
from app.services.skill_reference_scope_service import digest

RUNNING = ('pending', 'queued', 'running')
TABLE_LIMIT = '表格的试跑方式和正式运行还不完全一样，结果仅供参考'
REFERENCE_LIMIT = '补充的参考资料是否被逐章看到和引用，系统暂时还核对不了'
LEGACY_DRAFT = '这份草稿保留了原有反馈。请在前后对照里重新确认。'
LEGACY_RECEIPT = '这是旧版交审记录，请作者重新提交本版本的核对清单。'


def complete(adapter, preview):
    completion = preview.get('result_completion') or {}
    return bool(adapter.assess_run(preview) and completion.get('state') != 'incomplete')


def _paragraph_anchor(item, section):
    body = comparison.writing_body(item)
    return dict(unit_id=item['unit_id'], body_hash=digest(body), unique=sum(
        comparison.writing_body(part) == body for part in section['paragraphs']) == 1)


def save_choice(conn, adapter, attempt, preview, units, feedback, choice, stale, *, user_id):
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
    route = choice['route']
    saved = dict(route=route, item_key=selected)
    if item and item.get('writing') and selected != item['scope']:
        saved['paragraph'] = _paragraph_anchor(item, projected[item['scope']])
    note = choice.get('material_note') or {}
    if route == 'materials' and (detail := (note.get('text') or '').strip()):
        saved['material_note'] = dict(action=note['action'], text=detail)
    feedback.setdefault('review_choices', {})[mark_id] = saved
    if route != 'requirements':
        feedback['changes'] = [change for change in feedback['changes'] if change['mark_id'] != mark_id]


def save_recheck(ws, loop, choice):
    row = next((row for row in (loop or {}).get('recheck_rows', ()) if row['key'] == choice['key']), None)
    if not row or row['evidence_digest'] != choice['evidence_digest'] or not row['runs']:
        raise AuthoringFormError('workspace_result_changed', 409)
    decision = choice['choice']
    permitted = ('fixed', 'unfixed', 'undecided') if row['feedback'] else ('seen', 'undecided')
    if decision not in permitted:
        raise AuthoringFormError('workspace_result_changed', 409)
    if ws.get('rechecks', {}).get('version_id') != loop['version_id']:
        ws['rechecks'] = dict(version_id=loop['version_id'], choices={})
    saved = ws['rechecks']['choices']
    if decision == 'undecided':
        saved.pop(row['key'], None)
    else:
        saved[row['key']] = dict(choice=decision, evidence_digest=row['evidence_digest'],
                                 material_digest=loop['_materials'][row['key']],
                                 before_run_id=(row['before'] or {}).get('run_id'),
                                 feedback_digest=digest(row['feedback']),
                                 run_ids=[column['run_id'] for column in (*row['runs'], *row['other_runs'])])


def _origin(attempt, versions):
    return dict(run_id=attempt['run_id'], version_number=versions[attempt['version_id']],
                trial_number=attempt['sequence'] + 1, trial_purpose=attempt['purpose'])


def _feedback_groups(attempts, feedback, run, versions):
    groups = {}
    for attempt in attempts:
        run_id = attempt['run_id']
        saved = feedback.get(run_id) or {}
        for mark in saved.get('marks', ()):
            mark_id = mark['mark_id']
            if mark_id in saved.get('stale_mark_ids', ()):
                continue
            choice = (saved.get('review_choices') or {}).get(mark_id) or {}
            route, selected = choice.get('route'), choice.get('item_key')
            projected = run(attempt)
            candidates = dict(facts.selected_items(projected, mark['unit_id']))
            item = (candidates.get(selected) or next((part for part in candidates.values()
                                                       if part.get('_raw_key') == selected), None)) if selected else None
            if item is None and not selected and mark['unit_id'] is not None and len(candidates) == 1:
                item = next(iter(candidates.values()))
            scope = item['scope'] if item else f'feedback:{mark_id}'
            group_key = (digest(attempt.get('material')), scope)
            group = groups.setdefault(group_key, dict(origin=attempt, entries=[], anchor=None))
            if group['origin'] != attempt:
                group.update(origin=attempt, anchor=None)
            if item and item.get('writing') and item.get('unit_id') == mark['unit_id'] and item is not projected[scope]:
                # Older drafts already carry the original mark and its unit.
                # Recover the anchor from that run without reading old expectations.
                anchor = choice.get('paragraph') or _paragraph_anchor(item, projected[scope])
                if group['anchor'] is None:
                    group['anchor'] = dict(anchor, run_id=run_id)
                elif group['anchor']['unit_id'] != anchor['unit_id']:
                    group['anchor']['unique'] = False
            entry = dict(mark_id=mark_id, text=mark['text'], route=route, unit_id=mark['unit_id'],
                         **_origin(attempt, versions))
            if note := choice.get('material_note'):
                entry['material_note'] = note
            if item and item.get('writing'):
                entry['result'] = facts.public_result(item)
            group['entries'].append(entry)
    return groups


def _alternatives(origin, main, trials, *, material):
    later = [attempt for attempt in main if attempt['sequence'] > (origin or {}).get('sequence', -1)
             and attempt.get('material') == material]
    extra = [attempt for attempt in trials if attempt not in main
             and attempt['sequence'] > (origin or {}).get('sequence', -1)
             and attempt.get('material') == material]
    if not later and extra:
        later = [extra.pop()]
    return later, extra


def _comparison_rows(ws, baselines, primary, main, trials, groups, run, versions, *, opening, reviewed):
    # Row keys stay put when the author switches the active material.
    material_key = digest(opening.get('material'))
    coordinates = {}
    for attempt in (*baselines.values(), *trials):
        current_material = digest(attempt.get('material'))
        coordinates.update(((current_material, key), None) for key in run(attempt))
    coordinates.update(groups)
    tried = {digest(attempt.get('material')) for attempt in trials}
    chosen = ws.get('rechecks') or {}
    decisions = chosen.get('choices', {}) if chosen.get('version_id') == primary['version_id'] else {}
    changed_source_rows = set()
    rows, materials = [], {}
    for (current_material, scope), group in coordinates.items():
        origin = group['origin'] if group else baselines[current_material]
        anchor = group['anchor'] if group else None
        later, extra = _alternatives(origin, main, trials, material=origin.get('material'))
        entries = group['entries'] if group else []
        key = scope if current_material == material_key else f'{scope}:{current_material}'
        row, source_row = comparison.compare_columns(key, scope, origin, later, extra, run, versions, anchor=anchor)
        row['feedback'] = entries
        # List hits this version's compared or handed-in trials could not confirm as evaluated;
        # never someone else's run, and not tied to how trials are paired for comparison.
        gaps = [dict(gap, trial_number=attempt['sequence'] + 1) for attempt in reviewed
                if digest(attempt.get('material')) == current_material
                and (gap := (run(attempt).get(scope) or {}).get('name_list_gap'))]
        if gaps:
            row['name_list_gaps'] = gaps
            row['evidence_digest'] = digest([row['evidence_digest'], gaps])
        if current_material not in tried:
            row['no_complete_result'] = True
        if entries:
            row['evidence_digest'] = digest([row['evidence_digest'], entries])
        if group and not (row['before'] or {}).get('result') and not any(column['result'] for column in row['runs']):
            row['label'] = '整份结果的反馈' if entries[0]['unit_id'] is None else entries[0]['text']
        if source_row and row['source_changed']:
            source_coordinate = (current_material, source_row)
            row['source_changed'] = source_coordinate not in changed_source_rows
            changed_source_rows.add(source_coordinate)
        if not entries and not gaps and not (row['result_changed'] or row['source_changed'] or row['pairing_changed']):
            continue
        saved = decisions.get(key) or {}
        decision = saved.get('choice') if (saved.get('evidence_digest') == row['evidence_digest']
                                            and saved.get('material_digest') == current_material) else None
        row['choice'] = decision or ('undecided' if entries else None)
        if saved and decision is None and saved.get('material_digest') == current_material:
            # Say why an earlier choice no longer applies instead of clearing it silently.
            row['choice_reset'] = ('feedback' if 'feedback_digest' in saved
                                   and saved['feedback_digest'] != digest(entries) else 'result')
        reasons = []
        if entries:
            if decision == 'unfixed':
                reasons.append('unfixed')
            if any(entry['route'] == 'execution' for entry in entries):
                reasons.append('execution')
            if decision is None:
                reasons.append('undecided')
        elif decision != 'seen' and (row['result_changed'] or row['source_changed'] or row['pairing_changed']):
            reasons.append('changed')
        if gaps:
            # Its own reason: the author's choice does not clear it, even on a first trial with nothing changed.
            reasons.append('name_list')
        row['review_reasons'] = reasons
        rows.append(row)
        materials[key] = current_material
    return rows, materials


def _stored_evidence_readable(target, by_run, run, feedback):
    """Read submitted text only if its originating previews can still present it."""
    if target['run_id'] not in by_run:
        return False
    readable_marks = {(run_id, mark['mark_id']) for run_id, saved in feedback.items() if run_id in by_run
                      for mark in saved.get('marks', ()) if mark['mark_id'] not in saved.get('stale_mark_ids', ())}
    signatures = {}

    def readable(column):
        if not column or not column.get('result'):
            return True
        run_id = column['run_id']
        if run_id not in by_run:
            return False
        if run_id not in signatures:
            signatures[run_id] = {digest(facts.public_result(part)) for item in run(by_run[run_id]).values()
                                  for part in (item, *item.get('paragraphs', ()))}
        return digest(column['result']) in signatures[run_id]

    for row in target.get('review_items') or ():
        if any((entry['run_id'], entry['mark_id']) not in readable_marks or not readable(entry)
               for entry in row['feedback']):
            return False
        if not all(readable(column) for column in (row.get('before'), *row['runs'], *row['other_runs'])):
            return False
    return True


def _proof_missing(conn, adapter, material):
    """Say what the trial lacks to count as review proof, and how to supply it."""
    from app.core.database import fetch_one
    if adapter.KEY in ('record-checking', 'record-writing') and material and (fetch_one(conn,
            'SELECT source_kind FROM encounter_versions WHERE version_id=%s',
            (material.get('material_revision'),)) or {}).get('source_kind') == 'pdf':
        return '这次试跑用的是上传的 PDF 病历，交给管理员需要用院内系统导入的病历试跑。请换一份院内导入的病历完整试跑一次后提交。'
    return '这次试跑没能留下可交给管理员的完整记录（例如试跑后材料有更新）。请用当前材料完整重跑一次后提交。'


def project(conn, ws, adapter, previews, views, feedback, *, user_id, review_ready, review_run_id=None):
    if not previews:
        return None
    history = sorted(ws['attempts'].values(), key=lambda attempt: attempt['sequence'])
    attempts = [attempt for attempt in history if attempt['run_id'] in previews]
    by_run = {attempt['run_id']: attempt for attempt in attempts}
    raw, runs, references, skips = {}, {}, {}, {}

    def own(attempt):
        run_id = attempt['run_id']
        if run_id not in raw:
            raw[run_id] = facts.run_facts(conn, adapter, attempt, previews[run_id], views[run_id]['units'],
                                         user_id=user_id)
        return raw[run_id]

    def run(attempt):
        run_id = attempt['run_id']
        if run_id not in runs:
            material_key = digest(attempt.get('material'))
            reference = references.get(material_key)
            runs[run_id] = own(attempt) if not reference or reference['run_id'] == run_id else facts.align_rows(
                own(reference), own(attempt), skip=skips.get(material_key, ()))
        return runs[run_id]

    target = ws.get('review_target') or {}
    current = ws.get('current') or {}
    active = by_run.get(current.get('run_id')) or next((attempt for attempt in reversed(attempts)
        if attempt['purpose'] not in ('secondary', 'repeat')), None)
    if not active:
        return None
    version = active['version_id']
    current_trials = [attempt for attempt in attempts if attempt['version_id'] == version]
    selected = by_run.get(review_run_id or target.get('run_id'))
    if not selected or selected['version_id'] != version:
        selected = active
    primary = next((trial for trial in reversed(current_trials)
                    if trial['purpose'] not in ('secondary', 'repeat')), active)
    # The trial that created this version names the previous version's run, whichever material is now active.
    opening = next((trial for trial in current_trials if trial['purpose'] in ('initial', 'revision')), primary)
    versions = {version_id: index for index, version_id in enumerate(dict.fromkeys(
        attempt['version_id'] for attempt in history if attempt.get('version_id')), 1)}
    base = by_run.get((opening.get('base') or {}).get('run_id'))
    material = primary.get('material')
    terminal = [attempt for attempt in current_trials if previews[attempt['run_id']]['status'] not in RUNNING]
    completed = {trial['run_id']: complete(adapter, previews[trial['run_id']]) for trial in terminal}
    # A successful run may contain readable sections and still fail whole-version completion.
    observed = [trial for trial in terminal if previews[trial['run_id']]['status'] == 'success']
    repeats = [trial for trial in observed if trial['purpose'] == 'repeat' and trial.get('material') == material
               and trial['sequence'] > primary['sequence']]
    if selected in repeats:
        selected_repeat = selected
    elif target.get('run_id') == selected['run_id'] and 'comparison_repeat_id' in target:
        selected_repeat = next((trial for trial in repeats if trial['run_id'] == target['comparison_repeat_id']), None)
    else:
        selected_repeat = repeats[-1] if repeats else None
    main = [trial for trial in (primary, selected_repeat) if trial and trial in observed]
    # Switching material is how an author leaves an incomplete material behind.
    latest = {digest(trial.get('material')): trial for trial in terminal if trial.get('execution_scope') != 'partial'
              and (trial.get('material') == material or trial['sequence'] > primary['sequence'])}
    incomplete = []
    for trial in latest.values():
        run_id = trial['run_id']
        if not completed[run_id]:
            parts = [part.get('title') or part.get('label')
                     for part in (previews[run_id].get('result_completion') or {}).get('parts') or ()
                     if part.get('state') not in ('complete', 'completed')]
            if adapter.KEY == 'record-writing':
                parts.extend(item['label'] for item in own(trial).values() if not item['delivered'])
            incomplete.append(dict(run_id=run_id, parts=list(dict.fromkeys(part for part in parts if part))))

    baselines = {}
    for trial in observed:
        baselines.setdefault(digest(trial.get('material')), trial)
    # Earlier feedback stays readable even when this version has no comparable result on its material.
    previous = [trial for trial in attempts if base and trial['version_id'] == base['version_id']
                and trial['sequence'] < opening['sequence']]
    for trial in previous:
        if previews[trial['run_id']]['status'] == 'success' and digest(trial.get('material')) in baselines:
            baselines[digest(trial.get('material'))] = trial
    if base and digest(base.get('material')) in baselines:
        baselines[digest(base.get('material'))] = base
    if adapter.KEY == 'document-file':
        # Rows on one material are paired against its baseline, skipping fields the author asked to change.
        references.update(baselines)
        for attempt in attempts:
            for choice in ((feedback.get(attempt['run_id']) or {}).get('review_choices') or {}).values():
                if field := (own(attempt).get(choice.get('item_key')) or {}).get('_field'):
                    skips.setdefault(digest(attempt.get('material')), set()).add(field)
    groups = _feedback_groups([*previous, *current_trials], feedback, run, versions)
    # The trial handed to the administrator may be the second record, outside the primary/repeat pair.
    reviewed = sorted({trial['run_id']: trial for trial in (*main, selected) if trial in observed}.values(),
                      key=lambda trial: trial['sequence'])
    rows, materials = _comparison_rows(ws, baselines, primary, main, observed, groups, run, versions,
                                       opening=opening, reviewed=reviewed)
    items = [row for row in rows if row['feedback'] or row['review_reasons']]
    is_complete = not incomplete and any(completed[trial['run_id']] and trial.get('execution_scope') != 'partial'
                                         for trial in terminal)
    can_review = bool(review_ready and version == current.get('version_id') and is_complete)
    count = sum(completed[trial['run_id']] for trial in terminal if trial.get('material') == material
                and trial.get('execution_scope') != 'partial')
    if incomplete:
        missing = '、'.join(dict.fromkeys(part for trial in incomplete for part in trial['parts']))
        detail = f'未交付：{missing}。' if missing else '还有内容未完成。'
        next_step = f'这一版未完成。{detail}请完整补跑后交给管理员。'
    elif can_review:
        next_step = f'这一版已完整试跑 {count} 次。可以同份再跑一次，或直接标记后交给管理员。'
    elif is_complete:
        next_step = _proof_missing(conn, adapter, (by_run.get(current.get('run_id')) or {}).get('material'))
    else:
        next_step = '请完整试跑这一版，再交给管理员核对。'
    limits = [TABLE_LIMIT] if adapter.KEY == 'table-checking' else []
    revision = next((trial for trial in history if trial.get('version_id') == version and trial['purpose'] == 'revision'), None)
    prior = by_run.get((revision.get('base') or {}).get('run_id')) if revision else None
    if (prior and 'reference_readiness' in prior and 'reference_readiness' in revision
            and prior['reference_readiness'] != revision['reference_readiness']):
        limits.append(REFERENCE_LIMIT)
    legacy = any('expectation' in choice or 'expectation_key' in choice
                 for saved in ws.get('feedback', {}).values()
                 for choice in (saved.get('review_choices') or {}).values())
    # Bind decisions kept off the administrator's list as well as the evidence on it.
    review_digest = digest([items, [[row['key'], row['evidence_digest'], row['choice'], row['feedback']]
                                    for row in rows]])
    return dict(version_id=version, version_number=versions[version],
                trial_ids=[trial['run_id'] for trial in current_trials], run_id=primary['run_id'],
                run_count=count, complete=is_complete, can_review=can_review, next_step=next_step,
                incomplete_trials=incomplete, incomplete_trial_sequences=[trial['sequence'] for trial in terminal
                    if trial.get('execution_scope') != 'partial' and not completed[trial['run_id']]],
                comparable=bool(base and material and base.get('material') == material),
                limits=limits, has_feedback=bool(groups), recheck_rows=rows, review_items=items,
                **({'legacy_notice': LEGACY_DRAFT} if legacy else {}),
                _review_digest=review_digest, _materials=materials,
                _comparison_repeat_id=selected_repeat['run_id'] if selected_repeat else None,
                _receipt_readable=bool(target and _stored_evidence_readable(target, by_run, run, feedback)))


def effective_target(target, loop, eligible, *, published=False):
    if not target or not loop or target['version_id'] != loop['version_id']:
        return None
    public = {key: target[key] for key in ('version_id', 'run_id', 'report_blueprint_hash') if key in target}
    if 'review_digest' not in target:
        return dict(public, status='needs_update', message=LEGACY_RECEIPT, legacy_notice=LEGACY_RECEIPT, review_items=[])
    readable = loop['_receipt_readable']
    public['review_items'] = target['review_items'] if readable else []
    if published and readable:
        return public
    if target['run_id'] not in eligible or not readable:
        reason = '原试跑凭证无法核对，请选择一次完整试跑重新提交。'
    elif not loop['can_review']:
        reason = loop['next_step']
    elif target['review_digest'] != loop['_review_digest'] or set(loop['incomplete_trial_sequences']).difference(
            target.get('incomplete_trial_sequences', ())):
        reason = '核对选择或试跑记录有变化，请重新提交。'
    else:
        return public
    return dict(public, status='needs_update', message=f'交审待更新。{reason}')
