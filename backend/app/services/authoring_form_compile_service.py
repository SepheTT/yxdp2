"""Thin form compilation into the existing formal candidate/apply owners.

PG owns inputs and stable generation anchors; Redis alone owns session CAS/lease.
No form model writes prose/config, and no new execution/publication path exists.
"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path, PurePosixPath
import re
from uuid import uuid4

from psycopg.types.json import Jsonb

from app.core.database import fetch_one
from app.core.storage import resolve_file_reference_path
from app.schemas.authoring_form import AuthoringFormInput, parse_form
from app.services import authoring_form_service as forms
from app.services import general_authoring_session_service as sessions
from app.services import general_authoring_service as apply_owner
from app.services.authoring_form_assembler import (
    ASSEMBLER_VERSION, SECTIONS, assemble_body, assemble_form_candidate,
    form_candidate_hash, form_choices, safe_asset_path, serialize_form_skill_md,
)
from app.services.general_authoring_draft_store import GeneralAuthoringDraftStore, DraftNotFound, DraftConflict
from app.services.library_file_service import get_file_or_raise
from app.services.skill_brief import digest, make_brief, route_errors, choice_errors

NOTICE = '当前未发现平台硬限制，请核对检查项并试跑。'
BINARY_SUFFIXES = {'.pdf', '.docx', '.xlsx', '.pptx', '.zip', '.png', '.jpg', '.jpeg', '.gif'}
RULES = {
    'form_catalog_unavailable': ('暂时无法核对，请稍后重试。', 'runtime_capability_catalog_service.build_runtime_capability_catalog'),
    'form_email_unavailable': ('平台当前没有可用的邮件发送操作；请改成结果下载后人工发送，或由管理员接入后再核对。', 'authoring_form_compile_service.operation_requirements'),
    'form_his_unavailable': ('当前没有可用的所需院内取数操作；请上传所需材料，或由管理员接入后再核对。', 'authoring_form_compile_service.operation_requirements'),
    'form_binary_directory_dependency': ('文件保存在文件库，尚未进入目录；请改用文本文件或专业编辑。', 'authoring_form_compile_service.read_assets'),
    'form_table_checks_required': ('请先整理并核对逐项检查清单。', 'skill_brief.table_check_declaration'),
    'form_required_field': ('请填写用途、输入、输出，并确认能力名称。', 'authoring_form_compile_service.prepare_form'),
    'form_contract_unavailable': ('当前选择不满足现有输入或结果合同，请调整选择后重新核对。', 'skill_brief.make_brief'),
}


def issue(code, keys, asset_id=None):
    message, owner = RULES[code]
    return dict(code=code, field_keys=keys, asset_id=asset_id, message_template=message, owner_ref=owner)


def operation_requirements(form, catalog):
    """Only whole affirmative execution clauses prove a known demand.

    A nonempty operations inventory requires human binding/qualification, never
    guessing from a display label. Missing inventory is uncertainty, not absence.
    """
    issues, notices = [], []
    ops = catalog.get('operations', {}).get('connections')
    for key, _ in SECTIONS:
        for clause in re.split(r'[。；\r\n]', getattr(form, key)):
            code = None
            if re.fullmatch(r'\s*(?:请)?自动发送(?:结果|报告)?(?:到|至)?(?:电子)?邮件\s*', clause):
                code = 'form_email_unavailable'
            elif re.fullmatch(r'\s*(?:请)?自动从HIS(?:获取|读取|提取)(?:病历|数据|资料)\s*', clause, re.I):
                code = 'form_his_unavailable'
            if code:
                if ops == []:
                    issues.append(issue(code, [key]))
                else:
                    notices.append('这项需求需人工核对：请在专业模式绑定并核对所需操作。')
            elif re.search(r'邮件|HIS', clause, re.I):
                notices.append('这项需求需人工核对。')
    return issues, list(dict.fromkeys(notices))


def read_assets(conn, form, *, user_id, is_admin):
    bundle, external, errors, seen = [], [], [], set()
    from app.api.v1.library import _ALLOWED_SCRIPT_EXTENSIONS
    for asset in form.assets:
        row = get_file_or_raise(conn, file_id=asset.file_id, user_id=user_id, is_admin=is_admin)
        name = row['original_name']
        path = safe_asset_path(name, asset.role)
        if path.lower() in seen:
            raise forms.AuthoringFormError('form_duplicate_asset_path')
        seen.add(path.lower())
        try:
            # Read complete bytes, never the truncated/loosely decoded preview.
            content_bytes = resolve_file_reference_path(row).read_bytes()
        except (OSError, ValueError) as exc:
            raise forms.AuthoringFormError('form_asset_unavailable') from exc
        suffix = PurePosixPath(name).suffix.lower()
        try:
            content = content_bytes.decode('utf-8')
            # UTF-8-decodable container/binary bytes are still not text assets.
            if '\x00' in content or suffix in BINARY_SUFFIXES:
                raise UnicodeError()
        except UnicodeError:
            external.append(dict(file_id=asset.file_id, role=asset.role, name=name,
                                 status='library_only', message='保存在文件库，尚未进入目录'))
            if asset.role in {'script', 'readme'}:
                errors.append(issue('form_binary_directory_dependency', ['assets'], asset.file_id))
            # Only a literal bundle path dependency is a hard fact; do not infer it.
            dependency_fields = [key for key, _ in SECTIONS if any(re.match(
                r'\s*(?:请|必须|需要)?(?:读取|打开|使用|加载)\s*[`“「\"\']?' + re.escape(path), clause)
                for clause in re.split(r'[。；\r\n]', getattr(form, key)))]
            if dependency_fields:
                errors.append(issue('form_binary_directory_dependency', dependency_fields, asset.file_id))
            continue
        if asset.role == 'script' and suffix not in _ALLOWED_SCRIPT_EXTENSIONS:
            raise forms.AuthoringFormError('form_script_extension_invalid')
        bundle.append(dict(path=path, content=content))
    if 'readme.md' not in seen:
        bundle.append(dict(path='README.md', content='# 使用说明\n\n## 输入\n' + form.input + '\n\n## 输出\n' + form.output))
    apply_owner._validate_bundle_files(bundle)
    # The primary file participates in the importer's total budget too.
    if len(serialize_form_skill_md(form.name, assemble_body(form)).encode('utf-8')) > 262144:
        raise forms.AuthoringFormError('bundle_file_too_large')
    if sum(len(f['content'].encode('utf-8')) for f in bundle) + len(serialize_form_skill_md(form.name, assemble_body(form)).encode('utf-8')) > 1048576:
        raise forms.AuthoringFormError('bundle_too_large')
    return bundle, external, errors



def assert_text_baseline(conn, base):
    """The professional projection skips binary; forms must refuse that loss."""
    if not base:
        return
    from app.services.skill_service import _resolve_version_bundle_root
    row = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                    (base['skill_id'], base['version_id']))
    if not row:
        raise forms.AuthoringFormError('base_version_conflict', 409)
    root = _resolve_version_bundle_root(conn, row)
    if not root or not Path(root).is_dir():
        raise forms.AuthoringFormError('form_baseline_unavailable', 409)
    for path in Path(root).rglob('*'):
        if path.is_symlink():
            raise forms.AuthoringFormError('form_binary_inheritance_unavailable', 409)
        if not path.is_file():
            continue
        try:
            text = path.read_bytes().decode('utf-8')
            if path.suffix.lower() in BINARY_SUFFIXES or '\x00' in text:
                raise UnicodeError()
        except UnicodeError as exc:
            raise forms.AuthoringFormError('form_binary_inheritance_unavailable', 409) from exc
        except OSError as exc:
            raise forms.AuthoringFormError('form_baseline_unavailable', 409) from exc

def _generation(row, revision):
    return next((g for g in (row.get('generation_json') or {}).get('generations', []) if g['source_revision'] == revision), None)


def _persist(conn, *, form_draft_id, user_id, generation, state=None):
    row = fetch_one(conn, 'SELECT * FROM authoring_form_drafts WHERE form_draft_id=%s AND owner_user_id=%s FOR UPDATE',
                    (form_draft_id, user_id))
    data = deepcopy(row.get('generation_json') or {'generations': []})
    data['generations'] = [g for g in data['generations'] if g['source_revision'] != generation['source_revision']] + [generation]
    conn.execute('''UPDATE authoring_form_drafts SET generation_json=%s,
        state=CASE WHEN revision=%s AND state<>'archived' THEN %s ELSE state END,updated_at=now()
        WHERE form_draft_id=%s AND owner_user_id=%s''',
        (Jsonb(data), generation['source_revision'], state or row['state'], form_draft_id, user_id))
    conn.commit()


def _existing(conn, generation, *, user_id, is_admin):
    if generation.get('base'):
        return apply_owner._find_existing_revise_apply(conn, draft_id=generation['session_id'],
            skill_id=generation['base']['skill_id'], user_id=user_id, is_admin=is_admin)
    return apply_owner._find_existing_apply(conn, draft_id=generation['session_id'], user_id=user_id)


def _result(conn, generation, *, user_id, is_admin):
    # Always read the formal PG version, including after a lost response/Redis TTL.
    result = _existing(conn, generation, user_id=user_id, is_admin=is_admin)
    mode = generation.get('source_form', {}).get('mode', 'ability')
    return {**result, **apply_owner._editor_contract('workflow' if mode == 'workflow' else 'skill',
        result['skill_id'], result['version_id'], 'general_workflow_v2' if mode == 'workflow' else '', is_admin=is_admin)} if result else None


def project_generation(g):
    if not g or not g.get('prepared_hash'):
        return None
    return {k: deepcopy(g.get(k)) for k in ('source_revision', 'source_hash', 'assembler_version', 'prepared_hash',
        'catalog_revision', 'checks', 'checks_status', 'checks_error', 'checks_review_hash', 'issues', 'notices',
        'preview', 'external_assets', 'candidate', 'apply_result', 'preview_run_id',
        'workflow_cards', 'step_node_map', 'projection', 'warnings')}


def deterministic_form_checks(form, catalog, resources, *, bundle, asset_errors, checks=None):
    """Shared current owner predicates; no AI analysis or persistent writes."""
    errors = list(asset_errors)
    missing = [k for k in ('purpose', 'input', 'output') if not getattr(form, k).strip()]
    if not form.name.strip() or form.name == '未命名能力':
        missing.append('name')
    if missing:
        errors.append(issue('form_required_field', missing))
    brief = make_brief(assemble_body(form), form_choices(form), catalog, resources=resources)
    if brief['platform_gaps']:
        errors.append(issue('form_contract_unavailable', ['processing']))
    operation_errors, notices = operation_requirements(form, catalog)
    errors += operation_errors
    candidate = None
    if checks is not None:
        if form.processing == 'table' and not checks:
            errors.append(issue('form_table_checks_required', ['checks']))
        if not errors:
            candidate = assemble_form_candidate(form, checks=checks, bundle_files=bundle, resources=resources)
            if form.processing != 'material':
                brief = make_brief(assemble_body(form), form_choices(form), catalog, resources=resources, table_checks=checks)
                if choice_errors(brief, candidate):
                    errors.append(issue('form_contract_unavailable', ['processing']))
    return errors, notices, brief, candidate


def prepare_form(conn, *, form_draft_id, expected_revision, user_id, is_admin=False,
                 retry_checks=False, no_concern_reference_check_ids=None, llm_client=None):
    row = forms._owned(conn, form_draft_id, user_id)
    if parse_form(row['form_json']).mode == 'workflow':
        from app.services.workflow_form_service import prepare_workflow_form
        return prepare_workflow_form(conn, form_draft_id=form_draft_id, expected_revision=expected_revision,
            user_id=user_id, is_admin=is_admin)
    row = forms._owned(conn, form_draft_id, user_id)
    if row['revision'] != expected_revision or row['state'] == 'archived':
        raise forms.AuthoringFormError('form_revision_conflict', 409)
    form = AuthoringFormInput.model_validate(row['form_json'])
    forms.validate_file_references(conn, form, user_id=user_id, is_admin=is_admin)
    try:
        catalog = sessions._brief_catalog(conn, user_id=user_id, is_admin=is_admin)
    except Exception:
        conn.rollback()
        return dict(source_revision=expected_revision, checks=[], issues=[issue('form_catalog_unavailable', ['processing'])])
    # Short PG reservation precedes any session creation/model work.
    row = fetch_one(conn, 'SELECT * FROM authoring_form_drafts WHERE form_draft_id=%s AND owner_user_id=%s FOR UPDATE', (form_draft_id, user_id))
    if row['revision'] != expected_revision or row['state'] == 'archived':
        raise forms.AuthoringFormError('form_revision_conflict', 409)
    generation = _generation(row, expected_revision)
    old = [g for g in (row.get('generation_json') or {}).get('generations', []) if g['source_revision'] < expected_revision and g.get('started')]
    base = None
    if old:
        previous = max(old, key=lambda g: g['source_revision'])
        base = _result(conn, previous, user_id=user_id, is_admin=is_admin)
        if not base and not previous.get('failed'):
            raise forms.AuthoringFormError('form_previous_generation_pending', 409)
        previous_form = AuthoringFormInput.model_validate(previous['source_form'])
        if base and previous_form.basis_file_ids != form.basis_file_ids:
            raise forms.AuthoringFormError('resource_change_requires_new_object', 409)
        if base and previous.get('external_assets'):
            raise forms.AuthoringFormError('form_binary_inheritance_unavailable', 409)
        base = {k: base[k] for k in ('skill_id', 'version_id')} if base else None
        assert_text_baseline(conn, base)
    if generation and generation.get('started') and not generation.get('failed'):
        conn.commit()
        return project_generation(generation)
    if not generation:
        generation = dict(source_revision=expected_revision, source_hash=digest(form.model_dump()), source_form=form.model_dump(),
            assembler_version=ASSEMBLER_VERSION, session_id='gas_' + uuid4().hex,
            request_id=str(uuid4()), apply_request_id=str(uuid4()), base=base)
        _persist(conn, form_draft_id=form_draft_id, user_id=user_id, generation=generation)
    else:
        conn.commit()
    resources = apply_owner._resolve_resources(conn, resources=[dict(file_id=f, role='reference') for f in form.basis_file_ids], user_id=user_id, is_admin=is_admin)
    bundle, external, asset_errors = read_assets(conn, form, user_id=user_id, is_admin=is_admin)
    checks, status, checks_error = generation.get('checks') or [], generation.get('checks_status', 'empty'), None
    if form.checks.strip() and (retry_checks or not generation.get('checks_status')):
        try:
            resolved = sessions._resolve_route(conn)
            route = sessions.route_provenance(conn, resolved)
            checks = sessions.organize_checks(conn, dict(session_id=generation['session_id'], authoring_model_provenance=route),
                                              raw=form.checks, user_id=user_id, llm_client=llm_client)
            status = 'organized'
        except Exception:
            checks, status, checks_error = [], 'failed', '检查项整理失败，原文已保留；可重试或只核对原文。'
    if no_concern_reference_check_ids is not None:
        if not set(no_concern_reference_check_ids) <= {c['check_id'] for c in checks}:
            raise forms.AuthoringFormError('form_check_selection_invalid')
        for c in checks:
            c['no_concern_basis_roles'] = ['object_original', 'reference_original'] if c['check_id'] in no_concern_reference_check_ids else ['object_original']
    errors, notices, brief, candidate = deterministic_form_checks(form, catalog, resources,
        bundle=bundle, asset_errors=asset_errors, checks=checks)
    generation.update(catalog_revision=catalog['catalog_revision'], route=brief['route'], checks=checks,
        checks_status=status, checks_error=checks_error, issues=errors, notices=notices + [NOTICE],
        external_assets=external, candidate=candidate,
        preview=dict(body=assemble_body(form), skill_md=serialize_form_skill_md(form.name, assemble_body(form)), bundle_files=bundle),
        checks_review_hash=digest(dict(raw=form.checks, checks=checks, status=status)))
    generation['prepared_hash'] = digest({k: generation[k] for k in ('source_hash', 'assembler_version', 'catalog_revision',
        'checks_review_hash', 'candidate', 'external_assets', 'issues')})
    # A competing prepare may finish first. Never replace a started generation.
    row = fetch_one(conn, 'SELECT * FROM authoring_form_drafts WHERE form_draft_id=%s AND owner_user_id=%s FOR UPDATE', (form_draft_id, user_id))
    current = _generation(row, expected_revision)
    if row['revision'] != expected_revision:
        raise forms.AuthoringFormError('form_revision_conflict', 409)
    if current.get('started') and not current.get('failed'):
        conn.commit()
        return project_generation(current)
    _persist(conn, form_draft_id=form_draft_id, user_id=user_id, generation=generation, state='generated' if candidate and not errors else 'editing')
    return project_generation(generation)


def generate_form(conn, *, form_draft_id, expected_revision, prepared_hash, checks_review_hash,
                  user_id, is_admin=False, review_mode='organized', store=None):
    row = forms._owned(conn, form_draft_id, user_id)
    if parse_form(row['form_json']).mode == 'workflow':
        from app.services.workflow_form_service import generate_workflow_form
        return generate_workflow_form(conn, form_draft_id=form_draft_id, expected_revision=expected_revision,
            prepared_hash=prepared_hash, checks_review_hash=checks_review_hash, user_id=user_id,
            is_admin=is_admin, store=store)
    store = store or GeneralAuthoringDraftStore()
    row = forms._owned(conn, form_draft_id, user_id)
    if row['revision'] != expected_revision or row['state'] == 'archived':
        raise forms.AuthoringFormError('form_revision_conflict', 409)
    g = _generation(row, expected_revision)
    if not g or not g.get('prepared_hash'):
        raise forms.AuthoringFormError('form_prepare_required', 409)
    if g['prepared_hash'] != prepared_hash or g['checks_review_hash'] != checks_review_hash:
        raise forms.AuthoringFormError('form_review_required', 409)
    if g['checks_status'] == 'failed' and review_mode != 'raw_only':
        raise forms.AuthoringFormError('form_review_required', 409)
    existing = _result(conn, g, user_id=user_id, is_admin=is_admin)
    if existing:
        g['apply_result'] = existing
        _persist(conn, form_draft_id=form_draft_id, user_id=user_id, generation=g, state='applied')
        return existing
    assert_text_baseline(conn, g['base'])
    form = AuthoringFormInput.model_validate(row['form_json'])
    if digest(form.model_dump()) != g['source_hash']:
        raise forms.AuthoringFormError('form_source_changed', 409)
    forms.validate_file_references(conn, form, user_id=user_id, is_admin=is_admin)
    try:
        catalog = sessions._brief_catalog(conn, user_id=user_id, is_admin=is_admin)
    except Exception as exc:
        raise forms.AuthoringFormError('form_catalog_unavailable', 503) from exc
    if catalog['catalog_revision'] != g['catalog_revision']:
        raise forms.AuthoringFormError('form_catalog_changed', 409)
    resources = apply_owner._resolve_resources(conn, resources=[dict(file_id=f, role='reference') for f in form.basis_file_ids], user_id=user_id, is_admin=is_admin)
    bundle, external, errors = read_assets(conn, form, user_id=user_id, is_admin=is_admin)
    errors, _, _, candidate = deterministic_form_checks(form, catalog, resources,
        bundle=bundle, asset_errors=errors, checks=g['checks'])
    if errors:
        raise forms.AuthoringFormError('form_platform_issues', 422, detail=dict(code='form_platform_issues', issues=errors))
    if form.processing == 'table' and review_mode == 'raw_only':
        raise forms.AuthoringFormError('form_table_checks_required')
    if not g.get('candidate'):
        raise forms.AuthoringFormError('form_prepare_required', 409)
    if form_candidate_hash(candidate) != form_candidate_hash(g['candidate']) or external != g['external_assets']:
        raise forms.AuthoringFormError('form_source_changed', 409)
    source = dict(form_draft_id=form_draft_id, source_revision=expected_revision, source_hash=g['source_hash'],
        assembler_version=ASSEMBLER_VERSION, processing=form.processing, choices=form_choices(form),
        candidate_hash=form_candidate_hash(candidate), checks_source=g['checks_status'] if review_mode != 'raw_only' else 'raw_only',
        checks_review_hash=checks_review_hash, external_assets=external, route=g['route'],
        source_text=assemble_body(form), table_checks=g['checks'], confirmed=True)
    # CAS the saved revision before entering the formal session. No model/lease is held in PG.
    row = fetch_one(conn, 'SELECT * FROM authoring_form_drafts WHERE form_draft_id=%s AND owner_user_id=%s FOR UPDATE', (form_draft_id, user_id))
    if row['revision'] != expected_revision or row['state'] == 'archived' or _generation(row, expected_revision)['prepared_hash'] != prepared_hash:
        raise forms.AuthoringFormError('form_revision_conflict', 409)
    g['started'] = True
    g['failed'] = False
    _persist(conn, form_draft_id=form_draft_id, user_id=user_id, generation=g)
    forms.cancel_current_analysis(user_id=user_id, form_draft_id=form_draft_id)
    try:
        return _apply_generation(conn, form_draft_id=form_draft_id, g=g, source=source,
            candidate=candidate, resources=resources, user_id=user_id, is_admin=is_admin, store=store)
    except DraftConflict:
        # A concurrent owner can still be applying. Never abandon its anchor.
        raise
    except Exception:
        conn.rollback()
        if not _existing(conn, g, user_id=user_id, is_admin=is_admin):
            g['failed'] = True
            _persist(conn, form_draft_id=form_draft_id, user_id=user_id, generation=g)
        raise


def _apply_generation(conn, *, form_draft_id, g, source, candidate, resources, user_id, is_admin, store):
    try:
        session = store.get_session(user_id=user_id, session_id=g['session_id'])
    except DraftNotFound:
        workflow = source.get('mode') == 'workflow'
        sessions.create_session(conn, payload=dict(object_type='workflow' if workflow else 'skill',
            workflow_format='general_workflow_v2' if workflow else None, operation='revise' if g['base'] else 'create',
            request_id=g['request_id'], description='', base=g['base'], resources=[] if g['base'] else resources),
            user_id=user_id, is_admin=is_admin, store=store, form_source=source, form_session_id=g['session_id'])
        session = store.get_session(user_id=user_id, session_id=g['session_id'])
    if source.get('mode') == 'workflow' and g.get('base') and (session.get('base') or {}).get('snapshot_hash') != g['base']['snapshot_hash']:
        raise forms.AuthoringFormError('base_version_conflict', 409)
    if session.get('form_source') != source:
        session = store.confirm_form_source(user_id=user_id, session_id=g['session_id'], source=source)
    if not session.get('current_valid_snapshot') or form_candidate_hash(session['current_valid_snapshot']) != source['candidate_hash']:
        sessions.submit_candidate(conn, session_id=g['session_id'], expected_revision=session['revision'], candidate=candidate,
            user_id=user_id, is_admin=is_admin, store=store)
        session = store.get_session(user_id=user_id, session_id=g['session_id'])
    applied = sessions.apply_session(conn, session_id=g['session_id'], expected_revision=session['revision'],
        apply_request_id=g['apply_request_id'], user_id=user_id, is_admin=is_admin, store=store)
    result = dict(applied['apply_result'])
    result['version_id'] = result.pop('skill_version_id')
    g['failed'] = False
    g['apply_result'] = result
    _persist(conn, form_draft_id=form_draft_id, user_id=user_id, generation=g, state='applied')
    return result
