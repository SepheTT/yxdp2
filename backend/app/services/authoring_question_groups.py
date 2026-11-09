"""Creation-only tables and one-hop decisions. No runtime, model or database access."""
from copy import deepcopy

from app.schemas.authoring_questions import SharedDecisionInput, DraftAnswer


def _family(group, name, title, suffixes):
    return dict(family_id=f'{group}.{name}', group=group, title=title,
                template_ids=[f'{group}.{s}' for s in suffixes.split('/')])


FAMILIES = [
    _family('G1', 'task', '任务和单位', 'aspects/unit'),
    _family('G1', 'scope', '纳入与排除', 'include/exclude'),
    _family('G1', 'edges', '边界', 'boundary'),
    _family('G1', 'inventory_table', '应有清单', 'inventory'),
    _family('G2', 'facts_table', '必要事实', 'facts'),
    _family('G2', 'conditions', '条件关系', 'single/combine/premise'),
    _family('G2', 'summary', '概括说明', 'purpose'),
    _family('G2', 'uncertainty', '不确定表达', 'indeterminate'),
    _family('G3', 'sources', '来源角色与效力', 'roles/priority'),
    _family('G3', 'provenance', '出处与核准', 'locator/context/verified'),
    _family('G3', 'time', '时间含义与精度', 'time_role/time_precision'),
    _family('G3', 'windows', '使用窗口', 'window'),
    _family('G3', 'versions', '截止与版本', 'cutoff/late/version_use'),
    _family('G4', 'association', '身份与配组', 'identity/group/join'),
    _family('G4', 'duplicates', '重复与再次发生', 'duplicate/repeat/uncertain_duplicate'),
    _family('G4', 'levels', '层级与计数', 'level/count'),
    _family('G4', 'segments', '分段与汇总', 'segment/summary'),
    _family('G4', 'calculations', '计算与转换', 'operands/equivalence/formula/precision'),
    _family('G5', 'exceptions', '反证与阶段', 'counterevidence/stage'),
    _family('G5', 'conflicts', '规则冲突', 'rule_conflict'),
    _family('G6', 'availability', '没有记载／未读完／看不清', 'missing/unread/unreadable'),
    _family('G6', 'integrity', '记载冲突／记录无效／含义不明', 'conflict/invalid/ambiguous'),
    _family('G6', 'impact_table', '这些缺口影响哪里', 'impact'),
    _family('G7', 'references', '依据与适用', 'basis/applicability'),
    _family('G7', 'definitions', '原意与名称', 'meaning/names'),
    _family('G7', 'parameters', '参数', 'value/unit/boundary'),
    _family('G7', 'responsibility', '确认责任', 'authority'),
    _family('G7', 'changes', '变更与验收', 'change/acceptance'),
    _family('G8', 'conclusions', '结论与边界', 'labels/limits/na'),
    _family('G8', 'completeness_table', '完整性与整体结论', 'completeness/overall'),
    _family('G8', 'delivery', '交付与覆盖', 'handoff/notice/coverage'),
    _family('G8', 'shape', '③输出样式', 'structure/quote/raw_derived/order'),
]
FAMILY_BY_ID = {f['family_id']: f for f in FAMILIES}
FAMILY_BY_TEMPLATE = {t: f['family_id'] for f in FAMILIES for t in f['template_ids']}
GAP_TYPES = ('missing', 'unread', 'unreadable', 'conflict', 'invalid', 'ambiguous')
GAP_NAMES = dict(zip(GAP_TYPES, ('没有记载', '未读完', '看不清', '记载冲突', '记录无效', '含义不明')))


def validate_impact(template, answer, cases):
    from app.services.authoring_questions import QuestionError
    if template == 'G6.impact' and answer['requested_disposition'] != 'not_applicable':
        gaps = [kind for case in cases for kind in case['gap_types']]
        if (sorted(gaps) != sorted(GAP_TYPES) or any(not case['fragment'].strip() for case in cases)
                or ''.join(case['fragment'] for case in cases) != answer['text']):
            raise QuestionError('questionnaire_impact_cases_required')
    elif cases:
        raise QuestionError('questionnaire_impact_cases_invalid')


def validate_registration_applicability(state, question, answer):
    from app.services.authoring_questions import QuestionError
    if not scope_ready(state, question):
        raise QuestionError('questionnaire_scope_unresolved', question_ids=[question['question_id']])
    if question['template_id'].startswith('G6.') or question['template_id'] == 'G3.window':
        for item in question['binding_snapshot']:
            if item['kind'] == 'field' and not item['scenario_ids'] and answer['requested_disposition'] != 'not_applicable':
                raise QuestionError('questionnaire_explicit_scenarios_required', question_ids=[question['question_id']])


def v2(state):
    return state['schema_version'] in {'authoring_questions/v2', 'authoring_questions/v3'}


def scope_hash(item):
    from app.services.authoring_questions import digest
    return digest({k: item[k] for k in ('id', 'kind', 'roles', 'aspect_ids', 'scenario_ids', 'field_ids', 'related_ids')})


def set_scope(state, item, scope):
    from app.services.authoring_questions import QuestionError
    if scope['state'] == 'not_applicable' and (not scope['reason'].strip() or not scope['impact'].strip()):
        raise QuestionError('questionnaire_na_reason_required')
    if scope['state'] == 'selected' and item['kind'] == 'field' and not item['scenario_ids']:
        raise QuestionError('questionnaire_explicit_scenarios_required')
    state['registration_scopes'][item['id']] = {**deepcopy(scope), 'item_scope_hash': scope_hash(item)}


def scope_ready(state, question):
    scopes = state.get('registration_scopes', {})
    return all(scopes.get(i['id'], {}).get('state') in {'selected', 'not_applicable'}
               and scopes[i['id']].get('item_scope_hash') == scope_hash(i) for i in question['binding_snapshot'])


def migrate_legacy_scopes(draft_id, state, source_valid):
    """An explicit v1 upgrade records host scope bindings, never rewrites signatures."""
    from app.services import authoring_questions as q
    questions, valid, last = q.effective(draft_id, state, source_valid)
    for item in state['items']:
        has_links = bool(item['aspect_ids'] and (item['scenario_ids'] if item['kind'] == 'field' else True))
        if item['kind'] == 'aspect' or has_links:
            set_scope(state, item, dict(state='selected', reason='', impact=''))
    for question in questions:
        qid = question['question_id']
        if valid.get(qid) and scope_ready(state, question):
            state.setdefault('migrated_scope_bindings', {})[last[qid]['confirmation_id']] = q.digest(member_scope(state, question))


def current_ref(state, qid):
    binding = state.get('resolution_bindings', {}).get(qid)
    if binding:
        if binding.get('group_confirmation_id'):
            return binding['group_confirmation_id'] + ':' + qid
        if binding.get('confirmation_id'):
            return binding['confirmation_id']
    latest = next((c for c in reversed(state['confirmations']) if c['question_id'] == qid), None)
    if not binding and latest:
        return latest['confirmation_id']
    if qid in state['answers']:
        from app.services.authoring_questions import digest
        return 'direct-draft:' + digest(state['answers'][qid])
    return None


def receipts(state):
    """Return one current pointer per leaf; history can never supply a fallback."""
    from app.services import authoring_questions as q
    direct = {c['question_id']: c for c in state['confirmations']}
    groups = {c['group_confirmation_id']: c for c in state.get('group_confirmations', [])}
    result = dict(direct)
    for qid, binding in state.get('resolution_bindings', {}).items():
        result.pop(qid, None)
        if not binding.get('group_confirmation_id'):
            c = direct.get(qid)
            if c and c['confirmation_id'] == binding.get('confirmation_id'):
                result[qid] = c
            continue
        group = groups.get(binding['group_confirmation_id'])
        if not group:
            continue
        member = next((m for m in group['members'] if m['question_id'] == qid), None)
        decision = next((d for d in group['decision_snapshots'] if d['decision_id'] == binding.get('decision_id')), None)
        if (not member or not decision or q.digest(member) != binding.get('member_hash')
                or member['decision_id'] != decision['decision_id']
                or member['content_revision'] != binding.get('content_revision')):
            continue
        answer = decision['answer']
        disposition = answer['requested_disposition']
        result[qid] = dict(confirmation_id=group['group_confirmation_id'] + ':' + qid,
            group_confirmation_id=group['group_confirmation_id'], question_id=qid,
            decision_id=decision['decision_id'], content_revision=decision['content_revision'],
            member_hash=binding['member_hash'], fingerprint=member['fingerprint'], answer=answer,
            answer_hash=q.answer_digest(answer), adopted_text=q.adopted_text(answer, disposition, decision['impact_cases']),
            status='confirmed_not_applicable' if disposition == 'not_applicable' else ('confirmed_source' if disposition == 'source' else 'confirmed_author'),
            dependencies={**group['dependency_bindings'][decision['decision_id']]['questions'], **member.get('forced_dependencies', {})},
            decision_dependencies=group['dependency_bindings'][decision['decision_id']]['decisions'],
            empty_inventory_kinds=decision['empty_inventory_kinds'],
            dependencies_complete=decision['dependencies_complete'], member_scope_hash=member['member_scope_hash'])
    return result


def current_answer(state, qid):
    binding = state.get('resolution_bindings', {}).get(qid, {})
    decision = state.get('shared_decisions', {}).get(binding.get('decision_id')) if binding.get('group_confirmation_id') else None
    if decision:
        return decision['answer']
    return state['answers'].get(qid) or DraftAnswer().model_dump()


def member_scope(state, question):
    return [dict(item=deepcopy(i), scope=state.get('registration_scopes', {}).get(i['id']))
            for i in question['binding_snapshot']]


def compact_public_projection(projected):
    """The public item registry already carries these current registration objects."""
    if 'groups' in projected:
        for question in projected['questions']:
            question.pop('binding_snapshot', None)
            question.pop('triggers', None)
        for group in projected['groups']:
            group.pop('readback', None)
    return projected


def receipt_current(state, question, receipt):
    from app.services.authoring_questions import digest
    if receipt.get('group_confirmation_id'):
        decision = state['shared_decisions'].get(receipt['decision_id'])
        return bool(decision and decision['content_revision'] == receipt['content_revision']
                    and receipt['member_scope_hash'] == digest(member_scope(state, question))
                    and all(not any(i['kind'] == kind for i in state['items']) for kind in receipt['empty_inventory_kinds']))
    return not v2(state) or (scope_ready(state, question)
        and (receipt.get('member_scope_hash') or state.get('migrated_scope_bindings', {}).get(receipt['confirmation_id']))
            == digest(member_scope(state, question))
        and receipt.get('impact_cases', []) == state.get('direct_impacts', {}).get(question['question_id'], []))


def explicit_dependencies(state, qid, receipt=None):
    if receipt and receipt.get('group_confirmation_id'):
        return receipt.get('dependencies_complete', False)
    return state.get('direct_dependencies', {}).get(qid, {}).get('complete', False)


def forced_parameter_dependencies(state, question, all_questions, last, valid):
    """A registered parameter relation cannot be erased by 'no prose dependencies'."""
    direct = set(question['bindings'])
    bound = [i for i in state['items'] if i['id'] in direct]
    parameters = {p['id'] for p in state['items'] if p['kind'] == 'parameter'
                  and (direct & set(p['related_ids']) or any(p['id'] in i['related_ids'] for i in bound))}
    if not parameters:
        return {}
    return {r['question_id']: last.get(r['question_id'], {}).get('confirmation_id')
            if valid.get(r['question_id']) and last[r['question_id']]['status'] != 'confirmed_not_applicable' else None
            for r in all_questions if r['template_id'] in {'G7.value', 'G7.unit', 'G7.boundary'}
            and parameters & set(r['bindings'])}


def save_group(draft_id, state, edit):
    from app.services import authoring_questions as q
    if not v2(state) or not edit.get('group'):
        raise q.QuestionError('questionnaire_groups_required')
    group = edit['group']
    family = FAMILY_BY_ID.get(group['family_id'])
    if not family or group['group_id'] != family['family_id']:
        raise q.QuestionError('questionnaire_family_invalid')
    seen = set()
    for candidate in edit['decisions']:
        did = candidate['decision_id']
        if did in seen or candidate['template_id'] not in family['template_ids']:
            raise q.QuestionError('questionnaire_family_invalid')
        seen.add(did)
        old = state['shared_decisions'].get(did)
        if old and old['template_id'] != candidate['template_id']:
            raise q.QuestionError('questionnaire_decision_identity_changed')
        content = SharedDecisionInput.model_validate(candidate).model_dump()
        revision = (old['content_revision'] if old else 0)
        if not old or content != {k: old[k] for k in content}:
            revision += 1
        state['shared_decisions'][did] = {**content, 'content_revision': revision}
    questions = {r['question_id']: r for r in q.manifest(draft_id, state)}
    selected = set()
    for member in group['members']:
        qid, did = member['question_id'], member['decision_id']
        row = questions.get(qid)
        decision = state['shared_decisions'].get(did)
        if qid in selected or not row or row['template_id'] not in family['template_ids'] or not decision or decision['template_id'] != row['template_id']:
            raise q.QuestionError('questionnaire_member_invalid')
        selected.add(qid)
        if member.get('replaces_resolution_ref') != current_ref(state, qid):
            raise q.QuestionError('questionnaire_resolution_changed', 409, question_ids=[qid])
        binding = state['resolution_bindings'].get(qid, {})
        independent = qid in state['answers'] and not binding.get('group_confirmation_id')
        if independent and not member['replace_independent']:
            raise q.QuestionError('questionnaire_exception_protected', question_ids=[qid])
    state['group_drafts'][group['group_id']] = deepcopy(group)
    # No binding is written here. A candidate is never approval.


def coverage_rows(questions, members, state):
    """Compress exact tuples, not the Cartesian product of two label lists."""
    from app.services import authoring_questions as q
    selected = {m['question_id']: m for m in members}
    rows = {}
    for question in questions:
        qid = question['question_id']
        choice = selected.get(qid)
        binding = state.get('resolution_bindings', {}).get(qid, {})
        base = [i for i in question['binding_snapshot'] if i['id'] in question['bindings']]
        field = next((i for i in base if i['kind'] == 'field'), None)
        category = ('proposed' if choice else 'separate' if qid in state['answers'] and not binding.get('group_confirmation_id') else 'excluded')
        key = (field['id'] if field else q.digest(question['bindings']), category, question['status'])
        row = rows.setdefault(key, dict(label=field['label'] if field else '；'.join(i['label'] for i in base) or '整项任务／未展开占位',
                                       category=category, status=question['status'], cells=[]))
        cell_key = (question['template_id'], choice['decision_id'] if choice else None)
        cell = next((c for c in row['cells'] if (c['template_id'], c['decision_id']) == cell_key), None)
        if cell is None:
            cell = dict(template_id=question['template_id'], decision_id=cell_key[1], selected=bool(choice), pairs=[])
            row['cells'].append(cell)
        cell['pairs'].append(dict(question_id=qid, bindings=question['bindings'],
                                 labels=[i['label'] for i in base]))
    return list(rows.values())


def group_projection(draft_id, state, projected, last, valid, source_contexts=None):
    from app.services import authoring_questions as q
    from app.services import authoring_light as light
    source_contexts = source_contexts or {}
    output = []
    decisions = state.get('shared_decisions', {})
    all_questions = {r['question_id']: r for r in projected['questions']}
    for family in FAMILIES:
        if light.is_light(state):
            family = {**family, 'template_ids': [t for t in family['template_ids'] if t not in light.PURE_PLATFORM | {'G1.aspects'}]}
            if family['family_id']=='G8.shape':
                family['title']='结果栏目与排序'
            if not family['template_ids']:
                continue
        gid = family['family_id']
        questions = [r for r in projected['questions'] if r['template_id'] in family['template_ids']]
        draft = state['group_drafts'].get(gid) or dict(group_id=gid, family_id=gid, members=[])
        if light.is_light(state):
            eligible = {r['question_id'] for r in questions}
            draft = {**deepcopy(draft), 'members': [m for m in draft['members'] if m['question_id'] in eligible]}
        selected = {m['question_id']: m for m in draft['members']}
        indexed = {r['question_id']: r for r in questions}
        snapshots = [deepcopy(decisions[did]) for did in dict.fromkeys(m['decision_id'] for m in draft['members']) if did in decisions]
        members = []
        dependencies = {}
        for decision in snapshots:
            a = decision['answer']
            dependencies[decision['decision_id']] = dict(
                questions={dep: last.get(dep, {}).get('confirmation_id') if valid.get(dep) else None
                           for dep in sorted(set(a['dependency_question_ids'] + ([a['reference_question_id']] if a['reference_question_id'] else [])))},
                decisions={dep: dict(content_revision=decisions[dep]['content_revision'],
                    receipt_refs=sorted(c['confirmation_id'] for key, c in last.items() if valid.get(key) and c.get('decision_id') == dep))
                    if dep in decisions else None for dep in decision['dependency_decision_ids']})
        for member in draft['members']:
            question = indexed.get(member['question_id'])
            decision = decisions.get(member['decision_id'])
            if not question or not decision:
                continue  # The mismatch below makes the candidate unconfirmable, never complete.
            members.append(dict(question_id=question['question_id'], fingerprint=question['fingerprint'],
                decision_id=decision['decision_id'], content_revision=decision['content_revision'],
                resolution_kind='not_applicable' if decision['answer']['requested_disposition'] == 'not_applicable' else 'shared',
                target_binding=question['target_binding'], target_before_hash=question['target_before_hash'],
                member_scope_hash=q.digest(member_scope(state, question)),
                forced_dependencies=forced_parameter_dependencies(state, question, projected['questions'], last, valid),
                replaces_resolution_ref=member['replaces_resolution_ref'], replace_independent=member['replace_independent']))
        exceptions = [dict(question_id=r['question_id'], current_resolution_ref=current_ref(state, r['question_id']),
                           status=r['status'], remains_pending_or_separate=True) for r in questions if r['question_id'] not in selected]
        rows = coverage_rows(questions, draft['members'], state)
        registration_snapshot = []
        if any(r['template_id'] in {'G1.aspects', 'G2.facts'} for r in questions):
            registry = {i['id']: i for r in questions for i in r['binding_snapshot']}
            registration_snapshot = [dict(item=deepcopy(i), scope=deepcopy(state['registration_scopes'].get(i['id']))) for i in registry.values()]
        aspects = {i['id'] for r in questions for i in r['binding_snapshot'] if i['kind'] == 'aspect'}
        related_refs = {}
        for qid, receipt in last.items():
            other = all_questions.get(qid)
            if not other or not valid.get(qid) or not receipt.get('decision_id') or other['template_id'] in family['template_ids']:
                continue
            if other['template_id'].startswith('G6.') or other['template_id'] in {'G5.counterevidence', 'G8.labels', 'G8.limits', 'G7.value', 'G7.unit', 'G7.boundary', 'G2.premise'}:
                other_aspects = {i['id'] for i in other['binding_snapshot'] if i['kind'] == 'aspect'}
                if not aspects or not other_aspects or aspects & other_aspects:
                    related_refs[receipt['decision_id']] = dict(decision_id=receipt['decision_id'], content_revision=receipt['content_revision'], template_id=other['template_id'])
        contexts = {q.digest(s): source_contexts.get(q.digest(s), []) for d in snapshots for s in d['answer']['sources'] if s['kind'] == 'source_text'}
        attestations = {d['decision_id'] + ':' + str(index): q.digest(dict(source=s, context=contexts.get(q.digest(s), []),
                        question_ids=sorted(m['question_id'] for m in members if m['decision_id'] == d['decision_id'])))
                        for d in snapshots for index, s in enumerate(d['answer']['sources']) if s['kind'] == 'source_text'}
        body_changes = []
        for decision in snapshots:
            chosen = [m for m in members if m['decision_id'] == decision['decision_id']]
            before = {}
            for member in chosen:
                receipt = last.get(member['question_id'])
                if receipt and valid.get(member['question_id']):
                    key = (receipt.get('decision_id') or receipt['confirmation_id'], receipt.get('content_revision'))
                    before[key] = receipt['adopted_text']
            body_changes.append(dict(decision_id=decision['decision_id'], before=list(before.values()),
                after=q.adopted_text(decision['answer'], decision['answer']['requested_disposition'], decision['impact_cases'])
                if any(indexed[m['question_id']]['destination'] == 'body_section' for m in chosen) else '',
                destinations=sorted({indexed[m['question_id']]['destination'] for m in chosen})))
        readback = dict(decisions=snapshots, dependencies=dependencies, coverage=rows, exceptions=exceptions,
                        source_contexts=contexts, body_changes=body_changes, original_requirement=state['original_requirement'],
                        registration_snapshot=registration_snapshot, related_decision_refs=list(related_refs.values()))
        total = len(questions)
        resolved = sum(bool(valid.get(r['question_id'])) for r in questions)
        stale = sum(r['status'] == 'stale' for r in questions)
        context_by_binding = {d['decision_id'] + ':' + str(index): contexts.get(q.digest(s), [])
                              for d in snapshots for index, s in enumerate(d['answer']['sources']) if s['kind'] == 'source_text'}
        missing_dependencies = sorted({dep for m in members for dep, ref in m['forced_dependencies'].items() if not ref})
        output.append(dict(**family, template_prompts={t: q.TEMPLATES[t] for t in family['template_ids']}, group_id=gid, draft=deepcopy(draft), decisions=snapshots, members=members,
            unconfirmed_dependency_question_ids=missing_dependencies,
            exceptions=exceptions, coverage_rows=rows, source_contexts=contexts,
            source_context_by_binding=context_by_binding,
            body_changes=body_changes,
            registration_snapshot=registration_snapshot, related_decision_refs=list(related_refs.values()),
            dependency_bindings=dependencies, source_context_attestations=attestations,
            total=total, resolved_count=resolved, stale_count=stale, unresolved_count=total-resolved,
            status='confirmed' if total == resolved else 'partial_stale' if stale else 'pending',
            group_members_hash=q.digest(members), group_readback_hash=q.digest(readback),
            decision_bundle_hash=q.digest(snapshots), targets_before_hash=q.digest([(m['question_id'], m['target_before_hash'], current_ref(state, m['question_id'])) for m in members]),
            displayed_coverage_hash=q.digest(rows),
            can_confirm=bool(members) and len(members) == len(draft['members']) and all(scope_ready(state, indexed[m['question_id']])
                and m['replaces_resolution_ref'] == current_ref(state, m['question_id']) for m in members) and not missing_dependencies))
    return output


def validate_group(state, projected, group, payload, source_valid):
    from app.services import authoring_questions as q
    if payload['family_id'] != group['family_id'] or not payload.get('acknowledges_displayed_scope'):
        raise q.QuestionError('questionnaire_family_invalid')
    for key in ('group_members_hash', 'group_readback_hash', 'decision_bundle_hash', 'targets_before_hash', 'displayed_coverage_hash', 'source_context_attestations'):
        if payload[key] != group[key]:
            raise q.QuestionError('questionnaire_readback_changed', 409)
    if (not group['members'] or len(group['members']) != len(group['draft']['members'])
            or not all(scope_ready(state, next(r for r in projected['questions'] if r['question_id'] == m['question_id'])) for m in group['members'])):
        raise q.QuestionError('questionnaire_scope_unresolved', question_ids=[m['question_id'] for m in group['members']])
    indexed = {r['question_id']: r for r in projected['questions']}
    decisions = {d['decision_id']: d for d in group['decisions']}
    for decision in decisions.values():
        affected = [m['question_id'] for m in group['members'] if m['decision_id'] == decision['decision_id']]
        try:
            validate_impact(decision['template_id'], decision['answer'], decision['impact_cases'])
        except q.QuestionError as exc:
            exc.question_ids = affected
            raise
        if any(any(i['kind'] == kind for i in state['items']) for kind in decision['empty_inventory_kinds']):
            raise q.QuestionError('questionnaire_empty_inventory_contradiction', question_ids=affected)
        deps = group['dependency_bindings'][decision['decision_id']]
        if decision['decision_id'] in decision['dependency_decision_ids'] or any(not d or not d['receipt_refs'] for d in deps['decisions'].values()):
            raise q.QuestionError('questionnaire_reference_stale')
    for member in group['members']:
        qid = member['question_id']
        question = indexed[qid]
        if member['replaces_resolution_ref'] != current_ref(state, qid):
            raise q.QuestionError('questionnaire_resolution_changed', 409, question_ids=[qid])
        decision = decisions[member['decision_id']]
        answer = deepcopy(decision['answer'])
        if any(not ref for ref in member['forced_dependencies'].values()):
            raise q.QuestionError('questionnaire_reference_stale', question_ids=[qid])
        validate_registration_applicability(state, question, answer)
        if answer['requested_disposition'] == 'reference':
            raise q.QuestionError('questionnaire_group_one_hop_required')
        for source in answer['sources']:
            if source['kind'] == 'source_text':
                if not source_valid.get(q.digest(source)):
                    raise q.QuestionError('questionnaire_source_changed', 409, question_ids=[qid])
                # This explicit action attests the source and its range; saving did not.
                source['context_checked'] = True
        try:
            q.validate_answer(question, answer, [{**r, 'answer': current_answer(state, r['question_id'])} for r in projected['questions']])
        except q.QuestionError as exc:
            if not exc.question_ids:
                exc.question_ids = [qid]
            raise
        if question['template_id'] == 'G1.aspects' and not any(i['kind'] == 'aspect' for i in state['items']):
            raise q.QuestionError('questionnaire_aspect_required')


def confirm_state(state, projected, group, payload, *, confirmation_id, user_id, now, revision):
    from app.services import authoring_questions as q
    members = deepcopy(group['members'])
    # Targets_before hashes are preconditions, not part of the adopted anchor's identity.
    record = dict(group_confirmation_id=confirmation_id, group_id=group['group_id'], family_id=group['family_id'],
        confirmed_by=user_id, confirmed_at=now, request_id=payload['request_id'], source_revision=revision,
        required_manifest_hash=projected['required_manifest_hash'],
        **{k: group[k] for k in ('group_members_hash', 'group_readback_hash', 'decision_bundle_hash')},
        decision_snapshots=deepcopy(group['decisions']), dependency_bindings=deepcopy(group['dependency_bindings']),
        members=members, exceptions=deepcopy(group['exceptions']),
        scope_snapshot=[dict(original_requirement=state['original_requirement'])] + list({entry['item']['id']: entry
            for m in members for entry in member_scope(state, next(r for r in projected['questions'] if r['question_id'] == m['question_id']))}.values()),
        displayed_coverage_snapshot=deepcopy(group['coverage_rows']), source_context_attestations=deepcopy(payload['source_context_attestations']),
        source_context_snapshot=deepcopy(group['source_context_by_binding']),
        body_patch_hash=q.digest(group['body_changes']),
        payload_hash=q.digest(payload))
    state['group_confirmations'].append(record)
    for member in members:
        state['resolution_bindings'][member['question_id']] = dict(resolution_kind=member['resolution_kind'],
            group_confirmation_id=confirmation_id, decision_id=member['decision_id'], content_revision=member['content_revision'],
            member_hash=q.digest(member))
    return record
