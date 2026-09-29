"""Offline model-input projection over persisted messages. No model calls."""
import copy
import hashlib
import json
import statistics
import subprocess
import types
import sys
from pathlib import Path
import backend.tests
from app.services import source_qa_service as qa
from app.services.source_qa_model_view import compact_payload


def replay(path):
    data = json.loads(Path(path).read_text())
    baseline = types.ModuleType("source_qa_baseline")
    exec(compile(subprocess.check_output(["git", "show", "3e6a8d126:backend/app/services/source_qa_service.py"]), "baseline", "exec"), baseline.__dict__)
    rows = []
    unchanged = 0
    for row in data['rows']:
        execution = row.get('execution') or {}
        attempts = execution.get('attempts') or []
        if not attempts:
            continue
        first = attempts[0]
        messages = first['messages']
        payload = json.loads(messages[1]['content'])
        compact = compact_payload(payload, messages[0]["content"])
        new = copy.deepcopy(messages)
        new[1]['content'] = json.dumps(compact, ensure_ascii=False)
        size = lambda v: len(json.dumps(v, ensure_ascii=False).encode())
        n = len(payload['sources'])
        # Full historical replay where final authorities still match first input.
        authorities = dict(list(execution.get('sources', {}).items())[:n])
        if n and len(authorities) == n:
            rebuilt, _ = qa.generation_messages(row['frozen'], authorities,
                execution['traces'][:len(payload['reading_scope'])], payload['feedback'], payload['can_lookup'])
            original, _ = baseline.generation_messages(row['frozen'], authorities,
                execution['traces'][:len(payload['reading_scope'])], payload['feedback'], payload['can_lookup'])
            assert json.dumps(rebuilt, ensure_ascii=False).encode() == json.dumps(original, ensure_ascii=False).encode(), row['turn_id']
            assert json.loads(rebuilt[1]['content']) == payload, row['turn_id']
            unchanged += 1
        rows.append({'turn_id': row['turn_id'], 'sources': n,
            'before_bytes': size(messages), 'after_bytes': size(new),
            'before_mean_source_bytes': sum(size(s) for s in payload['sources']) / n if n else None,
            'after_mean_source_bytes': sum(size(s) for s in compact['sources']) / n if n else None})
    stats = {}
    for key in ('before_bytes','after_bytes','before_mean_source_bytes','after_mean_source_bytes'):
        values = [r[key] for r in rows if r[key] is not None]
        stats[key] = {'median': statistics.median(values), 'max': max(values), 'n': len(values)}
    return {'input_sha256': hashlib.sha256(Path(path).read_bytes()).hexdigest(),
            'historical_byte_identical': unchanged, 'rows': rows, 'statistics': stats}

if __name__ == '__main__':
    print(json.dumps(replay(sys.argv[1]), ensure_ascii=False, indent=2))
