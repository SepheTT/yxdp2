#!/usr/bin/env python3
"""Independent real-model fact extraction on frozen snapshots; no OCR or fact publication.

Run outside the sandbox with existing registry credentials in process environment.
Unlike schedule_version (which deduplicates the same input), each run calls the
model anew. Uses production build_work/advance/revalidation/identity merge.
"""
import argparse
import builtins
import json
import os
from pathlib import Path
import sys
import time
from regress_m4 import external, write, REPO


def extract(snapshot, call, policy):
    from app.services import patient_record_facts as f
    work = f.build_work(snapshot); cache = {}; results = []; entries = []
    for w in work:
        w = json.loads(f.encode(w))
        for _ in range(3):
            result = f.advance(w, cache, snapshot['version_id'], policy, call(w['work_index']))
            if not result.get('retryable'):
                break
        results.append(result)
        atoms = {a['atom_id']: a for a in w['atoms']}
        entries.extend((f"{w['work_index']}:{i}", f.revalidate_stored_fact(fact, atoms)) for i, fact in enumerate(result['facts']))
    facts = [{**fact, 'occurrence_id': occurrence, 'page_no': fact['source']['page_no']}
             for occurrence, fact in f.merge_identity_facts(entries)]
    return facts, results, f.coverage(work, results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--run-dir', type=Path, required=True, help='new external output')
    parser.add_argument('--runs', type=int, default=2)
    parser.add_argument('--execute-real', action='store_true', required=True)
    args = parser.parse_args()
    if args.runs < 2:
        parser.error('at least two runs required')
    if not os.environ.get('PG_DSN') or not os.environ.get('SETTINGS_ENCRYPTION_KEY'):
        parser.error('PG_DSN and existing SETTINGS_ENCRYPTION_KEY must be in the process environment; dotenv is disabled')
    # Only disables dotenv discovery; this does not bootstrap test defaults.
    builtins._yxdp2_test_mode = True
    def no_dotenv(event, values):
        if event == 'open' and isinstance(values[0], (str, bytes)) and Path(os.fsdecode(values[0])).name == '.env':
            raise RuntimeError('ENV_READ_BLOCKED')
    sys.addaudithook(no_dotenv)
    sys.path.insert(0, str(REPO/'backend'))
    from app.core.config import get_settings
    from app.core.database import get_conn
    from app.services.patient_record_processing import processing_policy
    from app.services.patient_record_models import call_model, MODEL
    from app.services import patient_record_facts as f
    from app.services.patient_record_facts_replay import Recorder, sha
    if get_settings().llm_mock_mode or not get_settings().llm_enabled:
        raise ValueError('real enabled model required')
    manifest = json.loads(external(args.manifest).read_text())
    if set(manifest) != {'s1', 's4', 's5'}:
        raise ValueError('s1/s4/s5 required')
    snapshots = {}
    for sample, inputs in manifest.items():
        path = Path(inputs['snapshot'])
        path = external(path if path.is_absolute() else args.manifest.resolve().parent/path)
        snapshot = json.loads(path.read_text())
        if 'snapshot_json' in snapshot:
            snapshot = snapshot['snapshot_json']
            if isinstance(snapshot, str): snapshot = json.loads(snapshot)
        snapshots[sample] = snapshot
    with get_conn() as conn:
        policy = processing_policy(conn)
    root = external(args.run_dir); root.mkdir(parents=True, exist_ok=False)
    for round_no in range(1, args.runs+1):
        out = root/f'run-{round_no}'; out.mkdir()
        for sample, snapshot in snapshots.items():
            started = time.monotonic()
            recording = out/f'{sample}.calls.jsonl'
            facts, results, coverage = extract(snapshot, lambda index: Recorder(recording, call_model, index), policy)
            write(out/f'{sample}.json', facts)
            write(out/f'{sample}.results.json', results)
            write(out/f'{sample}.snapshot.json', snapshot)
            write(out/f'{sample}.meta.json', {'ruleset': f.RULESET, 'model': MODEL,
                  'round': round_no, 'snapshot_hash': sha(snapshot), 'policy_hash': sha(policy),
                  'version_id': snapshot['version_id'], 'recording': str(recording),
                  'recorded_calls': len(recording.read_text().splitlines()) if recording.exists() else 0,
                  'elapsed_seconds': time.monotonic()-started, 'fact_count': len(facts), 'coverage': coverage,
                  'mode': 'real-model-frozen-snapshot-serial', 'production_published': False})
            print(f'run-{round_no} {sample}: {len(facts)} facts', flush=True)


if __name__ == '__main__':
    main()
