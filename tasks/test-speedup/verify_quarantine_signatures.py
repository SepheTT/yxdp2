"""Replay raw receipts after narrowing one quarantine signature; run no tests/models."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
import traceback
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts/dev'))
import suite_runner as runner


def assertion_event(paths):
    try:
        unittest.TestCase().assertEqual(paths, [])
    except AssertionError as exc:
        return dict(status='failed', failure_messages=[
            ''.join(traceback.format_exception_only(type(exc), exc))])
    raise AssertionError('negative control did not fail')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reports', type=Path)
    parser.add_argument('executed_manifest', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    entries = runner.quarantine_entries()
    original = {e['id']: e for e in json.loads(args.executed_manifest.read_text())['tests']}
    assert entries.keys() == original.keys(), 'quarantine membership changed'
    changed = []
    for key, entry in entries.items():
        a, b = dict(original[key]), dict(entry)
        a.pop('failure_contains'); b.pop('failure_contains')
        assert a == b, 'non-signature quarantine data changed'
        if original[key]['failure_contains'] != entry['failure_contains']:
            changed.append(key)
    key = next(k for k in entries if 'WriteBoundaryAudit.' in k)
    assert changed == [key], 'expected exactly one narrowed signature'
    single = assertion_event(['services/batch_report_service.py:85'])
    additional = assertion_event(['services/batch_report_service.py:85', 'services/new_writer.py:9'])
    assert runner.quarantine_matches(additional, original[key]), 'negative control did not expose old hole'
    assert runner.quarantine_matches(single, entries[key]), 'known failure no longer matches'
    assert not runner.quarantine_matches(additional, entries[key]), 'new writer was hidden'
    events = 0
    changes = []
    for stage in sorted(args.reports.iterdir()):
        if not stage.is_dir() or not (stage / 'summary.json').exists():
            continue
        summary = json.loads((stage / 'summary.json').read_text())
        assert summary['successful'], 'cannot replay an incomplete/failed gate'
        for event in summary['backend']['quarantine']:
            events += 1
            entry = entries[event['id']]
            if event['status'] in runner.BAD | {'expected_failure'}:
                if not runner.quarantine_matches(event, entry):
                    changes.append(dict(stage=stage.name, id=event['id']))
    assert events, 'no completed gate receipts to replay'
    assert not changes, 'final signature changes an actual gate outcome'
    result = dict(successful=True, membership_unchanged=True, non_signature_fields_unchanged=True,
        known_single_writer_accepted=True, old_signature_accepts_extra_writer=True,
        final_signature_accepts_extra_writer=False, raw_events_replayed=events,
        changed_classification=changes,
        final_manifest_sha256=hashlib.sha256(runner.QUARANTINE.read_bytes()).hexdigest(),
        executed_manifest_sha256=hashlib.sha256(args.executed_manifest.read_bytes()).hexdigest())
    if args.output:
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
