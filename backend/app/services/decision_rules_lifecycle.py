"""Host-owned authoring/version boundary for decision files; never calls a model.

PR3 writes decision_trial evidence into general_runs.trace_json. Until that
host calculation exists, a model's conclusion cannot qualify a rules trial.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from app.services.decision_rules import rules_hash, validate
from app.services.decision_rules.common import data, EXECUTOR_VERSION

RULE_PATH = 'rules/decision.json'
SUPPORTED_SCHEMAS = frozenset({'decision/v1'})
# 1.3 adds ref-valued selects; existing 1.2 literal-only packages remain readable.
SUPPORTED_EXECUTORS = frozenset({EXECUTOR_VERSION, 'decision-executor/1.2.0'})


def canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def questions_hash(questions):
    return hashlib.sha256(canonical_json([q.model_dump() if hasattr(q, 'model_dump') else q for q in questions]).encode()).hexdigest()


def chapters(form):
    """Match the author's visible chapters; bind reviews to content, not revision.

    Referenced nodes are included so changing a shared fact also invalidates the
    chapters that use it. A reverted edit cannot resurrect a deleted review.
    """
    if not form.decision:
        return []
    from app.services.decision_rules.common import references
    d = data(form.decision)
    groups, lookup = {}, {}
    for key in ('inputs', 'calculations', 'checks', 'manual'):
        for node in d[key]:
            name = node.get('group') or ('需要核对的资料' if key == 'inputs' else
                '哪些情况需要人工判断' if key == 'manual' else '评分办法')
            groups.setdefault(name, []).append(node)
            lookup[node['id']] = node
    groups.setdefault('哪些情况需要人工判断', [])
    groups.setdefault('最后怎样给建议', []).append(dict(d['conclusion'], id='conclusion'))
    result = []
    for name, nodes in groups.items():
        dependencies, pending = {}, list(references(nodes))
        while pending:
            root = pending.pop().split('.')[0]
            if root not in dependencies and root in lookup:
                dependencies[root] = lookup[root]
                pending.extend(references(lookup[root]))
        content = dict(nodes=nodes, dependencies=dependencies)
        digest = hashlib.sha256(canonical_json(content).encode()).hexdigest()
        result.append(dict(id=name, content_hash=digest,
            reviewed=form.decision_chapter_reviews.get(name) == digest))
    return result


def retained_chapter_reviews(old, form):
    previous = {c['id']: c['content_hash'] for c in chapters(old) if c['reviewed']}
    return {c['id']: c['content_hash'] for c in chapters(form)
            if previous.get(c['id']) == c['content_hash']}


def confirmation_valid(form):
    c = form.decision_confirmation
    return bool(form.decision and c and c.rules_hash == rules_hash(form.decision)
                and c.questions_hash == questions_hash(form.questions)
                and all(chapter['reviewed'] for chapter in chapters(form))
                and not any(q.status != 'answered' for q in form.questions))


def validation(form):
    return validate(form.decision) if form.decision else dict(valid=True, errors=[], hints=[])


def require_confirmed(form):
    if form.decision is not None and (not validation(form)['valid'] or not confirmation_valid(form)):
        raise ValueError('请先处理评分规则中的问题，并确认当前评分规则')
    if form.decision is None and form.questions:
        raise ValueError('请先补上评分规则并处理待确认问题')


def compile_rules(form, spec):
    require_confirmed(form)
    from app.services.decision_input_fields import merge_schema
    if form.decision or any(f.get('decision_input') for f in (spec.get('input_schema') or {}).get('fields', [])):
        spec['input_schema'] = merge_schema(spec.get('input_schema'), data(form.decision) if form.decision else None)
    if not form.decision:
        spec.get('output_schema', {}).pop('decision_rules', None)
        spec['bundle_files'] = [f for f in spec.get('bundle_files', []) if f['path'] != RULE_PATH]
        return
    # The only editable rules live in the bundle, never in prose/config/audit.
    spec['bundle_files'] = [f for f in spec.get('bundle_files', []) if f['path'] != RULE_PATH]
    spec['bundle_files'].append(dict(path=RULE_PATH, content=canonical_json(data(form.decision))))
    spec.setdefault('output_schema', {})['decision_rules'] = dict(schema_version=form.decision.schema_version,
        path=RULE_PATH, sha256=rules_hash(form.decision), executor_version=EXECUTOR_VERSION)


def authoring_proof(form):
    if not form.decision:
        return None
    require_confirmed(form)
    return dict(questions=[q.model_dump() for q in form.questions], confirmation=form.decision_confirmation.model_dump())


def _object(value):
    return json.loads(value) if isinstance(value, str) else value or {}


def declaration(version):
    output = _object(version.get('output_schema') or version.get('output_schema_json'))
    config = _object(version.get('skill_config') or version.get('skill_config_json'))
    if output.get('decision_rules') is not None and config.get('decision_rules') is not None:
        raise ValueError('请只保留一处评分规则文件声明')
    rule = output.get('decision_rules', config.get('decision_rules'))
    if rule is None:
        return None
    from app.schemas.decision_declaration import DecisionRulesDeclaration
    try:
        rule = DecisionRulesDeclaration.model_validate(rule).model_dump()
    except ValueError as exc:
        raise ValueError('评分规则声明不完整，请重新生成技能版本') from exc
    if rule['schema_version'] not in SUPPORTED_SCHEMAS or rule['executor_version'] not in SUPPORTED_EXECUTORS:
        raise ValueError('当前执行器不支持这个评分规则版本，请升级执行器后再运行')
    if rule['path'] != RULE_PATH:
        raise ValueError('评分规则文件位置不正确')
    return rule


def verify_file(version, payload):
    rule = declaration(version)
    if rule is None:
        if payload is not None:
            raise ValueError('技能包包含评分规则，但缺少评分规则声明')
        return None
    try:
        obj = json.loads(payload)
        if rule['executor_version'] != EXECUTOR_VERSION and any(
                isinstance(row.get('value'), dict) for node in obj.get('calculations', [])
                if node.get('op') == 'select' for row in node.get('rows', [])):
            raise ValueError('按条件取分需要新版执行器声明')
        if obj.get('schema_version') != rule['schema_version'] or rules_hash(obj) != rule['sha256']:
            raise ValueError('hash')
        canonical = canonical_json(data(obj)).encode('utf-8')
        if (payload.encode('utf-8') if isinstance(payload, str) else payload) != canonical:
            raise ValueError('noncanonical')
        if not validate(obj)['valid']:
            raise ValueError('invalid')
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError('评分规则文件缺失、已改变或校验未通过，请重新生成技能版本') from exc
    return data(obj)


def with_rule_declaration(version_declarations, output_schema, input_schema=None):
    """Preserved-runtime edits change only the rule pointer, keeping other settings."""
    from copy import deepcopy
    result = deepcopy(version_declarations)
    old = declaration(result)
    new = (output_schema or {}).get('decision_rules')
    if old is None and new is None:
        return result
    result.setdefault('output_schema', {}).pop('decision_rules', None)
    result.setdefault('skill_config', {}).pop('decision_rules', None)
    if new is not None:
        result['output_schema']['decision_rules'] = deepcopy(new)
    if input_schema is not None:
        result['input_schema'] = deepcopy(input_schema)
    declaration(result)
    return result


def read_bundle_rules(version):
    rule = declaration(version)
    root = version.get('bundle_root_path')
    payload = None
    if root:
        root = Path(root).resolve()
        path = root / RULE_PATH
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError('评分规则文件位置不正确')
        if path.is_file():
            payload = path.read_bytes()
    return verify_file(version, payload)


def compile_input_schema(version, schema):
    """Version creation/import also compiles user fields from the verified rule file."""
    if declaration(version) is None:
        return schema
    from app.services.decision_input_fields import merge_schema
    return merge_schema(schema, read_bundle_rules(version))


def read_version_rules(conn, *, skill_id, version_id):
    """Exact immutable snapshot only; never falls back to latest/live bundle."""
    from app.core.database import fetch_one
    from app.services.skill_snapshot_service import _version_snapshot_dir, get_version_snapshot
    row = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s', (skill_id, version_id))
    if not row:
        raise ValueError('找不到这个技能版本')
    if declaration(row) is None:
        return None
    manifest = get_version_snapshot(skill_id, version_id)
    root = _version_snapshot_dir(skill_id, version_id)
    if not manifest or manifest.get('skill_id') != skill_id or manifest.get('version_id') != version_id:
        raise ValueError('这个版本的评分规则快照不存在或不匹配')
    frozen_output = root / 'source' / 'output_schema.json'
    if not frozen_output.is_file():
        raise ValueError('这个版本的评分规则快照不完整')
    frozen_config = root / 'source' / 'skill_config.json'
    frozen = dict(output_schema=json.loads(frozen_output.read_bytes()),
        skill_config=json.loads(frozen_config.read_bytes()) if frozen_config.is_file() else {}, bundle_root_path=str(root / 'bundle'))
    if declaration(frozen) != declaration(row):
        raise ValueError('这个版本的评分规则与快照不一致')
    entries = {f['path']: f for f in manifest.get('bundle_files', [])}
    path = root / 'bundle' / RULE_PATH
    if not path.is_file() or RULE_PATH not in entries or hashlib.sha256(path.read_bytes()).hexdigest() != entries[RULE_PATH]['sha256']:
        raise ValueError('这个版本的评分规则快照文件不完整或已改变')
    return read_bundle_rules(frozen)


def version_fingerprint(version):
    """Bind trial evidence to candidate content as well as its exact version id."""
    values = {key: _object(version.get(key) or version.get(key + '_json'))
              for key in ('input_schema', 'output_schema', 'skill_config')}
    for key in ('tool_runtime_tools', 'agent_policy', 'evidence_convergence'):
        values[key] = _object(version.get(key) or version.get(key + '_json'))
    for key in ('logic_notes', 'runtime_mode', 'execution_protocol'):
        values[key] = version.get(key) or ''
    meta = _object(version.get('authoring_meta') or version.get('authoring_meta_json'))
    values['bundle_digest'] = (meta.get('bundle_assets') or {}).get('result_digest')
    if 'reference_basis' in meta:
        from app.services.skill_reference_scope_service import candidate
        values['reference_basis_hash'] = candidate(version)['hash']
    return hashlib.sha256(canonical_json(values).encode()).hexdigest()


def trial_evidence(run, *, version_id, rule_hash, version_hash):
    """PR3 contract: host-frozen calculation, actual material and verified sources.

    This key must be written by the host, never accepted from public requests.
    Examples additionally compare the host conclusion to expected_json.
    """
    try:
        trace = _object(run.get('trace_json'))
    except ValueError:
        return False
    if not isinstance(trace, dict):
        return False
    proof = trace.get('decision_trial') or {}
    if not isinstance(proof, dict):
        return False
    from app.services.common_result_exit_service import verify_submission
    from app.services.decision_runtime_service import fact_snapshot
    try:
        obj = _object(run.get('output_object_json'))
        decision = obj.get('decision') if isinstance(obj, dict) else None
        if (not isinstance(decision, dict) or decision.get('rules_hash') != rule_hash
                or decision.get('version_hash') != version_hash or not decision.get('completed')
                or decision.get('sources_verified') is not True or decision.get('actual_material') is not True
                or (decision.get('conclusion') or {}).get('label') != proof.get('conclusion')
                or proof.get('fact_snapshot') != fact_snapshot(decision)
                or not verify_submission(dict(output=run.get('output'), output_object=obj, trace=trace),
                    run_id=str(run.get('run_id')), version_id=version_id)):
            return False
        return (str(run.get('skill_version_id')) == str(version_id) and run.get('status') == 'success' and run.get('run_purpose') == 'studio_eval'
                and proof.get('schema_version') == 'decision_trial/v1'
                and proof.get('rules_hash') == rule_hash and proof.get('version_hash') == version_hash and proof.get('executor_version') == EXECUTOR_VERSION
                and proof.get('actual_material') is True and proof.get('sources_verified') is True
                and proof.get('completed') is True and bool(run.get('input_text') or _object(run.get('inputs_json')) or _object(run.get('input_files_json'))))
    except (ValueError, TypeError, KeyError, AttributeError):
        return False


def publish_gate(conn, version):
    """All publisher paths share this predicate via assert_child_completion_contract."""
    from app.core.database import fetch_one, fetch_all
    from app.schemas.authoring_form import DecisionQuestion, DecisionConfirmation
    rule = declaration(version)
    if rule is None:
        # Reject an undeclared file as well; it must never become a hidden rule source.
        read_bundle_rules(version)
        return dict(ready=True, items=[])
    items = []
    def check(code, passed, message):
        items.append(dict(code=code, passed=bool(passed), message=message))
    try:
        read_bundle_rules(version)
        valid = True
    except ValueError:
        valid = False
    check('rules_valid', valid, '分数范围和等级划分没有重复或遗漏' if valid else '评分规则有问题，请回到第③步修改')
    meta = _object(version.get('authoring_meta') or version.get('authoring_meta_json'))
    proof = (meta.get('form_source') or {}).get('decision_authoring') or {}
    try:
        questions = [DecisionQuestion.model_validate(q) for q in proof['questions']]
        c = DecisionConfirmation.model_validate(proof['confirmation'])
        confirmed = c.rules_hash == rule['sha256'] and c.questions_hash == questions_hash(questions)
        answered = all(q.status == 'answered' for q in questions)
    except (ValueError, KeyError, TypeError):
        confirmed, answered = False, False
    check('rules_confirmed', confirmed, '评分规则已确认' if confirmed else '请先确认当前评分规则')
    check('questions_answered', answered, '评分规则中的问题已处理' if answered else '还有评分规则问题没有回答，请回到第③步确认')
    vid, sid = str(version.get('skill_version_id') or ''), str(version.get('skill_id') or '')
    rows = fetch_all(conn, 'SELECT * FROM authoring_form_drafts WHERE generation_json @> %s::jsonb',
                     (canonical_json({'generations': [{'apply_result': {'version_id': vid}}]}),)) if vid else []
    accepted = []
    for draft in rows:
        for round in (draft.get('assist_json') or {}).get('trial_rounds', []):
            if round.get('version_id') != vid:
                continue
            for r in round.get('runs', []):
                if r.get('verdict') != 'right' or r.get('stale') or r.get('rules_hash') != rule['sha256']:
                    continue
                run = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s AND skill_id=%s AND skill_version_id=%s AND user_id=%s',
                                (r['run_id'], sid, vid, draft['owner_user_id']))
                if run and trial_evidence(run, version_id=vid, rule_hash=rule['sha256'], version_hash=version_fingerprint(version)) and _reference_trial_matches(conn, version, run):
                    accepted.append(run)
    release = meta.get('content_release') or {}
    if release and vid:
        item = fetch_one(conn, '''SELECT * FROM content_deployment_items WHERE import_id=%s AND asset_key=%s''',
            (release.get('deployment_id'), release.get('asset_key')))
        review = _object((item or {}).get('proof_refs_json'))
        from app.services.content_deployment_service import _general_reviewer
        if (review.get('result_correct') is True and review.get('reviewer_user_id')
                and review.get('skill_version_id') == vid and _general_reviewer(conn, review['reviewer_user_id'])):
            run = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s AND skill_id=%s AND skill_version_id=%s AND user_id=%s',
                (review.get('run_id'), sid, vid, review.get('run_user_id') or _object(item['target_refs_json']).get('owner_user_id')))
            if run and trial_evidence(run, version_id=vid, rule_hash=rule['sha256'], version_hash=version_fingerprint(version)) and _reference_trial_matches(conn, version, run):
                from app.services.content_deployment_service import _verify_general_run
                try:
                    _verify_general_run(conn, item, _object(item['target_refs_json']), run['run_id'])
                    accepted.append(run)
                except ValueError:
                    pass
    check('actual_trial_confirmed', accepted, '已用实际材料试跑并核对' if accepted else '请用当前版本和实际材料试跑，再核对结果')
    examples = fetch_all(conn, """SELECT * FROM authoring_examples WHERE skill_id=%s AND archived_at IS NULL
        AND NOT (input_json ? 'workspace_review')""", (sid,)) if sid else []
    mismatches = []
    for example in examples:
        runs = fetch_all(conn, 'SELECT * FROM general_runs WHERE skill_id=%s AND skill_version_id=%s AND user_id=%s',
                         (sid, vid, example['owner_user_id']))
        runs = [r for r in runs if _object(r.get('inputs_json')) == example['input_json']]
        expected = _object(example['expected_json']).get('conclusion')
        snapshot = _object(example['expected_json']).get('decision_facts')
        if snapshot is not None and valid:
            from app.services.decision_trial_authoring_service import recomputed
            comparison = recomputed(conn, example, read_bundle_rules(version))
            if comparison['status'] != 'recomputed' or comparison['changed']:
                mismatches.append(str(example['example_id']))
            continue
        if not expected or not any(trial_evidence(r, version_id=vid, rule_hash=rule['sha256'], version_hash=version_fingerprint(version))
                and _object(r['trace_json'])['decision_trial'].get('conclusion') == expected for r in runs):
            mismatches.append(str(example['example_id']))
    check('examples_match', not mismatches, '对照例子与原先认定一致' if not mismatches else '对照例子有变化或还没核对，请先处理')
    return dict(ready=all(i['passed'] for i in items), items=items, mismatched_example_ids=mismatches)


def _reference_trial_matches(conn, version, run):
    from app.services.skill_reference_scope_service import candidate, trial_doc_ids
    basis = candidate(version)
    if basis is None:
        return True
    try:
        return trial_doc_ids(conn, run_id=run['run_id'], user_id=run['user_id'],
            skill_id=run['skill_id'], version_id=run['skill_version_id']) == [m['doc_id'] for m in basis['members'] if m['enabled']]
    except ValueError:
        return False


def assert_publish_ready(conn, version):
    gate = publish_gate(conn, version)
    if not gate['ready']:
        raise ValueError('；'.join(i['message'] for i in gate['items'] if not i['passed']))
    return gate
