"""One frozen qualification case, exact transport, read-only DB, no health writes.

Use --source-root for an archived revision; no source module is replaced/mocked.
Model replies, tool arguments and host correction messages stay in the output.
Original inventory is represented by hashes to avoid duplicating private assets.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import time
import traceback

p = argparse.ArgumentParser()
p.add_argument('--source-root', type=Path, required=True)
p.add_argument('--case', default='default_skill_tool_loop')
p.add_argument('--label', required=True)
args = p.parse_args()
root = args.source_root.resolve()
sys.path.insert(0, str(root / 'backend'))
from app.core.config import _load_env_file
for path in (Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2/.env'),
             Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.env')):
    _load_env_file(path)
os.environ['PGOPTIONS'] = '-c default_transaction_read_only=on'
module = importlib.util.spec_from_file_location('qualification', root / 'scripts/validate_general_authoring_fixtures.py')
fixture = importlib.util.module_from_spec(module)
module.loader.exec_module(fixture)

def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

class ObservedClient(fixture.QualificationClient):
    def __init__(self):
        super().__init__(record_health=False)
        self.inputs = []

    def chat_tools_exact(self, **kwargs):
        messages = kwargs['messages']
        self.inputs.append({
            'system_sha256': digest(messages[0]),
            'initial_context_sha256': digest(messages[1]),
            'tools_sha256': digest(kwargs['tools']),
            'host_corrections': [m['content'] for m in messages[2:] if m['role'] == 'user'],
        })
        return super().chat_tools_exact(**kwargs)

candidate_capture = []
original_skill = fixture._run_skill_tool_loop
original_turn = fixture._run_skill_turn
def observed_turn(*a, **kw):
    result = original_turn(*a, **kw)
    candidate_capture.append({'candidate': result[0], 'summary': result[1], 'trace': result[2]})
    return result
fixture._run_skill_turn = observed_turn
client = ObservedClient()
started = time.monotonic()
result = {'label': args.label, 'case': args.case, 'source_root': str(root),
          'model_alias': 'qwen3.8-27b', 'record_health': False, 'task_route_written': False}
with fixture.get_conn() as conn:
    fixture.execute(conn, 'SET TRANSACTION READ ONLY')
    result['transaction_read_only'] = fixture.fetch_one(conn, 'SHOW transaction_read_only')['transaction_read_only']
    resolved = fixture.resolve_provider_for_model_name(conn, model_name='qwen3.8-27b',
        task_name=fixture.GENERAL_AUTHORING_TASK, capability='chat')
    result['route'] = {key: getattr(resolved, key, None) for key in
        ('model_id', 'model_name', 'provider_id', 'config_version')}
    try:
        result['detail'] = fixture.CASES[args.case](conn, client, resolved)
        result['passed'] = True
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        result.update(passed=False, error_kind=type(exc).__name__, error=str(exc)[:500])
result.update(elapsed_seconds=round(time.monotonic()-started, 3),
              model_inputs=client.inputs, model_rounds=client.rounds,
              attempts=client.attempts, candidates=candidate_capture)
choices = []
for index, response in enumerate(client.rounds, 1):
    for call in response.get('tool_calls') or []:
        raw = call.get('arguments')
        try:
            values = json.loads(raw) if isinstance(raw, str) else raw
        except (TypeError, ValueError):
            values = {}
        if call.get('name') == 'set_skill_spec':
            choices.append({'round': index, 'runtime_mode': (values or {}).get('runtime_mode')})
result['runtime_choices'] = choices
print(json.dumps(result, ensure_ascii=False, indent=2))
