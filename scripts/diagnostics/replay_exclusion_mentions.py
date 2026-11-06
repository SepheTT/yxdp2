"""Offline literal/floor replay of exported general_runs; never opens a database.

Input: [{case, run_id, report: output_object_json, trace: agent_trace_json}].
No patient text is copied into the output except the flagged literal mentions.
"""
import argparse
from copy import deepcopy
import json
from pathlib import Path


def observed_searches(row):
    """Reconstruct only metadata witnessed by execution AND actual-send traces.

    Old runs did not persist the new receipts. Their original tool payloads are
    unavailable here; retain the saved hash, never invent or re-hash a payload.
    """
    steps = row['trace']['steps']
    calls = [s for s in steps if s.get('tool') == 'patient_record_search' and s.get('tool_call_id')]
    sent = {s.get('payload_hash') for s in steps if s.get('step') == 'material_supplement_delivery'}
    receipts = []
    for step in steps:
        if step.get('step') != 'material_tool_return' or step.get('tool') != 'patient_record_search':
            continue
        words = step['args'].get('keywords', [])
        call = next((c for c in calls if c.get('args', {}).get('keywords') == words), None)
        if call is None:
            continue
        calls.remove(call)
        result = json.loads(call['result_preview'])
        if (result.get('ok') is not True or result.get('status') != 'complete'
                or result.get('general_run_id') != row['run_id'] or step.get('has_more') is not False
                or step.get('payload_hash') not in sent):
            continue
        receipts.append(dict(tool='patient_record_search', payload_hash=step['payload_hash'],
            general_run_id=row['run_id'], keywords=words, search_scope=step.get('search_scope', {}),
            zero_hits=step.get('logical_result_count') == 0 and 'cursor' not in step['args']['parameter_names']))
    return receipts


def replay(rows):
    from app.services.patient_record_result_contract import _check_prose, _drug_matcher
    from app.services.common_result_exit_service import _patient_floor
    results = []
    signature = lambda mentions: [(m['field'], m['start'], m['end'], m['normalised']) for m in mentions]
    for row in rows:
        report = deepcopy(row['report'])
        matcher, names = _drug_matcher(report['facts'])
        searches = observed_searches(row)
        changes = []
        for issue in report['issues']:
            facts = [f for f in report['facts'] if f['fact_id'] in issue['fact_ids']]
            _, before = _check_prose(issue, facts, issue['basis_refs'], matcher, names)
            if signature(before) != signature(issue['unreferenced_mentions']):
                raise AssertionError(f"{row['case']} {issue['issue_id']}: saved literal baseline differs")
            mentions, after = _check_prose(issue, facts, issue['basis_refs'], matcher, names, searches=searches)
            old_status = issue['record_evidence_status']
            # Upgrade only the literal-only partial case. Rejected citations or
            # unrelated manual reasons are outside this replay's authority.
            if before and not after and old_status == 'partial':
                if issue.get('basis_rejections') or any(f['record_evidence_status'] != 'verified' for f in facts):
                    raise AssertionError('Cannot isolate the literal downgrade')
                issue['record_evidence_status'] = 'verified'
            issue.update(prose_mentions=mentions, unreferenced_mentions=after,
                prose_check='unreferenced_mentions' if after else 'matched')
            if signature(before) != signature(after):
                changes.append(dict(issue_id=issue['issue_id'],
                    before=[m['text'] for m in before], after=[m['text'] for m in after],
                    record_status_before=old_status, record_status_after=issue['record_evidence_status'],
                    search_evidence=[m['search_evidence'] for m in mentions if m['matched_against'] == 'search']))
        _patient_floor(dict(status='success', output_object=report), None)
        results.append(dict(case=row['case'], run_id=row['run_id'], issues=len(report['issues']),
            literal_baseline_matches_saved=True, changes=changes,
            floor_before=[i.get('evidence_floor_verdict') for i in row['report']['issues']],
            floor_after=[i.get('evidence_floor_verdict') for i in report['issues']],
            needs_manual_before=row['report']['evidence_floor']['needs_manual'],
            needs_manual_after=report['evidence_floor']['needs_manual']))
    return dict(records=len(rows), same_mechanism_records=sum(bool(r['changes']) for r in results),
        changed_records=[r['case'] for r in results if r['changes']], results=results)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--saved-runs', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = replay(json.loads(args.saved_runs.read_text()))
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({k:v for k,v in result.items() if k != 'results'}, ensure_ascii=False))
