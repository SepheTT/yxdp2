"""Keep the editable outline separate from the version and its sealed check results."""
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from fastapi import HTTPException
from pydantic import ValidationError

from app.core.config import get_settings
from app.core.database import dumps_json, fetch_one, loads_json
from app.schemas.report_blueprint import (
    BatchVerdict, Count, Ledger, Prose, ReportBlueprint, SourceColumn, blueprint_hash, default_batch_parts,
    default_blueprint, from_version,
)
from app.services.authoring_form_service import AuthoringFormError

ADAPTERS = {'record-checking', 'table-checking'}


def batch_capable(ws):
    adapter = ws.get('adapter_key')
    return (adapter in ADAPTERS or adapter == 'record-writing' or
            adapter == 'fixed-workflow' and (ws.get('adapter_draft') or {}).get('kind') in ('encounter_batch', 'table_batch'))


def draft_value(ws):
    if not batch_capable(ws):
        return None
    raw = ws.get('report_blueprint')
    return ReportBlueprint.model_validate(raw) if raw else default_blueprint()


def project(conn, ws, *, published):
    from app.services.authoring_runtime_bridge import core_answers, stable_id
    from app.services.report_blueprint_batch import batch_parts
    from app.services.report_blueprint_read import structured_choices
    from app.services.result_display import status_labels

    blueprint = draft_value(ws)
    if blueprint is None:
        return {}
    draft = ws.get('adapter_draft') or {}
    attempt = next((item for item in ws['attempts'].values()
                    if item['run_id'] == (ws.get('current') or {}).get('run_id')), None)
    checks = []
    labels = None
    if ws['adapter_key'] == 'table-checking':
        settings = draft.get('settings') or (attempt or {}).get('shape') or {}
        checks = [dict(key=check['check_id'], title=check['label']) for check in settings.get('checks', [])]
        labels = settings.get('labels')
    else:
        checkpoint = draft.get('checkpoint')
        if checkpoint is None and attempt:
            source = fetch_one(conn, 'SELECT generation_json FROM authoring_form_drafts WHERE form_draft_id=%s',
                               (attempt['source_draft_id'],))
            checkpoint = (loads_json((source or {}).get('generation_json'), {}) or {}).get('workspace_checkpoint')
        if checkpoint:
            checks = [dict(key=stable_id('check', aspect['id']), title=aspect['label'])
                      for aspect in core_answers(checkpoint)['C1']['aspects']]
            labels = (checkpoint.get('display') or {}).get('labels')
    public_blueprint = blueprint.model_dump(mode='json')
    if blueprint.batch.parts:
        public_blueprint['batch']['parts'] = [part.model_dump(mode='json') for part in batch_parts(blueprint, labels)]
    return dict(report_blueprint=public_blueprint, report_checks=checks, report_status_labels=status_labels(labels),
                report_batch_capable=True, report_single_capable=ws['adapter_key'] in ADAPTERS,
                report_batch_defaults=[part.model_dump(mode='json') for part in default_batch_parts(labels)],
                report_sources=structured_choices() if ws['adapter_key'] == 'record-checking' else [],
                report_requires_revision=bool(published and attempt and needs_revision(conn, ws, attempt)),
                report_templates=ws.get('report_templates', {}))


def bind_judgment(ws, binding, key, title):
    if not key or not title:
        raise AuthoringFormError('workspace_requirements_unconfirmed', 422)
    blueprint = draft_value(ws)
    outline = getattr(blueprint, binding['outline'])
    part = next((item for item in outline.parts if item.id == binding['part_id'] and isinstance(item, Ledger)), None)
    if part is None or len(part.judgment_columns) >= 20:
        raise AuthoringFormError('workspace_report_invalid', 422)
    if all(column.key != key for column in part.judgment_columns):
        part.judgment_columns.append(SourceColumn(key=key, title=title))
    save_outline(ws, blueprint.model_dump(mode='json'))


def remap_checks(ws, mapping):
    if not ws.get('report_blueprint'):
        return
    blueprint = draft_value(ws)
    for outline in (blueprint.single, blueprint.batch):
        for part in outline.parts:
            if isinstance(part, (Ledger, Count, BatchVerdict)):
                part.check_ids = list(dict.fromkeys(mapping.get(key, key) for key in part.check_ids))
            if isinstance(part, Ledger):
                for column in part.judgment_columns:
                    column.key = mapping.get(column.key, column.key)
    save_outline(ws, blueprint.model_dump(mode='json'))


def save_outline(ws, raw):
    previous = draft_value(ws)
    if previous is None:
        raise AuthoringFormError('workspace_report_unsupported', 409)
    try:
        blueprint = ReportBlueprint.model_validate(raw)
    except ValidationError as exc:
        raise AuthoringFormError('workspace_report_invalid', 422, detail='请检查报告大纲的设置。') from exc
    templates = ws.get('report_templates', {})
    if any(outline.template and outline.template not in templates for outline in (blueprint.single, blueprint.batch)):
        raise AuthoringFormError('workspace_report_template_missing', 422, detail='请选择这个工作区已上传的模板。')
    if blueprint != previous:
        ws.update(report_blueprint=blueprint.model_dump(mode='json'), review_target=None)


def _version(conn, attempt):
    return fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s AND skill_id=%s',
                     (attempt['version_id'], attempt['skill_id']))


def needs_revision(conn, ws, attempt):
    if not ws.get('report_blueprint'):
        return False
    version = _version(conn, attempt)
    return bool(version and draft_value(ws) != from_version(version))


def confirm(conn, ws, attempt):
    blueprint = draft_value(ws)
    if blueprint is None or not (ws.get('report_blueprint') or ws['adapter_key'] in ADAPTERS):
        return
    version = _version(conn, attempt)
    if (version.get('is_published') or version.get('snapshot_digest')) and blueprint != from_version(version):
        raise AuthoringFormError('workspace_report_needs_trial', 409, detail='请用修改后的大纲发起一次新版本试跑。')
    schema = loads_json(version['output_schema_json'], {}) or {}
    checks = {item['check_id'] for item in (schema.get('result_contract') or {}).get('checks', [])}
    for outline in (blueprint.single, blueprint.batch):
        for part in outline.parts:
            if not isinstance(part, (Ledger, Count, BatchVerdict)):
                continue
            selected = set(part.check_ids)
            if isinstance(part, Ledger):
                selected.update(column.key for column in part.judgment_columns)
            if selected - checks:
                raise AuthoringFormError('workspace_report_check_missing', 422,
                                         detail='报告引用了已移除的检查项，请更新报告大纲。')
    if any(isinstance(part, Count) and part.query for part in blueprint.batch.parts):
        from app.services.report_blueprint_metrics import field_choices, validate_query
        run = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (attempt['run_id'],))
        snapshot, _ = _batch_snapshot(conn, run, blueprint, user_id=run['user_id'], role='member')
        choices = {field['key']: {entry['key'] for entry in field['values']} for field in field_choices(snapshot)}
        try:
            for part in blueprint.batch.parts:
                if isinstance(part, Count) and part.query:
                    validate_query(part.query, snapshot.fields, snapshot.checks, snapshot.members,
                                   selected_checks=part.check_ids, selected_statuses=part.statuses, choices=choices)
        except ValueError as exc:
            raise AuthoringFormError('workspace_report_stat_invalid', 422, detail=str(exc)) from exc
    ws['review_target']['report_blueprint_hash'] = blueprint_hash(blueprint)


def set_version_outline(conn, version, raw):
    schema = loads_json(version.get('output_schema_json'), {}) or {}
    schema['report_blueprint'] = raw
    version['output_schema_json'] = dumps_json(schema)
    conn.execute('UPDATE skill_versions SET output_schema_json=%s WHERE skill_version_id=%s',
                 (version['output_schema_json'], version['skill_version_id']))


def _template_path(root_id, template):
    return get_settings().storage_root / 'report_templates' / root_id / (template + '.docx')


def save_template(conn, *, root_id, expected_workspace_revision, outline, filename, data, user_id, is_admin):
    from app.services import authoring_workspace_service as workspace
    from app.services.authoring_form_service import get_form
    from app.services.report_blueprint_word import WordTemplateError, sanitize_template

    workspace.require_workspace_writes()
    row, ws, _ = workspace._owned(conn, root_id, user_id, lock=True)
    workspace._expect(ws, expected_workspace_revision)
    blueprint = draft_value(ws)
    if blueprint is None:
        raise AuthoringFormError('workspace_report_unsupported', 409)
    try:
        clean = sanitize_template(data, filename)
    except WordTemplateError as exc:
        raise AuthoringFormError('workspace_report_template_invalid', 422, detail=str(exc)) from exc
    digest = sha256(clean).hexdigest()
    path = _template_path(root_id, digest)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as staged:
        temporary = Path(staged.name)
        try:
            staged.write(clean)
            staged.flush()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    ws.setdefault('report_templates', {})[digest] = Path(filename).name[:160]
    raw = blueprint.model_dump(mode='json')
    raw[outline]['template'] = digest
    save_outline(ws, raw)
    ws['workspace_revision'] += 1
    workspace._write(conn, row, ws)
    conn.commit()
    return get_form(conn, form_draft_id=root_id, user_id=user_id, is_admin=is_admin)


def _stage_templates(conn, version, root_id, owner, digests):
    from app.core.storage import resolve_legacy_stored_path
    from app.services.authoring_bundle_asset_service import enumerate_bundle, rebuild_imported_bundle_assets
    from app.services.authoring_form_assembler import safe_asset_path
    from app.services.local_skill_package_service import LocalPackageUpload, import_local_skill_package
    from app.services.report_blueprint_word import verified_template
    from app.services.skill_service import _resolve_version_bundle_root

    baseline = resolve_legacy_stored_path(_resolve_version_bundle_root(conn, version))
    files, _, _ = enumerate_bundle(baseline)
    for digest in digests:
        path = _template_path(root_id, digest)
        files[safe_asset_path(path.name, 'template')] = verified_template(path, digest)
    if 'checksums.json' in files:
        from app.services.portable_method_package_contract import build_checksums_manifest
        files['checksums.json'] = dumps_json(build_checksums_manifest(files)).encode('utf-8')
    saved = import_local_skill_package(conn, owner_user_id=owner,
        files=[LocalPackageUpload(filename=path, content=data) for path, data in sorted(files.items())])
    package = fetch_one(conn, 'SELECT bundle_root_path FROM skill_packages WHERE package_id=%s', (saved['package_id'],))
    root = package['bundle_root_path']
    conn.execute('''UPDATE skill_versions SET package_id=%s,bundle_root_path=%s,skill_md_path=%s
        WHERE skill_version_id=%s''', (saved['package_id'], root, str(Path(root) / 'SKILL.md'), version['skill_version_id']))
    version.update(package_id=saved['package_id'], bundle_root_path=root)
    metadata = loads_json(version.get('authoring_meta_json'), {}) or {}
    metadata['bundle_assets'] = rebuild_imported_bundle_assets(Path(root), skill_id=version['skill_id'],
                                                               version_id=version['skill_version_id'])
    version['authoring_meta_json'] = metadata


def freeze_for_publish(conn, version, root):
    ws = root.get('workspace')
    if not ws:
        if from_version(version) is not None:
            raise ValueError('workspace_review_target_changed')
        return
    blueprint = draft_value(ws)
    if blueprint is None or not (ws.get('report_blueprint') or ws['adapter_key'] in ADAPTERS):
        return
    target = ws.get('review_target') or {}
    outline_hash = blueprint_hash(blueprint)
    if target.get('report_blueprint_hash') != outline_hash:
        # Earlier authoring workspaces can complete the existing review without a retrofit.
        if not ws.get('report_blueprint') and not from_version(version):
            return
        raise ValueError('workspace_review_target_changed')
    templates = {outline.template for outline in (blueprint.single, blueprint.batch) if outline.template}
    if templates:
        _stage_templates(conn, version, ws['root_id'], root['owner_user_id'], templates)
    set_version_outline(conn, version, blueprint.model_dump(mode='json'))
    return outline_hash


def _trial(conn, root_id, run_id, actor, *, lock=False):
    from app.services import authoring_workspace_service as workspace
    from app.services.skill_run_router_service import SkillRunRouteError, get_skill_run_detail

    row, ws, _ = workspace._owned(conn, root_id, actor.user_id, lock=lock)
    blueprint = draft_value(ws)
    if blueprint is None:
        raise AuthoringFormError('workspace_report_unsupported', 409)
    attempt = workspace._attempt_for_run(ws, run_id)
    if not workspace._preview(conn, attempt, user_id=actor.user_id, is_admin=actor.is_admin):
        raise HTTPException(404, '试跑结果不可用。')
    try:
        detail = get_skill_run_detail(conn, run_id, user_id=actor.user_id, role=actor.role,
            department=actor.department, is_department_head=actor.is_department_head,
            report_outline=blueprint, report_prose=(ws.get('report_prose') or {}).get(run_id))
    except SkillRunRouteError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    if not detail.get('report_blueprint_view'):
        raise HTTPException(409, '这次试跑还没有可展示的报告。')
    return row, ws, attempt, blueprint, detail


def preview(conn, root_id, run_id, actor):
    _, _, _, _, detail = _trial(conn, root_id, run_id, actor)
    return detail['report_blueprint_view']


def regenerate(conn, root_id, run_id, actor, expected_revision):
    from app.services import authoring_workspace_service as workspace
    from app.services.general_task_service import _result_text_model
    from app.services.report_blueprint_service import generate_prose

    workspace.require_workspace_writes()
    row, ws, attempt, blueprint, detail = _trial(conn, root_id, run_id, actor, lock=True)
    workspace._expect(ws, expected_revision)
    if not any(isinstance(part, Prose) for part in blueprint.single.parts):
        raise HTTPException(409, '请先添加文字段落。')
    report = detail['analysis_result']['output_object']
    version = _version(conn, attempt)
    callback = _result_text_model(version, {}, run_id=run_id)
    prose = generate_prose(blueprint, report, call_model=lambda messages: callback(messages, []))
    ws.setdefault('report_prose', {})[run_id] = prose
    workspace._write(conn, row, ws)
    conn.commit()
    return preview(conn, root_id, run_id, actor)


def trial_word(conn, root_id, run_id, actor):
    from app.services.report_blueprint_word import render_word, verified_template

    _, _, _, blueprint, detail = _trial(conn, root_id, run_id, actor)
    digest = blueprint.single.template
    template = verified_template(_template_path(root_id, digest), digest) if digest else None
    return render_word(detail['report_blueprint_view'], template=template,
        skill_name=detail.get('skill_name') or '', generated_date=str(detail.get('ended_at') or '')[:10])


def _batch_snapshot(conn, run, blueprint, *, user_id, role):
    from collections import Counter
    from app.services import report_blueprint_batch as batch
    from app.services.batch_report_service import _report_schema
    marker = loads_json(run.get('inputs_json'), {}) or {}
    profile = 'user_table_review/v1' if marker.get('_table_review') else 'encounter_batch_v1' if marker.get('_batch_check') else None
    if profile in ('encounter_batch_v1', 'user_table_review/v1'):
        schema = _report_schema(conn, run, profile)
        return batch.read_snapshot(conn, run, schema, profile, blueprint, user_id=user_id, role=role), None
    summary = batch.ledger.Summary([], [], {}, Counter(), 0, [])
    report = loads_json(run.get('output_object_json'), {}) or {}
    version = fetch_one(conn, 'SELECT output_schema_json FROM skill_versions WHERE skill_version_id=%s',
                        (run['skill_version_id'],))
    output_schema = loads_json((version or {}).get('output_schema_json'), {}) or {}
    contract = output_schema.get('result_contract') or {}
    if run['status'] == 'success' and report.get('schema_version') == 'check_items/v1' and contract.get('checks'):
        from app.services.common_result_exit_service import verify_submission
        from app.services.check_items_contract import validate_saved
        from app.services.check_result_completion import saved_trace

        result = dict(output=run.get('output') or '', output_object=report, trace=saved_trace(run))
        if verify_submission(result, run_id=run['run_id'], version_id=run['skill_version_id']):
            report = validate_saved(report)
            binding = (loads_json(run.get('options_json'), {}) or {}).get('_table_object_binding') or {}
            table = binding.get('kind') == 'workspace_trial'
            source_marker, frozen = {}, {}
            if table:
                from app.services.authoring_workspace_table import frozen_run_source
                source_marker, frozen = frozen_run_source(conn, run['run_id'], binding, user_id=user_id,
                                                         is_admin=role == 'admin')
            summary.labels = (report.get('display') or {}).get('labels')
            if table:
                label = batch.batch_material_name(frozen, '第 1 份')
            else:
                from app.services.patient_record_report_presentation import record_identity

                record = fetch_one(conn, 'SELECT version_id FROM encounter_run_bindings WHERE run_id=%s', (run['run_id'],))
                label = record_identity(conn, record['version_id'])['label'] if record else '第 1 份'
            summary.objects.append((label, '试跑样本', '只能反映该份材料的结果。'))
            summary.members = [(dict(item_index=0), frozen, run, report, False)]
            members, fields, checks = batch.check_members(conn, summary, source_marker, contract,
                batch.needed_sources(blueprint), user_id=user_id, role=role, table=table)
            counts = Counter(entry['status'] for entry in members[0]['entries'])
            for key, title in checks.items():
                group = Counter(entry['status'] for entry in members[0]['entries'] if entry['check'] == key)
                summary.aspects.append((title, int(group['issue'] > 0), group['issue'],
                                        group['manual_required'], group['not_checked']))
            summary.counts.update(issue=int(counts['issue'] > 0), manual=int(counts['manual_required'] > 0),
                                  unfinished=int(counts['not_checked'] > 0),
                                  clear=int(not (counts['issue'] or counts['manual_required'] or counts['not_checked'])))
            return batch.BatchSnapshot(summary, members, fields, checks), '这次只试跑了单份。下面用这一份演示汇总。'
    return (batch.BatchSnapshot(summary, [], {}, {}, deliveries=None if blueprint.batch.parts else []),
            '这次只试跑了单份。换一批材料试跑后，这里会显示汇总。')


def batch_preview(conn, root_id, run_id, actor, *, raw=None, generate_revision=None):
    from app.services import authoring_workspace_service as workspace
    from app.services import report_blueprint_analysis as analysis, report_blueprint_batch as batch
    from app.services.report_blueprint_metrics import field_choices
    from app.services.skill_result_view_service import ResultViewError

    generate = generate_revision is not None
    if generate:
        workspace.require_workspace_writes()
        if raw is not None:
            raise HTTPException(422, '请先保存报告大纲，再生成分析预览。')
    row, ws, _ = workspace._owned(conn, root_id, actor.user_id, lock=generate)
    blueprint = draft_value(ws)
    if blueprint is None:
        raise HTTPException(409, '这个技能没有批量汇总。')
    attempt = workspace._attempt_for_run(ws, run_id)
    if not workspace._preview(conn, attempt, user_id=actor.user_id, is_admin=actor.is_admin):
        raise HTTPException(404, '试跑结果不可用。')
    if raw is not None:
        try:
            blueprint = ReportBlueprint.model_validate(raw)
        except ValidationError as exc:
            raise HTTPException(422, '请检查报告大纲的设置。') from exc
    run = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
    try:
        snapshot, note = _batch_snapshot(conn, run, blueprint, user_id=actor.user_id, role=actor.role)
    except ResultViewError as exc:
        raise HTTPException(exc.status, '这批试跑结果无法查看。') from exc
    digest = batch.snapshot_digest(blueprint, snapshot)
    cached = (ws.get('batch_report_prose') or {}).get(run_id) or {}
    prose = cached.get('analysis') if cached.get('digest') == digest else None
    if generate:
        workspace._expect(ws, generate_revision)
        if not snapshot.members or not any(isinstance(part, Prose) for part in blueprint.batch.parts):
            raise HTTPException(409, '请先添加分析段落并用一批材料试跑。')
        prose, _ = analysis.generate(run_id, blueprint, snapshot, batch.render(blueprint, snapshot, preview=True))
        try:
            live_run = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
            live, _ = _batch_snapshot(conn, live_run, blueprint, user_id=actor.user_id, role=actor.role)
        except ResultViewError as exc:
            raise HTTPException(exc.status, '这批试跑结果无法查看。') from exc
        if batch.snapshot_digest(blueprint, live) != digest:
            raise HTTPException(409, '试跑结果已变化，请重新打开汇总。')
        ws.setdefault('batch_report_prose', {})[run_id] = dict(digest=digest, analysis=prose)
        workspace._write(conn, row, ws)
        conn.commit()
    view = batch.render(blueprint, snapshot, analysis=prose, limit=batch.ledger.WORD_LIMIT, sample=note, preview=True)
    return dict(view=view, fields=field_choices(snapshot), can_generate=bool(snapshot.members))
