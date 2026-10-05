#!/usr/bin/env python3
"""Replay frozen PPI inputs through production retrieval and prompt delivery.

No generative model, run writes, .env reads or patient export. Service settings
must be inherited from the main checkout's authorized local-env wrapper.
Exit 1 means missing delivery; exit 2 means resources/replay unavailable.
"""
import argparse
from contextlib import contextmanager, ExitStack
from contextvars import ContextVar
import json
import logging
import os
from pathlib import Path
import re
import sys
from threading import Lock
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
_ACTIVE_QUERY = ContextVar('ppi_probe_query', default=None)


def safe_error_code(value):
    """Keep machine codes only; exception/payload text can contain patient data."""
    value = str(value or '').removeprefix('检索失败: ')
    return value if re.fullmatch(r'[a-z][a-z0-9_]{0,100}', value) else 'query_unavailable'


class ReplayUnavailable(ValueError):
    def __init__(self, code):
        self.code = safe_error_code(code)
        super().__init__(self.code)


def load_frozen_replay(conn, run_id):
    """Validate the same persisted authority as search, before any remote calls.

    Never borrow another run/version, turn production_review into studio_eval,
    or substitute today's parse/projection for an explicitly frozen identity.
    """
    from app.services.document_retrieval_gateway import (
        AuthorizationContext, RequestedScope, resolve_retrieval_scope, DocumentRetrievalGatewayError)
    from app.services.tool_runtime.search_skill_kb_tool import _resolve_bound_doc_ids
    run = conn.execute('SELECT user_id,skill_id,inputs_json,caller_is_admin,run_purpose FROM general_runs WHERE run_id=%s',
                       (run_id,)).fetchone()
    if not run:
        raise ReplayUnavailable('run_unavailable')
    try:
        sources = json.loads(run['inputs_json'])['_table_review']['sources']
        docs = [s['doc_id'] for s in sources]
        if not docs or len(set(docs)) != len(docs):
            raise ValueError()
        rows = conn.execute("""SELECT frozen_input_json FROM workflow_v2_iteration_items
            WHERE parent_run_id=%s AND profile='ppi_table_review/v1' ORDER BY item_index""", (run_id,)).fetchall()
        prescriptions = [json.loads(r['frozen_input_json']) for r in rows]
        if len(rows) != 60:
            raise ReplayUnavailable('frozen_items_not_60')
        if {str(p['fields'].get('serial')) for p in prescriptions} != {str(i) for i in range(1,61)}:
            raise ReplayUnavailable('frozen_serials_not_1_to_60')
    except ReplayUnavailable:
        raise
    except (KeyError, TypeError, ValueError):
        raise ReplayUnavailable('frozen_inputs_malformed') from None
    bound = _resolve_bound_doc_ids(conn, skill_id=run['skill_id'], user_id=run['user_id'],
        is_admin=bool(run['caller_is_admin']), kb_scope={'doc_ids': docs})
    try:
        scope = resolve_retrieval_scope(conn,
            AuthorizationContext(kind='skill_run', actor_user_id=run['user_id'], persisted_run_id=run_id),
            RequestedScope(requested_doc_ids=tuple(docs)))
    except DocumentRetrievalGatewayError as exc:
        raise ReplayUnavailable(str(exc)) from None
    if set(bound) != set(docs) or set(scope.doc_ids) != set(docs):
        raise ReplayUnavailable('frozen_scope_no_longer_readable_or_bound')
    exact = {s.doc_id: s for s in scope.canonical_scopes}
    for frozen in sources:
        current = exact.get(frozen['doc_id'])
        for field in ('active_parse_run_id', 'active_projection_id', 'active_retrieval_projection_id'):
            pinned = frozen.get(field)
            current_field = 'active_projection_id' if field == 'active_retrieval_projection_id' else field
            if pinned and (current is None or getattr(current, current_field) != pinned):
                raise ReplayUnavailable('frozen_document_identity_changed')
    return run, docs, rows


def unreplayable_report(run_id, content_version, code):
    from app.services.evidence_miss_guards import basis_map
    return dict(run_id=run_id, content_version=content_version, map_version=basis_map()['version'],
        replay_status='unreplayable', reason='不可重放', error_code=code, items=[],
        summary=dict(prescriptions=None, expected=None, delivered=None, coverage_rate=None,
            missing_items=None, replay_errors=0, query_count=0, degraded_queries=0,
            semantic_attempted_queries=0, semantic_skipped_queries=0, semantic_unknown_queries=0,
            qdrant_attempted_queries=0))


def query_health(payload, observed):
    """Unknown telemetry is never zero; fallback vectors are never remote success."""
    trace = payload.get('retrieval_trace') or {}
    traces = observed['hybrid_traces']
    attempted = trace.get('semantic_attempted')
    if any(t.get('semantic_attempted') is True for t in traces) or observed['embedding_statuses']:
        attempted = True
    elif traces:
        attempted = False  # Observed lexical-only/graph exact activation, no embedding.
    return dict(status='failed' if payload.get('error') else payload.get('retrieval_status', 'unknown'),
        error_code=safe_error_code(payload.get('error_code') or payload.get('error')) if payload.get('error') else None,
        provider=str((trace.get('provider') or {}).get('provider') or payload.get('retrieval_mode') or 'unknown'),
        semantic_attempted=attempted,
        qdrant_attempted=bool(observed['qdrant_calls']),
        semantic_degraded=bool(observed['qdrant_errors']) or
            any(s != 'remote_ok' for s in observed['embedding_statuses']) or
            any(t.get('semantic_error') or t.get('qdrant_timed_out') for t in traces) or
            any(str(c).startswith(('semantic_', 'qdrant_')) for c in payload.get('limitations', [])))


@contextmanager
def observe_queries(health):
    """Observe existing calls, including LinearRAG's nested hybrid fallback.

    No routing/configuration/result changes. Per-query context also isolates v7+
    query workers. Only booleans, provider and status survive; never query/text.
    """
    from app.services import general_task_service as service
    from app.retrieval import pg_qdrant_stack as stack, vector_qdrant as vector
    from app.llm import embedding
    build, hybrid = service._build_skill_runtime_tools, stack.search_kb_hybrid
    embed, qdrant = embedding.embed_texts, vector._qdrant_request
    lock = Lock()

    def measured_hybrid(*args, **kwargs):
        trace = kwargs.get('retrieval_trace')
        if trace is None:
            trace = {}
            kwargs['retrieval_trace'] = trace
        try:
            return hybrid(*args, **kwargs)
        finally:
            observed = _ACTIVE_QUERY.get()
            if observed is not None:
                observed['hybrid_traces'].append(dict(trace))

    def measured_embed(texts, **kwargs):
        observed = _ACTIVE_QUERY.get()
        status = 'error'
        try:
            vectors = embed(texts, **kwargs)
            status = 'placeholder' if any(v == embedding._hash_embed(t, dim=len(v))
                for t, v in zip(texts, vectors)) else 'remote_ok'
            if len(vectors) != len(texts):
                status = 'invalid_vectors'
            return vectors
        finally:
            if observed is not None:
                observed['embedding_statuses'].append(status)

    def measured_qdrant(*args, **kwargs):
        observed = _ACTIVE_QUERY.get()
        failed = True
        try:
            result = qdrant(*args, **kwargs)
            failed = result[0] >= 300
            return result
        finally:
            if observed is not None:
                observed['qdrant_calls'] += 1
                observed['qdrant_errors'] += int(failed)

    def measured_build(*args, **kwargs):
        definitions, executors, metadata = build(*args, **kwargs)
        search = executors.get('search_skill_kb')
        if search is not None:
            def measured_search(*args, **kwargs):
                observed = dict(hybrid_traces=[], embedding_statuses=[], qdrant_calls=0, qdrant_errors=0)
                token = _ACTIVE_QUERY.set(observed)
                payload = {'error': True}
                try:
                    result = search(*args, **kwargs)
                    payload = json.loads(result)
                    return result
                finally:
                    _ACTIVE_QUERY.reset(token)
                    with lock:
                        health.append(query_health(payload, observed))
            executors = {**executors, 'search_skill_kb': measured_search}
        return definitions, executors, metadata

    with ExitStack() as patches:
        patches.enter_context(patch.object(service, '_build_skill_runtime_tools', measured_build))
        patches.enter_context(patch.object(stack, 'search_kb_hybrid', measured_hybrid))
        patches.enter_context(patch.object(embedding, 'embed_texts', measured_embed))
        patches.enter_context(patch.object(vector, 'embed_texts', measured_embed))
        patches.enter_context(patch.object(vector, '_qdrant_request', measured_qdrant))
        yield


def replay(conn, run_id, *, content_version='v8', conn_factory=None, baseline=None):
    from app.services import general_workflow_v2_executors as ex
    from app.services.ppi_review_workflow import fixed_definition, clinical_item
    from app.services.evidence_miss_guards import delivery_coverage, basis_map
    try:
        run, docs, rows = baseline or load_frozen_replay(conn, run_id)
    except ReplayUnavailable as exc:
        return unreplayable_report(run_id, content_version, exc.code)
    definition = fixed_definition(docs, content_version=content_version)
    nodes = definition['nodes'][2]['config']['body']['nodes']
    @contextmanager
    def connection():
        yield conn  # Synthetic/serial callers; main supplies separate snapshot connections.
    items, failures, health = [], 0, []
    with observe_queries(health):
        for row in rows:
            health_start = len(health)
            p = json.loads(row['frozen_input_json'])
            registry = ex.WorkflowReceiptRegistry(request_id='evidence-miss-replay', run_id=run_id)
            ctx = ex.ExecutionContext(parent_run_id=run_id, parent_skill_id=run['skill_id'], user_id=run['user_id'],
                is_admin=bool(run['caller_is_admin']), run_purpose=run['run_purpose'], safe_mode=True, lifecycle_enforcement='enforce',
                registry=registry, conn_factory=conn_factory or connection,
                table_definition=definition, table_item=dict(item_key=p['item_key'],frozen_input_json=row['frozen_input_json']),
                manifest={'knowledge_scopes':{'guidelines':{'resolved_doc_ids':docs}}},
                runtime_file_ids=[], runtime_files=[], workflow_inputs=None, input_text='', runtime_options={},
                # Empty checks are intentional: only execute the production delivery owner.
                llm_invoke=lambda **kwargs:'{"checks":[]}')
            error = False
            if p['ppi_medication_ids']:
                try:
                    resolver = ex.ValueResolver({}, iteration_vars={'item':ex.RuntimeValue(clinical_item(p,content_version=content_version))})
                    query = ex.exec_template_transform(ctx, nodes[0], resolver)
                    resolver.outputs['query'] = query.outputs
                    found = ex.exec_knowledge_retrieval(ctx, nodes[1], resolver)
                    resolver.outputs['guidelines'] = found.outputs
                    ex.exec_llm(ctx, nodes[2], resolver)
                except Exception:
                    error = True
                    failures += 1
            table = delivery_coverage(p, ctx.table_deliveries, registry, run_id, content_version=content_version)
            unavailable = error or any(h['status'] != 'complete' or h['semantic_degraded'] or
                h['semantic_attempted'] is None for h in health[health_start:])
            if unavailable:
                # Unchecked is not false: failed retrieval cannot establish a miss.
                table.update(status='unavailable', delivered_count=None, key_basis_missing=None)
                for basis in table['rows']:
                    basis['delivered'] = None
            items.append(dict(serial=p['fields']['serial'], replay_status='unavailable' if unavailable else 'completed', **table))
    expected = sum(i['expected_count'] for i in items)
    unavailable = any(i['replay_status'] == 'unavailable' for i in items)
    delivered = None if unavailable else sum(i['delivered_count'] for i in items)
    error_counts = {}
    for h in health:
        if h['error_code']:
            error_counts[h['error_code']] = error_counts.get(h['error_code'], 0) + 1
    return dict(run_id=run_id, content_version=content_version, map_version=basis_map()['version'], items=items,
        replay_status='unavailable' if unavailable else 'completed', query_error_counts=error_counts,
        summary=dict(prescriptions=len(items), expected=expected, delivered=delivered,
            coverage_rate=None if unavailable else delivered / expected if expected else 1,
            missing_items=None if unavailable else sum(bool(i['key_basis_missing']) for i in items), replay_errors=failures,
            query_count=len(health), degraded_queries=sum(h['status'] != 'complete' or h['semantic_degraded'] for h in health),
            semantic_attempted_queries=sum(h['semantic_attempted'] is True for h in health),
            semantic_skipped_queries=sum(h['semantic_attempted'] is False for h in health),
            semantic_unknown_queries=sum(h['semantic_attempted'] is None for h in health),
            qdrant_attempted_queries=sum(h['qdrant_attempted'] for h in health)))



def readonly_snapshot_factory(conn, dsn):
    """Pin all concurrent readers to the coordinator's read-only snapshot."""
    import psycopg
    from psycopg import sql
    from psycopg.rows import dict_row
    snapshot = conn.execute('SELECT pg_export_snapshot() AS snapshot').fetchone()['snapshot']
    @contextmanager
    def connection():
        with psycopg.connect(dsn, options='-c default_transaction_read_only=on', row_factory=dict_row) as reader:
            reader.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            reader.execute(sql.SQL('SET TRANSACTION SNAPSHOT {}').format(sql.Literal(snapshot)))
            yield reader
    return connection


def report_status(runs):
    if any(r.get('replay_status') in {'unreplayable', 'unavailable'} or
           r['summary']['replay_errors'] or r['summary']['degraded_queries'] or
           r['summary']['semantic_unknown_queries'] for r in runs):
        return 'unavailable'
    return 'missing' if any(r['summary']['missing_items'] for r in runs) else 'covered'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-ids', nargs='+', required=True)
    parser.add_argument('--content-version', choices=('v6', 'v7', 'v8', 'v9'), default='v8',
        help='Current content to replay against frozen inputs, not the original run version (default v8)')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    # This flag only prevents config's .env file loader. Do NOT import test_env:
    # it changes embedding/Qdrant settings and installs unittest network isolation.
    os.environ['YXDP2_TEST_MODE'] = '1'
    os.environ.setdefault('JWT_SECRET', 'synthetic-readonly-evidence-miss')
    logging.disable(logging.CRITICAL)
    import psycopg
    from psycopg.rows import dict_row
    report = {'schema_version':'ppi-evidence-miss-regression/v3','mode':'real_retrieval_local_model_stub',
        'reranker_used_by_current_ppi_path':False,'runs':[]}
    stage = 'configuration'
    try:
        from app.core.config import get_settings
        settings = get_settings()
        stage = 'frozen_run_preflight'
        with psycopg.connect(settings.pg_dsn, options='-c default_transaction_read_only=on', row_factory=dict_row) as conn:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            baselines = []
            for run_id in args.run_ids:
                try:
                    baselines.append(load_frozen_replay(conn, run_id))
                    report['runs'].append(None)
                except ReplayUnavailable as exc:
                    baselines.append(None)
                    report['runs'].append(unreplayable_report(run_id, args.content_version, exc.code))
            if any(baselines):
                stage = 'configuration'
                if settings.llm_mock_mode or settings.vector_backend != 'qdrant' or not settings.qdrant_url:
                    raise ValueError('real_retrieval_configuration_required')
                # No independent BGE gate: this production path does not call it.
                report['reranker_preflight'] = 'not_used_by_current_ppi_path'
                stage = 'embedding_readiness'
                from app.llm.embedding import embed_texts_with_status
                _, status = embed_texts_with_status(['PPI 指导原则'], timeout=settings.embedding_timeout_seconds)
                if status != 'remote_ok':
                    raise ValueError('real_embedding_required')
                report['embedding_preflight'] = status
                stage = 'qdrant_readiness'
                from app.retrieval.vector_qdrant import _qdrant_request
                code, _ = _qdrant_request('GET', settings.qdrant_url.rstrip('/') + '/collections', None, max_retries=1)
                if code >= 300:
                    raise ValueError('real_qdrant_required')
                report['qdrant_preflight'] = 'ready'
            stage = 'frozen_run_or_retrieval'
            connection = readonly_snapshot_factory(conn, settings.pg_dsn)
            for index, (run_id, baseline) in enumerate(zip(args.run_ids, baselines)):
                if baseline:
                    report['runs'][index] = replay(conn, run_id, content_version=args.content_version,
                        conn_factory=connection, baseline=baseline)
        report['status'] = report_status(report['runs'])
    except Exception:
        report['runs'] = [r for r in report['runs'] if r is not None]
        report['status'] = 'unavailable'
        report['error_code'] = 'regression_' + stage + '_unavailable'
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(json.dumps(dict(status=report['status'], runs=[dict(run_id=r['run_id'],
        replay_status=r['replay_status'], error_code=r.get('error_code'), summary=r['summary'])
        for r in report['runs']]),ensure_ascii=False))
    return {'covered':0,'missing':1,'unavailable':2}[report['status']]


if __name__ == '__main__':
    sys.exit(main())
