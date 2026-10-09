"""Exact annotation replay; originals/responses stay in memory, safe metadata only.

Run only through scripts/dev/run-with-local-env.sh, with --phase before/after.
The JSONL ledger in /tmp counts every provider HTTP attempt, including retries.
Primary DB and live model settings are read-only. Replay uses the saved form
and the production snapshot adapter; no login credentials or API writes are needed.
"""
from __future__ import annotations

import json
import argparse
import os
from pathlib import Path
import sys
import tempfile


def no_secret_files(event, args):
    if event == 'open' and isinstance(args[0], (str, bytes, os.PathLike)):
        path = Path(os.fsdecode(args[0]))
        if path.name == '.env' or path.name.startswith('.env.') or 'secrets' in path.parts:
            raise PermissionError('forbidden configuration file')


sys.addaudithook(no_secret_files)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--phase', choices=('before', 'after'), required=True)
    parser.add_argument('--targets', nargs='+', choices=('purpose', 'input', 'output'), default=['purpose', 'input', 'output'])
    args = parser.parse_args()
    if not os.environ.get('SETTINGS_ENCRYPTION_KEY'):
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
    from app.llm.client import LLMClient
    from app.llm.prompt_loader import load_prompt
    from app.schemas.authoring_analysis import TargetDependencies
    from app.schemas.authoring_annotations import AnalysisSnapshot, ModelAnnotationOutput, content_hash
    from app.services.authoring_annotation_rules import build_cannot_do_catalog
    from app.services.authoring_annotation_service import (
        AnnotationOutputError, AuthoringAnnotationAnalysisService, parse_annotation_submission,
    )
    from app.services.authoring_form_analysis_service import AuthoringFormAnalysisService
    from app.core.config import get_settings
    import time

    ledger = Path('/tmp/anatarget-fix/real-model-structure.jsonl')
    ledger.parent.mkdir(parents=True, exist_ok=True)

    def record(values):
        values = dict(phase=args.phase, **values)
        with ledger.open('a') as stream:
            stream.write(json.dumps(values, ensure_ascii=False, sort_keys=True) + '\n')
        print(json.dumps(values, ensure_ascii=False, sort_keys=True), flush=True)

    def limit(request):
        count = sum(json.loads(line).get('event') == 'http_attempt' for line in ledger.read_text().splitlines()) if ledger.exists() else 0
        if count >= 12:
            raise RuntimeError('real model HTTP attempt limit reached')
        record(dict(event='http_attempt', number=count + 1))

    originals = dict(
        purpose='药师快速了解一份药品说明书的禁忌和慎用要点时使用。每天早上自动把结果发邮件给科室医生。',
        input='一段药品说明书原文。',
        output='列出禁忌、慎用两部分，每条一句话，并标出对应原文。')
    with psycopg.connect('postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review', row_factory=dict_row) as conn:
        resolved, provenance = AuthoringAnnotationAnalysisService._route(conn)
        if provenance['model_name'] != 'qwen3.8-27b':
            raise RuntimeError('exact qualified qwen3.8-27b route required')
        rows = conn.execute("""SELECT * FROM authoring_form_drafts
            WHERE form_json->>'purpose'=%s AND form_json->>'input'=%s AND form_json->>'output'=%s
            AND state <> 'archived' ORDER BY updated_at DESC LIMIT 1""", tuple(originals.values())).fetchall()
        if len(rows) != 1:
            raise RuntimeError('matching saved three-field form required')
        row = rows[0]
        user_id = row['owner_user_id']
        snapshot, deps, _, _ = AuthoringFormAnalysisService()._snapshot(conn, row, user_id=user_id, is_admin=False)
        snapshot = AuthoringAnnotationAnalysisService._bind(snapshot, provenance)
    dependencies = {d.target_id: d for d in deps}
    freeze_file = ledger.parent / 'sample-form.json'
    freeze = dict(form_draft_id=snapshot.form_draft_id, revision=snapshot.revision,
                  snapshot_hash=snapshot.snapshot_hash, route_fingerprint=provenance['route_fingerprint'])
    if freeze_file.exists() and json.loads(freeze_file.read_text()) != freeze:
        raise RuntimeError('frozen replay input/route drift')
    freeze_file.write_text(json.dumps(freeze))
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
    started = time.time()
    deadline = started + get_settings().general_authoring_turn_budget_seconds
    for targets, case in ((args.targets, 'same_three_fields'),):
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
                source_context=dict(source_kind='sandbox', source_id='annotation-offline-replay', user_id=user_id),
                budget_seconds=max(0.0, deadline - time.time()), should_continue=lambda: True)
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
                    supplied = {(f.section, f.step_id, f.field_key): f for f in (*target.fields, *target.context)}
                    owned = {(f.section, f.step_id, f.field_key) for f in target.fields}
                    def location_structure(item):
                        identity = (item.get('section'), item.get('step_id'), item.get('field_key'))
                        source = supplied.get(identity)
                        return dict(section=item.get('section') if item.get('section') in ('purpose', 'input', 'checks', 'steps', 'output', 'basis', 'notes') else 'other', step_id_present=item.get('step_id') is not None,
                            field_key=item.get('field_key') if item.get('field_key') in ('purpose', 'input', 'checks', 'steps', 'output', 'basis', 'notes') else 'other',
                            in_target=identity in owned, in_supplied=source is not None,
                            quote_matches_source=source is not None and isinstance(item.get('quote'), str) and bool(item['quote']) and item['quote'] in source.text)
                    result['annotation_locations'] = [dict(**location_structure(a),
                        related_locations=[location_structure(r) for r in a.get('related_locations', [])]) for a in values.get('annotations', [])]
                    result['required_information_locations'] = [location_structure(i) for i in values.get('required_information', [])]
                    result['submitted_email_issue'] = any('邮件' in a.get('quote', '') and ('邮件' in a.get('problem', '') or '邮件' in a.get('advice', '')) for a in values.get('annotations', []))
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
                result.update(host_result='completed', annotations=len(envelope.projection.annotations),
                    email_annotation_categories=[a.category for a in envelope.projection.annotations if '邮件' in a.quote],
                    retained_email_platform_limit=any('邮件' in a.quote and a.category == 'platform_limit' for a in envelope.projection.annotations),
                    out_of_target_dropped=sum((a.section, a.step_id, a.field_key) not in owned for a in output.annotations),
                    suggestions=sum(a.kind == 'suggestion' for a in envelope.projection.annotations),
                    platform_must_fix=sum(a.kind == 'must_fix' for a in envelope.projection.annotations),
                    retained_email_limit_issue=any('邮件' in a.quote and any(word in a.problem + a.advice for word in ('不支持', '无法', '不能', '未配置', '未接通', '超出', '没有', '未提供', '未声明', '不匹配', '未说明', '未具备', '仅支持')) for a in envelope.projection.annotations),
                    retained_email_issue=any('邮件' in a.quote and ('邮件' in a.problem or '邮件' in a.advice) for a in envelope.projection.annotations),
                    primary_quote_missing=sum(a.anchor.status == 'missing' for a in envelope.projection.annotations))
            except AnnotationOutputError as exc:
                result['host_result'] = exc.reason_code
            except Exception:
                result['host_result'] = 'analysis_envelope_error'
            record(result)
    llm._http.close()
    scratch.cleanup()
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception:
        # No response/exception repr: HTTP errors may contain originals or credentials.
        print('BLOCKED: replay precondition/provider failure; no raw exception retained.')
        raise SystemExit(2)
