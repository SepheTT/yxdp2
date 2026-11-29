"""Thin form compilation into the existing formal candidate/apply owners.

PG owns inputs and stable generation anchors; Redis alone owns session CAS/lease.
No form model writes prose/config, and no new execution/publication path exists.
"""
from __future__ import annotations

from copy import deepcopy
import logging
from pathlib import Path
import re
from uuid import uuid4

from psycopg.types.json import Jsonb

from app.core.database import execute, fetch_one
from app.schemas.authoring_form import AuthoringFormInput, parse_form
from app.services import authoring_form_service as forms
from app.services import general_authoring_session_service as sessions
from app.services import general_authoring_service as apply_owner
from app.services.authoring_form_assembler import (
    ASSEMBLER_VERSION, MATERIAL_FILE_TYPES, SECTIONS, assemble_body, assemble_form_candidate,
    form_candidate_hash, form_choices, serialize_form_skill_md,
)
from app.services.general_authoring_draft_store import GeneralAuthoringDraftStore, DraftNotFound, DraftConflict
from app.services.check_runner.contract import authoring_enabled as check_runner_authoring_enabled
from app.services.skill_brief import digest, make_brief, choice_errors, options_from_catalog

logger = logging.getLogger(__name__)

NO_BASIS_NOTICE = '没有提供依据资料，回答只能依靠模型自身知识，同一问题多次回答的结论和格式可能不一致；如需稳定、有出处的回答，请上传指南/说明书等作为依据。'
# File formats a material upload cannot be (see MATERIAL_FILE_TYPES); plain "表格" also names tables inside a PDF.
TABLE_FILE_WORDS = re.compile(r'xlsx|xls|csv|excel|电子表格', re.I)
RULES = {
    'record_writing_declaration_invalid': ('成文要求与所用病历设置不一致，请重新核对章节和材料要求。', 'material_blocks.record_writing.declaration'),
    'writing_intent_required': ('请先说清并核对要完成的工作，再生成技能。', 'authoring_writing.writing_form_issue'),
    'writing_one_bound_record_required': ('这次成文需要每次选择一份住院病历；其他材料或组合任务请先说明要写的内容。', 'authoring_writing.writing_form_issue'),
    'writing_sections_shape_required': ('请填写要写的章节；每节会保留出处，全部章节都显示。', 'authoring_writing.writing_form_issue'),
    'writing_section_requirements_invalid': ('请为每一节填写要写哪些内容；删除章节时同时删除对应要求。', 'authoring_writing.writing_form_issue'),
    'writing_section_source_priorities_invalid': ('请为已有章节选择材料，每种材料在同一章节只选一次。', 'authoring_writing.writing_form_issue'),
    'form_operation_unavailable': ('所选取数接口已不可用或不是可用的只读操作，请在“资料从哪来”中重新选择，或联系管理员检查外部系统连接。', 'skill_brief.options_from_catalog'),
    'form_catalog_unavailable': ('暂时无法核对，请稍后重试。', 'runtime_capability_catalog_service.build_runtime_capability_catalog'),
    'form_email_unavailable': ('平台当前没有可用的邮件发送操作；请改成结果下载后人工发送，或由管理员接入后再核对。', 'authoring_form_compile_service.operation_requirements'),
    'form_his_unavailable': ('当前没有可用的所需院内取数操作；请上传所需材料，或由管理员接入后再核对。', 'authoring_form_compile_service.operation_requirements'),
    'form_document_columns_required': ('请在输出要求中明确写出汇总表栏目，例如：栏目：条目、内容、出处。', 'document_section_organize.columns_from_text'),
    'form_document_basis_required': ('请在依据资料中选择要逐段整理的文档；运行时不上传整理对象。', 'authoring_form_compile_service.deterministic_form_checks'),
    'form_document_operation_unsupported': ('按文档逐段整理使用下方绑定的文档，请取消外部取数选择。', 'authoring_form_assembler.form_choices'),
    'form_material_table_input': ('“一份材料”运行时只能上传 PDF、Word（.docx）或文本文件，读不了输入说明里写的表格文件。要逐行或按处方号核对表格，请把处理方式改为“表格逐行或分组”；只需要读 PDF 或文字的，请从输入说明里删掉表格。', 'authoring_form_assembler.MATERIAL_FILE_TYPES'),
    'form_table_checks_required': ('请先整理并核对逐项检查清单。', 'skill_brief.scoped_table_checks'),
    'form_shape_unconfirmed': ('请先在“确认结果样子”里看一眼并确认结果长什么样，再生成。改过输出要求后需要重新确认。', 'authoring_form_assembler.form_shape'),
    'form_shape_runtime_unsupported': ('表格检查器路径还不能按确认的结果样子出结果，请联系管理员关闭检查器后再生成。', 'authoring_form_assembler.form_shape'),
    'form_required_field': ('请填写用途、输入、输出，并确认能力名称。', 'authoring_form_compile_service.prepare_form'),
    'form_contract_unavailable': ('当前选择不满足现有输入或结果合同，请调整选择后重新核对。', 'skill_brief.make_brief'),
    'form_preserved_body_required': ('请填写正文。', 'authoring_form_compile_service.preserved_form_checks'),
    'form_preserved_assets_unsupported': ('这个技能导入时只有正文、没有附件，沿用原设置时不能添加附件；请移除附件。', 'authoring_form_compile_service.preserved_form_checks'),
    'form_preserved_unavailable': ('暂时读不到原版本的设置，不能在表单里修改；请稍后重试，仍不行请联系管理员。', 'general_authoring_session_service.project_baseline_snapshot'),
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
                if form.operation and code == 'form_his_unavailable':
                    continue
                if ops == []:
                    issues.append(issue(code, [key]))
                else:
                    notices.append('这项需求需人工核对。' if form.operation else '这项需求需人工核对：请在表单“资料从哪来”中选择“运行时从外部系统取数”，绑定并核对所需操作。')
            elif re.search(r'邮件|HIS', clause, re.I):
                notices.append('这项需求需人工核对。')
    return issues, list(dict.fromkeys(notices))


def read_assets(conn, form, *, user_id, is_admin, preserved=False, author_text=None):
    """Text preview only. All six roles freeze/copy bytes through the host owner."""
    from app.services.authoring_bundle_asset_service import authorized_upload, _load_upload, validate_paths, BundleAssetError
    # Preserve the existing form prose limit; binary capacity is independent.
    prose = (form.body or '') if preserved else serialize_form_skill_md(form.name, assemble_body(form, author_text=author_text))
    if len(prose.encode('utf-8')) > 262144:
        raise forms.AuthoringFormError('bundle_file_too_large')
    bundle, seen = [], []
    try:
        for asset in form.assets:
            upload = authorized_upload(conn, file_id=asset.file_id, role=asset.role, user_id=user_id, is_admin=is_admin)
            seen.append(upload.path)
            payload = _load_upload(upload)
            from app.services.authoring_bundle_asset_service import _editable_text
            text = _editable_text(upload.path, payload)
            if text is not None:
                bundle.append(dict(path=upload.path, content=text))
        validate_paths(seen)
    except BundleAssetError as exc:
        raise forms.AuthoringFormError(exc.code) from exc
    if 'README.md' not in seen and not preserved:
        bundle.append(dict(path='README.md', content='# 使用说明\n\n## 输入\n' + form.input + '\n\n## 输出\n' + form.output))
    return bundle, [], []


def freeze_form_assets(conn, form, generation, candidate, *, previous, user_id, is_admin, preserved=None):
    from app.services.authoring_bundle_asset_service import (authorized_upload, empty_bundle, restore_bundle,
        AssetOperation, with_operations, BundleAssetError)
    from dataclasses import replace
    try:
        if generation['base']:
            projected = sessions.project_baseline_snapshot(conn, **generation['base'], user_id=user_id, is_admin=is_admin)
            baseline = restore_bundle(projected['bundle_asset_state'])
        else:
            baseline = empty_bundle(generation['session_id'])
        prior_files = (previous or {}).get('bundle_assets', {}).get('files', [])
        if preserved and previous is None:
            # The first edit of a kept version targets that version's own frozen files.
            prior_files = [f.summary() for f in baseline.files]
        old_assets = (previous or {}).get('source_form', {}).get('assets', [])
        old_by_id = {a['file_id']: a for a in old_assets}
        prior_by_ref = {f['asset_ref']: f for f in prior_files}
        entries = {f.path: f for f in baseline.files}
        # Preserve trusted form provenance through exact-version freezing. Old
        # library_only references have no directory entry and are never backfilled.
        for f in prior_files:
            if f['path'] in entries and entries[f['path']].sha256 == f['sha256']:
                entries[f['path']] = replace(entries[f['path']], source_file_id=f.get('source_file_id'))
        baseline = replace(baseline, files=tuple(entries[f.path] for f in baseline.files))
        selected = {a.file_id: a for a in form.assets}
        operations, handled, targets = [], set(), set()
        # Requests from prior saved revisions are consumed once, not replayed onto a new baseline.
        consumed = {o['operation_id']: o for o in (previous or {}).get('source_form', {}).get('asset_operations', [])}
        def append(action, upload=None, target=None, raw=None):
            if action == 'add' and upload.path in entries:
                raise BundleAssetError('asset_path_collision', upload.path)
            operations.append(AssetOperation(raw.operation_id if raw else 'form-' + str(len(operations)) + '-' + generation['session_id'],
                action, user_id, len(operations) + 1, target.asset_ref if target else None,
                raw.before_sha256 if raw else None, upload, raw.confirmed if raw else False))
        for raw in form.asset_operations:
            if raw.operation_id in consumed:
                if raw.model_dump() != consumed[raw.operation_id]:
                    raise BundleAssetError('asset_operation_replay_conflict')
                continue
            if raw.action == 'add':
                asset = selected.get(raw.file_id)
                if not asset:
                    raise BundleAssetError('asset_add_invalid')
                upload = authorized_upload(conn, file_id=asset.file_id, role=asset.role, user_id=user_id, is_admin=is_admin)
                append('add', upload, raw=raw); handled.add(asset.file_id)
                continue
            before = prior_by_ref.get(raw.target_ref)
            target = entries.get(before['path']) if before else None
            if (not target or before['sha256'] != raw.before_sha256 or target.sha256 != raw.before_sha256
                    or target.asset_ref in targets):
                raise BundleAssetError('asset_operation_target_hash_invalid')
            targets.add(target.asset_ref)
            old_id = before.get('source_file_id')
            if raw.action == 'delete':
                if old_id in selected and not (selected[old_id].role != old_by_id.get(old_id, {}).get('role')):
                    raise BundleAssetError('asset_delete_selection_conflict')
                append('delete', target=target, raw=raw)
            else:
                asset = selected.get(raw.file_id)
                if not asset:
                    raise BundleAssetError('asset_replace_invalid')
                upload = authorized_upload(conn, file_id=asset.file_id, role=asset.role, user_id=user_id, is_admin=is_admin)
                append('replace', upload, target, raw); handled.add(asset.file_id)
        external = []
        for asset in form.assets:
            if asset.file_id in handled:
                continue
            upload = authorized_upload(conn, file_id=asset.file_id, role=asset.role, user_id=user_id, is_admin=is_admin)
            old = old_by_id.get(asset.file_id)
            target = next((f for f in entries.values() if f.source_file_id == asset.file_id), None)
            # Compatibility for pre-BIN text files: actual path/hash proves bytes;
            # absent old external attachments stay external until explicit add.
            if old and not target:
                target = entries.get(upload.path)
            if old:
                if old['role'] != asset.role:
                    if target and target.asset_ref in targets and any(op.action == 'delete' and op.target_ref == target.asset_ref for op in operations):
                        append('add', upload)
                        continue
                    raise BundleAssetError('asset_role_change_requires_explicit_operation')
                if not target:
                    external.append(dict(file_id=asset.file_id, role=asset.role, name=Path(upload.path).name,
                        status='library_only', message='历史外部文件；显式添加后才进入新版本'))
                elif (target.sha256 != upload.sha256 or target.size_bytes != upload.size_bytes):
                    raise BundleAssetError('asset_replace_required', target.path)
                continue
            append('add', upload)
        unconfirmed = [f for f in prior_files if f.get('source_file_id') and f['source_file_id'] not in selected
                       and entries.get(f['path']) and entries[f['path']].asset_ref not in targets]
        if unconfirmed:
            # Name the exact targets a delete operation must carry, so the page can confirm them in place.
            raise forms.AuthoringFormError('asset_delete_confirmation_required', 409, detail=dict(
                code='asset_delete_confirmation_required',
                files=[{k: f[k] for k in ('asset_ref', 'path', 'sha256')} for f in unconfirmed]))
        # Uploads/explicit targets are host-owned, never model text candidates.
        uploaded_paths = {a.path for a in (op.upload for op in operations) if a}
        changed_paths = {entries[f['path']].path for f in prior_files if f['path'] in entries and entries[f['path']].asset_ref in targets}
        from app.services.authoring_runtime_bridge import RULES_PATH
        from app.services.skill_rule_basis_service import AUTHOR_CHECKS_PATH, skill_rule_contract
        author_checks = not preserved and skill_rule_contract(candidate['skill_spec']) is not None
        if author_checks and generation.get('base') and AUTHOR_CHECKS_PATH in entries:
            base_version = fetch_one(conn, 'SELECT output_schema_json FROM skill_versions WHERE skill_version_id=%s',
                (generation['base']['version_id'],))
            if not skill_rule_contract(base_version or {}):
                raise BundleAssetError('asset_path_collision', AUTHOR_CHECKS_PATH)
        candidate['skill_spec']['bundle_files'] = [f for f in candidate['skill_spec']['bundle_files']
            if f['path'] not in uploaded_paths | changed_paths and (f['path'] == 'rules/decision.json'
                or generation.get('bridge_version') and f['path'] == RULES_PATH
                or author_checks and f['path'] == AUTHOR_CHECKS_PATH
                or not generation['base'] or f['path'] not in entries)]
        declarations = None
        if preserved:
            # The kept runtime's own declarations, never the form's.
            declarations = sessions.version_declarations(fetch_one(conn, '''SELECT * FROM skill_versions
                WHERE skill_id=%s AND skill_version_id=%s''', (generation['base']['skill_id'], generation['base']['version_id'])))
        draft = {**candidate, 'form_source': {'confirmed': True, **({'preserved_runtime': preserved} if preserved else {})},
                 'bundle_asset_state': with_operations(baseline, operations)}
        _, composed = apply_owner._deep_agent_package_uploads(draft, declarations=declarations)
        state = with_operations(baseline, operations, composed)
        return state, {**composed.summary(), 'files': [f.summary() for f in composed.result_files]}, external
    except BundleAssetError as exc:
        raise forms.AuthoringFormError(exc.code, 409 if 'required' in exc.code or 'drift' in exc.code else 422) from exc


def _preserved(row):
    """Host-owned anchor of a form that edits a version the form did not build."""
    return (row.get('generation_json') or {}).get('preserved_runtime')


def _needs_bundle(generation):
    # Form-built candidates are always deep_agent; only a kept default runtime has no directory.
    return ((generation.get('candidate') or {}).get('skill_spec') or {}).get('runtime_mode', 'deep_agent') == 'deep_agent'


def preserved_candidate(conn, form, base, *, user_id, is_admin):
    """The base version's own projection with only its prose replaced; frontmatter is kept byte for byte.
    A confirmed result shape is the one output change a kept runtime takes (migrating an old version)."""
    from app.services.authoring_form_assembler import form_shape, split_prose
    projected = sessions.project_baseline_snapshot(conn, skill_id=base['skill_id'], version_id=base['version_id'],
                                                   user_id=user_id, is_admin=is_admin)
    row = fetch_one(conn, 'SELECT logic_notes FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                    (base['skill_id'], base['version_id']))
    head, _ = split_prose(str((row or {}).get('logic_notes') or ''))
    candidate = deepcopy(projected['snapshot'])
    spec = candidate['skill_spec']
    spec['system_prompt' if spec['runtime_mode'] == 'deep_agent' else 'prompt_template'] = head + (form.body or '')
    shape = form_shape(form)
    if shape is not None:
        spec['output_schema'] = {**(spec.get('output_schema') or {}), 'author_shape': shape.model_dump()}
    # Bind the prepared hash to the same normalized projection submit_candidate stores.
    # These authoring defaults are validation-only: _revise_preserved_skill copies
    # runtime declarations from the base version, adding only the confirmed shape.
    blocking = sessions.validate_skill_candidate(candidate, inherited_bundle=bool(projected.get('bundle_asset_state')))
    if blocking:
        raise sessions.AuthoringError('candidate_invalid', '; '.join(blocking))
    return candidate


def preserved_form_checks(conn, form, base, *, user_id, is_admin):
    """Host predicates for a kept runtime: prose present, base readable, files only where a directory exists."""
    errors = []
    if not (form.body or '').strip():
        errors.append(issue('form_preserved_body_required', ['body']))
    candidate = None
    try:
        candidate = preserved_candidate(conn, form, base, user_id=user_id, is_admin=is_admin)
    except sessions.AuthoringError as exc:
        code = exc.detail if exc.detail in RULES and str(exc.detail).startswith(('writing_', 'record_writing_')) else 'form_preserved_unavailable'
        errors.append(issue(code, ['body']))
    if candidate and candidate['skill_spec']['runtime_mode'] != 'deep_agent' and form.assets:
        errors.append(issue('form_preserved_assets_unsupported', ['assets']))
    return errors, None if errors else candidate


def _preserved_prompt(candidate):
    spec = candidate['skill_spec']
    return spec['system_prompt' if spec['runtime_mode'] == 'deep_agent' else 'prompt_template']


def _generation(row, revision):
    return next((g for g in (row.get('generation_json') or {}).get('generations', []) if g['source_revision'] == revision), None)


def _persist(conn, *, form_draft_id, user_id, generation, state=None):
    row = fetch_one(conn, 'SELECT * FROM authoring_form_drafts WHERE form_draft_id=%s AND owner_user_id=%s FOR UPDATE',
                    (form_draft_id, user_id))
    data = deepcopy(row.get('generation_json') or {'generations': []})
    if generation.get('bridge_version'):
        data['generations'] = [g for g in data['generations'] if g.get('generation_key') != generation['generation_key']] + [generation]
    else:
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
    if result and generation.get('source_form', {}).get('processing') == 'document':
        from app.core.database import loads_json
        row = fetch_one(conn, 'SELECT authoring_meta_json FROM skill_versions WHERE skill_version_id=%s', (result['version_id'],))
        entry = loads_json((row or {}).get('authoring_meta_json'), {}).get('document_batch_intent', {}).get('entry')
        if entry:
            result = {**result, 'document_batch_entry': entry}
    mode = generation.get('source_form', {}).get('mode', 'ability')
    return {**result, 'notices': list(generation.get('notices') or []), **apply_owner._editor_contract('workflow' if mode == 'workflow' else 'skill',
        result['skill_id'], result['version_id'], 'general_workflow_v2' if mode == 'workflow' else '', is_admin=is_admin)} if result else None


def ever_published(conn, skill_id) -> bool:
    return bool(fetch_one(conn, '''SELECT 1 AS present FROM skill_versions v WHERE v.skill_id=%s
        AND (v.is_published=1 OR (v.snapshot_digest IS NOT NULL AND EXISTS (
            SELECT 1 FROM publish_attempt_audit a WHERE a.skill_version_id=v.skill_version_id
            AND a.skill_id=v.skill_id AND a.decision='allowed'))) LIMIT 1''', (skill_id,)))


def sync_basis_bindings(conn, *, skill_id, file_ids, user_id, is_admin) -> None:
    """A skill never released has no published behaviour to protect: its reference bindings follow the
    basis the draft now names. Checked again here, since a publish may have landed after prepare."""
    from app.services.file_binding_service import create_file_binding
    # Same lock the publish path takes first, so a publish cannot land between this check and the change.
    fetch_one(conn, 'SELECT skill_id FROM skills WHERE skill_id=%s FOR UPDATE', (skill_id,))
    if ever_published(conn, skill_id):
        return  # Published references change only inside publish_version.
    current = forms.bound_basis_file_ids(conn, skill_id)
    for file_id in [f for f in file_ids if f not in current]:
        try:
            create_file_binding(conn, skill_id=skill_id, file_id=file_id, user_id=user_id, is_admin=is_admin, binding_role='reference')
        except ValueError as exc:
            if not str(exc).startswith('already_bound:'):
                raise
            existing = fetch_one(conn, '''SELECT b.binding_id, COALESCE(b.binding_role,'reference') AS role FROM skill_kb_bindings b
                JOIN kb_documents d ON d.doc_id=b.doc_id WHERE b.skill_id=%s AND d.source_file_id=%s''', (skill_id, file_id))
            if not existing or existing['role'] != 'reference':
                # Bound for another use (e.g. a sample): it cannot silently count as the basis.
                raise forms.AuthoringFormError('basis_bound_with_other_role', 409) from exc
            # A disabled reference binding of the same document comes back on.
            execute(conn, 'UPDATE skill_kb_bindings SET enabled=TRUE WHERE binding_id=%s', (existing['binding_id'],))
    removed = [f for f in current if f not in file_ids]
    if removed:
        execute(conn, '''DELETE FROM skill_kb_bindings WHERE skill_id=%s AND COALESCE(binding_role,'reference')='reference'
            AND doc_id IN (SELECT doc_id FROM kb_documents WHERE source_file_id = ANY(%s))''', (skill_id, removed))


def project_generation(g):
    if not g or not g.get('prepared_hash'):
        return None
    return {k: deepcopy(g.get(k)) for k in ('source_revision', 'source_hash', 'assembler_version', 'prepared_hash',
        'catalog_revision', 'checks', 'checks_status', 'checks_error', 'checks_review_hash', 'issues', 'notices',
        'preview', 'external_assets', 'candidate', 'apply_result', 'preview_run_id',
        'workflow_cards', 'step_node_map', 'projection', 'warnings', 'bundle_assets', 'platform_modules')}


def shape_gate_errors(form, *, revising: bool) -> list:
    """The author confirms what the result looks like before a new skill is made. A version reopened
    without a shape keeps its old result until it is migrated; a stale confirmation must be redone."""
    from app.services.authoring_form_assembler import form_shape
    if not form_shape(form) and (not revising or form.author_shape is not None):
        return [issue('form_shape_unconfirmed', ['output'])]
    return []


def deterministic_form_checks(form, catalog, resources, *, bundle, asset_errors, checks=None,
                              author_text=None, confirmed_checklist=None, workspace_material=None):
    """Shared current owner predicates; no AI analysis or persistent writes."""
    errors = list(asset_errors)
    from app.services.authoring_writing import is_writing_form
    required = ('purpose', 'output') if is_writing_form(form) else ('purpose', 'input', 'output')
    missing = [k for k in required if not getattr(form, k).strip()]
    if not form.name.strip() or form.name == '未命名能力':
        missing.append('name')
    if missing:
        errors.append(issue('form_required_field', missing))
    if form.operation and form.processing != 'document' and not any(all(op[k] == v for k, v in form.operation.model_dump().items())
                                  for op in options_from_catalog(catalog)['operations']):
        errors.append(issue('form_operation_unavailable', ['operation']))
    if form.processing == 'document':
        from app.services.authoring_form_assembler import document_columns
        try:
            document_columns(form)
        except ValueError:
            errors.append(issue('form_document_columns_required', ['output']))
        if not resources:
            errors.append(issue('form_document_basis_required', ['basis']))
        if form.operation:
            errors.append(issue('form_document_operation_unsupported', ['input']))
    if confirmed_checklist is None and form.processing == 'table' and check_runner_authoring_enabled():
        from app.services.authoring_form_assembler import form_shape
        if form_shape(form):
            errors.append(issue('form_shape_runtime_unsupported', ['output']))
    if form.processing == 'material' and TABLE_FILE_WORDS.search(form.input):
        errors.append(issue('form_material_table_input', ['processing', 'input']))
    brief = make_brief(assemble_body(form, author_text=author_text), form_choices(form), catalog, resources=resources)
    if brief['platform_gaps']:
        errors.append({**issue('form_contract_unavailable', ['processing']),
            'message_template': brief['platform_gaps'][0]['message']})
    operation_errors, notices = operation_requirements(form, catalog)
    notices.extend(w for resource in resources for w in resource.get('warnings', []))
    if form.processing != 'document' and not form.basis.strip() and not form.basis_file_ids and not form.checks.strip() and not form.assets:
        notices.append(NO_BASIS_NOTICE)
    errors += operation_errors
    from app.services.decision_rules_lifecycle import require_confirmed
    try:
        require_confirmed(form)
    except ValueError as exc:
        errors.append(dict(code='decision_confirmation_required', sections=['decision'], message_template=str(exc)))
    candidate = None
    if checks is not None:
        if form.processing == 'table' and not checks:
            errors.append(issue('form_table_checks_required', ['checks']))
        if not errors:
            candidate_files = [f for f in bundle if f['path'] == 'README.md' and not any(a.role == 'readme' for a in form.assets)]
            candidate = assemble_form_candidate(form, checks=checks, bundle_files=candidate_files, resources=resources,
                inherited_bundle=True, author_text=author_text, confirmed_checklist=confirmed_checklist,
                workspace_material=workspace_material)
            if form.processing != 'material':
                brief = make_brief(assemble_body(form, author_text=author_text), form_choices(form), catalog, resources=resources, table_checks=checks)
                if choice_errors(brief, candidate):
                    errors.append(issue('form_contract_unavailable', ['processing']))
    return errors, notices, brief, candidate


def _workspace_author_text(row, form, internal):
    if (row.get('generation_json') or {}).get('workspace_checkpoint'):
        raise forms.AuthoringFormError('workspace_source_changed', 409)
    assist = row.get('assist_json') or {}
    if assist.get('workspace') or bool(assist.get('workspace_source')) != internal:
        raise forms.AuthoringFormError('workspace_source_read_only', 409)
    return form.authoring_entry.original_text if internal else None


def _confirmed_checklist(row, author_text):
    sealed = (row.get('generation_json') or {}).get('confirmed_checklist')
    if sealed is not None and (author_text is None or sealed.get('author_hash') != digest(author_text)
                               or not sealed.get('checks')):
        raise forms.AuthoringFormError('workspace_source_changed', 409)
    return sealed


def _workspace_material(row, author_text):
    material = (row.get('generation_json') or {}).get('workspace_material')
    if material is not None and (author_text is None or material.get('author_hash') != digest(author_text)):
        raise forms.AuthoringFormError('workspace_source_changed', 409)
    return material


def prepare_form(conn, *, form_draft_id, expected_revision, user_id, is_admin=False,
                 retry_checks=False, no_concern_reference_check_ids=None, no_concern_requires_tools=None, scope_overrides=None, llm_client=None, _workspace=False):
    row = forms._owned(conn, form_draft_id, user_id)
    if forms.is_question_form(row):
        from app.services.authoring_runtime_bridge import prepare_bridge
        if retry_checks or any(v is not None for v in (no_concern_reference_check_ids, no_concern_requires_tools, scope_overrides)):
            raise forms.AuthoringFormError('bridge_legacy_options_forbidden', 422)
        return prepare_bridge(conn, form_draft_id=form_draft_id, expected_revision=expected_revision, user_id=user_id, is_admin=is_admin)
    if parse_form(row['form_json']).mode == 'workflow':
        from app.services.workflow_form_service import prepare_workflow_form
        return prepare_workflow_form(conn, form_draft_id=form_draft_id, expected_revision=expected_revision,
            user_id=user_id, is_admin=is_admin)
    row = forms._owned(conn, form_draft_id, user_id)
    if row['revision'] != expected_revision or row['state'] == 'archived':
        raise forms.AuthoringFormError('form_revision_conflict', 409)
    form = AuthoringFormInput.model_validate(row['form_json'])
    author_text = _workspace_author_text(row, form, _workspace)
    sealed = _confirmed_checklist(row, author_text)
    forms.require_writing_entry(conn, row, row['form_json'], internal=_workspace)
    forms.require_independent_entry(conn, row, row['form_json'], internal=_workspace)
    from app.services.authoring_writing import writing_form_issue
    code = writing_form_issue(form)
    if code:
        targets = {'writing_intent_required': ['creation_intent'],
            'writing_section_source_priorities_invalid': ['writing_section_source_priorities']}
        return dict(source_revision=expected_revision, checks=[], issues=[issue(code,
            targets.get(code, ['author_shape', 'writing_section_requirements']))], candidate=None)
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
    base, previous, rebind = None, None, False
    if old:
        previous = max(old, key=lambda g: g['source_revision'])
        base = _result(conn, previous, user_id=user_id, is_admin=is_admin)
        if not base and not previous.get('failed'):
            raise forms.AuthoringFormError('form_previous_generation_pending', 409)
        previous_form = AuthoringFormInput.model_validate(previous['source_form'])
        if base and set(previous_form.basis_file_ids) != set(form.basis_file_ids):
            # Bindings belong to the whole skill; only one never released may follow the draft's basis.
            rebind = True
        base = {k: base[k] for k in ('skill_id', 'version_id')} if base else None
    preserved = _preserved(row)
    if preserved and base is None:
        # A failed generation with no version also returns to the anchored version. Bindings are skill-level
        # and shared with its published version, so a revise keeps them as they are.
        base = {k: preserved[k] for k in ('skill_id', 'version_id')}
        rebind = set(form.basis_file_ids) != set(forms.bound_basis_file_ids(conn, preserved['skill_id']))
    workspace_base = (row.get('generation_json') or {}).get('workspace_base') if _workspace else None
    if workspace_base:
        base = workspace_base['version']
        source = forms._owned(conn, workspace_base['source_draft_id'], user_id)
        previous = _generation(source, source['revision'])
        if not previous or previous.get('source_hash') != digest(source['form_json']):
            raise forms.AuthoringFormError('workspace_source_changed', 409)
        rebind = False
    if generation and generation.get('started') and not generation.get('failed'):
        conn.commit()
        return project_generation(generation)
    if not generation:
        generation = dict(source_revision=expected_revision, source_hash=digest(form.model_dump()), source_form=form.model_dump(),
            assembler_version=ASSEMBLER_VERSION, session_id='gas_' + uuid4().hex,
            request_id=str(uuid4()), apply_request_id=str(uuid4()), base=base, **({'rebind_basis': True} if rebind else {}))
        _persist(conn, form_draft_id=form_draft_id, user_id=user_id, generation=generation)
    else:
        conn.commit()
    resources = apply_owner._resolve_resources(conn, resources=[dict(file_id=f, role='reference') for f in dict.fromkeys(form.basis_file_ids)], user_id=user_id, is_admin=is_admin)
    bundle, external, asset_errors = read_assets(conn, form, user_id=user_id, is_admin=is_admin, preserved=bool(preserved), author_text=author_text)
    checks, status, checks_error = generation.get('checks') or [], generation.get('checks_status', 'empty'), generation.get('checks_error')
    if sealed is not None:
        if retry_checks or any(option is not None for option in
                (scope_overrides, no_concern_requires_tools, no_concern_reference_check_ids)):
            raise forms.AuthoringFormError('workspace_source_read_only', 409)
        checks, status, checks_error = deepcopy(sealed['checks']), 'organized', None
    reuse = False
    organize = sealed is None and form.checks.strip() and (retry_checks or not generation.get('checks_status'))
    if organize:
        last_checklist = max((g for g in (row.get('generation_json') or {}).get('generations', [])
            if g['source_revision'] <= expected_revision and g.get('checks')),
            key=lambda g: g['source_revision'], default={})
        previous_checks = {c['source_quote']: c for c in last_checklist.get('checks', []) if c.get('source_quote')}
        # Checker-scoped table checklists are scoped again below; only a plain list is reused as is.
        reuse = (not retry_checks and (form.processing != 'table' or not check_runner_authoring_enabled())
                 and last_checklist.get('checks_status') == 'organized'
                 and (last_checklist.get('source_form') or {}).get('checks') == form.checks)
    if organize and reuse:
        # The same check text was organized and confirmed before (another field or the shape changed since):
        # keep that list instead of asking the model again, so the confirmation stays valid.
        checks, status, checks_error = deepcopy(last_checklist['checks']), 'organized', None
    elif organize:
        try:
            resolved = sessions._resolve_route(conn)
            route = sessions.route_provenance(conn, resolved)
            checks = sessions.organize_checks(conn, dict(session_id=generation['session_id'], authoring_model_provenance=route),
                                              raw=form.checks, user_id=user_id, llm_client=llm_client,
                                              bound_reference_file_ids=form.basis_file_ids)
            for check in checks:
                previous_check = previous_checks.get(check.get('source_quote'))
                if previous_check is not None:
                    for key in ('no_concern_requires_tools', 'no_concern_basis_roles'):
                        if key in previous_check:
                            check[key] = deepcopy(previous_check[key])
                        else:
                            check.pop(key, None)
            status, checks_error = 'organized', None
        except Exception as exc:
            reason = exc.reason_code if isinstance(exc, sessions.AuthoringError) else 'checks_organize_failed'
            # Exception text and tracebacks may contain model output or source text.
            logger.warning('checks_organize_failed exception_type=%s cause_type=%s reason_code=%s',
                type(exc).__name__, type(exc.__cause__).__name__ if exc.__cause__ else 'none', reason)
            detail = (exc.detail if reason in ('checks_source_quote_invalid', 'checks_output_invalid', 'checks_empty')
                      else '检查项整理失败，请稍后重试；仍失败请把检查要点逐条写明。')
            checks, status = [], 'failed'
            recovery = ('原文已保留，请重新整理；表格检查清单整理成功后才能试跑。' if form.processing == 'table'
                        else '原文已保留；可重新整理或只核对原文。')
            checks_error = f'{detail}（{reason}）{recovery}'
    from app.services.check_runner.contract import authoring_enabled
    if sealed is None and form.processing == 'table' and checks and authoring_enabled():
        from app.services.skill_brief import scoped_table_checks
        checks, _ = scoped_table_checks(checks, source_text=form.checks)
    if scope_overrides is not None:
        from app.schemas.authoring_form import CheckScopeOverride
        if (form.processing != 'table' or not authoring_enabled()
                or not set(scope_overrides) <= {c['check_id'] for c in checks}):
            raise forms.AuthoringFormError('form_check_selection_invalid')
        checks = deepcopy(checks)
        for c in checks:
            if c['check_id'] in scope_overrides:
                override = CheckScopeOverride.model_validate(scope_overrides[c['check_id']]).model_dump()
                c.update(override)
        try:
            checks, _ = scoped_table_checks(checks, source_text=form.checks)
        except ValueError as exc:
            raise forms.AuthoringFormError('form_check_selection_invalid') from exc
    if no_concern_reference_check_ids is not None:
        if not set(no_concern_reference_check_ids) <= {c['check_id'] for c in checks}:
            raise forms.AuthoringFormError('form_check_selection_invalid')
        for c in checks:
            c['no_concern_basis_roles'] = ['object_original', 'reference_original'] if c['check_id'] in no_concern_reference_check_ids else ['object_original']
    if no_concern_requires_tools is not None:
        from app.services.check_items_contract import normalize_required_reference_tools
        if not set(no_concern_requires_tools) <= {c['check_id'] for c in checks}:
            raise forms.AuthoringFormError('form_check_selection_invalid')
        for c in checks:
            if c['check_id'] not in no_concern_requires_tools:
                continue
            tools = no_concern_requires_tools[c['check_id']]
            if tools == []:
                c.pop('no_concern_requires_tools', None)
            else:
                try:
                    c['no_concern_requires_tools'] = normalize_required_reference_tools(tools)
                except ValueError as exc:
                    raise forms.AuthoringFormError('form_check_selection_invalid') from exc
    from app.services.decision_rules_lifecycle import require_confirmed, compile_rules
    try:
        require_confirmed(form)
    except ValueError as exc:
        asset_errors.append(dict(code='decision_confirmation_required', sections=['decision'], message_template=str(exc)))
    if preserved:
        errors, candidate = preserved_form_checks(conn, form, generation['base'], user_id=user_id, is_admin=is_admin)
        errors, notices, brief = asset_errors + errors, [], dict(route=None)
        notices.extend(w for resource in resources for w in resource.get('warnings', []))
        if candidate and not errors:
            compile_rules(form, candidate['skill_spec'])
    else:
        errors, notices, brief, candidate = deterministic_form_checks(form, catalog, resources,
            bundle=bundle, asset_errors=asset_errors, checks=checks, author_text=author_text,
            confirmed_checklist=sealed, workspace_material=_workspace_material(row, author_text))
        if sealed is None:
            errors += shape_gate_errors(form, revising=bool(old))
    if candidate and _needs_bundle(dict(candidate=candidate)):
        state, summary, external = freeze_form_assets(conn, form, generation, candidate, previous=previous,
            user_id=user_id, is_admin=is_admin, preserved=preserved)
        generation.update(bundle_asset_state=state, bundle_assets=summary)
    from app.services.check_runner.tools import REGISTRY
    # Scope controls are offered only while new table capabilities use the scoped contract.
    generation['platform_modules'] = ([dict(name=name, label=tool.label) for name, tool in REGISTRY.items()]
                                      if sealed is None and authoring_enabled() else [])
    generation.update(catalog_revision=catalog['catalog_revision'], route=brief['route'], checks=checks,
        checks_status=status, checks_error=checks_error, issues=errors, notices=notices,
        external_assets=external, candidate=candidate,
        preview=dict(body=form.body, skill_md=_preserved_prompt(candidate) if candidate else form.body, bundle_files=bundle) if preserved
        else dict(body=assemble_body(form, author_text=author_text), skill_md=serialize_form_skill_md(form.name,
            candidate['skill_spec']['system_prompt'] if form.processing == 'document' and candidate else assemble_body(form, author_text=author_text)), bundle_files=bundle),
        checks_review_hash=digest(dict(raw=form.checks, checks=checks, status=status)))
    if base:
        from app.services.skill_reference_scope_service import build_candidate
        generation['reference_basis'] = build_candidate(conn, skill_id=base['skill_id'], file_ids=form.basis_file_ids,
            source=dict(form_draft_id=form_draft_id, source_revision=expected_revision, source_hash=generation['source_hash']),
            base=(row.get('generation_json') or {}).get('reference_baseline'), user_id=user_id, is_admin=is_admin,
            inherited_members=workspace_base['members'] if workspace_base else None)
    generation['prepared_hash'] = digest({k: generation.get(k) for k in ('source_hash', 'assembler_version', 'catalog_revision',
        'checks_review_hash', 'candidate', 'external_assets', 'issues', 'bundle_assets', 'reference_basis')})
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
                  user_id, is_admin=False, review_mode='organized', store=None, _workspace=False):
    row = forms._owned(conn, form_draft_id, user_id)
    if forms.is_question_form(row):
        from app.services.authoring_runtime_bridge import generate_bridge
        if review_mode != 'organized':
            raise forms.AuthoringFormError('bridge_legacy_options_forbidden', 422)
        return generate_bridge(conn, form_draft_id=form_draft_id, expected_revision=expected_revision, prepared_hash=prepared_hash,
            checks_review_hash=checks_review_hash, user_id=user_id, is_admin=is_admin, store=store)
    if parse_form(row['form_json']).mode == 'workflow':
        from app.services.workflow_form_service import generate_workflow_form
        return generate_workflow_form(conn, form_draft_id=form_draft_id, expected_revision=expected_revision,
            prepared_hash=prepared_hash, checks_review_hash=checks_review_hash, user_id=user_id,
            is_admin=is_admin, store=store)
    store = store or GeneralAuthoringDraftStore()
    row = forms._owned(conn, form_draft_id, user_id)
    if row['revision'] != expected_revision or row['state'] == 'archived':
        raise forms.AuthoringFormError('form_revision_conflict', 409)
    from app.services.authoring_writing import writing_entry_block_code, writing_form_issue
    _workspace_author_text(row, AuthoringFormInput.model_validate(row['form_json']), _workspace)
    forms.require_writing_entry(conn, row, row['form_json'], internal=_workspace)
    forms.require_independent_entry(conn, row, row['form_json'], internal=_workspace)
    blocked = writing_form_issue(AuthoringFormInput.model_validate(row['form_json']))
    if blocked:
        raise forms.AuthoringFormError(blocked, 409)
    g = _generation(row, expected_revision)
    blocked = writing_entry_block_code(((g or {}).get('candidate') or {}).get('skill_spec') or {})
    if blocked:
        raise forms.AuthoringFormError(blocked, 409)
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
    if g.get('issues'):
        raise forms.AuthoringFormError('form_platform_issues', 422, detail=dict(code='form_platform_issues', issues=g['issues']))
    if not g.get('bundle_asset_state') and _needs_bundle(g):
        raise forms.AuthoringFormError('form_prepare_required', 409)
    from app.services.authoring_bundle_asset_service import verify_upload_sources, _load_baseline, restore_bundle, BundleAssetError
    try:
        if g.get('bundle_asset_state'):
            verify_upload_sources(conn, g['bundle_asset_state'], user_id=user_id, is_admin=is_admin)
            _load_baseline(restore_bundle(g['bundle_asset_state']))
    except BundleAssetError as exc:
        raise forms.AuthoringFormError('form_file_not_accessible' if exc.code == 'asset_file_not_accessible' else 'form_source_changed', 409) from exc
    form = AuthoringFormInput.model_validate(row['form_json'])
    author_text = _workspace_author_text(row, form, _workspace)
    sealed = _confirmed_checklist(row, author_text)
    if sealed is not None and (g['checks'] != sealed['checks'] or review_mode != 'organized'):
        raise forms.AuthoringFormError('workspace_source_changed', 409)
    if digest(form.model_dump()) != g['source_hash']:
        raise forms.AuthoringFormError('form_source_changed', 409)
    if g.get('reference_basis'):
        from app.services.skill_reference_scope_service import validate_members, supports_trial
        gaps = validate_members(conn, g['reference_basis']['members'], user_id=user_id, is_admin=is_admin)
        if _workspace and gaps:
            raise forms.AuthoringFormError('workspace_reference_changed', 409)
        base_version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (g['base']['version_id'],))
        if not supports_trial(base_version or {}) and ever_published(conn, g['base']['skill_id']):
            wanted = {m['doc_id'] for m in g['reference_basis']['members'] if m['enabled']}
            prior = {m['doc_id'] for m in g['reference_basis']['baseline']['members'] if m['enabled']}
            if wanted != prior:
                raise forms.AuthoringFormError('reference_change_runtime_unsupported', 409)
    forms.validate_file_references(conn, form, user_id=user_id, is_admin=is_admin)
    try:
        catalog = sessions._brief_catalog(conn, user_id=user_id, is_admin=is_admin)
    except Exception as exc:
        raise forms.AuthoringFormError('form_catalog_unavailable', 503) from exc
    if catalog['catalog_revision'] != g['catalog_revision']:
        raise forms.AuthoringFormError('form_catalog_changed', 409)
    resources = apply_owner._resolve_resources(conn, resources=[dict(file_id=f, role='reference') for f in dict.fromkeys(form.basis_file_ids)], user_id=user_id, is_admin=is_admin)
    preserved = _preserved(row)
    bundle, external, errors = read_assets(conn, form, user_id=user_id, is_admin=is_admin, preserved=bool(preserved), author_text=author_text)
    if preserved:
        more, _ = preserved_form_checks(conn, form, g['base'], user_id=user_id, is_admin=is_admin)
        errors += more
    else:
        errors, _, _, candidate = deterministic_form_checks(form, catalog, resources,
            bundle=bundle, asset_errors=errors, checks=g['checks'], author_text=author_text,
            confirmed_checklist=sealed, workspace_material=_workspace_material(row, author_text))
    if errors:
        raise forms.AuthoringFormError('form_platform_issues', 422, detail=dict(code='form_platform_issues', issues=errors))
    if form.processing == 'table' and review_mode == 'raw_only':
        raise forms.AuthoringFormError('form_table_checks_required')
    if not g.get('candidate'):
        raise forms.AuthoringFormError('form_prepare_required', 409)
    candidate = deepcopy(g['candidate'])
    source = dict(form_draft_id=form_draft_id, source_revision=expected_revision, source_hash=g['source_hash'],
        assembler_version=ASSEMBLER_VERSION, candidate_hash=form_candidate_hash(candidate),
        checks_source=g['checks_status'] if review_mode != 'raw_only' else 'raw_only',
        checks_review_hash=checks_review_hash, external_assets=g['external_assets'],
        prepared_asset_digest=(g.get('bundle_assets') or {}).get('prepared_asset_digest'), confirmed=True)
    if _workspace:
        source['workspace_root_id'] = row['assist_json']['workspace_source']['root_id']
        if material := _workspace_material(row, author_text):
            source['workspace_material'] = material
        if sealed is not None:
            source['confirmed_checklist_hash'] = digest(sealed)
    from app.services.decision_rules_lifecycle import authoring_proof
    proof = authoring_proof(form)
    if proof:
        source['decision_authoring'] = proof
    if preserved:
        # Run/publish behaviour stays the kept version's own (see behavior_meta).
        source['preserved_runtime'] = {k: preserved.get(k) for k in ('skill_id', 'version_id', 'schema_version')}
    else:
        source.update(processing=form.processing, choices=form_choices(form), route=g['route'],
                      source_text=assemble_body(form, author_text=author_text), table_checks=g['checks'])
        if form.processing == 'document':
            from app.services.authoring_form_assembler import document_columns
            source['declared_columns'] = document_columns(form)
    # CAS the saved revision before entering the formal session. No model/lease is held in PG.
    row = fetch_one(conn, 'SELECT * FROM authoring_form_drafts WHERE form_draft_id=%s AND owner_user_id=%s FOR UPDATE', (form_draft_id, user_id))
    if row['revision'] != expected_revision or row['state'] == 'archived' or _generation(row, expected_revision)['prepared_hash'] != prepared_hash:
        raise forms.AuthoringFormError('form_revision_conflict', 409)
    g['started'] = True
    g['failed'] = False
    _persist(conn, form_draft_id=form_draft_id, user_id=user_id, generation=g)
    forms.cancel_current_analysis(user_id=user_id, form_draft_id=form_draft_id)
    try:
        if not _workspace and g.get('rebind_basis') and g.get('base'):
            sync_basis_bindings(conn, skill_id=g['base']['skill_id'], file_ids=form.basis_file_ids, user_id=user_id, is_admin=is_admin)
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
    if g.get('bundle_asset_state') and session.get('bundle_asset_state') != g['bundle_asset_state']:
        session = store.set_bundle_assets(user_id=user_id, session_id=g['session_id'], expected_revision=session['revision'],
            state=g['bundle_asset_state'], candidate=None)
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
    result['notices'] = list(g.get('notices') or [])
    result['version_id'] = result.pop('skill_version_id')
    if source.get('processing') == 'document':
        # Session acknowledgement carries only the single skill identity.
        # Read the entry from the persisted exact version.
        projected = _result(conn, g, user_id=user_id, is_admin=is_admin)
        if not projected or not projected.get('document_batch_entry'):
            raise forms.AuthoringFormError('form_document_entry_missing', 409)
        result = projected
    g['failed'] = False
    g['apply_result'] = result
    _persist(conn, form_draft_id=form_draft_id, user_id=user_id, generation=g, state='applied')
    return result
