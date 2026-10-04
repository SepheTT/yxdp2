#!/usr/bin/env python3
"""Prepared only: opt-in real samples 1/4/5 acceptance. Never prints PHI.

DB operations are SELECTs in read-only transactions. --execute authorizes HTTP
run creation only; this script has no approval/publish/record mutation endpoint.
See tasks/patient-record-platform/batch-check-acceptance.md before running.
"""
import argparse
import hashlib
import json
import os
import sys
import time
from io import BytesIO
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


class AcceptanceError(Exception):
    pass


def require(condition):
    if not condition:
        raise AcceptanceError()


def parsed(value, default=None):
    return json.loads(value) if isinstance(value, str) else value if value is not None else default


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--api-base', default='http://127.0.0.1:8000/api/v1')
    parser.add_argument('--batch-run-id', help='Read an existing batch instead of creating one')
    parser.add_argument('--execute', action='store_true', help='Explicitly permit real single/batch HTTP runs')
    parser.add_argument('--continue-batch', action='store_true', help='Explicitly continue the given batch; verifies saved success unchanged')
    parser.add_argument('--failure-isolation', action='store_true', help='Use an incompatible second version, without modifying any real record')
    parser.add_argument('--timeout', type=int, default=1800)
    args = parser.parse_args()
    require(urlsplit(args.api_base).hostname in ('127.0.0.1', 'localhost', '::1'))
    require(not args.continue_batch or (args.execute and args.batch_run_id))
    require(not args.failure_isolation or (args.execute and not args.batch_run_id))
    with open(args.manifest, encoding='utf-8') as handle:
        manifest = json.load(handle)
    samples = manifest['samples']
    require([s['sample'] for s in samples] == [1, 4, 5])
    require(len({s['encounter_id'] for s in samples}) == 3)
    require(all(all(k in s['context'] for k in ('file_sha256', 'parse_run_id', 'version_revision', 'generation_id')) for s in samples))
    token = os.environ.get('BATCH_ACCEPTANCE_TOKEN', '')
    require(bool(token))
    # No application config imports or .env reads. A separate operator-supplied
    # DSN is mandatory; read-only transaction mode is enforced on every query.
    import psycopg
    from psycopg.rows import dict_row
    from psycopg.conninfo import conninfo_to_dict
    dsn = os.environ['BATCH_ACCEPTANCE_PG_DSN']
    require(conninfo_to_dict(dsn).get('host') in ('127.0.0.1', 'localhost', '::1'))
    conn = psycopg.connect(dsn, autocommit=True, row_factory=dict_row)
    def rows(sql, params=()):
        with conn.transaction():
            conn.execute('SET TRANSACTION READ ONLY')
            return conn.execute(sql, params).fetchall()
    def one(sql, params=()):
        result = rows(sql, params)
        require(len(result) == 1)
        return result[0]
    def api(path, payload=None, binary=False):
        request = Request(args.api_base.rstrip('/') + path,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'},
            method='POST' if payload is not None else 'GET')
        try:
            with urlopen(request, timeout=60) as response:
                data = response.read()
        except HTTPError:
            raise AcceptanceError() from None  # Never print an API body or input.
        return data if binary else json.loads(data)['data']
    def wait_run(identity):
        deadline = time.monotonic() + args.timeout
        while time.monotonic() < deadline:
            run = one('SELECT * FROM general_runs WHERE run_id=%s', (identity,))
            if run['status'] in ('success', 'failed', 'cancelled'):
                return run
            time.sleep(2)
        raise AcceptanceError()
    def cost(identity):
        audit = one('''SELECT count(*) AS calls, sum(prompt_tokens) AS input_tokens,
            sum(completion_tokens) AS output_tokens, count(*) FILTER(WHERE prompt_tokens IS NULL OR completion_tokens IS NULL) AS usage_unknown
            FROM llm_call_audit WHERE run_id=%s''', (identity,))
        return dict(audit)
    def child(identity, sample):
        run = one('SELECT * FROM general_runs WHERE run_id=%s', (identity,))
        require(run['skill_version_id'] == manifest['skill_version_id'])
        frozen_inputs = parsed(run['inputs_json'], {}).get('general_input', {})
        if any(f.get('key') == 'focus' for f in schema.get('fields', [])):
            require(frozen_inputs.get('focus', '') == manifest.get('focus', ''))
        snapshot = parsed(run['skill_version_snapshot_json'], {})
        require(snapshot.get('encounter_trial_content_hash') == manifest['child_content_hash'])
        binding = one('SELECT context_json FROM encounter_run_bindings WHERE run_id=%s', (identity,))
        context = parsed(binding['context_json'], {})
        require(context['encounter_id'] == sample['encounter_id'] and context['version_id'] == sample['version_id'])
        require(all(context.get(k) == v for k, v in sample['context'].items()))
        report = parsed(run['output_object_json'], {})
        require(run['status'] == 'success' and isinstance(report, dict))
        require(report.get('encounter_ref') == {k: sample[k] for k in ('encounter_id', 'version_id')})
        # Live API read check as the real actor, not solely a DB observer.
        api('/skill-runs/' + identity)
        def material_steps(value):
            if isinstance(value, dict):
                if value.get('step') == 'material_run_budget':
                    yield value
                for nested in value.values():
                    yield from material_steps(nested)
            elif isinstance(value, list):
                for nested in value:
                    yield from material_steps(nested)
        budgets = list(material_steps(parsed(run.get('trace_json'), {}))) + list(material_steps(parsed(run.get('agent_trace_json'), {})))
        limits_hash = digest(budgets[-1].get('limits')) if budgets else None
        facts = report.get('facts', [])
        result = {'sample': sample['sample'], 'status': 'success', 'analysis_completion': report.get('analysis_completion'),
            'facts': len(facts), 'verified_facts': sum(f.get('record_evidence_status') == 'verified' for f in facts),
            'record_refs': sum(len(f.get('record_refs', [])) for f in facts),
            'issues': len(report.get('issues', [])),
            'blocked_issues': sum(i.get('record_evidence_status') == 'blocked' for i in report.get('issues', [])),
            'unverified_basis': sum(i.get('basis_status') != 'source_verified' for i in report.get('issues', [])),
            'not_checked': len({e['entry_id'] for e in report.get('ledger', []) if e.get('verdict') == 'not_checked'} |
                               {e['entry_id'] for e in report.get('ledger_missing_entries', [])}),
            'expected_complete': (report.get('material_coverage') or {}).get('expected_complete'),
            'duration_ms': run.get('duration_ms'), 'material_budget_present': bool(budgets),
            'material_prefetch_responses': budgets[-1].get('prefetch_responses') if budgets else None, **cost(identity)}
        result['_limits_hash'] = limits_hash
        # Report bytes/IDs stay in memory; print aggregates only.
        return result, digest(report), run

    version = one('SELECT s.status,sv.* FROM skill_versions sv JOIN skills s ON s.skill_id=sv.skill_id WHERE sv.skill_id=%s AND sv.skill_version_id=%s',
                  (manifest['skill_id'], manifest['skill_version_id']))
    require(version['status'] == 'published' and int(version['is_published']) == 1)
    approval = parsed(version['authoring_meta_json'], {}).get('encounter_trial_approval', {})
    require(approval.get('approver_role') == 'admin' and approval.get('scope') == 'record_facts_and_source_locations')
    require(approval.get('content_hash') == manifest['child_content_hash'])
    event = one('SELECT payload_json FROM nl_authoring_events WHERE event_id=%s AND event_type=%s AND success IS TRUE',
                (approval['audit_event_id'], 'encounter_trial_fact_check_approved'))
    require(parsed(event['payload_json'], {}) == approval)
    # Approval is read only. An unapproved skill stops here; never approve/publish.
    schema = parsed(version['input_schema_json'], {})
    fields = [f for f in schema.get('fields', []) if f.get('type') == 'encounter']
    require(len(fields) == 1)
    readiness = api('/skill-runs/batch-check/readiness?skill_id=' + manifest['skill_id'] + '&skill_version_id=' + manifest['skill_version_id'])
    require(readiness.get('ready') and readiness.get('wrapper_version_id') == manifest['wrapper_version_id'])
    baselines = []
    for sample in samples:
        baseline = sample.get('single_run_id')
        if not baseline:
            require(args.execute and not args.failure_isolation)
            raw = {fields[0]['key']: {k: sample[k] for k in ('encounter_id', 'version_id')}}
            if any(f.get('key') == 'focus' for f in schema.get('fields', [])):
                raw['focus'] = manifest.get('focus', '')
            baseline = api('/skill-runs', {'skill_id': manifest['skill_id'], 'skill_version_id': manifest['skill_version_id'], 'general_input': raw})['run_id']
            wait_run(baseline)
        metric, _, _ = child(baseline, sample)
        baselines.append(metric)
    batch_id = args.batch_run_id
    retained = {}
    if args.continue_batch:
        for item in rows("SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND status='success'", (batch_id,)):
            run = one('SELECT output_object_json FROM general_runs WHERE run_id=%s', (item['child_run_id'],))
            retained[item['item_index']] = (item['child_run_id'], digest(parsed(run['output_object_json'])), cost(item['child_run_id'])['calls'])
        api('/skill-runs/' + batch_id + '/continue', {})
    if not batch_id:
        require(args.execute)
        resources = [{k: sample[k] for k in ('encounter_id', 'version_id')} for sample in samples]
        if args.failure_isolation:
            resources[1]['version_id'] = resources[0]['version_id']
        batch_id = api('/skill-runs/batch-check', {'skill_id': manifest['skill_id'], 'skill_version_id': manifest['skill_version_id'],
            'encounters': resources, 'focus': manifest.get('focus', ''), 'trial': False})['run_id']
    parent = wait_run(batch_id)
    marker = parsed(parent['inputs_json'], {})['_batch_check']
    require(parent['run_purpose'] == 'production_review')
    require(marker['wrapper_version_id'] == manifest['wrapper_version_id'] and marker['wrapper_content_hash'] == manifest['wrapper_content_hash'])
    ledger = rows('SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s ORDER BY item_index', (batch_id,))
    require(len(ledger) == 3)
    require(cost(batch_id)['calls'] == 0)
    def has_prefetch(value):
        if isinstance(value, dict):
            return value.get('step') == 'material_prefetch' or any(has_prefetch(v) for v in value.values())
        return isinstance(value, list) and any(has_prefetch(v) for v in value)
    require(not has_prefetch(parsed(parent.get('trace_json'), {})))
    require(not has_prefetch(parsed(parent.get('agent_trace_json'), {})))
    metrics, comparisons = [], []
    for index, (item, sample, baseline) in enumerate(zip(ledger, samples, baselines)):
        require(item['item_index'] == index)
        if args.failure_isolation and index == 1:
            require(item['status'] == 'failed' and not item['child_run_id'])
            metrics.append({'sample': 4, 'status': 'failed', 'calls': 0})
            continue
        require(item['status'] == 'success')
        metric, saved_hash, run = child(item['child_run_id'], sample)
        require(run['parent_run_id'] == batch_id)
        if index in retained:
            require(retained[index] == (item['child_run_id'], saved_hash, metric['calls']))
        metrics.append(metric)
        ratios = {}
        for key in ('input_tokens', 'output_tokens', 'duration_ms'):
            base = baseline.get(key)
            ratios[key] = round(metric[key] / base, 3) if base and metric.get(key) is not None else None
        require(metric['_limits_hash'] and metric['_limits_hash'] == baseline['_limits_hash'])
        comparisons.append({'sample': sample['sample'], 'material_limits_matched': True, 'call_difference': metric['calls'] - baseline['calls'],
            'ratios': ratios, 'needs_cost_diagnosis': any(v is not None and v > 1.2 for v in ratios.values())})
    exported = False
    if not args.failure_isolation:
        projected = api('/skill-runs/' + batch_id + '/batch-check')
        require(projected['counts']['total'] == 3)
        from openpyxl import load_workbook
        book = load_workbook(BytesIO(api('/skill-runs/' + batch_id + '/batch-check/export', binary=True)))
        require(book['逐份汇总'].max_row == 4)
        for item, row in zip(projected['items'], list(book['逐份汇总'].rows)[1:]):
            require(row[7].value == item['issue_count'] and row[8].value == item['blocked_issue_count'])
        exported = True
    conn.close()
    for metric in baselines + metrics:
        metric.pop('_limits_hash', None)
    print(json.dumps({'samples': [1, 4, 5], 'parent_model_calls': 0, 'batch_model_calls': sum(m['calls'] for m in metrics), 'submitted': len(ledger),
        'success_saved': sum(i['status'] == 'success' for i in ledger), 'failed': sum(i['status'] == 'failed' for i in ledger),
        'retained_success_unchanged': len(retained), 'summary_xlsx_matched': exported,
        'baselines': baselines, 'batch': metrics, 'comparison': comparisons,
        'human_fact_source_review_required': True, 'clinical_accuracy_claimed': False}, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except (Exception, KeyboardInterrupt):
        print(json.dumps({'acceptance': 'NOT_READY', 'reason': '前置条件、权限、冻结或验收检查未通过；未输出患者内容'}, ensure_ascii=False))
        sys.exit(1)
