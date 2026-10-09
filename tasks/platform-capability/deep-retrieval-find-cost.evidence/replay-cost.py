"""Read-only counterfactual, fixed-version continuation and high-frequency timings."""
import ast
import json
import statistics
import subprocess
import time
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from app.core.config import get_settings
from app.services import document_retrieval_gateway as gateway
from app.services.document_ingest_contract import analyze_search_text
from app.services.document_version_scope_service import CanonicalDocumentScope

OUT = Path(__file__).resolve().parent
OLD = OUT.parent / 'deep-retrieval-find-relevance.evidence'
live = json.loads((OLD / 'Q05-live.json').read_text())
source = (OUT / 'selector-before.py').read_text()
namespace = dict(gateway.__dict__)
exec(compile(source, '<prior selector>', 'exec'), namespace)
before = namespace['discover_canonical_documents_literal']
# Verify the counterfactual before changing production code.
simple = source.replace('    relevance_sql, relevance_params = _literal_relevance_rank(ranking_query)\n', '')
simple = simple.replace('                  MAX({relevance_sql}) AS relevance,\n', '')
simple = simple.replace('DESC,relevance DESC,exact_match', 'DESC,exact_match')
simple = simple.replace('keyword, *relevance_params,', 'keyword,')
exec(compile(simple, '<counterfactual selector>', 'exec'), namespace)
after = namespace['discover_canonical_documents_literal']
head_source = subprocess.check_output(['git', 'show', 'HEAD:backend/app/services/document_retrieval_gateway.py'], text=True)
head_definition = next(n for n in ast.parse(head_source).body
                       if isinstance(n, ast.FunctionDef) and n.name == 'discover_canonical_documents_literal')
exec(compile(ast.Module(body=[head_definition], type_ignores=[]), '<HEAD selector>', 'exec'), namespace)
head = namespace['discover_canonical_documents_literal']

with psycopg.connect(get_settings().pg_dsn, row_factory=dict_row, prepare_threshold=None) as conn:
    conn.execute('SET TRANSACTION READ ONLY')
    documents = next(t['result_json']['publication_result']['publication']['documents']
                     for t in live['tools'] if (t['result_json'].get('publication_result') or {}).get('publication', {}).get('documents'))
    scopes = tuple(CanonicalDocumentScope(d['document_id'], d['parse_run_id'], d['projection_id']) for d in documents)
    scope = gateway.ResolvedRetrievalScope(authorization_scope_hash='offline-replay', authorization_kind='knowledge_base', actor_user_id='offline-replay',
        canonical_scopes=scopes, approved_derived_scopes=(), seed_scopes=(), document_source_scopes=(),
        denied_requested_ids=(), denied_source_run_ids=(), _seal=gateway._RESOLVED_SCOPE_SEAL)
    preferred = live['tools'][0]['result_json']['_host_state']['discovered_document_ids']
    target = '8c4b806d-c7d6-475c-980a-fa3ef428ed4d'
    args = dict(resolved_scope=scope, exact_scopes=scopes, literal_keyword='疗程', limit=8,
                ranking_query=live['question'], preferred_doc_ids=preferred)
    first = after(conn, **args)
    actual_args = {k: v for k, v in args.items() if k != 'ranking_query'}
    assert gateway.discover_canonical_documents_literal(conn, **actual_args) == first
    head_args = {k: v for k, v in actual_args.items() if k != 'preferred_doc_ids'}
    head_first = head(conn, **head_args)
    assert target not in [r['doc_id'] for r in head_first]
    assert gateway.discover_canonical_documents_literal(conn, **head_args) == head_first
    assert target in preferred
    assert target in [r['doc_id'] for r in first]
    visited, batches = [], []
    for _ in range(4):
        rows = after(conn, **args, scanned_doc_ids=visited)
        ids = [r['doc_id'] for r in rows]
        remaining = rows[0]['total_document_matches'] - len(set(visited))
        assert not set(visited).intersection(ids[:min(8, remaining)])
        visited.extend(ids)
        batches.append(ids)
    timings = []
    for keyword in ('疗程', '治疗'):
        trial = dict(args, literal_keyword=keyword)
        measured = {}
        for label, fn in [('before', before), ('without_document_relevance', after)]:
            fn(conn, **trial)  # warm-up, excluded
            seconds = []
            for _ in range(5):
                start = time.perf_counter()
                rows = fn(conn, **trial)
                seconds.append(time.perf_counter() - start)
            measured[label] = dict(seconds=seconds, median_seconds=statistics.median(seconds),
                matched_documents=rows[0]['total_document_matches'], first_batch=[r['doc_id'] for r in rows])
        counts = conn.execute('SELECT count(*) AS chunks, count(*) FILTER (WHERE POSITION(%s IN COALESCE(evidence_text,chunk_text))>0) AS literal_matches FROM kb_chunks', (keyword,)).fetchone()
        baseline_args = {k: v for k, v in trial.items() if k not in ('ranking_query', 'preferred_doc_ids')}
        assert gateway.discover_canonical_documents_literal(conn, **baseline_args) == head(conn, **baseline_args)
        seconds = []
        for _ in range(5):
            start = time.perf_counter()
            head(conn, **baseline_args)
            seconds.append(time.perf_counter() - start)
        measured['head_original_selector'] = dict(seconds=seconds, median_seconds=statistics.median(seconds))
        timings.append(dict(keyword=keyword, **counts, measurements=measured))
    result = dict(read_only=True, prepared_statements=False, production_matches_counterfactual=True,
        target=target, query_preferred=preferred, target_in_query=True,
        target_in_first_batch=True, first_batch=first, continuation_batches=batches,
        eligible_documents=len(scopes), distinct_documents_visited=len(set(visited)), timings=timings)
    result['head_target_in_first_batch'] = False
    result['default_selector_unchanged'] = True
    result['question_term_count'] = len(gateway._literal_relevance_rank(live['question'])[1][0])
    result['analyzed_term_occurrences'] = len(analyze_search_text(live['question']).split())
    (OUT / 'counterfactual-cost.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print('target in Query and first batch:', True, 'continuation visited:', len(set(visited)))
    for t in timings:
        print(t['keyword'], 'literal chunks', t['literal_matches'], 'median seconds',
              {k: round(v['median_seconds'], 6) for k, v in t['measurements'].items()})
