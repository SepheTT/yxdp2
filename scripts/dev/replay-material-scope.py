#!/usr/bin/env python3
"""Freeze authorised local runs, or replay recorded reports without any model.

Private inputs stay under .codex-out. Stdout contains counts/codes only.
Replay restores frozen IO; receipt identity/hash/range and delivery gates still
execute. It does not prove current ACL, live model behaviour or clinical accuracy.
"""
import argparse
from collections import Counter
from contextlib import ExitStack
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / 'backend'))
os.environ['YXDP2_TEST_MODE'] = '1'  # Explicitly prevent .env loading.
os.environ['LLM_MOCK_MODE'] = 'true'


def private_dir(value):
    path = Path(value).resolve()
    if not path.is_relative_to(REPO / '.codex-out'):
        raise ValueError('private_inputs_require_codex_out')
    path.mkdir(parents=True, exist_ok=True)
    return path


def freeze(folder, dsn, parents, runs=()):
    import psycopg
    from psycopg.rows import dict_row
    from app.services.patient_record_medication_service import load_medication_snapshot
    from app.services.patient_record_medication_contract import MedicationScope
    with psycopg.connect(dsn, row_factory=dict_row,
            options='-c default_transaction_read_only=on') as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        groups = [conn.execute('SELECT child_run_id FROM workflow_v2_iteration_items WHERE parent_run_id=%s ORDER BY item_index', (parent,)).fetchall() for parent in parents]
        groups.extend([[dict(child_run_id=run_id)] for run_id in runs])
        for round_no, children in enumerate(groups, 1):
            if not children:
                raise ValueError('batch_not_found')
            for case, child in enumerate(children, 1):
                run_id = child['child_run_id']
                row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
                context = json.loads(conn.execute('SELECT context_json FROM encounter_run_bindings WHERE run_id=%s', (run_id,)).fetchone()['context_json'])
                total = conn.execute('SELECT max(page_no) AS n FROM document_parse_pages WHERE parse_run_id=%s', (context['parse_run_id'],)).fetchone()['n']
                scope = MedicationScope(**{k: context[k] for k in ('encounter_id', 'version_id', 'parse_run_id', 'structure_id', 'generation_id', 'file_sha256')}, expected_page_count=total)
                frozen = dict(run=row, context=context,
                    drafts=conn.execute('SELECT * FROM patient_record_report_drafts WHERE run_id=%s ORDER BY round_no', (run_id,)).fetchall(),
                    sources=conn.execute('SELECT s.* FROM patient_record_returned_sources s JOIN patient_record_qa_runs q USING(qa_run_id) WHERE q.general_run_id=%s', (run_id,)).fetchall(),
                    medication_snapshot=load_medication_snapshot(conn, scope))
                target = folder / f'round{round_no}-case{case}.json'
                if target.exists():
                    raise ValueError('frozen_input_already_exists')
                target.write_text(json.dumps(frozen, ensure_ascii=False, default=str))
                target.chmod(0o600)
    print(json.dumps(dict(code='frozen', count=len(list(folder.glob('round*-case*.json'))))))


def reject_io(*args, **kwargs):
    raise AssertionError('offline_replay_forbids_network_database_model')


def baseline(stack, sha):
    """Evaluate only selected original functions in memory; no checkout/copy."""
    from app.services import patient_record_result_contract as gate
    from app.services.material_blocks import consistency, l7_report, runtime, scope, medication_batches
    for module, functions in (
        (consistency, ('screen', 'prepare_checks', 'prepare_consistency')),
        (gate, ('_validate_ledger', 'ledger_incomplete', 'render_report')), (l7_report, ('_repair_ledger',)),
        (runtime, ('annotate_report',)), (medication_batches, ('merge',)),
        (scope, ('model_outside', 'exemption', 'decision', 'summarize'))):
        relative = Path(module.__file__).resolve().relative_to(REPO)
        if module is scope and subprocess.run(['git', 'cat-file', '-e', f'{sha}:{relative}'],
                cwd=REPO, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
            continue  # Older baselines predate the scope module entirely.
        code = subprocess.check_output(['git', 'show', f'{sha}:{relative}'], cwd=REPO)
        original = ModuleType(module.__name__)
        original.__file__ = module.__file__
        exec(compile(code, str(relative), 'exec'), original.__dict__)
        for function in functions:
            stack.enter_context(patch.object(module, function, getattr(original, function)))


def replay_one(frozen, projection):
    from app.services import patient_record_result_contract as gate
    from app.services.material_blocks import consistency, medication_batches, runtime, supplements
    from app.services.material_blocks.assembly import DeliverySet
    from app.services.material_blocks.run_budget import RunBudget
    from app.services.patient_record_medication_tool import slim_list, MedicationInput
    context = frozen['context']; run_id = frozen['run']['run_id']
    trace = json.loads(frozen['run']['agent_trace_json'])
    saved = json.loads(frozen['run']['output_object_json'])
    meta = json.loads(frozen['run']['skill_version_snapshot_json'])
    navigation = slim_list(projection, MedicationInput(detail=True, page_size=100))['items']
    by_id = {e['entry_id']:e for e in navigation if e['classification'] == 'drug' and e['source_role'] in ('order', 'discharge_medication')}
    assert set(by_id) == {e['entry_id'] for e in saved['ledger']}, 'frozen_navigation_drift'
    sources = {s['source_ref']: s for s in frozen['sources']}
    records = {k: json.loads(s['payload_json']) for k, s in sources.items()}
    def receipt_context(conn, identity, ref):
        assert identity == run_id
        return {**context, 'qa_run_id': records.get(ref, {}).get('qa_run_id')}, {}, {}
    def fetch_source(conn, sql, params):
        source = sources.get(params[0])
        return source if source and source['qa_run_id'] == params[1] else None
    checks = next(s for s in reversed(trace['steps']) if s['step'] == 'patient_record_result_contract')
    audits = checks.get('batch_audits', [checks])
    bases = {ref['source_ref']: ref for audit in audits for issue in audit.get('issues', []) for ref in issue.get('basis_refs', [])}
    registry = SimpleNamespace(scope=gate.SCOPE_SKILL_KB, run_id=run_id, registry_id='frozen-registry')
    def get_basis(ref):
        public = bases.get(ref)
        if not public:
            return None
        return SimpleNamespace(registry_id=registry.registry_id, origin_run_id=public['origin_run_id'],
            runtime_owner=public['runtime_owner'], channel='search_skill_kb', to_public=lambda: deepcopy(public))
    registry.get = get_basis
    union = DeliverySet(context); union.expected = deepcopy(by_id); union.ledger_mode = 'medication_entries'
    union_material = dict(block_id='record.medications', items=list(union.expected.values()), originals=[],
        gaps=[], coverage=dict(pending_count=0))
    consistency.prepare_checks([union_material], None, meta)
    union.expected = {e['entry_id']: e for e in union_material['items']}
    results = []
    deliveries = [s for s in trace['steps'] if s['step'] == 'material_model_delivery']
    assert len(deliveries) == len(frozen['drafts']), 'recorded_attempt_mapping_required'
    with ExitStack() as stack:
        stack.enter_context(patch.object(gate.contexts, 'start_run_context', return_value=(context, {}, {})))
        stack.enter_context(patch.object(gate.contexts, 'receipt_context', side_effect=receipt_context))
        stack.enter_context(patch.object(gate.evidence, 'fetch_one', side_effect=fetch_source))
        stack.enter_context(patch.object(supplements, 'frozen_inputs', return_value=[]))
        for event, draft, old_audit in zip(deliveries, frozen['drafts'], audits):
            delivery = DeliverySet(context); delivery.ledger_mode = 'medication_entries'
            delivery.expected = {key: deepcopy(union.expected[key]) for key in event['medication_entry_ids']}
            delivery.scope_universe = union.expected
            delivery.facts = {f['fact_id']: dict(dimension='medication' if f['fact_id'].startswith('m_') else 'other', **f) for f in event['fact_bindings']}
            for ref in event['record_ranges']:
                delivery.ranges.setdefault(ref['source_ref'], []).append((ref['start'], ref['end']))
            for ref in event['basis_refs']:
                if ref in bases:
                    delivery.kb_content[ref] = bases[ref]['excerpt']
            delivery.receive('patient_record_medication_list', dict(ok=True,
                **{k: context[k] for k in ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id')}, items=list(delivery.expected.values())))
            budget = RunBudget()
            result = gate.validate_report(None, run_id, draft['model_content'], registry,
                medication_deliveries=delivery.medications, model_delivery=delivery, local_review=True)
            assert result['status'] != 'failed', 'recorded_report_gate_failed'
            coverage = old_audit.get('material_coverage', {}).get('blocks', [])
            materials = [dict(block_id='record.medications', items=list(delivery.expected.values()), originals=[], gaps=[], coverage=dict(pending_count=0)), *coverage]
            result = runtime.annotate_report(result, delivery, materials, budget)
            if result['output_object']['analysis_completion'] == 'not_completed':
                for row in result['output_object']['ledger']:
                    if row['verdict'] == 'not_checked':
                        row['reason'] = '未检查：批次未完成；batch_no_valid_judgement'
            results.append(result)
            union.medications.extend(delivery.medications)
            union.facts.update(delivery.facts)
        final = medication_batches.merge(results, union, [], RunBudget()) if len(results) > 1 else results[0]
    return final


def replay(folder, original=None):
    from app.services.patient_record_medication_service import compute_medication_list
    from app.services.patient_record_medication_projection import catalog_from_text
    from app.services.material_blocks.scope import RESOURCES, screen, requirements
    from app.services.material_blocks import report_json
    from app.services.patient_record_medication_tool import slim_list, MedicationInput
    from app.services.patient_record_result_contract import ISSUE_FIELDS
    import psycopg
    catalog = catalog_from_text((RESOURCES / 'drug_names.txt').read_text(), (RESOURCES / 'drug_aliases.txt').read_text())
    summaries, projections = [], {}
    with ExitStack() as stack:
        stack.enter_context(patch.object(socket.socket, 'connect', side_effect=reject_io))
        stack.enter_context(patch.object(psycopg, 'connect', side_effect=reject_io))
        if original:
            baseline(stack, original)
        for path in sorted(folder.glob('round*-case*.json')):
            frozen = json.loads(path.read_text()); identity = frozen['context']['generation_id']
            requirement = requirements(json.loads(frozen['run']['skill_version_snapshot_json']))
            if identity not in projections:
                projections[identity] = compute_medication_list(frozen['medication_snapshot'], catalog, computed_at='frozen-replay')
            result = replay_one(frozen, projections[identity]); report = result['output_object']
            stored = json.loads(frozen['run']['output_object_json'])
            state = lambda value: dict(Counter('issue' if r['verdict'].startswith('issue:') else r['verdict'] for r in value['ledger']))
            clinical = lambda value: [{k: i.get(k) for k in (*ISSUE_FIELDS, 'fact_ids')}
                                      for i in value['issues']]
            applicable = lambda value: {r['entry_id']: {k:r.get(k) for k in ('verdict', 'dimensions')}
                                        for r in value['ledger'] if r['verdict'].startswith('issue:')}
            recorded_rows = {r['entry_id']: r for d in frozen['drafts']
                for r in report_json.unwrap_single(json.loads(d['model_content'])).get('ledger', [])}
            confirmations = [r for r in report['ledger'] if r['verdict'] == 'class_confirmation_required']
            notes = report.get('summary_notes', [])
            source_issues = [i for d in frozen['drafts'] for i in
                report_json.unwrap_single(json.loads(d['model_content'])).get('issues', [])]
            summaries.append(dict(sample=path.stem, run_id=frozen['run']['run_id'],
                input_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                frozen_generation_id=identity, recorded_attempt_count=len(frozen['drafts']),
                host_in_scope_count=sum(screen(e.get('name', ''), requirement)['status'] == 'in_scope' for e in
                    slim_list(projections[identity], MedicationInput(detail=True, page_size=100))['items']),
                confirmation_reasons_preserved=all(r['reason'] == recorded_rows[r['entry_id']]['reason'] for r in confirmations),
                summary_note_count=len(notes),
                summary_notes_preserve_recorded_issues=all(any(all(n['issue'].get(k) == i.get(k) for k in (*ISSUE_FIELDS, 'fact_ids')) for i in source_issues) for n in notes),
                no_object_summary_visible=not notes or '摘要说明（无对象可查，不计问题）' in result['output'],
                stored_states=state(stored), replay_states=state(report),
                stored_issue_count=len(stored['issues']), replay_issue_count=len(report['issues']),
                analysis_completion=report['analysis_completion'], scope_summary=report.get('scope_summary'),
                scope_decision_sources=dict(Counter(r.get('scope_decision', {}).get('source', 'none') for r in report['ledger'])),
                clinical_issues_unchanged=clinical(stored) == clinical(report),
                issue_objects_exactly_unchanged=stored['issues'] == report['issues'],
                issue_objects_sha256=hashlib.sha256(json.dumps(report['issues'], sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
                issue_ledger_sha256=hashlib.sha256(json.dumps(applicable(report), sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
                in_scope_issue_ledger_unchanged=applicable(stored) == applicable(report),
                ledger_errors=dict(Counter(e['reason'] for a in result['audit'].get('batch_audits', [result['audit']]) for e in a.get('ledger_errors', []))),
                baseline_states_match=state(stored) == state(report)))
    print(json.dumps(summaries, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--folder', required=True)
    parser.add_argument('--freeze', action='store_true')
    parser.add_argument('--dsn')
    parser.add_argument('--parent', action='append', default=[])
    parser.add_argument('--run', action='append', default=[])
    parser.add_argument('--baseline')
    args = parser.parse_args(); folder = private_dir(args.folder)
    if args.freeze:
        if not args.dsn or not (args.parent or args.run):
            parser.error('--freeze requires explicit --dsn and --parent or --run')
        freeze(folder, args.dsn, args.parent, args.run)
    else:
        replay(folder, args.baseline)


if __name__ == '__main__':
    main()
