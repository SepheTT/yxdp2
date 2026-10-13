"""Table profile control for the existing V2 scheduler and iteration ledger."""
from app.services.ppi_review_content import content_at_least
import hashlib
import json
import time
from app.llm.provider_quota import ProviderQuotaExhausted, CODE as QUOTA_CODE
from datetime import datetime, timezone
from fastapi import HTTPException
from app.core.database import execute, fetch_one, dumps_json, loads_json, utc_now_iso
from app.services import workflow_v2_iteration_store as store
from app.services.ppi_review_workflow import (PROFILE, MAX_ITEMS, qualified_definition, clinical_item,
                                            definition_content_version, ITERATION_ID)
from app.services.general_workflow_v2_executors import NodeFailure, RunCancelled


# 16384 output tokens at ~80 tokens/s take ~205s; 360s covers prefill and
# generation variability, with another 120s here for retrieval and binding.
TABLE_ITEM_SECONDS = 480


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def budget(count):
    if type(count) is not int or not 1 <= count <= MAX_ITEMS:
        raise NodeFailure('workflow_iteration_limit_exceeded', '固定处方流程支持1至60张处方')
    return count * TABLE_ITEM_SECONDS + 600


def marker_for(conn, run_id):
    row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
    return row, loads_json((row or {}).get('inputs_json'), {}).get('_table_review')


def authorize(conn, run_id, user_id):
    from app.services.patient_record_run_context import load_user
    actor = load_user(conn, user_id)
    row, marker = marker_for(conn, run_id)
    if not marker or marker.get('kind') not in (PROFILE,'user_table_review/v1'):
        raise HTTPException(409, 'TABLE_REVIEW_REQUIRED')
    if row['user_id'] != actor.user_id and actor.role != 'admin':
        raise HTTPException(403, 'TABLE_REVIEW_ACCESS_DENIED')
    return row, marker


def read_access(conn, run_id, user_id):
    from app.services.general_workflow_v2_service import DependencyUnavailable
    row, marker = marker_for(conn, run_id)
    if not marker:
        return False, None
    try:
        authorize(conn, run_id, user_id)
        if marker['kind']=='user_table_review/v1':
            from app.services.user_table_review import read_material as read_user_material
            if digest(read_user_material(conn,marker['inputs'],user_id)) != marker['material_hash']:
                raise ValueError('table_changed')
        else:
            read_material(conn, marker['inputs'], user_id, marker)
        from app.services.general_workflow_v2_service import DbDependencyResolver
        from app.services.patient_record_run_context import load_user
        actor = load_user(conn, user_id)
        resolver = DbDependencyResolver(conn, user_id=user_id, is_admin=actor.role == 'admin')
        for source in marker.get('sources',[]):
            resolver._readable_document(source['doc_id'])
        if marker['kind']=='user_table_review/v1':
            for item in store.items(conn, run_id):
                saved = loads_json(item['result_json'], {}) or {}
                for source in (saved.get('child_run') or {}).get('source_refs', []):
                    resolver._readable_document(source['document_id'])
    except (HTTPException, ValueError, NodeFailure, DependencyUnavailable):
        return True, 'TABLE_REVIEW_ACCESS_DENIED'
    return True, None


def read_material(conn, inputs, user_id, marker=None):
    from app.services.general_task_service import _resolve_runtime_files
    from app.services.patient_record_run_context import load_user
    from app.services.table_prescription_material import prepare_table_prescriptions
    actor = load_user(conn, user_id)
    # This existing resolver owns file visibility, lifecycle and storage checks.
    files = _resolve_runtime_files(conn, [inputs['file']], user_id=user_id, is_admin=actor.role == 'admin')
    mapping = json.loads(inputs['mapping'])
    allowed = {'sheet', 'header_rows', 'data_start_row', 'column_mapping', 'mapping_version'}
    if not isinstance(mapping, dict) or not set(mapping) <= allowed:
        raise ValueError('workflow_table_mapping_invalid')
    from app.services.terminology_vocabulary import LEGACY_REF
    # No marker means a new preview/run. An existing unmarked run is legacy.
    ref = (marker.get('terminology_ref', LEGACY_REF) if marker is not None else None)
    if marker is not None and not isinstance(ref, dict):
        raise ValueError('terminology_ref_invalid')
    from app.services.terminology_store import resolve_snapshot, select_for_version
    snapshot = None
    if marker is None:
        # PPI uploads have no hospital identity chain: public only. A host with
        # an approved version identity can pass its release to the pure builder.
        snapshot = select_for_version(conn)['snapshot']
    elif ref.get('mode') == 'release':
        snapshot = resolve_snapshot(conn, ref)
    material = prepare_table_prescriptions(files[0]['stored_path'], file_id=inputs['file'],
                                          terminology_ref=ref, terminology_snapshot=snapshot, **mapping)
    if marker is not None and marker.get('matcher_version') is not None:
        from app.services.ppi_review_content import apply_content_matcher
        if marker['matcher_version'] != 'whole-cell-pair/v2':
            raise ValueError('terminology_matcher_version_unsupported')
        snapshot = snapshot or resolve_snapshot(conn, material['terminology_ref'])
        material = apply_content_matcher(material, content_version='v9', snapshot=snapshot)
    return material


def source_snapshot(conn, definition, user_id):
    from app.services.general_workflow_v2_service import DbDependencyResolver
    from app.services.patient_record_run_context import load_user
    actor = load_user(conn, user_id)
    resolver = DbDependencyResolver(conn, user_id=user_id, is_admin=actor.role == 'admin')
    body = next(n for n in definition['nodes'] if n['id'] == 'review_prescriptions')['config']['body']
    refs = next(n for n in body['nodes'] if n['id'] == 'guidelines')['config']['scope_refs']
    snapshot = []
    for ref in refs:
        live = resolver._readable_document(ref['id'])
        snapshot.append({k: live.get(k) for k in ('doc_id', 'version_label', 'active_parse_run_id')})
    return snapshot


def freeze(ctx, material):
    from app.services.general_workflow_v2_service import workflow_v2_hashes
    from app.services.patient_record_publish_service import version_fingerprint
    from app.services.ppi_review_content import load_content
    definition = ctx.table_definition
    if not qualified_definition(definition):
        raise NodeFailure('workflow_table_profile_invalid', '处方表流程结构未通过固定组合校验')
    expected = (getattr(ctx, 'runtime_options', {}) or {}).get('table_material_hash')
    count = len(material['prescriptions'])
    seconds = budget(count)
    with ctx.conn_factory() as conn:
        row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR UPDATE', (ctx.parent_run_id,))
        if row['user_id'] != ctx.user_id:
            raise NodeFailure('workflow_table_access_denied', '运行身份不一致')
        version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (row['skill_version_id'],))
        inputs = loads_json(row['inputs_json'], {})
        current = inputs.get('_table_review')
        preview_hash = current.get('preview_material_hash') if current and current.get('matcher_version') else digest(material)
        if expected and expected != preview_hash:
            raise NodeFailure('workflow_table_preview_drift', '表格已变化，请重新预览确认')
        if current:
            revalidate(conn, row, current, material=material)
            if current['hashes'] != workflow_v2_hashes(definition):
                raise NodeFailure('workflow_table_freeze_drift', '流程冻结内容已变化')
        else:
            preview_material_hash = digest(material)
            version_name = definition_content_version(definition)
            if content_at_least(version_name, 9):
                from app.services.ppi_review_content import apply_content_matcher
                from app.services.terminology_store import resolve_snapshot
                snapshot = resolve_snapshot(conn, material['terminology_ref'])
                upgraded = apply_content_matcher(material, content_version=version_name, snapshot=snapshot)
                material.clear()
                material.update(upgraded)
            current = {'kind': PROFILE, 'hashes': workflow_v2_hashes(definition),
                       'version_fingerprint': version_fingerprint(version),
                       'model_snapshot': ctx.table_model_snapshot,
                       'inputs': dict(ctx.workflow_inputs), 'material_hash': digest(material),
                       'content_hash': digest(load_content(definition_content_version(definition))),
                       'sources': source_snapshot(conn, definition, row['user_id']),
                       'budget_seconds': seconds, 'started_at': utc_now_iso(), 'item_count': count}
            if loads_json(row.get('skill_version_snapshot_json'), {}).get('_runtime_limits_enabled'):
                from types import SimpleNamespace
                from app.services.runtime_limits import capacity_limits, derive_budget
                content = load_content(definition_content_version(definition))
                item_limits = derive_budget(capacity_limits(SimpleNamespace(model_capacity=(ctx.table_model_snapshot or {}).get('model_capacity'))),
                    route='ppi_table', checks=[dict(check_id=c['check_key'],label=c['check_key']) for c in content['checks']], objects=count,
                    concurrency=next(n for n in definition['nodes'] if n['id']==ITERATION_ID)['config']['max_concurrency'])
                current.update(runtime_limits=item_limits, budget_seconds=item_limits['T'])
                from app.services.runtime_limits import freeze_pool
                freeze_pool(conn,ctx.parent_run_id,item_limits)

            if 'matcher_version' in material:
                current.update(matcher_version=material['matcher_version'], preview_material_hash=preview_material_hash)
            if 'terminology_ref' in material:
                current['terminology_ref'] = dict(material['terminology_ref'])
            for index, prescription in enumerate(material['prescriptions']):
                store.insert_table(conn, ctx.parent_run_id, index, prescription)
            inputs['_table_review'] = current
            execute(conn, 'UPDATE general_runs SET inputs_json=%s WHERE run_id=%s', (dumps_json(inputs), ctx.parent_run_id))
        conn.commit()
    elapsed = max(0, (datetime.now(timezone.utc) - datetime.fromisoformat(current['started_at'])).total_seconds())
    from app.services.runtime_limits import parent_seconds
    ctx.deadline = time.monotonic() + parent_seconds(max(0, current['budget_seconds'] - elapsed),
        loads_json(row.get('skill_version_snapshot_json'), {}))
    ctx.table_marker = current
    return [clinical_item(p, content_version=definition_content_version(definition))
            for p in material['prescriptions']]


def revalidate(conn, row, marker, *, material=None, check_model=True):
    from app.services.general_workflow_v2_service import prepare_workflow_v2_run, WorkflowV2Error
    from app.services.patient_record_run_context import load_user
    from app.services.patient_record_publish_service import version_fingerprint
    from app.services.ppi_review_content import load_content
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (row['skill_version_id'],))
    definition = loads_json((version or {}).get('compiled_dsl_json'), {})
    if not qualified_definition(definition) or version_fingerprint(version) != marker['version_fingerprint']:
        raise NodeFailure('workflow_table_freeze_drift', '流程版本已变化，请新建运行')
    # Freeze uses the prepared execution definition, including host-resolved
    # dependencies. Rebuild that same definition from the current Version;
    # hashing the saved draft directly invents drift on every draft preview.
    actor = load_user(conn, row['user_id'])
    try:
        definition, _, hashes = prepare_workflow_v2_run(conn,
            parent_skill_id=row['skill_id'], workflow_definition=definition,
            user_id=row['user_id'], is_admin=actor.role == 'admin',
            skill_version_id=row['skill_version_id'],
            version_is_published=bool(version.get('is_published')))
    except WorkflowV2Error as exc:
        raise NodeFailure('workflow_table_freeze_drift', '流程依赖已变化，请新建运行') from exc
    model_snapshot = resolve_model(conn, row['run_id'])[1] if check_model else marker['model_snapshot']
    if 'model_capacity' not in marker['model_snapshot']:
        model_snapshot.pop('model_capacity', None)
    if (hashes != marker['hashes']
            or digest(load_content(definition_content_version(definition))) != marker['content_hash']
            or source_snapshot(conn, definition, row['user_id']) != marker['sources']
            or (check_model and model_snapshot != marker['model_snapshot'])
            or marker['budget_seconds'] != marker.get('runtime_limits', {}).get('T', budget(marker['item_count']))):
        raise NodeFailure('workflow_table_freeze_drift', '流程或知识来源已变化，请新建运行')
    from app.services.terminology_vocabulary import LEGACY_REF, load_seed, validate_legacy_ref
    ref = marker.get('terminology_ref', LEGACY_REF)
    try:
        if ref.get('mode') == 'legacy':
            validate_legacy_ref(ref)
        elif ref.get('mode') == 'release':
            from app.services.terminology_store import resolve_snapshot
            resolve_snapshot(conn, ref)
        else:
            load_seed(ref)
    except (ValueError, TypeError, AttributeError) as exc:
        raise NodeFailure('workflow_table_freeze_drift', '固定术语版本不可用，请核查原版本') from exc
    expected_matcher = load_content(definition_content_version(definition)).get('terminology_matcher_version')
    if marker.get('matcher_version') != expected_matcher:
        raise NodeFailure('workflow_table_freeze_drift', '固定匹配版本不一致')
    material = material or read_material(conn, marker['inputs'], row['user_id'], marker)
    expected_ref = None if ref == LEGACY_REF else ref
    if material.get('terminology_ref') != expected_ref:
        raise NodeFailure('workflow_table_freeze_drift', '固定术语版本不一致')
    if digest(material) != marker['material_hash']:
        raise NodeFailure('workflow_table_freeze_drift', '文件或列对应已变化，请新建运行')
    rows = store.items(conn, row['run_id'])
    if len(rows) != marker['item_count'] or any(
            r['profile'] != PROFILE or r['item_key'] != p['item_key']
            or loads_json(r['frozen_input_json'], None) != p
            for r, p in zip(rows, material['prescriptions'])):
        raise NodeFailure('workflow_table_freeze_drift', '处方账本冻结内容不一致')


def execute_items(ctx, run_item):
    """Use V2 run_item callback; this is control/persistence, not a batch runtime."""
    if content_at_least(definition_content_version(ctx.table_definition), 7):
        return _execute_concurrent_items(ctx, run_item)
    with ctx.conn_factory() as conn, store.executor_lock(conn, ctx.parent_run_id + ':table-items') as acquired:
        if not acquired:
            raise NodeFailure('workflow_table_executor_busy', '该批已有执行者')
        row, marker = marker_for(conn, ctx.parent_run_id)
        revalidate(conn, row, marker)
        conn.commit()
        for saved in store.items(conn, ctx.parent_run_id):
            ensure_not_cancelled(conn, ctx.parent_run_id)
            ctx.check_budget()
            if ctx.table_store_failed:
                raise NodeFailure('workflow_table_store_failed', '处方保存失败，已停止派发')
            if run_models_active(ctx.parent_run_id):
                raise NodeFailure('workflow_table_model_active', '上项模型调用尚未终止，已暂停派发')
            from app.services.batch_check_service import heartbeat
            heartbeat(conn, ctx.parent_run_id)
            # Saved canonical success is authoritative even after a lost parent checkpoint.
            if saved['result_json'] is not None:
                canonical = loads_json(saved['result_json'], {}).get('result', {})
                if canonical.get('item_key') != saved['item_key'] or canonical.get('run_id') != ctx.parent_run_id:
                    raise NodeFailure('workflow_table_result_identity_invalid', '已保存处方结果身份不一致')
                if saved['status'] != 'success':
                    store.update_table(conn, saved, status='success')
                continue
            if saved['status'] == 'success':
                raise NodeFailure('workflow_table_saved_result_missing', '成功项缺少已保存结果')
            if saved['status'] == 'running' and model_inflight(saved):
                raise NodeFailure('workflow_table_model_active', '该项模型调用仍在运行')
            if saved['attempt'] >= 3:
                continue
            revalidate(conn, row, marker)
            conn.commit()
            saved = store.update_table(conn, saved, status='running', retry=True, cost={})
            ctx.table_item = saved
            ctx.table_deliveries = ()
            ctx.table_guideline_refs = frozenset()
            ctx.table_guideline_passages = None
            ctx.table_cost = {'logical_calls': 0, 'http_attempts': 0, 'prompt_tokens': 0,
                              'completion_tokens': 0, 'duration_ms': 0, 'model_duration_ms': 0,
                              'retrieval_cost': 'unknown', 'inflight': False}
            started = time.monotonic()
            ctx.table_item_deadline = min(ctx.deadline, started + marker.get('runtime_limits', {}).get('item_seconds', TABLE_ITEM_SECONDS))
            try:
                prescription = loads_json(saved['frozen_input_json'], {})
                if prescription['status'] != 'ready':
                    raise NodeFailure('workflow_table_input_invalid', '处方结构需要核对')
                if not prescription['ppi_medication_ids']:
                    from app.services.table_review_result_contract import validate_table_review_result
                    value = validate_table_review_result(prescription, {}, run_id=ctx.parent_run_id,
                        registry=ctx.registry, deliveries=(), allowed_document_ids=frozenset())
                    failure = {}
                else:
                    _, value, _, failure = run_item(saved['item_index'])
                ensure_not_cancelled(conn, ctx.parent_run_id)
                ctx.check_budget()
                if time.monotonic() >= ctx.table_item_deadline:
                    raise NodeFailure('workflow_table_item_budget_exceeded', f'本处方超过{TABLE_ITEM_SECONDS}秒预算')
                revalidate(conn, row, marker)
                conn.commit()
                ctx.table_cost['duration_ms'] = int((time.monotonic() - started) * 1000)
                if ctx.table_store_failed:
                    raise NodeFailure('workflow_table_store_failed', '处方保存失败，已停止派发')
                if failure:
                    ctx.table_cost['outcome_unknown'] = bool(ctx.table_cost.get('inflight'))
                    store.update_table(conn, saved, status='failed', cost=ctx.table_cost,
                                       error_code=failure.get('error_code', 'workflow_table_item_failed'),
                                       rejection_diagnostics=failure.get('rejection_diagnostics'))
                else:
                    snapshot = {'result': value, 'deliveries': [d.__dict__ for d in ctx.table_deliveries]}
                    store.update_table(conn, saved, status='success', result=snapshot, cost=ctx.table_cost)
            except ProviderQuotaExhausted:
                # Account failures consume no item retry; saved results stay intact.
                store.update_table(conn, saved, status='pending', quota_pause=True, cost=ctx.table_cost, error_code=QUOTA_CODE)
                marker['quota_paused_at'] = utc_now_iso()
                inputs = loads_json(row['inputs_json'], {})
                inputs['_table_review'] = marker
                execute(conn, 'UPDATE general_runs SET inputs_json=%s WHERE run_id=%s', (dumps_json(inputs), ctx.parent_run_id))
                conn.commit()
                raise
            except RunCancelled:
                ctx.table_cost['duration_ms'] = int((time.monotonic() - started) * 1000)
                ctx.table_cost['outcome_unknown'] = bool(ctx.table_cost['logical_calls'])
                store.update_table(conn, saved, status='failed', cost=ctx.table_cost, error_code='workflow_table_cancelled')
                raise
            except NodeFailure as exc:
                if ctx.table_store_failed:
                    raise
                ctx.table_cost['duration_ms'] = int((time.monotonic() - started) * 1000)
                ctx.table_cost['outcome_unknown'] = bool(ctx.table_cost['logical_calls'])
                store.update_table(conn, saved, status='failed', cost=ctx.table_cost, error_code=exc.code,
                                   rejection_diagnostics=getattr(exc, 'rejection_diagnostics', None))
                if exc.code in ('workflow_run_budget_exceeded', 'workflow_table_freeze_drift'):
                    raise
            finally:
                ctx.table_item = None
                ctx.table_item_deadline = 0.0
        return store.table_projection(conn, ctx.parent_run_id)


def _execute_concurrent_items(ctx, run_item):
    """One ledger coordinator, bounded rolling dispatch, private item contexts.

    Only this thread transitions item statuses. Provider response/cost writers
    keep their existing attempt CAS and short connections. In-flight calls are
    allowed to settle before releasing the batch lock, including on cancellation.
    """
    from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
    from copy import copy
    from app.services.batch_check_service import heartbeat
    concurrency = next(n for n in ctx.table_definition['nodes']
                       if n['id'] == 'review_prescriptions')['config']['max_concurrency']
    stop = threading.Event()
    ctx.table_stop = stop
    ctx.table_stop_errors = []
    fatal = None
    with ctx.conn_factory() as conn, store.executor_lock(conn, ctx.parent_run_id + ':table-items') as acquired:
        if not acquired:
            raise NodeFailure('workflow_table_executor_busy', '该批已有执行者')
        row, marker = marker_for(conn, ctx.parent_run_id)
        revalidate(conn, row, marker)
        conn.commit()
        if run_models_active(ctx.parent_run_id):
            raise NodeFailure('workflow_table_model_active', '上次模型调用尚未终止，已暂停派发')
        pending = {}
        queued = iter(store.items(conn, ctx.parent_run_id))
        exhausted = False
        pool = ThreadPoolExecutor(max_workers=concurrency)

        last_heartbeat = 0.0
        def check_dispatch(*, recheck=True):
            nonlocal last_heartbeat
            ensure_not_cancelled(conn, ctx.parent_run_id)
            ctx.check_budget()
            if ctx.table_stop_errors:
                raise ctx.table_stop_errors[0]
            if ctx.table_store_failed or any(local.table_store_failed for _, local, _ in pending.values()):
                raise NodeFailure('workflow_table_store_failed', '处方保存失败，已停止派发')
            if recheck: revalidate(conn, row, marker)
            if time.monotonic() - last_heartbeat >= 5:
                heartbeat(conn, ctx.parent_run_id)
                last_heartbeat = time.monotonic()
            conn.commit()

        def work(saved, local):
            local.check_budget()
            prescription = loads_json(saved['frozen_input_json'], {})
            if prescription['status'] != 'ready':
                raise NodeFailure('workflow_table_input_invalid', '处方结构需要核对')
            if not prescription['ppi_medication_ids']:
                from app.services.table_review_result_contract import validate_table_review_result
                value = validate_table_review_result(prescription, {}, run_id=ctx.parent_run_id,
                    registry=local.registry, deliveries=(), allowed_document_ids=frozenset(), content_version=definition_content_version(ctx.table_definition))
                return saved['item_index'], value, frozenset(), {}
            return run_item(saved['item_index'], local)

        try:
            while pending or not exhausted:
                drain = getattr(ctx, 'table_journal_drain', None)
                if drain is not None: drain()
                if fatal is None:
                    try:
                        check_dispatch(recheck=False)
                    except Exception as exc:
                        fatal = exc
                        stop.set()
                # Process all observed completions before rolling dispatch. A
                # quota/storage/contract failure cannot hide behind another success.
                done = [future for future in pending if future.done()]
                for future in done:
                    saved, local, started = pending[future]
                    local.table_cost['duration_ms'] = int((time.monotonic() - started) * 1000)
                    try:
                        _, value, _, failure = future.result()
                        if local.table_store_failed:
                            raise NodeFailure('workflow_table_store_failed', '处方保存失败，已停止派发')
                        if failure and failure.get('error_code') in (
                                'workflow_run_budget_exceeded', 'workflow_table_freeze_drift',
                                'workflow_table_store_failed', 'workflow_execution_limit_exceeded'):
                            raise NodeFailure(failure['error_code'])
                        if failure:
                            local.table_cost['outcome_unknown'] = bool(local.table_cost.get('inflight'))
                            store.update_table(conn, saved, status='failed', cost=local.table_cost,
                                error_code=failure.get('error_code', 'workflow_table_item_failed'),
                                rejection_diagnostics=failure.get('rejection_diagnostics'))
                        else:
                            # Revalidate before accepting a canonical result, even
                            # if the worker completed while a sibling stopped dispatch.
                            ensure_not_cancelled(conn, ctx.parent_run_id)
                            ctx.check_budget()
                            revalidate(conn, row, marker)
                            conn.commit()
                            if time.monotonic() >= local.table_item_deadline:
                                raise NodeFailure('workflow_table_item_budget_exceeded')
                            snapshot = {'result': value, 'deliveries': [d.__dict__ for d in local.table_deliveries]}
                            store.update_table(conn, saved, status='success', result=snapshot, cost=local.table_cost)
                    except ProviderQuotaExhausted as exc:
                        store.update_table(conn, saved, status='pending', quota_pause=True,
                                           cost=local.table_cost, error_code=QUOTA_CODE)
                        marker['quota_paused_at'] = utc_now_iso()
                        inputs = loads_json(row['inputs_json'], {})
                        inputs['_table_review'] = marker
                        execute(conn, 'UPDATE general_runs SET inputs_json=%s WHERE run_id=%s',
                                (dumps_json(inputs), ctx.parent_run_id))
                        conn.commit()
                        if fatal is None: fatal = exc
                        stop.set()
                    except (RunCancelled, NodeFailure) as exc:
                        if local.table_store_failed:
                            ctx.table_store_failed = True
                            stop.set()
                        local.table_cost['outcome_unknown'] = bool(local.table_cost.get('inflight'))
                        code = 'workflow_table_cancelled' if isinstance(exc, RunCancelled) else exc.code
                        store.update_table(conn, saved, status='failed', cost=local.table_cost, error_code=code,
                                           rejection_diagnostics=getattr(exc, 'rejection_diagnostics', None))
                        if isinstance(exc, RunCancelled) or code in (
                                'workflow_run_budget_exceeded', 'workflow_table_freeze_drift',
                                'workflow_table_store_failed', 'workflow_execution_limit_exceeded'):
                            if fatal is None: fatal = exc
                            stop.set()
                    except Exception as exc:
                        # A persistence fault is a batch stop, never converted to
                        # a synthetic success or followed by another dispatch.
                        if fatal is None: fatal = exc
                        stop.set()
                    finally:
                        del pending[future]
                if fatal is None and stop.is_set():
                    fatal = ctx.table_stop_errors[0] if ctx.table_stop_errors else NodeFailure('workflow_table_store_failed', '处方保存失败，已停止派发')
                while fatal is None and not exhausted and len(pending) < concurrency:
                    try:
                        check_dispatch()
                        saved = next(queued)
                    except StopIteration:
                        exhausted = True
                        break
                    except Exception as exc:
                        fatal = exc
                        stop.set()
                        break
                    if saved['result_json'] is not None:
                        canonical = loads_json(saved['result_json'], {}).get('result', {})
                        if canonical.get('item_key') != saved['item_key'] or canonical.get('run_id') != ctx.parent_run_id:
                            raise NodeFailure('workflow_table_result_identity_invalid')
                        if saved['status'] != 'success': store.update_table(conn, saved, status='success')
                        continue
                    if saved['status'] == 'success': raise NodeFailure('workflow_table_saved_result_missing')
                    if saved['status'] == 'running' and model_inflight(saved):
                        raise NodeFailure('workflow_table_model_active')
                    if saved['attempt'] >= 3: continue
                    saved = store.update_table(conn, saved, status='running', retry=True, cost={})
                    local = copy(ctx)
                    local.table_item = saved
                    local.table_deliveries = ()
                    local.table_guideline_refs = frozenset()
                    local.table_guideline_passages = None
                    local.table_store_failed = False
                    local.table_cost = {'logical_calls': 0, 'http_attempts': 0, 'prompt_tokens': 0,
                        'completion_tokens': 0, 'duration_ms': 0, 'model_duration_ms': 0,
                        'retrieval_cost': 'unknown', 'inflight': False}
                    started = time.monotonic()
                    local.table_item_deadline = min(ctx.deadline, started + marker.get('runtime_limits', {}).get('item_seconds', TABLE_ITEM_SECONDS))
                    def check_item(local=local):
                        ctx.check_budget()
                        if stop.is_set(): raise NodeFailure('workflow_table_dispatch_stopped')
                        if time.monotonic() >= local.table_item_deadline:
                            raise NodeFailure('workflow_table_item_budget_exceeded')
                    local.check_budget = check_item
                    factory = getattr(ctx, 'llm_invoke_factory', None)
                    if factory is not None: local.llm_invoke = factory(local)
                    future = pool.submit(work, saved, local)
                    pending[future] = (saved, local, started)
                if fatal is not None: exhausted = True
                if pending: wait(pending, timeout=0.1, return_when=FIRST_COMPLETED)
            if fatal is not None: raise fatal
            return store.table_projection(conn, ctx.parent_run_id)
        finally:
            stop.set()
            pool.shutdown(wait=True, cancel_futures=False)


# Live requests are registered before the HTTP call. A timed-out scheduler
# cannot allow continuation while that provider thread is still running.
import threading
import uuid
HOST_ID = uuid.uuid4().hex
_ACTIVE = set()
_ACTIVE_LOCK = threading.Lock()


def call_key(item):
    return (item['parent_run_id'], item['item_index'], item['attempt'])


def model_inflight(item):
    cost = loads_json(item['cost_json'], {})
    if not cost.get('inflight'):
        return False
    if cost.get('host_id') != HOST_ID:
        # Unknown outcome after a process crash; the stale parent gate controls retry.
        return False
    with _ACTIVE_LOCK:
        return call_key(item) in _ACTIVE


def persist_cost(ctx, item, cost):
    # Late completions may update their own cost, never a newer attempt/result.
    with ctx.conn_factory() as conn:
        execute(conn, '''UPDATE workflow_v2_iteration_items SET cost_json=%s
            WHERE parent_run_id=%s AND item_index=%s AND iteration_node_id='review_prescriptions'
            AND attempt=%s ''',
            (dumps_json(cost), item['parent_run_id'], item['item_index'], item['attempt']))
        conn.commit()


def persist_model_response(ctx, item, content):
    try:
        with ctx.conn_factory() as conn:
            store.save_table_model_response(conn, item, content)
    except Exception:
        ctx.table_store_failed = True
        if getattr(ctx, 'table_stop', None) is not None: ctx.table_stop.set()
        raise NodeFailure('workflow_table_store_failed', '模型响应保存失败，已停止派发') from None


def invoke_model(ctx, invoke):
    saved = dict(ctx.table_item)
    cost = ctx.table_cost  # capture; later items cannot receive this call's cost
    previous = {k: cost.get(k, 0) for k in ('http_attempts', 'prompt_tokens', 'completion_tokens', 'model_duration_ms')}
    cost.update(logical_calls=cost.get('logical_calls', 0) + 1, http_attempts=None, prompt_tokens=None, completion_tokens=None,
                inflight=True, host_id=HOST_ID)
    key = call_key(saved)
    with _ACTIVE_LOCK:
        _ACTIVE.add(key)
    started = time.monotonic()
    try:
        try:
            persist_cost(ctx, saved, cost)  # no call when accounting storage fails
        except Exception:
            ctx.table_store_failed = True
            if getattr(ctx, 'table_stop', None) is not None: ctx.table_stop.set()
            raise NodeFailure('workflow_table_store_failed', '费用保存失败，已停止派发')
        data = invoke()
        usage = data.get('usage') or {}
        for field, value in {'http_attempts': 1, 'prompt_tokens': usage.get('prompt_tokens'),
                             'completion_tokens': usage.get('completion_tokens')}.items():
            cost[field] = previous[field] + value if previous[field] is not None and value is not None else None
        persist_model_response(ctx, saved, data['choices'][0]['message'].get('content'))
        return data
    finally:
        cost.update(inflight=False, model_duration_ms=(previous['model_duration_ms'] or 0) + int((time.monotonic() - started) * 1000))
        try:
            try:
                persist_cost(ctx, saved, cost)
            except Exception:
                ctx.table_store_failed = True
                if getattr(ctx, 'table_stop', None) is not None: ctx.table_stop.set()
                raise NodeFailure('workflow_table_store_failed', '费用保存失败，已停止派发')
        finally:
            with _ACTIVE_LOCK:
                _ACTIVE.discard(key)


def continue_table(conn, run_id, *, user_id):
    _, marker = authorize(conn,run_id,user_id)
    if marker['kind']=='user_table_review/v1':
        from app.services.user_table_review import continue_table as continue_user_table
        return continue_user_table(conn, run_id, user_id=user_id)
    from app.services import general_task_service as tasks
    from app.services.batch_check_service import recently_active
    tasks._ensure_skill_runs_create_accept()
    row, marker = authorize(conn, run_id, user_id)
    conn.commit()
    with store.executor_lock(conn, run_id) as free, store.executor_lock(conn, run_id + ':table-items') as items_free:
        row, marker = authorize(conn, run_id, user_id)
        if not free or not items_free or row['status'] == 'queued' or (row['status'] == 'running' and recently_active(row)):
            return {'run_id': run_id, 'status': row['status'], 'executor_active': True}
        rows = store.items(conn, run_id)
        all_saved = all(r['result_json'] is not None for r in rows) and len(rows) == marker['item_count']
        revalidate(conn, row, marker, check_model=not all_saved)
        if any(model_inflight(r) for r in rows):
            return {'run_id': run_id, 'status': row['status'], 'executor_active': True}
        if all_saved:
            for saved in rows:
                canonical = loads_json(saved['result_json'], {}).get('result', {})
                if canonical.get('item_key') != saved['item_key'] or canonical.get('run_id') != run_id:
                    raise HTTPException(409, 'TABLE_REVIEW_SAVED_RESULT_INVALID')
                if saved['status'] != 'success':
                    store.update_table(conn, saved, status='success')
            reports = store.table_projection(conn, run_id)
            output = {'reports': reports, 'batch_status': 'all_succeeded'}
            execute(conn, """UPDATE general_runs SET status='success',output_object_json=%s,
                output=%s,cancel_requested_at=NULL,ended_at=%s,error_text=NULL,error_stage=NULL
                WHERE run_id=%s""", (dumps_json(output), dumps_json(reports), utc_now_iso(), run_id))
            conn.commit()
            return {'run_id': run_id, 'status': 'success', 'executor_active': False}
        if marker.get('quota_paused_at'):
            from datetime import timedelta
            paused = max(0, (datetime.now(timezone.utc)-datetime.fromisoformat(marker.pop('quota_paused_at'))).total_seconds())
            marker['started_at'] = (datetime.fromisoformat(marker['started_at'])+timedelta(seconds=paused)).isoformat()
            inputs = loads_json(row['inputs_json'], {})
            inputs['_table_review'] = marker
            execute(conn, 'UPDATE general_runs SET inputs_json=%s WHERE run_id=%s', (dumps_json(inputs),run_id))
        if (datetime.now(timezone.utc) - datetime.fromisoformat(marker['started_at'])).total_seconds() >= marker['budget_seconds']:
            raise HTTPException(409, 'TABLE_REVIEW_BUDGET_EXHAUSTED')
        if not any(r['result_json'] is None and r['attempt'] < 3 for r in rows):
            raise HTTPException(409, 'TABLE_REVIEW_ATTEMPTS_EXHAUSTED')
        version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (row['skill_version_id'],))
        execute(conn, "UPDATE general_runs SET status='queued',cancel_requested_at=NULL,ended_at=NULL,error_text=NULL,error_stage=NULL WHERE run_id=%s", (run_id,))
        conn.commit()
        payload = {'skill_id': row['skill_id'], 'input_text': row['input_text'],
                   'input_files': loads_json(row['input_files_json'], []),
                   'options': {**loads_json(row['options_json'], {}), '_workflow_inputs': marker['inputs']}}
    try:
        tasks._EXECUTOR.submit(tasks._run_task, run_id, payload, dict(version))
    except Exception:
        execute(conn, "UPDATE general_runs SET status='failed',error_text='executor submit failed' WHERE run_id=%s AND status='queued'", (run_id,))
        conn.commit()
        raise
    return {'run_id': run_id, 'status': 'queued', 'executor_active': False}


def summary(conn, run_id, *, user_id):
    row, marker = authorize(conn, run_id, user_id)
    if marker['kind']=='user_table_review/v1':
        from app.services.user_table_review import summary as user_summary
        return {**user_summary(conn,run_id,user_id=user_id), 'owner_user_id': row['user_id']}
    _, error = read_access(conn, run_id, user_id)
    if error:
        raise HTTPException(403, error)
    from app.services.table_review_projection import project
    projection = {'kind': PROFILE, 'run_id': run_id, 'status': row['status'],
            **project(store.items(conn, run_id)), 'budget_seconds': marker['budget_seconds']}
    from app.services.runtime_limits import table_completion
    projection['completion'] = table_completion(projection,marker)
    return projection


def cancel_table(conn, run_id, *, user_id):
    row, _ = authorize(conn, run_id, user_id)
    if row['status'] in ('queued', 'running'):
        execute(conn, """UPDATE general_runs SET cancel_requested_at=COALESCE(cancel_requested_at,%s),
            status=CASE WHEN status='queued' THEN 'cancelled' ELSE status END WHERE run_id=%s""", (utc_now_iso(), run_id))
    current = fetch_one(conn, 'SELECT status,cancel_requested_at FROM general_runs WHERE run_id=%s', (run_id,))
    conn.commit()
    return {'run_id': run_id, 'status': current['status'], 'cancel_requested': bool(current['cancel_requested_at'])}


def active_long_table(row, now=None):
    from app.services.batch_check_service import recently_active
    marker = loads_json(row.get('inputs_json'), {}).get('_table_review')
    if not marker or marker.get('kind') not in (PROFILE, 'user_table_review/v1') or row['status'] != 'running':
        return False
    try:
        elapsed = ((now or datetime.now(timezone.utc)) - datetime.fromisoformat(marker['started_at'])).total_seconds()
        expected = marker['item_count'] * 480 + 600 if marker['kind'] == 'user_table_review/v1' else marker.get('runtime_limits', {}).get('T', budget(marker['item_count']))
        if marker['kind']=='user_table_review/v1' and marker.get('runtime_limits'):
            import math
            expected = math.ceil(marker['item_count']/marker['concurrency'])*marker['item_seconds']+600
        return marker['budget_seconds'] == expected and elapsed < marker['budget_seconds'] and recently_active(row, now)
    except (TypeError, ValueError, KeyError):
        return False


def require_27b_route(conn, target):
    """Fail closed on exact current registry route + recent model/config health."""
    import re
    resolved = getattr(target, 'resolved', None)
    if (getattr(target, 'registry_mode', None) != 'true' or resolved is None
            or not re.search(r'(?<![0-9])27b(?![0-9])', str(target.model_name).casefold())):
        raise NodeFailure('workflow_table_model_unqualified', 'PPI判断需要已合格的27B注册路由；请先确认路由')
    health = fetch_one(conn, """SELECT passed FROM llm_capability_health
        WHERE provider_id=%s AND model_id=%s AND config_version=%s
        AND created_at >= now() - interval '24 hours' ORDER BY created_at DESC LIMIT 1""",
        (resolved.provider_id, resolved.model_id, resolved.config_version))
    if not health or not health['passed']:
        raise NodeFailure('workflow_table_model_unqualified', '27B当前配置缺少通过的能力健康记录')


MODEL_TASK = 'ppi_table_review_v1'


def resolve_model(conn, run_id):
    """A profile-local exact route; never provisions a route or falls back."""
    from app.core.config import get_settings
    from app.llm.registry_runtime import ChatCompletionTarget
    from app.services.llm_registry_service import resolve_provider_for_exact_task_route, effective_model_registry_mode
    from app.services.system_settings_service import get_effective_qwen36_thinking_mode
    settings = get_settings()
    if settings.llm_mock_mode or not settings.llm_enabled:
        return None, {'mode': 'mock', 'task_name': MODEL_TASK}
    if effective_model_registry_mode(conn, settings) != 'true':
        raise NodeFailure('workflow_table_model_unqualified', 'PPI需要已启用的精确27B注册路由')
    try:
        resolved = resolve_provider_for_exact_task_route(conn, task_name=MODEL_TASK, capability='chat')
    except Exception as exc:
        raise NodeFailure('workflow_table_model_unqualified', 'PPI精确27B路由缺失或不可用；请先确认路由') from exc
    thinking, source = get_effective_qwen36_thinking_mode(conn, settings=settings, task_name=MODEL_TASK)
    target = ChatCompletionTarget(settings=settings, task_name=MODEL_TASK,
        source_context={'source_kind': 'general_run', 'source_id': run_id, 'general_run_id': run_id},
        model_name=resolved.model_name, api_base=resolved.api_base, api_key=resolved.api_key,
        registry_mode='true', qwen36_thinking_mode=thinking, qwen36_thinking_source=source, resolved=resolved)
    require_27b_route(conn, target)
    return target, {'mode': 'live', 'task_name': MODEL_TASK, 'model_name': resolved.model_name,
                    'model_id': resolved.model_id, 'provider_id': resolved.provider_id,
                    'config_version': resolved.config_version, 'api_base_fingerprint': resolved.api_base_fingerprint,
                    'thinking_mode': thinking, 'model_capacity': getattr(resolved, 'model_capacity', None)}


def ensure_not_cancelled(conn, run_id):
    row = fetch_one(conn, 'SELECT status,cancel_requested_at FROM general_runs WHERE run_id=%s', (run_id,))
    conn.commit()
    if not row or row['status'] == 'cancelled' or row.get('cancel_requested_at'):
        raise RunCancelled()


def run_models_active(run_id):
    with _ACTIVE_LOCK:
        return any(key[0] == run_id for key in _ACTIVE)
