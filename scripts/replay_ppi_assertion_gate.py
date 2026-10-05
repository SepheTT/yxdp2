#!/usr/bin/env python3
"""Read-only assertion-gate replay; output identifiers, catalog tokens and codes.

Responses, prescriptions and served passages stay in memory. No generation or
runtime writes. Require every saved delivery to retain a cited receipt identity
or to match exactly one chunk in the run's frozen document/parse scope.
"""
import argparse
import ast
from collections import Counter
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

os.environ['YXDP2_TEST_MODE'] = '1'
os.environ['JWT_SECRET'] = 'offline-ppi-assertion-replay'
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
import psycopg
from psycopg.rows import dict_row
from app.services import ppi_io_control as io
from app.services.general_workflow_v2_executors import _parse_llm_output
from app.services.ppi_review_content import load_content
from app.services.table_review_result_contract import GuidelineDelivery, validate_table_review_result

RUNS = [
    '2c9a520a-0257-40ce-a794-c67aff90206e',
    '2c01e732-27b0-4e69-9f00-1835032dc01a',
    '45c977d7-4e62-4d4e-950a-05fc56b545a1',
    '22681360-95af-4f41-aa06-5244226e1d4d',
    '9d8064bd-b540-476b-b913-f1871be3b784',
]
CODES = {'asserted_drug_absent_from_prescription', 'asserted_diagnosis_absent_from_prescription'}


def receipts_for(saved, chunks, run_id):
    deliveries = tuple(GuidelineDelivery(**d) for d in saved['deliveries'])
    identities = {b['source_ref']: b for c in saved['result']['checks'] for b in c.get('basis', [])}
    receipts = {}
    origins = Counter()
    registry_ids = {d.registry_id for d in deliveries}
    if len(registry_ids) > 1:
        raise ValueError('multiple_saved_registry_ids')
    registry_id = next(iter(registry_ids), 'offline-no-delivery')
    for d in deliveries:
        if d.run_id != run_id or d.item_key != saved['result']['item_key']:
            raise ValueError('saved_delivery_scope_mismatch')
        b = identities.get(d.source_ref)
        if b:
            source = b
            origins['saved_cited_identity'] += 1
        else:
            matches = [c for c in chunks if d.text.strip() and d.text in (c['evidence_text'] or '')]
            if len(matches) != 1:
                raise ValueError('saved_delivery_identity_not_unique')
            c = matches[0]
            source = dict(document_id=c['doc_id'], document_name='历史未引用交付段落',
                page_no=c['page_no'], chunk_id=c['kb_chunk_id'], parse_run_id=c['parse_run_id'],
                projection_id=c['projection_id'], origin_run_id=run_id)
            origins['unique_frozen_scope_text_match'] += 1
        receipts[d.source_ref] = SimpleNamespace(**source, registry_id=registry_id,
            runtime_owner='workflow', retrieval_tier='canonical', excerpt=d.text)
    return SimpleNamespace(run_id=run_id, registry_id=registry_id, get=receipts.get), deliveries, origins



def legacy_trace(baseline, namespace):
    """Instrument the frozen detector's exact predicates; export no clause text."""
    tree = ast.parse(baseline)
    function = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                    and n.name == 'explicit_fact_conflicts')
    source = ast.get_source_segment(baseline, function)
    replacements = {
        'problems = set()': 'problems = set(); details = []; clause_index = -1',
        "for clause in re.split(r'[，,]', sentence):":
            "for clause in re.split(r'[，,]', sentence):\n            clause_index += 1",
        "problems.add('asserted_drug_absent_from_prescription')":
            "details.append(dict(code='asserted_drug_absent_from_prescription', "
            "tokens=sorted(tokens(drug[1]) - present_drugs), clause_index=clause_index))",
        "problems.add('asserted_diagnosis_absent_from_prescription')":
            "details.append(dict(code='asserted_diagnosis_absent_from_prescription', "
            "tokens=sorted(t for t in hits if not diagnosis_tokens(t) & present_diagnoses), clause_index=clause_index))",
        'return sorted(problems)': 'return details',
    }
    for old, new in replacements.items():
        if source.count(old) != 1:
            raise ValueError('legacy_assertion_detector_shape_mismatch')
        source = source.replace(old, new)
    traced = dict(namespace)
    exec(compile(source, '<frozen-assertion-token-trace>', 'exec'), traced)
    return traced['explicit_fact_conflicts']


def replay(conn, before, trace):
    reports = []
    current_validator = io.validate_io_result
    for round_no, run_id in enumerate(RUNS, 12):
        run = conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
        pins = json.loads(run['inputs_json'])['_table_review']['sources']
        chunks = []
        for pin in pins:
            chunks.extend(conn.execute('''SELECT kb_chunk_id,doc_id,page_no,parse_run_id,projection_id,
                evidence_text FROM kb_chunks WHERE doc_id=%s AND parse_run_id=%s''',
                (pin['doc_id'], pin['active_parse_run_id'])).fetchall())
        rows = conn.execute('''SELECT item_index,frozen_input_json,result_json FROM workflow_v2_iteration_items
            WHERE parent_run_id=%s ORDER BY item_index''', (run_id,)).fetchall()
        if [r['item_index'] for r in rows] != list(range(60)):
            raise ValueError('expected_60_saved_items')
        counts = {name: Counter() for name in ['versions', 'saved_verdicts', 'before_verdicts', 'after_verdicts',
            'before_hit_dimensions', 'after_hit_dimensions', 'before_gate_dimensions',
            'after_gate_dimensions', 'receipt_identity']}
        items = []
        matches = 0
        for row in rows:
            p = json.loads(row['frozen_input_json'])
            saved = json.loads(row['result_json'])
            raw = saved['model_response']
            if not raw or raw.get('truncated'):
                raise ValueError('complete_saved_response_required')
            version = saved['result']['io_control_version'].rsplit('/', 1)[-1]
            counts['versions'][version] += 1
            _, model, _, _ = _parse_llm_output(raw['content'], mode='object', has_sources=True)
            repaired = io.repair_result_structure(model, p)
            registry, deliveries, origins = receipts_for(saved, chunks, run_id)
            counts['receipt_identity'].update(origins)
            kwargs = dict(run_id=run_id, registry=registry, deliveries=deliveries,
                allowed_document_ids=frozenset(pin['doc_id'] for pin in pins), content_version=version)
            try:
                io.validate_io_result = before['validate_io_result']
                old = validate_table_review_result(p, deepcopy(model), **kwargs)
            finally:
                io.validate_io_result = current_validator
            new = validate_table_review_result(p, deepcopy(model), **kwargs)
            signature = lambda r: (r['verdict'], [(c['check_key'], c['verdict'], c['assessability'],
                c['gap_reasons'], c.get('model_fact_conflicts', [])) for c in r['checks']])
            matched = signature(old) == signature(saved['result'])
            matches += matched
            saved_checks = {c['check_key']: c for c in saved['result']['checks']}
            saved_differences = []
            for c in old['checks']:
                previous = saved_checks[c['check_key']]
                fields = [f for f in ('verdict', 'assessability', 'gap_reasons', 'model_fact_conflicts')
                          if c.get(f, []) != previous.get(f, [])]
                if fields:
                    saved_differences.append(dict(key=c['check_key'], fields=fields,
                        saved_verdict=previous['verdict'], replay_verdict=c['verdict'],
                        saved_gate_codes=sorted(CODES.intersection(previous['gap_reasons'])),
                        replay_gate_codes=sorted(CODES.intersection(c['gap_reasons']))))
            counts['saved_verdicts'][saved['result']['verdict']] += 1
            counts['before_verdicts'][old['verdict']] += 1
            counts['after_verdicts'][new['verdict']] += 1
            old_checks = {c['check_key']: c for c in old['checks']}
            new_checks = {c['check_key']: c for c in new['checks']}
            details = []
            changes = []
            for candidate in repaired['checks']:
                key = candidate['check_key']
                prior_details = trace(p, candidate, load_content(version))
                prior = sorted({d['code'] for d in prior_details})
                after = io.explicit_fact_conflict_details(p, candidate, load_content(version))
                if prior:
                    counts['before_hit_dimensions'][key] += 1
                if after:
                    counts['after_hit_dimensions'][key] += 1
                old_gaps = sorted(CODES.intersection(old_checks[key]['gap_reasons']))
                new_gaps = sorted(CODES.intersection(new_checks[key]['gap_reasons']))
                if old_gaps:
                    counts['before_gate_dimensions'][key] += 1
                if new_gaps:
                    counts['after_gate_dimensions'][key] += 1
                if prior or after:
                    details.append(dict(key=key, before_codes=prior, before_details=prior_details, after_details=after,
                        before_gate_codes=old_gaps, after_gate_codes=new_gaps))
            for key, old_check in old_checks.items():
                new_check = new_checks[key]
                if (old_check['verdict'], old_check['gap_reasons'], old_check.get('model_fact_conflicts', [])) != (
                        new_check['verdict'], new_check['gap_reasons'], new_check.get('model_fact_conflicts', [])):
                    changes.append(dict(key=key, before=old_check['verdict'], after=new_check['verdict'],
                        removed_gate_codes=sorted(CODES.intersection(old_check['gap_reasons']))))
            items.append(dict(item_index=row['item_index'], serial=row['item_index'] + 1,
                saved=saved['result']['verdict'], before=old['verdict'], after=new['verdict'], saved_match=matched,
                saved_differences=saved_differences,
                assertion_checks=details, changed_dimensions=changes))
        reports.append(dict(round=round_no, run_id=run_id, rows=len(rows),
            saved_replay_matches=matches, **{k: dict(v) for k, v in counts.items()}, items=items))
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-sha', required=True)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if not args.output.resolve().is_relative_to((ROOT / '.codex-out').resolve()):
        raise ValueError('output_must_be_in_worktree_codex_out')
    baseline = subprocess.run(['git', 'show', args.base_sha + ':backend/app/services/ppi_io_control.py'],
        cwd=ROOT, check=True, capture_output=True, text=True).stdout
    before = dict(io.__dict__)
    exec(compile(baseline, '<frozen-ppi-io-control>', 'exec'), before)
    trace = legacy_trace(baseline, before)
    with psycopg.connect('postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review',
            options='-c default_transaction_read_only=on', row_factory=dict_row) as conn:
        report = dict(base_sha=args.base_sha, runs=replay(conn, before, trace))
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps([{k: v for k, v in r.items() if k != 'items'} for r in report['runs']],
                     ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
