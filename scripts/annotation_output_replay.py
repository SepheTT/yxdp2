"""Exact annotation replay; originals/responses stay in memory, safe metadata only.

Run with STUDIO_USER/STUDIO_PASS/SETTINGS_ENCRYPTION_KEY in the process environment:
  PYTHONPATH=backend backend/.venv/bin/python scripts/annotation_output_replay.py
The JSONL ledger in /tmp counts every provider HTTP attempt, including retries.
No application code, primary DB or live model settings are changed. Only API
creation of the synthetic form and transient analysis snapshots is performed.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import uuid


def no_secret_files(event, args):
    if event == 'open' and isinstance(args[0], (str, bytes, os.PathLike)):
        path = Path(os.fsdecode(args[0]))
        if path.name == '.env' or path.name.startswith('.env.') or 'secrets' in path.parts:
            raise PermissionError('forbidden configuration file')


sys.addaudithook(no_secret_files)


def main():
    if not all(os.environ.get(k) for k in ('STUDIO_USER', 'STUDIO_PASS', 'SETTINGS_ENCRYPTION_KEY')):
        print('BLOCKED: missing process credentials (no configuration files read).')
        return 2
    os.environ['YXDP2_TEST_MODE'] = '1'  # Suppress automatic .env loading, without test network/bootstrap.
    os.environ['LLM_MOCK_MODE'] = 'false'
    os.environ['JWT_SECRET'] = 'offline-replay-unused-jwt-secret'
    os.environ['PGOPTIONS'] = '-c default_transaction_read_only=on'
    scratch = tempfile.TemporaryDirectory(prefix='annotation-replay-')
    os.environ['STORAGE_ROOT'] = scratch.name
    import httpx
    import psycopg
    from psycopg.rows import dict_row
    import redis
    from app.llm.client import LLMClient
    from app.llm.prompt_loader import load_prompt
    from app.schemas.authoring_analysis import TargetDependencies
    from app.schemas.authoring_annotations import AnalysisSnapshot, ModelAnnotationOutput, content_hash
    from app.services.authoring_annotation_rules import build_cannot_do_catalog
    from app.services.authoring_annotation_service import (
        AnnotationOutputError, AuthoringAnnotationAnalysisService, parse_annotation_submission,
    )
    from app.services.general_authoring_draft_store import GeneralAuthoringDraftStore

    ledger = Path('/tmp/anaout-fix/real-model-structure.jsonl')
    ledger.parent.mkdir(parents=True, exist_ok=True)

    def record(values):
        with ledger.open('a') as stream:
            stream.write(json.dumps(values, ensure_ascii=False, sort_keys=True) + '\n')
        print(json.dumps(values, ensure_ascii=False, sort_keys=True), flush=True)

    def limit(request):
        count = sum(json.loads(line).get('event') == 'http_attempt' for line in ledger.read_text().splitlines()) if ledger.exists() else 0
        if count >= 12:
            raise RuntimeError('real model HTTP attempt limit reached')
        record(dict(event='http_attempt', number=count + 1))

    def api(client, method, path, **kwargs):
        response = client.request(method, path, **kwargs)
        if response.status_code != 200:
            raise RuntimeError('local API precondition failed')
        return response.json()['data']

    client = httpx.Client(base_url='http://127.0.0.1:8000/api/v1', timeout=60)
    login = api(client, 'POST', '/auth/login', json=dict(username=os.environ['STUDIO_USER'], password=os.environ['STUDIO_PASS']))
    client.headers['Authorization'] = 'Bearer ' + login['token']
    readiness = api(client, 'GET', '/general-authoring/readiness')
    if not readiness['authoring_ready'] or readiness['route']['model_name'] != 'qwen3.8-27b':
        raise RuntimeError('exact qualified qwen3.8-27b route required')
    with psycopg.connect('postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review', row_factory=dict_row) as conn:
        resolved, provenance = AuthoringAnnotationAnalysisService._route(conn)
    if provenance != readiness['route']:
        raise RuntimeError('route drift before replay')
    llm = LLMClient()
    llm._http.event_hooks['request'] = [limit]

    # Offline replay audit sink replaces primary-DB writes, not model transport.
    def audit(**kwargs):
        record(dict(event='http_result', **{key: kwargs[key] for key in (
            'task_name', 'logical_call_id', 'retry_index', 'request_hash', 'status_code', 'elapsed_ms', 'model_name')},
            usage={key: kwargs['usage'][key] for key in ('prompt_tokens', 'completion_tokens', 'total_tokens')
                if isinstance(kwargs['usage'].get(key), (int, float))}, generation_controls=kwargs['generation_controls'],
            failed=kwargs['error'] is not None))
    llm._record_attempt_audit = audit
    live_redis = redis.Redis.from_url('redis://127.0.0.1:6379/0', decode_responses=True)
    original = 'c890b0d9-797d-479a-a95b-6c520a8ca3f2'
    sample = api(client, 'POST', '/general-authoring/forms', json=dict(create_request_id=str(uuid.uuid4()), form=dict(
        name='AI批注运输回归测试', processing='material',
        purpose='分析上传材料，每天早上自动把结果发邮件给科室医生，并定时推送到外部系统。',
        input='由用户上传文字材料。', output='生成供人工查看的文字报告。')))
    for form_id, targets, case in ((original, ['purpose', 'input', 'output'], 'same_form'),
                                   (sample['form_draft_id'], ['purpose'], 'email_scheduled_push')):
        form = api(client, 'GET', '/general-authoring/forms/' + form_id)
        state = api(client, 'POST', f'/general-authoring/forms/{form_id}/analyses', json=dict(
            expected_revision=form['revision'], request_id='replay-' + uuid.uuid4().hex, targets=targets))
        key = GeneralAuthoringDraftStore.analysis_keys(login['user_id'], form_id, state['analysis_id'])[0]
        saved = json.loads(live_redis.get(key))
        snapshot = AnalysisSnapshot.model_validate_json(json.dumps(saved['frozen_snapshot']))
        dependencies = {d['target_id']: TargetDependencies.model_validate_json(json.dumps(d)) for d in saved['frozen_dependencies']}
        for target_id in targets:
            target = next(t for t in snapshot.targets if t.target_id == target_id)
            context = dict(target=target.model_dump(mode='json'), mode=snapshot.mode, processing_kind=snapshot.processing_kind,
                platform_snapshot=snapshot.platform_snapshot.model_dump(mode='json'),
                cannot_do_catalog=[item.model_dump(mode='json') for item in build_cannot_do_catalog(snapshot)[0]],
                dependency=dependencies[target_id].model_dump(mode='json'))
            prompt = load_prompt('tasks', 'authoring_annotations_v1')
            schema = ModelAnnotationOutput.model_json_schema()
            schema['required'] = ['annotations', 'required_information']
            response = llm.chat_tools_exact(task_name='general_capability_authoring_v1', resolved=resolved,
                messages=[dict(role='system', content=prompt), dict(role='user', content=json.dumps(context, ensure_ascii=False, sort_keys=True))],
                tools=[dict(type='function', function=dict(name='submit_annotations',
                    description='提交当前目标的批注和信息需求；不执行任何业务操作。', parameters=schema))],
                source_context=dict(source_kind='sandbox', source_id='annotation-offline-replay', user_id=login['user_id']),
                budget_seconds=saved['deadline'] - saved['started_at'], should_continue=lambda: True)
            calls = response.get('tool_calls')
            result = dict(event='structure', case=case, target=target_id, form_revision=snapshot.revision,
                prompt_hash=content_hash(prompt), input_hash=content_hash(context), schema_hash=content_hash(schema),
                route_fingerprint=provenance['route_fingerprint'],
                finish_reason=response.get('finish_reason') if response.get('finish_reason') in ('stop', 'tool_calls', 'length', 'content_filter', None) else 'other',
                content_type=type(response.get('content')).__name__, content_chars=len(response.get('content') or ''),
                tool_call_count=len(calls) if isinstance(calls, list) else None,
                raw_tool_call_count=len(response.get('raw_tool_calls', [])))
            if isinstance(calls, list) and len(calls) == 1:
                arguments = calls[0].get('arguments')
                result['submit_annotations'] = calls[0].get('name') == 'submit_annotations'
                result['arguments_type'] = type(arguments).__name__
                try:
                    values = json.loads(arguments)
                    result['arguments_keys_exact'] = isinstance(values, dict) and set(values) == {'annotations', 'required_information'}
                    if isinstance(values, dict):
                        result['array_types'] = {k: type(values.get(k)).__name__ for k in ('annotations', 'required_information')}
                    ModelAnnotationOutput.model_validate_json(arguments)
                    result['schema_valid'] = True
                except Exception as exc:
                    result['schema_valid'] = False
                    if hasattr(exc, 'errors'):
                        result['schema_error_types'] = sorted({e['type'] for e in exc.errors()})
                        allowed = {'annotations', 'required_information', 'section', 'step_id', 'field_key', 'quote',
                            'kind', 'category', 'problem', 'advice', 'cannot_do_id', 'related_locations', 'label', 'reason'}
                        result['schema_error_paths'] = [[part if isinstance(part, int) or part in allowed else 'unknown_field'
                            for part in e['loc']] for e in exc.errors()]
            try:
                output = parse_annotation_submission(response)
                envelope = AuthoringAnnotationAnalysisService._envelope(snapshot, target_id, dependencies[target_id], output)
                result.update(host_result='accepted', annotations=len(envelope.projection.annotations),
                    suggestions=sum(a.kind == 'suggestion' for a in envelope.projection.annotations),
                    platform_must_fix=sum(a.kind == 'must_fix' for a in envelope.projection.annotations),
                    primary_quote_missing=sum(a.anchor.status == 'missing' for a in envelope.projection.annotations))
            except AnnotationOutputError as exc:
                result['host_result'] = exc.reason_code
            except Exception:
                result['host_result'] = 'analysis_envelope_error'
            record(result)
    llm._http.close()
    client.close()
    scratch.cleanup()
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception:
        # No response/exception repr: HTTP errors may contain originals or credentials.
        print('BLOCKED: replay precondition/provider failure; no raw exception retained.')
        raise SystemExit(2)
