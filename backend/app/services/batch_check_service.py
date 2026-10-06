"""Host control for the fixed encounter composition (no model calls)."""
from app.llm.provider_quota import ProviderQuotaExhausted, CODE as QUOTA_CODE
import concurrent.futures
import logging
import time
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from psycopg import Error as PGError

from app.core.database import execute, fetch_one, dumps_json, loads_json, utc_now_iso
from app.services import workflow_v2_iteration_store as store
from app.services import encounter_skill_run_launch as launch
from app.services.general_workflow_v2_executors import NodeFailure

logger = logging.getLogger(__name__)
CHILD_SECONDS = 300
CONTROL_SECONDS = 600
CANCEL_GRACE_SECONDS = 5
HEARTBEAT_SECONDS = 15
STALE_SECONDS = 60


def fixed_batch_child(conn, definition):
    """Budget/continue eligibility derives from semantics, never a user flag."""
    from app.services.encounter_batch_workflow import fixed_batch_definition
    from app.services.general_workflow_v2_service import compute_execution_definition_hash
    frozen = (definition.get('frozen_dependencies') or {}).get('skills', {}).get('check_record')
    if (not isinstance(frozen, dict) or not frozen.get('content_hash')
            or not frozen.get('published_at_freeze') or frozen.get('external_write_capable')):
        return None
    child = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                      (frozen.get('skill_id'), frozen.get('skill_version_id')))
    if not child:
        return None
    try:
        expected = fixed_batch_definition(child)
    except ValueError:
        return None
    if compute_execution_definition_hash(definition) != compute_execution_definition_hash(expected):
        return None
    return frozen


def batch_budget(count):
    if not isinstance(count, int) or not 1 <= count <= 50:
        raise ValueError('workflow_batch_size_invalid')
    return count * CHILD_SECONDS + CONTROL_SECONDS


def remaining_parent_budget(conn, run_id, budget):
    row = fetch_one(conn, 'SELECT started_at FROM general_runs WHERE run_id=%s', (run_id,))
    try:
        started = datetime.fromisoformat(row['started_at'])
        elapsed = max(0, (datetime.now(timezone.utc) - started).total_seconds())
    except (ValueError, TypeError, KeyError):
        elapsed = 0
    return max(0, budget - elapsed)


def safe_item_error(exc):
    # No raw exception message, patient name or source text in the parent.
    if isinstance(exc, HTTPException):
        return 'workflow_batch_record_unavailable'
    return 'workflow_skill_version_drift' if str(exc) == 'workflow_skill_version_drift' else 'workflow_batch_item_failed'


def freeze_batch_if_eligible(conn, run_id, definition, inputs, *, user_id, safe_mode=False):
    frozen = fixed_batch_child(conn, definition)
    if frozen is None:
        if any(n.get('type') == 'start_input' and any(f.get('type') == 'list<encounter>'
               for f in n.get('config', {}).get('fields', [])) for n in definition.get('nodes', [])):
            row = fetch_one(conn, 'SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,))
            if loads_json((row or {}).get('inputs_json'), {}).get('_batch_check'):
                raise ValueError('workflow_batch_freeze_drift')
        return None
    from app.services.general_workflow_v2_service import coerce_workflow_v2_start_inputs, workflow_v2_hashes
    from app.services.patient_record_publish_service import version_fingerprint
    from app.services.workflow_v2_encounter_input import resource_start_inputs
    from app.services.patient_record_versions import resolve
    inputs = resource_start_inputs(definition, coerce_workflow_v2_start_inputs(definition, inputs or {}),
                                   resolve_id=lambda identity: resolve(conn, identity))
    resources = inputs['encounters']
    budget = batch_budget(len(resources))
    parent = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR UPDATE', (run_id,))
    if not parent or parent['user_id'] != user_id:
        raise ValueError('workflow_batch_parent_invalid')
    if parent.get('run_purpose') == 'studio_eval':
        from app.services.patient_record_run_context import load_user
        if load_user(conn, user_id).role != 'admin':
            raise HTTPException(403, 'BATCH_ADMIN_TRIAL_REQUIRED')
    saved_inputs = loads_json(parent.get('inputs_json'), {})
    hashes = workflow_v2_hashes(definition)
    existing = saved_inputs.get('_batch_check')
    wrapper = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (parent.get('skill_version_id'),))
    wrapper_hash = version_fingerprint(wrapper) if wrapper else None
    if existing:
        if (existing['hashes'] != hashes or existing['inputs'] != inputs
                or existing.get('wrapper_content_hash') != wrapper_hash or existing['budget_seconds'] != budget):
            raise ValueError('workflow_batch_freeze_drift')
        if len(store.items(conn, run_id)) != len(resources):
            raise ValueError('workflow_batch_ledger_incomplete')
        return existing
    # The child policy is global; reject it before item dispatch or persistence.
    child = launch.eligible_child(conn, skill_id=frozen['skill_id'], version_id=frozen['skill_version_id'],
                                  user_id=user_id)
    if version_fingerprint(child) != frozen['content_hash']:
        raise ValueError('workflow_skill_version_drift')
    mapping = next(n for n in definition['nodes'] if n['id'] == 'check_records')['config']['body']['nodes'][0]['config']['input_mapping']
    marker = {'kind': 'encounter_batch_v1', 'inputs': inputs, 'hashes': hashes,
              'wrapper_content_hash': wrapper_hash, 'budget_seconds': budget,
              'wrapper_version_id': parent.get('skill_version_id'),
              'wrapper_published_at_launch': bool(wrapper and int(wrapper.get('is_published') or 0) == 1)}
    # Every valid child and binding is frozen before any child may execute.
    # Item-domain errors roll back their savepoint; storage errors abort all.
    with conn.transaction():
        for index, resource in enumerate(resources):
            child_id, error = None, None
            try:
                with conn.transaction():
                    child_inputs = {key: resource if ref['scope'] == 'iteration' else inputs.get(ref['output_key'], '')
                                    for key, ref in mapping.items()}
                    child_id = launch.create_child(conn, skill_id=frozen['skill_id'], version_id=frozen['skill_version_id'],
                        inputs=child_inputs, user_id=user_id, parent_run_id=run_id, content_hash=frozen['content_hash'],
                        safe_mode=safe_mode, commit_launch=False)['run_id']
            except (HTTPException, ValueError) as exc:
                logger.info('batch %s item %s rejected during freeze: %s', run_id, index, type(exc).__name__)
                error = safe_item_error(exc)
            store.insert(conn, run_id, index, resource, child_id, error)
        saved_inputs['_batch_check'] = marker
        execute(conn, 'UPDATE general_runs SET inputs_json=%s WHERE run_id=%s', (dumps_json(saved_inputs), run_id))
    return marker


def heartbeat(conn, run_id):
    from app.services.general_run_lifecycle_service import _update_heartbeat_sync
    _update_heartbeat_sync(run_id, conn)
    conn.commit()


def child_row(conn, child_id):
    row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (child_id,))
    conn.commit()
    if not row:
        raise NodeFailure('workflow_batch_child_missing', '批次子运行记录缺失')
    return row


def request_child_cancel(conn, child_id):
    execute(conn, '''UPDATE general_runs SET cancel_requested_at=COALESCE(cancel_requested_at,%s)
        WHERE run_id=%s AND status IN ('queued','running')''', (utc_now_iso(), child_id))
    conn.commit()


def recently_active(row, now=None):
    value = row.get('last_heartbeat_at') or row.get('started_at')
    if not value:
        return False
    try:
        when = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return False
    return when >= (now or datetime.now(timezone.utc)) - timedelta(seconds=STALE_SECONDS)


def wait_child(conn, ctx, child_id, future=None):
    deadline = time.monotonic() + CHILD_SECONDS
    cancel_deadline = None
    last_beat = 0
    while True:
        row = child_row(conn, child_id)
        # A stale heartbeat or released DB lock is not terminal proof. A
        # running child is only observed/cancel-requested, never reclassified.
        if row['status'] in ('success', 'failed', 'cancelled'):
            if future is not None:
                try:
                    future.result(timeout=CANCEL_GRACE_SECONDS)
                except PGError:
                    raise  # A child store failure interrupts dispatch, too.
                except concurrent.futures.TimeoutError as exc:
                    raise NodeFailure('workflow_batch_child_still_running', '子执行者尚未确认停止') from exc
                except Exception:
                    if row['status'] == 'success':
                        raise
                    logger.exception('batch child %s failed; persisted terminal is %s', child_id, row['status'])
            return row
        if future is not None and future.done():
            # Exceptions from the child must be surfaced, not converted into
            # a successful batch. Domain failures are recorded per item below.
            future.result()
            raise NodeFailure('workflow_batch_child_not_terminal', '子运行没有保存终态')
        now = time.monotonic()
        if now - last_beat >= HEARTBEAT_SECONDS:
            heartbeat(conn, ctx.parent_run_id)
            last_beat = now
        cancelled = ctx.cancel_probe and ctx.cancel_probe()
        expired = now >= deadline or (ctx.deadline and now >= ctx.deadline)
        if cancelled or expired:
            if cancel_deadline is None:
                request_child_cancel(conn, child_id)
                cancel_deadline = now + CANCEL_GRACE_SECONDS
            if now >= cancel_deadline:
                # No terminal proof: retain running/pending and stop dispatch.
                if cancelled:
                    from app.services.general_workflow_v2_executors import RunCancelled
                    raise RunCancelled()
                raise NodeFailure('workflow_batch_child_still_running', '子检查已请求停止，尚未确认终止；请稍后继续核对')
        time.sleep(0.05)


def batch_concurrency():
    """Per-batch runtime tuning, independent of the generic V2 graph hash."""
    import os
    try:
        return max(1, int(os.environ.get('ENCOUNTER_BATCH_CONCURRENCY', '4')))
    except ValueError:
        logger.warning('invalid ENCOUNTER_BATCH_CONCURRENCY; using 4')
        return 4


def prepare_item(conn, ctx, item):
    if item['status'] == 'success':
        return None
    if not item['child_run_id']:
        from app.services.patient_record_run_context import authorized_version, host_user
        try:
            authorized_version(conn, item['encounter_id'], item['version_id'], host_user(conn, ctx.parent_run_id))
            code = 'workflow_batch_freeze_missing'
        except (HTTPException, ValueError) as exc:
            code = safe_item_error(exc)
        store.update(conn, item, status='failed', error_code=code, retry=True)
        return None
    row = child_row(conn, item['child_run_id'])
    if row['status'] == 'success':
        require_saved_report(row)
        store.update(conn, item, status='success')
        return None
    if row['status'] in ('failed', 'cancelled'):
        try:
            with conn.transaction():
                child_id = launch.retry_child(conn, item['child_run_id'])
                item = store.update(conn, item, status='pending', child_run_id=child_id, retry=True, commit=False)
            conn.commit()
        except (HTTPException, ValueError) as exc:
            conn.rollback()
            store.update(conn, item, status='failed', error_code=safe_item_error(exc))
            return None
        row = child_row(conn, item['child_run_id'])
    if row['status'] not in ('queued', 'running'):
        raise NodeFailure('workflow_batch_child_not_terminal', '子运行状态无法确认')
    return store.update(conn, item, status='running'), row['status'] == 'queued'


def finish_item(conn, item, row):
    if row.get('error_stage') == QUOTA_CODE:
        store.update(conn, item, status='pending', error_code=QUOTA_CODE)
        return True
    if row['status'] == 'success':
        require_saved_report(row)
    store.update(conn, item, status='success' if row['status'] == 'success' else 'failed',
                 error_code=None if row['status'] == 'success' else 'workflow_batch_child_failed')
    return False


def execute_iteration(ctx, *, control_conn=None):
    """One ledger writer; independent child connections and bounded in-flight work.

    Do not submit the whole list: refill only after terminal results are persisted.
    Cancellation/quota interrupts admission, while already dispatched work retains
    its own persisted terminal state and immutable binding for continuation.
    """
    with (nullcontext(control_conn) if control_conn is not None else ctx.conn_factory()) as conn, \
            store.executor_lock(conn, ctx.parent_run_id) as acquired:
        if not acquired:
            raise NodeFailure('workflow_batch_executor_busy', '该批次已有执行者')
        heartbeat(conn, ctx.parent_run_id)
        pending = iter(store.items(conn, ctx.parent_run_id))
        active = {}
        exhausted = False
        limit = batch_concurrency()
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=limit, thread_name_prefix='encounter-batch')
        last_beat = time.monotonic()

        def run_child(identity):
            with ctx.conn_factory() as child_conn:
                return launch.execute_child(child_conn, identity)

        def observe(identity, entry):
            item, future, _ = entry
            row = child_row(conn, identity)
            if future is not None and future.done():
                try:
                    future.result()
                except PGError:
                    raise
                except (HTTPException, ValueError) as exc:
                    execute(conn, """UPDATE general_runs SET status='failed',error_text=%s,ended_at=%s
                        WHERE run_id=%s AND status='queued' """, (safe_item_error(exc), utc_now_iso(), identity))
                    conn.commit()
                    row = child_row(conn, identity)
                    if row['status'] not in ('failed', 'cancelled'):
                        raise
                except Exception:
                    if row['status'] not in ('failed', 'cancelled'):
                        raise
                # The SELECT may predate the terminal commit that Future.done
                # observed. Re-read after joining the executor before judging it.
                row = child_row(conn, identity)
                if row['status'] not in ('success', 'failed', 'cancelled'):
                    raise NodeFailure('workflow_batch_child_not_terminal', '子运行没有保存终态')
            if row['status'] in ('success', 'failed', 'cancelled') and (future is None or future.done()):
                quota = finish_item(conn, item, row)
                del active[identity]
                return quota
            # Billing failure is enough to stop new admissions, even before
            # the executing thread has unwound its DB lock.
            return row.get('error_stage') == QUOTA_CODE

        try:
            while active or not exhausted:
                ctx.check_budget()
                if ctx.cancel_probe and ctx.cancel_probe():
                    from app.services.general_workflow_v2_executors import RunCancelled
                    raise RunCancelled()
                quota = False
                for identity, entry in list(active.items()):
                    quota = observe(identity, entry) or quota
                if quota:
                    raise ProviderQuotaExhausted()
                now = time.monotonic()
                if now - last_beat >= HEARTBEAT_SECONDS:
                    heartbeat(conn, ctx.parent_run_id)
                    last_beat = now
                for identity, (_, _, started) in active.items():
                    if now - started >= CHILD_SECONDS or (ctx.deadline and now >= ctx.deadline):
                        raise NodeFailure('workflow_batch_child_still_running', '子检查已请求停止，尚未确认终止；请稍后继续核对')
                while len(active) < limit and not exhausted:
                    ctx.check_budget()
                    if ctx.cancel_probe and ctx.cancel_probe():
                        from app.services.general_workflow_v2_executors import RunCancelled
                        raise RunCancelled()
                    item = next(pending, None)
                    if item is None:
                        exhausted = True
                        break
                    ready = prepare_item(conn, ctx, item)
                    if ready:
                        item, queued = ready
                        future = pool.submit(run_child, item['child_run_id']) if queued else None
                        active[item['child_run_id']] = (item, future, time.monotonic())
                if active:
                    time.sleep(0.05)
            return store.index_projection(conn, ctx.parent_run_id)
        except BaseException:
            # Signal every in-flight child before waiting for any one of them.
            # No speculative terminal assignment or retry of a live executor.
            conn.rollback()
            for identity in active:
                request_child_cancel(conn, identity)
            grace = time.monotonic() + CANCEL_GRACE_SECONDS
            while active and time.monotonic() < grace:
                for identity, entry in list(active.items()):
                    observe(identity, entry)
                if active:
                    time.sleep(0.05)
            raise
        finally:
            pool.shutdown(wait=False, cancel_futures=True)


def require_saved_report(row):
    if not isinstance(loads_json(row.get('output_object_json'), None), dict):
        raise NodeFailure('workflow_batch_report_missing', '成功子运行缺少已保存报告')


def authorized_parent(conn, run_id, user_id, *, lock=True):
    from app.services.patient_record_run_context import load_user
    actor = load_user(conn, user_id)
    row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s' + (' FOR UPDATE' if lock else ''), (run_id,))
    if not row:
        raise HTTPException(404, 'BATCH_NOT_FOUND')
    marker = loads_json(row.get('inputs_json'), {}).get('_batch_check')
    if not marker or marker.get('kind') != 'encounter_batch_v1':
        raise HTTPException(409, 'BATCH_REQUIRED')
    if row['user_id'] != actor.user_id and actor.role != 'admin':
        raise HTTPException(403, 'BATCH_ACCESS_DENIED')
    return row, marker


def batch_read_access(conn, run_id, user_id):
    """A batch never falls through to department/shared general-run ACL."""
    row = fetch_one(conn, 'SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,))
    if not loads_json((row or {}).get('inputs_json'), {}).get('_batch_check'):
        return False, None
    try:
        authorized_parent(conn, run_id, user_id, lock=False)
        from app.services.patient_record_run_context import load_user
        from app.services import patient_record_access as access, patient_record_versions as versions
        from app.services.patient_record_run_access import bound_run_read_access
        actor = load_user(conn, user_id)
        for item in store.items(conn, run_id):
            encounter = access.encounter(conn, item['encounter_id'], actor)
            version = access.version(conn, item['version_id'], actor)
            if versions.resolve(conn, encounter['encounter_id']) != versions.resolve(conn, version['encounter_id']):
                raise HTTPException(403, 'BATCH_RECORD_ACCESS_DENIED')
            if item['child_run_id']:
                bound, error = bound_run_read_access(conn, item['child_run_id'], user_id)
                if not bound or error:
                    raise HTTPException(403, 'BATCH_RECORD_ACCESS_DENIED')
    except (HTTPException, ValueError):
        return True, 'BATCH_RECORD_ACCESS_DENIED'
    return True, None


def all_medications_not_applicable(report):
    """Completed scope screening, distinct from missing delivery or judgement.

    This also projects historical zero-issue reports whose analysis_completion
    counted only therapeutic judgements. Preserve that saved field and all gaps.
    Unrelated material gaps do not negate a fully delivered medication ledger.
    """
    ledger = report.get('ledger') or []
    coverage = report.get('material_coverage') or {}
    identities = {row.get('entry_id') for row in ledger}
    return bool(ledger and None not in identities and len(identities) == len(ledger)
        and all(row.get('verdict') == 'not_applicable' for row in ledger)
        and report.get('ledger_status') == 'complete' and not report.get('issues')
        and not report.get('ledger_missing_entries')
        and coverage.get('expected_complete') is True
        and coverage.get('pending_count') == 0
        and coverage.get('expected_count') == coverage.get('delivered_count') == len(ledger))


def project_item(item, child, report, *, record_label=None):
    """One deterministic projection; missing reports have unknown counts."""
    result = {key: item[key] for key in ('item_index', 'encounter_id', 'version_id', 'child_run_id')}
    result.update(execution_status=item['status'], status='not_run', record_label=record_label,
                  report_url=None, issue_count=None, blocked_issue_count=None, not_checked_count=None, not_applicable_count=None, checked_ok_count=None,
                  issues=[], analysis_completion=None, ledger_status=None, expected_complete=None,
                  record_evidence_status=None, basis_status=None, clinical_review_status=None,
                  error_code=item.get('error_code'), safe_reason=item.get('safe_reason'))
    if item['status'] == 'failed' or (child and child['status'] in ('failed', 'cancelled')):
        result['status'] = 'failed'
    if not child or child['status'] != 'success' or not isinstance(report, dict):
        if item['status'] == 'success':
            result.update(status='failed', error_code='workflow_batch_report_missing', safe_reason='已保存报告不可用')
        return result
    # Report identity must agree with the ledger; no cross-record projection.
    ref = report.get('encounter_ref')
    if ref != {key: item[key] for key in ('encounter_id', 'version_id')}:
        result.update(status='failed', error_code='workflow_batch_report_identity_invalid', safe_reason='报告身份不一致')
        return result
    completion = report.get('analysis_completion') or ('partial' if report.get('ledger_status') == 'partial' else 'completed')
    result['status'] = {'completed': 'success', 'partial': 'partial', 'not_completed': 'not_completed'}.get(completion, 'success')
    if all_medications_not_applicable(report):
        result['status'] = 'not_applicable'
    result['report_url'] = '/skill-runs/' + child['run_id']
    for key in ('analysis_completion', 'ledger_status', 'record_evidence_status', 'basis_status', 'clinical_review_status'):
        result[key] = report.get(key)
    result['expected_complete'] = (report.get('material_coverage') or {}).get('expected_complete')
    # Preserve all four issue fields and verification states, never infer categories.
    result['issues'] = [{key: issue.get(key) for key in (
        'issue_id', 'problem', 'trigger', 'reasoning', 'recommendation',
        'record_evidence_status', 'basis_status', 'clinical_review_status')}
        for issue in report.get('issues', [])]
    from app.services.patient_record_report_presentation import issue_fields
    for projected, issue in zip(result['issues'], report.get('issues', [])):
        projected.update(issue_fields(report, issue))
    result['blocked_issue_count'] = sum(i['record_evidence_status'] == 'blocked' for i in result['issues'])
    result['issue_count'] = len(result['issues']) - result['blocked_issue_count']
    if result['ledger_status'] != 'not_applicable':
        unchecked = {entry['entry_id'] for entry in report.get('ledger', []) if entry.get('verdict') == 'not_checked'}
        unchecked.update(entry['entry_id'] for entry in report.get('ledger_missing_entries', []))
        result['not_checked_count'] = len(unchecked)
        for verdict, field in (('not_applicable', 'not_applicable_count'), ('no_concern', 'checked_ok_count')):
            result[field] = len({entry['entry_id'] for entry in report.get('ledger', []) if entry.get('verdict') == verdict})
    return result


def issue_detail(report, issue, field):
    """Resolve saved placeholders only, with the single-report verification labels."""
    from app.services.patient_record_result_contract import TOKEN
    facts = {fact['fact_id']: fact for fact in report.get('facts', [])}
    basis = {ref['source_ref']: ref for ref in issue.get('basis_refs', [])}
    def replace(match):
        kind, identity = match.groups()
        if kind == 'fact':
            fact = facts.get(identity)
            return f"[{identity}] {fact.get('assertion', '')}" if fact and fact.get('record_evidence_status') == 'verified' else '【未核实】'
        ref = basis.get(identity)
        return (f"{ref.get('document_name', '')}（第{ref.get('page_no', '?')}页）：{ref.get('excerpt', '')}"
                if ref else '【依据未核实】')
    text = issue.get(field) or ''
    for mention in sorted((m for m in issue.get('unreferenced_mentions', []) if m.get('field') == field),
                          key=lambda m: m['start'], reverse=True):
        text = text[:mention['start']] + '【未核实】' + text[mention['start']:]
    return TOKEN.sub(replace, text)


def summary(conn, run_id, *, user_id):
    row, marker = authorized_parent(conn, run_id, user_id, lock=False)
    _, error = batch_read_access(conn, run_id, user_id)
    if error:
        raise HTTPException(403, error)
    from app.services.patient_record_run_context import load_user
    from app.services import patient_record_access as access
    actor = load_user(conn, user_id)
    from app.services.patient_record_report_presentation import record_identity
    projected = []
    items = store.items(conn, run_id)
    if len(items) != len(marker['inputs']['encounters']):
        raise HTTPException(409, 'BATCH_LEDGER_INCOMPLETE')
    for item in items:
        child = fetch_one(conn, 'SELECT run_id,parent_run_id,status,output_object_json FROM general_runs WHERE run_id=%s',
                          (item['child_run_id'],)) if item['child_run_id'] else None
        if child and child['parent_run_id'] != run_id:
            raise HTTPException(409, 'BATCH_CHILD_IDENTITY_INVALID')
        encounter = access.encounter(conn, item['encounter_id'], actor)
        identity = record_identity(conn, item['version_id'])
        projected.append(project_item(item, child, loads_json((child or {}).get('output_object_json'), None),
                                      record_label=identity['label']))
        projected[-1]['record_identity'] = identity
    counts = {status: sum(item['status'] == status for item in projected)
              for status in ('success', 'not_applicable', 'partial', 'not_completed', 'failed', 'not_run')}
    counts.update(total=len(projected), records_with_issues=sum(bool(i['issue_count']) for i in projected),
        issue_count=sum(i['issue_count'] or 0 for i in projected),
        blocked_issue_count=sum(i['blocked_issue_count'] or 0 for i in projected),
        not_checked_count=sum(i['not_checked_count'] or 0 for i in projected),
        not_applicable_count=sum(i['not_applicable_count'] or 0 for i in projected),
        checked_ok_count=sum(i['checked_ok_count'] or 0 for i in projected),
        ledger_not_applicable=sum(i['ledger_status'] == 'not_applicable' for i in projected),
        counts_unknown=sum(i['issue_count'] is None for i in projected),
        scope_undetermined=sum(i['expected_complete'] is False for i in projected))
    return {'kind': 'encounter_batch_summary_v1', 'run_id': run_id, 'status': row['status'],
            'wrapper_version_id': marker['wrapper_version_id'], 'counts': counts, 'items': projected,
            'unfinished': row['status'] in ('queued', 'running') or bool(counts['not_run'])}


def available_wrapper(conn, *, skill_id, version_id, user_id, trial=False):
    """Select an already validated/published asset. Never create or publish one."""
    from app.core.database import fetch_all
    from app.services.skill_runtime_policy import resolve_runtime_policy
    from app.services.patient_record_run_context import load_user
    actor = load_user(conn, user_id)
    if trial and actor.role != 'admin':
        raise HTTPException(403, 'BATCH_ADMIN_TRIAL_REQUIRED')
    try:
        launch.eligible_child(conn, skill_id=skill_id, version_id=version_id, user_id=user_id)
    except ValueError as exc:
        raise HTTPException(409, 'BATCH_PUBLISHED_CHILD_REQUIRED') from exc
    condition = "s.status<>'archived'" if trial else "sv.is_published=1 AND s.status='published'"
    for candidate in fetch_all(conn, f'''SELECT sv.* FROM skill_versions sv JOIN skills s ON s.skill_id=sv.skill_id
            WHERE sv.runtime_mode='workflow' AND {condition}
            ORDER BY sv.created_at DESC,sv.skill_version_id DESC'''):
        definition = loads_json(candidate.get('compiled_dsl_json'), {})
        frozen = fixed_batch_child(conn, definition)
        if not frozen or (frozen['skill_id'], frozen['skill_version_id']) != (skill_id, version_id):
            continue
        if trial:
            return candidate
        policy = resolve_runtime_policy(conn, candidate['skill_id'], user_id=user_id, is_admin=actor.role == 'admin',
            explicit_version_id=candidate['skill_version_id'], require_general=True, purpose='general_task')
        if policy.get('can_run'):
            return candidate
    raise HTTPException(409, 'BATCH_PUBLISHED_WRAPPER_REQUIRED')


def create_batch(conn, payload, *, user_id):
    from app.services.general_task_service import _create_general_task_internal
    from app.services.patient_record_run_context import load_user
    actor = load_user(conn, user_id)
    wrapper = available_wrapper(conn, skill_id=payload.skill_id, version_id=payload.skill_version_id, user_id=user_id, trial=payload.trial)
    try:
        return _create_general_task_internal(conn, {'skill_id': wrapper['skill_id'],
            'general_input': {'encounters': [item.model_dump() for item in payload.encounters], 'focus': payload.focus}},
            user_id=user_id, is_admin=actor.role == 'admin', skill_version_id=wrapper['skill_version_id'], batch_trial=payload.trial)
    except ValueError as exc:
        raise HTTPException(409, 'BATCH_INPUT_OR_SKILL_UNAVAILABLE') from exc


def continue_batch(conn, run_id, *, user_id):
    from app.services import general_task_service as tasks
    from app.services.general_workflow_v2_service import workflow_v2_hashes
    tasks._ensure_skill_runs_create_accept()
    row, marker = authorized_parent(conn, run_id, user_id)
    # Request actor and original executor actor are separately checked live.
    from app.services.patient_record_run_context import load_user
    original_actor = load_user(conn, row['user_id'])
    if row.get('run_purpose') == 'studio_eval' and original_actor.role != 'admin':
        raise HTTPException(403, 'BATCH_ADMIN_TRIAL_REQUIRED')
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (row['skill_version_id'],))
    definition = loads_json((version or {}).get('compiled_dsl_json'), {})
    from app.services.patient_record_publish_service import version_fingerprint
    if (fixed_batch_child(conn, definition) is None or workflow_v2_hashes(definition) != marker['hashes']
            or version_fingerprint(version) != marker['wrapper_content_hash']):
        raise HTTPException(409, 'BATCH_FREEZE_DRIFT')
    # This response contains only parent status. Record ACL/parse revalidation
    # is per child, so one revoked/voided item cannot block the remaining items.
    conn.commit()
    with store.executor_lock(conn, run_id) as free:
        row, marker = authorized_parent(conn, run_id, user_id)
        if not free or row['status'] == 'queued' or (row['status'] == 'running' and recently_active(row)):
            conn.commit()
            return {'run_id': run_id, 'status': row['status'], 'executor_active': True}
        if row['status'] == 'success' and all(item['status'] == 'success' for item in store.items(conn, run_id)):
            conn.commit()
            return {'run_id': run_id, 'status': row['status'], 'executor_active': False}
        execute(conn, '''UPDATE general_runs SET status='queued',cancel_requested_at=NULL,
            ended_at=NULL,error_text=NULL,error_stage=NULL WHERE run_id=%s''', (run_id,))
        conn.commit()
        payload = {'skill_id': row['skill_id'], 'input_text': row['input_text'],
                   'input_files': loads_json(row['input_files_json'], []),
                   'options': {**loads_json(row['options_json'], {}), '_workflow_inputs': marker['inputs']}}
    # The queued CAS reserves dispatch. Release the session lock before the
    # worker can enter, so an immediate executor does not race this request.
    conn.commit()
    try:
        tasks._EXECUTOR.submit(tasks._run_task, run_id, payload, dict(version))
    except Exception:
        execute(conn, "UPDATE general_runs SET status='failed',error_text='executor submit failed' WHERE run_id=%s AND status='queued'", (run_id,))
        conn.commit()
        raise
    return {'run_id': run_id, 'status': 'queued', 'executor_active': False}


def cancel_batch(conn, run_id, *, user_id):
    row, _ = authorized_parent(conn, run_id, user_id)
    if row['status'] in ('queued', 'running'):
        execute(conn, '''UPDATE general_runs SET cancel_requested_at=COALESCE(cancel_requested_at,%s),
            status=CASE WHEN status='queued' THEN 'cancelled' ELSE status END WHERE run_id=%s''',
            (utc_now_iso(), run_id))
        for item in store.items(conn, run_id):
            if item['child_run_id']:
                execute(conn, '''UPDATE general_runs SET cancel_requested_at=COALESCE(cancel_requested_at,%s)
                    WHERE run_id=%s AND status='running' ''', (utc_now_iso(), item['child_run_id']))
    current = fetch_one(conn, 'SELECT status,cancel_requested_at FROM general_runs WHERE run_id=%s', (run_id,))
    conn.commit()
    return {'run_id': run_id, 'status': current['status'], 'cancel_requested': bool(current['cancel_requested_at'])}


def active_long_batch(row, now=None):
    """Janitor exemption only for host-frozen, live, finitely bounded batches."""
    marker = loads_json(row.get('inputs_json'), {}).get('_batch_check')
    if not marker or marker.get('kind') != 'encounter_batch_v1' or row['status'] != 'running':
        return False
    now = now or datetime.now(timezone.utc)
    try:
        budget = batch_budget(len(marker['inputs']['encounters']))
        start = datetime.fromisoformat(row['started_at'])
        return (marker['budget_seconds'] == budget and recently_active(row, now)
                and now < start + timedelta(seconds=budget))
    except (ValueError, TypeError, KeyError):
        return False
