#!/usr/bin/env python3
"""Read-only PPI response replay. Emit counts/serials/codes only, never patient text.

Historical delivery snapshots lack uncited receipt identities. Those are resolved
uniquely against the frozen canonical KB scopes, in memory. Nothing is minted,
retrieved anew, or persisted. This is a contract replay, not a new clinical run.
"""
import argparse
from collections import Counter, defaultdict
import ast
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

# Do not load local .env or default JWT secret on this read-only offline path.
os.environ['YXDP2_TEST_MODE'] = '1'
os.environ['JWT_SECRET'] = 'offline-ppi-io-replay-synthetic'
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import psycopg
from psycopg.rows import dict_row
from app.services.ppi_review_content import clinical_policy_facts
from app.services.ppi_io_control import match_delivered_quote
from app.services.general_workflow_v2_executors import _parse_llm_output
from app.services.table_review_result_contract import (GuidelineDelivery, validate_table_review_result,
                                                       decode_table_review_result)



def safe_gap_codes(codes):
    # Model-authored gap_reason is unrestricted prose; never export it, even if
    # it happens to look like a code. Whitelist only host source-code literals.
    root = Path(__file__).resolve().parents[1] / 'backend/app/services'
    tree = ast.parse((root/'table_review_result_contract.py').read_text() + '\n' + (root/'ppi_io_control.py').read_text())
    allowed = {'required_check_missing', 'model_decision_unusable', 'duplicate_check_ambiguous', 'model_manual_without_host_gap', 'supply_days_calculation_unavailable',
               'model_manual_assessment', 'asserted_drug_absent_from_prescription',
               'asserted_diagnosis_absent_from_prescription'}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in {'append', 'extend'}:
            for arg in node.args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str): allowed.add(arg.value)
                if isinstance(arg, ast.List):
                    allowed.update(v.value for v in arg.elts if isinstance(v, ast.Constant) and isinstance(v.value, str))
    return sorted(set(c if c in allowed else 'supply_days_calculation_unavailable' if c.startswith('supply_days_gap:') else 'model_reported_substantive_gap' for c in codes))


def replay(conn, run_id, gold, *, before_version=None, after_version='v3'):
    run = conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
    marker = json.loads(run['inputs_json'])['_table_review']
    # Original source snapshot pins document/parse only. Require a unique exact-text
    # match across retained projections; never substitute the latest parse.
    pins = marker['sources']
    rows = conn.execute('''SELECT item_index, frozen_input_json, result_json, attempts_json
        FROM workflow_v2_iteration_items WHERE parent_run_id=%s ORDER BY item_index''', (run_id,)).fetchall()
    chunks = []
    for pin in pins:
        chunks.extend(conn.execute('''SELECT c.kb_chunk_id,c.doc_id,c.page_no,c.parse_run_id,c.projection_id,
            c.evidence_text FROM kb_chunks c WHERE c.doc_id=%s AND c.parse_run_id=%s''',
            (pin['doc_id'], pin['active_parse_run_id'])).fetchall())
    report = {'run_id': run_id, 'rows': len(rows), 'response_counts': Counter(),
        'before_verdicts': Counter(), 'after_verdicts': Counter(), 'old_replay_matches': 0,
        'receipt_identity': Counter(), 'classification_before': Counter(), 'classification_after': Counter(),
        'dimensions': {}, 'items': [], 'gold_before_agreement': [], 'gold_after_agreement': [],
        'quote_failure_categories': Counter(), 'unreplayable_serials': [],
        'missing_saved_result_serials': [], 'host_replay_failures': 0}
    dims = defaultdict(lambda: {'before_manual': 0, 'after_manual': 0,
        'before_reasons': Counter(), 'before_reason_only': Counter(), 'after_reasons': Counter(), 'format_repairs': Counter()})
    labels = {int(i['序号']): i['判定'] for i in gold['items']}
    for row in rows:
        p = json.loads(row['frozen_input_json'])
        serial = int(p['fields']['serial'])
        saved = json.loads(row['result_json']) if row['result_json'] else {}
        before = saved.get('result')
        if before is None:
            # A complete attempt response can be parsed and host-replayed, but
            # no delivery snapshot means no evidence can be asserted as served.
            report['missing_saved_result_serials'].append(serial)
        raw = saved.get('model_response') or next((a.get('format_repair_response') or a['model_response']
            for a in reversed(json.loads(row['attempts_json'])) if a.get('model_response')), None)
        report['response_counts']['present' if raw else 'absent'] += 1
        if not raw or raw.get('truncated'):
            raise ValueError('complete_model_response_required')
        report['response_counts']['complete'] += 1
        _, model, _, _ = _parse_llm_output(raw['content'], mode='object', has_sources=True)
        deliveries = tuple(GuidelineDelivery(**d) for d in saved.get('deliveries', []))
        registry_id = deliveries[0].registry_id if deliveries else 'offline-no-saved-delivery'
        identity = {b['source_ref']: b for c in (before or {}).get('checks', []) for b in c.get('basis', [])}
        receipts = {}
        for d in deliveries:
            b = identity.get(d.source_ref)
            if b:
                source = b
                report['receipt_identity']['saved_cited_identity'] += 1
            else:
                matches = [c for c in chunks if d.text.strip() and d.text in (c['evidence_text'] or '')]
                if len(matches) != 1:
                    report['receipt_identity']['unresolved'] += 1
                    continue
                c = matches[0]
                source = {'document_id': c['doc_id'], 'document_name': '历史未引用交付段落',
                          'page_no': c['page_no'], 'chunk_id': c['kb_chunk_id'],
                          'parse_run_id': c['parse_run_id'], 'projection_id': c['projection_id'], 'origin_run_id': run_id}
                report['receipt_identity']['unique_frozen_scope_text_match'] += 1
            receipts[d.source_ref] = SimpleNamespace(**source, registry_id=registry_id,
                runtime_owner='workflow', retrieval_tier='canonical', excerpt=d.text)
        registry = SimpleNamespace(run_id=run_id, registry_id=registry_id, get=receipts.get)
        allowed = frozenset(pin['doc_id'] for pin in pins)
        kwargs = dict(run_id=run_id, registry=registry, deliveries=deliveries, allowed_document_ids=allowed)
        old_version = before_version or ('v2' if (before or {}).get('institution_policy_facts') else 'v1')
        if before is not None:
            old = validate_table_review_result(p, decode_table_review_result(deepcopy(model), content_version=old_version), content_version=old_version, **kwargs)
            if all((a['verdict'], a['assessability'], a['gap_reasons']) == (b['verdict'], b['assessability'], b['gap_reasons'])
                   for a,b in zip(old['checks'], before['checks'])) and old['verdict'] == before['verdict']:
                report['old_replay_matches'] += 1
        after = validate_table_review_result(p, decode_table_review_result(deepcopy(model), content_version=after_version), content_version=after_version, **kwargs)
        previous = before or {'verdict': '技术失败', 'checks': [], 'institution_policy_facts': {}}
        report['before_verdicts'][previous['verdict']] += 1; report['after_verdicts'][after['verdict']] += 1
        report['classification_before'][previous.get('institution_policy_facts', {}).get('duration_policy', {}).get('classification', 'not_recorded_in_v1')] += 1
        report['classification_after'][after['institution_policy_facts']['duration_policy']['classification']] += 1
        if previous['verdict'] == labels[serial]: report['gold_before_agreement'].append(serial)
        if after['verdict'] == labels[serial]: report['gold_after_agreement'].append(serial)
        item = {'serial': serial, 'before': previous['verdict'], 'after': after['verdict'],
                'gold': labels[serial], 'dimensions': []}
        old_checks = {c['check_key']:c for c in previous['checks']}
        for a in after['checks']:
            b = old_checks.get(a['check_key'], {'verdict': '无旧结果', 'gap_reasons': []})
            key = a['check_key']; d = dims[key]
            d['before_manual'] += b['verdict'] == '需人工'; d['after_manual'] += a['verdict'] == '需人工'
            before_gaps, after_gaps = safe_gap_codes(b['gap_reasons']), safe_gap_codes(a['gap_reasons'])
            if b['verdict'] == '需人工' and not before_gaps: before_gaps = ['model_manual_without_host_gap']
            if len(before_gaps) == 1: d['before_reason_only'].update(before_gaps)
            d['before_reasons'].update(before_gaps); d['after_reasons'].update(after_gaps)
            d['format_repairs'].update(a.get('io_repairs', []))
            item['dimensions'].append({'key': key, 'before': b['verdict'], 'after': a['verdict'],
                'before_gaps': before_gaps, 'after_gaps': after_gaps})
        checks = model.get('checks') or json.loads(model.get('checks_json', '[]'))
        alias = {d.citation_id: d for d in deliveries}; direct = {d.source_ref: d for d in deliveries}
        for c in checks:
            for b in c.get('basis', []):
                d = alias.get(b.get('source_ref')) or direct.get(b.get('source_ref'))
                if not d: report['quote_failure_categories']['undelivered_reference'] += 1
                elif ' '.join(b['quote'].split()) not in ' '.join(d.text.split()):
                    match = match_delivered_quote(b['quote'], d.text)
                    report['quote_failure_categories'][match[1] if match else 'insufficient_delivered_overlap'] += 1
        report['items'].append(item)
    report['dimensions'] = dict(dims)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', default='742ab8a8-6932-4c67-8b7b-903376db81ff')
    parser.add_argument('--gold', type=Path, default=Path.home()/'.yxdp2/ppi-gold/claude-provisional-v2.json')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--before-version', choices=['v1', 'v2', 'v3', 'v4', 'v5', 'v6', 'v7', 'v8'])
    parser.add_argument('--after-version', choices=['v3', 'v4', 'v5', 'v6', 'v7', 'v8'], default='v3')
    args = parser.parse_args()
    with psycopg.connect('postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review',
            options='-c default_transaction_read_only=on', row_factory=dict_row) as conn:
        report = replay(conn, args.run_id, json.loads(args.gold.read_text()), before_version=args.before_version, after_version=args.after_version)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps({k:v for k,v in report.items() if k not in {'items','dimensions'}}, ensure_ascii=False, indent=2))


if __name__ == '__main__': main()
