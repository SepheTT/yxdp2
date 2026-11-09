#!/usr/bin/env python3
"""Inspect now; Claude applies later through authenticated isolated admin APIs."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time

from common import PATCH, PRIVATE, api, digest, install_env, login, save

TASK = 'patient_record_skill_run'
MODEL = 'qwen3.6-35b-a3b'


def registry(token):
    return api('GET', '/admin/llm/registry', token=token)


def version(value):
    return value['global_config_version']


def selected(value):
    matches = [m for m in value['models'] if m['model_name'] == MODEL and m['status'] == 'enabled']
    assert len(matches) == 1, 'Approved exact model must be unique and enabled'
    return matches[0]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--route-fix-receipt', type=Path, help='Claude-reviewed sol A fix/restart/conservation evidence; required before apply')
    args = parser.parse_args()
    token = login('admin')
    before = registry(token)  # Read config_version immediately before the first write.
    model = selected(before)
    patch = json.loads(PATCH.read_text())
    install_env()
    from app.api.v1.llm_registry import ModelUpdate
    ModelUpdate.model_validate(patch)
    from app.services.runtime_limits import validate_capacity
    validate_capacity(patch['model_capacity'])
    summary = {'mode': 'inspect', 'model_id': model['model_id'], 'model_name': MODEL,
               'config_version': version(before), 'capacity_is_null': model.get('model_capacity') is None,
               'patch_sha256': digest(PATCH.read_bytes()),
               'route': {'task_name': TASK, 'model_id': model['model_id'], 'capability': 'chat'}}
    if not args.apply:
        save(PRIVATE / 'model-config-inspect.json', summary)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return
    assert args.route_fix_receipt and args.route_fix_receipt.is_file(), 'Wait for sol A and Claude route-fix/restart verification'
    # This script calls no evaluation/test/probe endpoints and never calls a model.
    # Keep raw admin responses (which may include endpoint metadata) private.
    receipt = {'started_at': time.time(), 'before': before,
               'route_fix_receipt_sha256': digest(args.route_fix_receipt.read_bytes()),
               'patch_sha256': summary['patch_sha256'], 'steps': []}
    save(PRIVATE / 'model-config-apply.json', receipt)
    result = api('PATCH', '/admin/llm/models/' + model['model_id'], token=token, body=patch, version=version(before))
    after_patch = registry(token)
    assert version(after_patch) == result['global_config_version']
    assert selected(after_patch)['model_capacity'] == patch['model_capacity']
    receipt['steps'].append({'operation': 'PATCH', 'config_version': version(after_patch)})
    save(PRIVATE / 'model-config-apply.json', receipt)
    result = api('PUT', '/admin/llm/task-routing', token=token, body=summary['route'], version=version(after_patch))
    after_route = registry(token)
    assert version(after_route) == result['global_config_version']
    assert selected(after_route)['model_capacity'] == patch['model_capacity']
    routes = [r for r in after_route['task_routing'] if r['task_name'] == TASK]
    assert len(routes) == 1 and all(routes[0][k] == v for k, v in summary['route'].items())
    receipt['steps'].append({'operation': 'PUT', 'config_version': version(after_route)})
    receipt.update(after=after_route, completed_at=time.time(), readback_verified=True)
    save(PRIVATE / 'model-config-apply.json', receipt)
    print(json.dumps({'mode': 'applied', 'model_name': MODEL, 'config_version': version(after_route), 'readback_verified': True}))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        import traceback
        save(PRIVATE / 'model-config-error.json', {'exception_type': type(exc).__name__, 'frames': [{'file': f.filename, 'line': f.lineno, 'name': f.name} for f in traceback.extract_tb(exc.__traceback__)]})
        print('FAILED: ' + type(exc).__name__ + '; stop and inspect private model-config-error.json; never blindly repeat writes')
        raise SystemExit(1)
