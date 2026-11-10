"""Read-only persisted-response replay and an explicit four-call local sample.

Raw record text, responses and credentials stay in memory. Default: zero calls.
Run with the shared venv interpreter from this worktree; --real sends four calls.
"""
from copy import deepcopy
from collections import Counter
from datetime import datetime, timezone
import argparse
import json
import logging
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
MAIN = Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2')
OUT = Path(__file__).resolve().parent
EVIDENCE = Path('/Users/ryan/.yxdp2/ppi-small-model-exp/realrun2')
sys.path.insert(0, str(ROOT / 'backend'))
sys.dont_write_bytecode = True
logging.disable(logging.CRITICAL)
from dotenv import load_dotenv
load_dotenv(MAIN / '.env', override=False)
load_dotenv(MAIN / 'backend/.env', override=False)
import psycopg
from psycopg.rows import dict_row
from app.core.config import get_settings
from app.core.forbidden_models import assert_model_allowed, assert_api_base_allowed
from app.services.check_items_contract import digest, ItemIdentityError
from app.services import packet_narrative_preparation as narrative
from app.services import packet_narrative_runtime as runtime
from app.services.packet_v2_contract import extraction_snapshot, route_identity
from app.services.packet_v2_capacity import payload_for, response_thinking_metadata
from app.services.per_check_packet_contract import validate_packet_snapshot
from app.services.llm_registry_service import resolve_provider_for_model_name

assert all(Path(module.__file__).resolve().is_relative_to(ROOT) for module in (narrative, runtime))


def read_json(value):
    return json.loads(value) if isinstance(value, str) else value


def save(name, value):
    path = OUT / name
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + '\n')


def stamp():
    return datetime.now(timezone.utc).isoformat()


def collect():
    cases = {c['case']: c['run_id'] for c in read_json((EVIDENCE/'batch-results.json').read_text())['cases']}
    selected = {case: cases[case] for case in ('MC00761', 'MC00473')}
    settings = get_settings()
    values = []
    with psycopg.connect(settings.pg_dsn, row_factory=dict_row,
            options='-c default_transaction_read_only=on -c statement_timeout=30000 -c application_name=narrative_host_readonly') as conn:
        assert conn.execute('SHOW transaction_read_only').fetchone()['transaction_read_only'] == 'on'
        for case, rid in selected.items():
            run = conn.execute('SELECT skill_version_id,options_json FROM general_runs WHERE run_id=%s', (rid,)).fetchone()
            frozen = read_json(run['options_json'])['_packet_execution']
            validate_packet_snapshot(frozen, run_id=rid, version_id=run['skill_version_id'])
            rows = conn.execute("""SELECT item_index,attempt,frozen_input_json,attempts_json
                FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND profile='narrative_prepare/v1'
                ORDER BY item_index""", (rid,)).fetchall()
            assert len(rows) == (3 if case == 'MC00761' else 1)
            for row in rows:
                resource = read_json(row['frozen_input_json'])
                segment = resource['segment']
                original = dict(preparation_key=resource['preparation_key'], plan_hash=resource['plan_hash'],
                    segment_id=segment['segment_id'], attempt=row['attempt'])
                checkpoint = read_json(row['attempts_json'])[-1]['narrative_response']
                raw = runtime.unseal(checkpoint, original, version_id=run['skill_version_id'])
                legacy = runtime.replay_checkpoint(segment, checkpoint, original, version_id=run['skill_version_id'])
                new_frozen = deepcopy(frozen)
                new_frozen['narrative_request_contract'] = narrative.REQUEST_CONTRACT
                new_segment = deepcopy(segment)
                new_segment['request'] = narrative.segment_request(extraction_snapshot(new_frozen),
                    read_json(segment['request']['messages'][1]['content'])['columns'], segment)
                # A changed request must never gain authority from an old seal.
                try:
                    runtime.replay_checkpoint(new_segment, checkpoint, original, version_id=run['skill_version_id'])
                except ItemIdentityError as exc:
                    assert str(exc) == 'narrative_response_request_changed'
                else:
                    raise AssertionError('changed_request_replay_was_allowed')
                counterfactual = narrative.process(new_segment, raw['response'])
                if legacy['status'] == 'completed':
                    assert legacy == counterfactual, 'unaffected_segment_result_changed'
                safe = dict(case=case, segment_index=row['item_index'], original_checkpoint_verified=True,
                    changed_request_replay_blocked=True, original_request_hash=digest(segment['request']),
                    original_response_hash=digest(raw['response']), new_request_hash=digest(new_segment['request']),
                    legacy_status=legacy['status'], legacy_code=legacy['code'], legacy_counts=legacy['counts'],
                    new_status=counterfactual['status'], new_code=counterfactual['code'],
                    counts=counterfactual['counts'], identity_warnings=counterfactual.get('identity_warnings', []),
                    rejected_codes=[r['code'] for r in counterfactual['rejected']],
                    column_id_lengths=[len(c['id']) for c in read_json(segment['request']['messages'][1]['content'])['columns']])
                values.append(dict(safe=safe, segment=new_segment, frozen=new_frozen))
        target = resolve_provider_for_model_name(conn, model_name=values[0]['frozen']['runtime_config']['model'],
            task_name='skill_run', capability='chat')
        conn.rollback()
    assert_model_allowed(target.model_name, where='narrative_host_sample')
    assert_api_base_allowed(target.api_base, where='narrative_host_sample')
    assert target.model_name == 'qwen3.6-35b-a3b'
    assert target.config_version == 65, 'approved_config_version_changed'
    assert all(route_identity(target) == v['frozen']['route_identity'] for v in values), 'frozen_route_changed'
    return values, target


def main(real):
    values, target = collect()
    save('replay.json', dict(at=stamp(), model_calls=0, business_db_read_only=True,
        mode='verified legacy checkpoint replay; new contract counterfactual uses the verified response in memory',
        segments=[v['safe'] for v in values]))
    print('REPLAY', json.dumps([dict(case=v['safe']['case'], segment=v['safe']['segment_index'],
        old=v['safe']['legacy_status'], new=v['safe']['new_status'], counts=v['safe']['counts']) for v in values]))
    if not real:
        return
    receipt = OUT/'real-sample.json'
    assert not receipt.exists(), 'sample_already_started_no_automatic_retry'
    result = dict(started_at=stamp(), model_calls=0, model=target.model_name, thinking='disabled',
        config_version=target.config_version, request_contract=narrative.REQUEST_CONTRACT,
        business_db_read_only=True, results=[])
    save(receipt.name, result)
    import httpx
    from app.services.general_task_service import _parse_non_stream_tool_response
    base = target.api_base.rstrip('/')
    url = base + ('/chat/completions' if base.endswith('/v1') else '/v1/chat/completions')
    with httpx.Client(follow_redirects=False, trust_env=False, timeout=httpx.Timeout(240, connect=10)) as client:
        for value in values:
            segment, frozen = value['segment'], value['frozen']
            stage = extraction_snapshot(frozen)
            config = stage['runtime_config']
            assert config['thinking'] == 'disabled'
            assert len(result['results']) < 4
            payload = payload_for(stage, segment['request']['messages'])
            assert 'segment_id' not in json.loads(payload['messages'][1]['content'])
            one = dict(case=value['safe']['case'], segment_index=value['safe']['segment_index'],
                request_hash=digest(payload), input_upper_tokens=segment['request']['capacity_receipt']['input_upper_tokens'])
            result['model_calls'] += 1
            result['results'].append(one)
            save(receipt.name, result)  # Reserve before send; never retry uncertain sends.
            started = time.monotonic()
            try:
                response = client.post(url, json=payload, headers={'Authorization': 'Bearer '+target.api_key})
                one['http_status'] = response.status_code
                assert response.status_code == 200, 'gateway_http_failure'
                envelope = response.json()
                thinking = response_thinking_metadata(envelope)
                one['response_thinking'] = thinking
                assert not (thinking['reasoning_present'] or thinking['inline_reasoning_present']
                    or (thinking['reasoning_tokens'] or 0) > 0), 'thinking_disable_violated'
                raw = _parse_non_stream_tool_response(envelope, strip_think=True)
                processed = narrative.process(segment, raw)
                assert processed['segment_id'] == segment['request']['segment_id']
                assert all(a['segment_id'] == segment['request']['segment_id']
                    for fact in processed['facts'] for a in fact['annotations'])
                try:
                    body = json.loads(raw['content'])
                    json_parsed = True
                except (ValueError, TypeError):
                    body = None
                    json_parsed = False
                one.update(finish_reason=raw['finish_reason'], response_hash=digest(raw),
                    json_parsed=json_parsed, response_is_object=isinstance(body, dict), status=processed['status'],
                    model_returned_segment_id=isinstance(body, dict) and 'segment_id' in body,
                    host_segment_binding_verified=True,
                    code=processed['code'], counts=processed['counts'], usage=raw['usage'],
                    identity_warnings=processed.get('identity_warnings', []),
                    rejected_codes=[r['code'] for r in processed['rejected']],
                    rejected_reason_counts=dict(Counter(r['code'] for r in processed['rejected'])))
            except Exception as exc:
                one['error_type'] = type(exc).__name__
                raise RuntimeError('sample_failed_see_safe_receipt') from None
            finally:
                one['seconds'] = round(time.monotonic()-started, 3)
                result['updated_at'] = stamp()
                save(receipt.name, result)
            print('REAL', one['case'], one['segment_index'], one['status'], one['counts'], flush=True)
    result['completed_at'] = stamp()
    save(receipt.name, result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--real', action='store_true')
    args = parser.parse_args()
    main(args.real)
