"""PR4b author review of host decisions. No model I/O and no new persistence owner."""
from copy import deepcopy
import json
import math

from psycopg.types.json import Jsonb

from app.core.database import fetch_one, fetch_all, loads_json, utc_now_iso
from app.schemas.authoring_form import parse_form
from app.services import authoring_form_service as forms
from app.services import authoring_examples_service as examples
from app.services import decision_rules_lifecycle as lifecycle
from app.services.decision_rules import rules_hash
from app.services.decision_rules.common import data
from app.services.decision_runtime_service import fact_snapshot, input_signature, recompute_example
from app.services.authoring_trial_diagnose_service import draft_trial_row


def context(conn, *, form_draft_id, user_id, expected_revision, version_id, **_):
    # Lock the form before touching either assist or examples. Rule writes use the same lock.
    row = forms._owned(conn, form_draft_id, user_id, for_update=True)
    if row['revision'] != expected_revision or row['state'] == 'archived':
        raise forms.AuthoringFormError('内容刚有修改，请按最新内容重新核对', 409)
    form = parse_form(row['form_json'])
    decision = getattr(form, 'decision', None)
    applied = [g['apply_result'] for g in (row.get('generation_json') or {}).get('generations', []) if g.get('apply_result')]
    if not decision or not applied or str(applied[-1]['version_id']) != str(version_id):
        raise forms.AuthoringFormError('试跑版本已经变化，请读取最新内容', 409)
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s AND skill_id=%s',
                        (version_id, applied[-1]['skill_id']))
    if not version:
        raise forms.AuthoringFormError('试跑版本不存在', 404)
    return row, data(decision), version


def _decision(run):
    obj = loads_json(run.get('output_object_json'), {}) or {}
    d = obj.get('decision')
    from app.services.common_result_exit_service import verify_submission
    if (run.get('status') != 'success' or not isinstance(d, dict) or not d.get('completed')
            or not verify_submission(dict(output=run.get('output'), output_object=obj,
                trace=loads_json(run.get('trace_json'), {}) or {}), run_id=str(run['run_id']), version_id=run['skill_version_id'])):
        raise forms.AuthoringFormError('这次试跑尚未形成可核对的结果，请重新试跑', 422)
    return d


def trial_data(conn, *, is_admin=False, **kwargs):
    row, rules, version = context(conn, **kwargs)
    # Latest successful host-accepted material, including a prior generated version.
    for round in reversed((row.get('assist_json') or {}).get('trial_rounds', [])):
        for item in reversed(round.get('runs', [])):
            run = draft_trial_row(conn, row, item['run_id'], user_id=kwargs['user_id'], is_admin=is_admin)
            try:
                d = _decision(run)
            except forms.AuthoringFormError:
                continue
            if d.get('input_signature') == input_signature(rules):
                return dict(revision=row['revision'], version_id=kwargs['version_id'], rules_hash=rules_hash(rules),
                            trial=dict(run_id=str(run['run_id']), label=item.get('label') or '上次材料', facts=d['accepted_facts']))
    return dict(revision=row['revision'], version_id=kwargs['version_id'], rules_hash=rules_hash(rules), trial=None)


def _write_assist(conn, row, assist):
    fetch_one(conn, 'UPDATE authoring_form_drafts SET assist_json=%s,updated_at=now() WHERE form_draft_id=%s RETURNING form_draft_id',
              (Jsonb(assist), row['form_draft_id']))
    conn.commit()
    return dict(assist=assist)


def review_trial(conn, *, run_id, action, rule_id=None, kind=None, text='', is_admin=False, **kwargs):
    row, rules, version = context(conn, **kwargs)
    run = draft_trial_row(conn, row, run_id, user_id=kwargs['user_id'], is_admin=is_admin)
    d = _decision(run)
    if (str(run['skill_version_id']) != str(kwargs['version_id']) or d.get('rules_hash') != rules_hash(rules)
            or d.get('version_hash') != lifecycle.version_fingerprint(version)):
        raise forms.AuthoringFormError('试跑对应的规则或版本已变化，请重新试跑', 409)
    if action == 'complete' and not lifecycle.trial_evidence(run, version_id=kwargs['version_id'],
            rule_hash=rules_hash(rules), version_hash=lifecycle.version_fingerprint(version)):
        raise forms.AuthoringFormError('本次材料或出处还没核清，请处理反馈后重新试跑', 422)
    assist = deepcopy(row.get('assist_json') or {})
    item = next((r for rd in assist.get('trial_rounds', []) for r in rd.get('runs', []) if r['run_id'] == str(run_id)), None)
    if item is None:
        raise forms.AuthoringFormError('请先保存本次试跑记录', 409)
    if action == 'complete':
        item.update(verdict='right', rules_hash=rules_hash(rules), stale=False, reviewed_at=utc_now_iso(),
                    reviewed_revision=row['revision'])
    else:
        nodes = [*rules['inputs'], *rules['calculations'], *rules['checks']]
        if rule_id not in {n['id'] for n in nodes} or kind not in {'source', 'standard', 'missed', 'other'}:
            raise forms.AuthoringFormError('请选择这一项哪里不对', 422)
        annotations = item.setdefault('annotations', [])
        if len(annotations) >= 100:
            raise forms.AuthoringFormError('本次试跑反馈已满，请重新试跑', 422)
        annotations.append(dict(rule_id=rule_id, kind=kind, text=text, at=utc_now_iso()))
        item.update(verdict=None, reviewed_at=None)
    return _write_assist(conn, row, assist)


def replay_input(conn, row, run, version):
    saved = loads_json(run.get('inputs_json'), {}) or {}
    if isinstance(saved.get('general_input'), dict):
        return dict(inputs=saved['general_input'], input_files=saved.get('input_files', []))
    # Reopened drafts may keep the examples but not the previous draft's trial rounds.
    candidates = [row]
    candidates.extend(fetch_all(conn, """SELECT assist_json FROM authoring_form_drafts WHERE owner_user_id=%s
        AND form_draft_id<>%s AND assist_json @> %s::jsonb""", (row['owner_user_id'],row['form_draft_id'],
        json.dumps(dict(trial_rounds=[dict(runs=[dict(run_id=str(run['run_id']))])])))))
    from app.services.skill_run_service import _build_input_text
    for candidate in candidates:
        original = next((r.get('input') for rd in (candidate.get('assist_json') or {}).get('trial_rounds', [])
            for r in rd.get('runs', []) if r['run_id'] == str(run['run_id'])), None)
        if isinstance(original, dict) and isinstance(original.get('inputs'), dict):
            inputs = original['inputs']
            if (all(isinstance(v, str) for v in inputs.values())
                    and _build_input_text(version, inputs) == saved.get('input_text')
                    and original.get('input_files', []) == saved.get('input_files', [])):
                return original
    # Older examples saved the request envelope itself, before canonical snapshots.
    if isinstance(saved.get('inputs'), dict):
        return dict(inputs=saved['inputs'], input_files=saved.get('input_files', []))
    return None


def save_example(conn, *, run_id, label, conclusion, calculations=None, note='', is_admin=False, **kwargs):
    row, rules, version = context(conn, **kwargs)
    run = draft_trial_row(conn, row, run_id, user_id=kwargs['user_id'], is_admin=is_admin)
    d = _decision(run)
    if str(run['skill_version_id']) != str(kwargs['version_id']) or d.get('rules_hash') != rules_hash(rules):
        raise forms.AuthoringFormError('试跑对应的规则已变化，请重新试跑', 409)
    allowed = {o['label'] for o in rules['conclusion']['options']} | {'待人工判断'}
    if conclusion not in allowed:
        raise forms.AuthoringFormError('请选择你认定的等级或建议', 422)
    if calculations is not None and (not set(calculations) <= {n['id'] for n in rules['calculations']}
            or any(v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)) for v in calculations.values())):
        raise forms.AuthoringFormError('请填写有效的关键分数', 422)
    return examples.save_example(conn, form_draft_id=kwargs['form_draft_id'], user_id=kwargs['user_id'], is_admin=is_admin,
        run_id=run_id, label=label, input=loads_json(run.get('inputs_json'), {}) or {}, conclusion=conclusion,
        note=note, calculations=dict(d['calculations'], **(calculations or {})),
        trial_input=replay_input(conn, row, run, version))


def verified_snapshot(conn, example):
    source = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s AND skill_id=%s AND user_id=%s',
                       (example.get('source_run_id'), example['skill_id'], example['owner_user_id']))
    from app.services.patient_record_run_access import bound_run_read_access
    if source and bound_run_read_access(conn, str(source['run_id']), example['owner_user_id'])[1]:
        return None
    snapshot = (loads_json(example['expected_json'], {}) or {}).get('decision_facts')
    try:
        if not source or not snapshot or snapshot.get('sources_verified') is not True or snapshot.get('completed') is not True:
            return None
        if fact_snapshot(_decision(source)) != snapshot:
            return None
    except (forms.AuthoringFormError, ValueError, TypeError, KeyError):
        return None
    return snapshot


def recomputed(conn, example, rules):
    snapshot = verified_snapshot(conn, example)
    if snapshot is None:
        return dict(status='needs_trial', message='没有可核对的材料内容，需要重新试跑')
    expected = loads_json(example['expected_json'], {}) or {}
    result = recompute_example(snapshot, rules, expected.get('conclusion'))
    if result['status'] == 'recomputed':
        baseline = expected.get('calculations', snapshot.get('calculations', {}))
        result['calculations_changed'] = result['result']['calculations'] != baseline
        result['previous_calculations'] = baseline
        result['changed'] = result['conclusion_changed'] or result['calculations_changed']
        # Locate a changed rule against the exact source run's saved rule tree.
        source = fetch_one(conn, 'SELECT output_object_json FROM general_runs WHERE run_id=%s', (example['source_run_id'],))
        old = (loads_json(source['output_object_json'], {}) or {})['decision']['rules']
        changed = []
        for key in ('calculations', 'checks', 'manual', 'inputs'):
            prior = {n['id']: n for n in old[key]}
            changed.extend(n for n in rules[key] if prior.get(n['id']) != n)
        if old['conclusion'] != rules['conclusion']:
            changed.append(dict(id='conclusion', label=rules['conclusion']['label']))
        result['rule_id'] = changed[0]['id'] if changed else 'conclusion'
        result['reason'] = ('修改了' + '、'.join(n['label'] for n in changed[:3]) + '，按当前标准计算得到这个结果。') if changed else '当前计算结果与你原先认定的结果不同。'
    return result


def recompute_examples(conn, **kwargs):
    row, rules, version = context(conn, **kwargs)
    rows = fetch_all(conn, '''SELECT * FROM authoring_examples WHERE skill_id=%s AND owner_user_id=%s
        AND archived_at IS NULL ORDER BY created_at''', (version['skill_id'], kwargs['user_id']))
    projected = []
    for e in rows:
        expected = loads_json(e['expected_json'], {}) or {}
        original = expected.get('trial_input')
        if original is None:
            source = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (e.get('source_run_id'),))
            if source:
                source_version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (source['skill_version_id'],))
                original = replay_input(conn, row, source, source_version or {})
        item = examples._project(e)
        # Comparisons need verdicts and numbers; raw accepted material stays server-side.
        item['expected'] = {k: v for k, v in expected.items() if k not in ('decision_facts', 'trial_input')}
        projected.append(dict(**item, trial_input=original, comparison=recomputed(conn, e, rules)))
    return dict(revision=row['revision'], version_id=kwargs['version_id'], rules_hash=rules_hash(rules), examples=projected)


def accept_example(conn, *, example_id, expected_rules_hash, **kwargs):
    row, rules, version = context(conn, **kwargs)
    if rules_hash(rules) != expected_rules_hash:
        raise forms.AuthoringFormError('规则已经变化，请重新核对对照例子', 409)
    example = fetch_one(conn, '''SELECT * FROM authoring_examples WHERE example_id=%s AND skill_id=%s
        AND owner_user_id=%s AND archived_at IS NULL FOR UPDATE''', (example_id, version['skill_id'], kwargs['user_id']))
    if not example:
        raise forms.AuthoringFormError('example_not_found', 404)
    comparison = recomputed(conn, example, rules)
    if comparison['status'] != 'recomputed':
        raise forms.AuthoringFormError('材料内容需要重新试跑，不能直接改用结果', 409)
    expected = dict(loads_json(example['expected_json'], {}) or {})
    expected.update(conclusion=comparison['result']['conclusion']['label'], calculations=comparison['result']['calculations'],
                    accepted_rules_hash=rules_hash(rules))
    saved = fetch_one(conn, 'UPDATE authoring_examples SET expected_json=%s WHERE example_id=%s RETURNING *',
                      (Jsonb(expected), example_id))
    conn.commit()
    return examples._project(saved)
