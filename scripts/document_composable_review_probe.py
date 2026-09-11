"""One authorized frozen review observation, not a new Chat/publication.

Reuses a persisted Explain context and the qualified current route. Captures
decoded transport objects/response shape, not raw HTTP bytes. No retries.
"""
import argparse
import asyncio
import hashlib
import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.llm.chat_stream import _build_payload, stream_chat_completion_to_target
from app.llm.registry_runtime import resolve_exact_chat_completion_target
from app.services.document_source_limited_explanation_service import project_isolated_review_model_request
from ten_drug_frozen_review_ab import classify, save


async def run(args):
    records = json.loads(args.capture.read_text())
    turn = next(r for s in records['sessions'] for r in s['runs'] if r['run_id'] == args.run)
    contexts = [r['result_json']['reviewer_context'] for r in turn['receipts']
                if 'reviewer_context' in (r.get('result_json') or {})]
    context = contexts[args.context_index]
    logical = 'document-review-observation-' + uuid.uuid4().hex
    target = resolve_exact_chat_completion_target(task_name='default_agent_turn_v1', source_context={
        'source_kind': 'admin_test', 'source_id': logical, 'stage': 'frozen_review_observation'})
    assert target.model_name == 'deepseek-v4-flash', 'route drift; no fallback'
    assert target.api_base.rstrip('/') == 'https://aiapi.chocwell.com/v1', 'endpoint drift'
    request = project_isolated_review_model_request(context)
    actual, _ = _build_payload(target, **request)
    args.output.mkdir(parents=True, exist_ok=False)
    save(args.output / 'freeze.json', {
        'created_at': datetime.now(timezone.utc).isoformat(),
        'authorization': 'User approved continuing the remaining fixed-document source/review repairs, existing model and test literature; one observation, no retries.',
        'run_source': args.run, 'logical_call_id': logical,
        'source_capture_sha256': hashlib.sha256(args.capture.read_bytes()).hexdigest(),
        'route': {'provider_id': target.resolved.provider_id, 'model_id': target.resolved.model_id,
                  'model_name': target.model_name, 'api_base': target.api_base,
                  'config_version': target.resolved.config_version},
        'capture_layer': 'decoded final transport object, not raw provider bytes',
        'original_context': context, 'actual_request': actual,
        'publication_submitted': False, 'automatic_retries': 0})
    events, observation = [], {}
    start = time.monotonic()
    try:
        async for event in stream_chat_completion_to_target(target, **request, logical_call_id=logical,
                emit_terminal_receipt=True, capture_response_shape=True, transport_observation=observation):
            row = {'type': event.type, 'data': event.data}
            events.append(row)
            save(args.output / 'events' / f'{len(events):05d}.json', row)
    finally:
        result = {**classify(context, events), 'elapsed_ms': int((time.monotonic()-start)*1000)}
        save(args.output / 'observation.json', observation)
        save(args.output / 'result.json', result)
        print(json.dumps({k:result.get(k) for k in ('elapsed_ms','protocol_errors','host_protocol_accepted','model_verdict')}, ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture', required=True, type=Path)
    parser.add_argument('--run', required=True)
    parser.add_argument('--context-index', type=int, default=-1)
    parser.add_argument('--output', required=True, type=Path)
    asyncio.run(run(parser.parse_args()))
