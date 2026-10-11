#!/usr/bin/env python3
"""Create/test/publish one Workflow V2 version through existing HTTP APIs only.

No application imports or database access. Run with Python 3.9+ (stdlib only).
All server bodies and streams stay private; stdout is a redacted JSON receipt.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid


class Stop(Exception):
    """A static, non-sensitive operator-facing refusal."""


def emit(status, **facts):
    print(json.dumps(dict(status=status, **facts), sort_keys=True), flush=True)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    separators=(',', ':')).encode()).hexdigest()


def identifier(value):
    try:
        return str(uuid.UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise Stop('invalid_uuid_id') from None


def differences(a, b, path=()):
    if type(a) is not type(b):
        return [path]
    if isinstance(a, dict):
        out = []
        for key in sorted(set(a) | set(b)):
            out += differences(a[key], b[key], path + (key,)) if key in a and key in b else [path + (key,)]
        return out
    if isinstance(a, list):
        if len(a) != len(b):
            return [path]
        return [p for i, (x, y) in enumerate(zip(a, b)) for p in differences(x, y, path + (i,))]
    return [] if a == b else [path]


# Definition fields exposed by list_skill_versions/_hydrate_version. Generated
# identity, publish receipts, validation state and UI eligibility are lifecycle
# facts, not version definitions. Unwritable definition fields are also compared:
# the server must inherit them unchanged, or this operation stops before testing.
CREATE_FIELDS = (
    'clinical_intent', 'logic_notes', 'contraindication_notes', 'input_schema',
    'output_schema', 'skill_config', 'section_schema', 'facts_contract',
    'report_template', 'authoring_meta', 'rule_templates', 'risk_mapping_rules',
    'runtime_mode', 'execution_protocol', 'agent_policy', 'package_id',
    'runtime_adapter', 'runtime_bundle', 'authoring_bundle', 'launch_contract',
    'entry_shell_policy', 'output_object_types', 'tool_runtime_tools',
)
COMPARE_FIELDS = CREATE_FIELDS + (
    'compiled_dsl', 'reasoning_schema', 'evidence_convergence_json',
    'bundle_root_path', 'tool_runtime_tools_json', 'default_agent_auto_select_enabled',
    'origin_listing_id', 'runtime_bundle_json', 'authoring_bundle_json',
    'launch_contract_json', 'output_object_types_json', 'pack_format',
    'agent_policy_json', 'authoring_source', 'source_type', 'method_source_doc_id',
    'source_doc_ids_json', 'facts_contract_id', 'catalog_id', 'catalog_version',
    'catalog_hash', 'report_template_id', 'skill_md_path', 'skill_md_file_id',
    'source_ref', 'compatibility_status', 'compatibility_report_json',
    'bundle_status', 'asset_source_mode',
)


class API:
    def __init__(self, base, timeout=30):
        parsed = urllib.parse.urlsplit(base)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise Stop('invalid_api_base')
        self.base = base.rstrip('/')
        self.timeout = timeout
        self.auth = None
        # No redirects: do not forward credentials or mutate another endpoint.
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None
        self.opener = urllib.request.build_opener(NoRedirect())

    def open(self, method, path, body=None, timeout=None):
        headers = {'Accept': 'application/json'}
        if self.auth:
            headers['Authorization'] = 'Bearer ' + self.auth
        data = None
        if body is not None:
            headers['Content-Type'] = 'application/json'
            data = json.dumps(body, ensure_ascii=False).encode()
        try:
            return self.opener.open(urllib.request.Request(self.base + path, data=data,
                                                         headers=headers, method=method), timeout=self.timeout if timeout is None else timeout)
        except urllib.error.HTTPError as exc:
            # Arbitrary server errors may embed input values. Never echo them.
            code = exc.code
            exc.close()
            raise Stop('http_%d_request_refused' % code) from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise Stop('http_transport_failed_check_ids_before_retry') from None

    def call(self, method, path, body=None):
        with self.open(method, path, body) as response:
            try:
                payload = json.load(response)
            except (ValueError, OSError):
                raise Stop('invalid_http_response') from None
        if not isinstance(payload, dict) or payload.get('success') is False:
            raise Stop('api_reported_failure')
        return payload.get('data', payload)

    def login(self):
        user, password = os.environ.get('STUDIO_USER'), os.environ.get('STUDIO_PASS')
        if not user or not password:
            raise Stop('studio_credentials_missing_in_environment')
        data = self.call('POST', '/auth/login', {'username': user, 'password': password})
        self.auth = data.get('token')
        if not isinstance(self.auth, str) or not self.auth:
            raise Stop('login_response_invalid')
        return identifier(data.get('user_id'))


def versions(api, skill_id):
    result = api.call('GET', '/skills/' + skill_id + '/versions')
    items = result.get('items') if isinstance(result, dict) else result
    if not isinstance(items, list):
        raise Stop('version_list_invalid')
    return items


def exact_version(api, skill_id, version_id):
    found = [v for v in versions(api, skill_id) if v.get('skill_version_id') == version_id]
    if len(found) != 1:
        raise Stop('source_or_draft_version_not_readable')
    return found[0]


def current_ids(api, skill_id):
    return sorted(v['skill_version_id'] for v in versions(api, skill_id) if v.get('is_published'))


def definition_view(version):
    return {key: version.get(key) for key in COMPARE_FIELDS}


def assert_definition(source, target, expected_path):
    changes = differences(definition_view(source), definition_view(target))
    if changes != [expected_path]:
        emit('definition_diff_refused', diff_count=len(changes),
             source_definition_hash=digest(definition_view(source)),
             target_definition_hash=digest(definition_view(target)))
        raise Stop('unexpected_definition_or_frozen_dependency_change')


def prepare_change(source, node_id, concurrency):
    graph = source.get('compiled_dsl')
    if source.get('pack_format') != 'native_json' or source.get('runtime_mode') != 'workflow' or source.get('execution_protocol') != 'code_block_v1' or not isinstance(graph, dict) or graph.get('format') != 'general_workflow_v2':
        raise Stop('source_must_be_workflow_v2_code_block_v1')
    if not isinstance(graph.get('frozen_dependencies'), dict):
        raise Stop('source_dependencies_not_frozen')
    if 'minimax' in json.dumps(graph, ensure_ascii=False).lower():
        raise Stop('forbidden_provider_in_source_definition_requires_operator_resolution')
    changed = copy.deepcopy(graph)
    matches = [(i, n) for i, n in enumerate(changed.get('nodes', [])) if n.get('id') == node_id]
    if len(matches) != 1 or matches[0][1].get('type') != 'iteration':
        raise Stop('unique_top_level_iteration_required')
    index, node = matches[0]
    old = node.get('config', {}).get('max_concurrency')
    if type(old) is not int or not 1 <= old <= 4 or old == concurrency:
        raise Stop('source_concurrency_invalid_or_already_target')
    node['config']['max_concurrency'] = concurrency
    path = ('compiled_dsl', 'nodes', index, 'config', 'max_concurrency')
    expected = dict(source, compiled_dsl=changed)
    assert_definition(source, expected, path)
    return changed, path, old


def prepare_input(api, args, source):
    # This operation intentionally admits the existing generic table composition
    # only. It does not invent an undocumented runtime limit or alter the graph.
    graph = source['compiled_dsl']
    start = [n for n in graph['nodes'] if n.get('type') == 'start_input']
    fields = start[0].get('config', {}).get('fields', []) if len(start) == 1 else []
    if {f.get('key'): f.get('type') for f in fields} != {'file': 'file', 'mapping': 'text'}:
        raise Stop('unsupported_inputs_use_single_row_generic_table_workflow')
    if args.run_id:
        historical = api.call('GET', '/general-tasks/' + args.run_id)
        if historical.get('skill_id') != args.skill_id:
            raise Stop('historical_run_skill_mismatch')
        saved = historical.get('inputs')
        if not isinstance(saved, dict):
            raise Stop('historical_saved_inputs_unavailable')
        inputs = saved.get('general_input') or (saved.get('options') or {}).get('_workflow_inputs')
        if not isinstance(inputs, dict) or set(inputs) != {'file', 'mapping'}:
            raise Stop('historical_workflow_inputs_unavailable_no_text_reconstruction')
        inputs = copy.deepcopy(inputs)
        file_id = identifier(inputs.get('file'))
        files = saved.get('input_files') or []
        if files != [file_id] or saved.get('supplementary_files'):
            raise Stop('historical_file_references_unsupported')
    else:
        file_id = args.file_id
        inspected = api.call('POST', '/skill-runs/table-review/inspect', {
            'skill_id': args.skill_id, 'skill_version_id': args.source_version_id,
            'file_id': file_id, 'sheet': args.sheet,
        })
        mapping = inspected.get('mapping')
        if not isinstance(mapping, dict) or mapping.get('mapping_version') != 'user-table-coordinates/v1':
            raise Stop('generic_table_mapping_unavailable')
        inputs = {'file': file_id, 'mapping': json.dumps(mapping, ensure_ascii=False)}
        files = [file_id]
    try:
        mapping = json.loads(inputs['mapping'])
    except (TypeError, ValueError):
        raise Stop('saved_mapping_invalid') from None
    if mapping.get('mapping_version') != 'user-table-coordinates/v1':
        raise Stop('generic_table_mapping_required')
    preview = api.call('POST', '/skill-runs/table-review/preview', {
        'skill_id': args.skill_id, 'skill_version_id': args.source_version_id,
        'file_id': file_id, 'mapping': mapping,
    })
    counts = preview.get('counts') or {}
    if not preview.get('ready') or counts.get('objects') != 1 or counts.get('rows') != 1:
        raise Stop('requires_exactly_one_object_and_one_data_row_no_limit_parameter')
    emit('input_verified', file_id=file_id, object_count=1, row_count=1,
         input_hash=digest(inputs), material_hash=preview['material_hash'])
    return {'inputs': inputs, 'input_files': files,
            'runtime_options': {'table_material_hash': preview['material_hash']}}


def readiness(api, prefix, before=False):
    result = api.call('GET', prefix + '/publish-readiness')
    codes = [b.get('code') for b in result.get('blocking', [])]
    if not result.get('definition_valid') or (before and codes != ['workflow_v2_proof_required']):
        raise Stop('compile_validation_or_publish_readiness_refused')
    if not before and not result.get('publishable'):
        raise Stop('publish_proof_or_current_model_route_refused')
    return result


def run_preview(api, args, version_id, body):
    response = api.open('POST', '/skill-editor/' + args.skill_id + '/versions/' + version_id + '/preview-stream', body, timeout=args.run_timeout)
    try:
        run_id = identifier(response.headers.get('X-Run-Id'))
    except Stop:
        response.close()
        raise Stop('preview_run_id_missing_check_studio_history') from None
    emit('studio_eval_started', run_id=run_id, version_id=version_id)
    # The stream drives inline execution. Keep draining without storing or
    # printing any model text, while polling the persisted Studio projection.
    def drain():
        try:
            while response.read(8192):
                pass
        except (OSError, ValueError):
            pass
        finally:
            response.close()
    thread = threading.Thread(target=drain, daemon=True)
    thread.start()
    deadline = time.monotonic() + args.run_timeout
    try:
        while time.monotonic() < deadline:
            detail = api.call('GET', '/skill-editor/previews/' + run_id)
            status = detail.get('status')
            if status in ('success', 'failed', 'cancelled', 'blocked', 'insufficient_info', 'partial_success'):
                emit('studio_eval_terminal', run_id=run_id, run_status=status,
                     duration_ms=detail.get('duration_ms'))
                if status != 'success' or not detail.get('ended_at') or detail.get('run_purpose') != 'studio_eval' or detail.get('skill_version_id') != version_id:
                    raise Stop('studio_eval_not_successful_terminal_exact_version')
                return run_id
            time.sleep(args.poll_interval)
        raise Stop('studio_eval_timeout_cancel_requested')
    except (Stop, KeyboardInterrupt):
        # Never retry launching or publish on uncertainty. Cancel only our run.
        try:
            api.call('POST', '/skill-editor/previews/' + run_id + '/cancel')
        except Stop:
            emit('cancel_unconfirmed', run_id=run_id)
        raise


def operate(args):
    api = API(args.api_base, args.http_timeout)
    stage = 'login'
    new_id = None
    try:
        user_id = api.login()
        stage = 'source_preflight'
        skill = api.call('GET', '/skills/' + args.skill_id)
        if (skill.get('owner_user_id') or skill.get('updated_by')) != user_id:
            raise Stop('login_must_be_exact_skill_owner_for_publish_proof')
        source = exact_version(api, args.skill_id, args.source_version_id)
        if not source.get('is_published'):
            raise Stop('source_version_not_current_published')
        original_current = current_ids(api, args.skill_id)
        graph, path, old = prepare_change(source, args.node_id, args.concurrency)
        source_hash = digest(definition_view(source))
        stage = 'input_preflight'
        body = prepare_input(api, args, source)
        emit('planned', skill_id=args.skill_id, source_version_id=args.source_version_id,
             node_id=args.node_id, diff_count=1, old_concurrency=old,
             new_concurrency=args.concurrency, source_definition_hash=source_hash,
             target_graph_hash=digest(graph), diff_field='compiled_dsl.nodes[%d].config.max_concurrency' % path[2],
             steps=['create_draft_and_validate', 'read_compile_readiness',
                    'studio_eval_full_graph', 'poll_terminal', 'read_publish_proof',
                    'publish', 'verify_published_definition'])
        if args.dry_run:
            emit('dry_run_complete', mutation_count=0)
            return
        stage = 'create_draft'
        payload = {k: copy.deepcopy(source[k]) for k in CREATE_FIELDS if k in source}
        payload['version_label'] = 'ops-concurrency-' + uuid.uuid4().hex[:16]
        payload['workflow_definition'] = graph
        new_id = identifier(api.call('POST', '/skills/' + args.skill_id + '/versions', payload)['version_id'])
        emit('draft_created', version_id=new_id)
        prefix = '/workflow-v2/skills/' + args.skill_id + '/versions/' + new_id
        stage = 'compile_validate_and_diff'
        draft = exact_version(api, args.skill_id, new_id)
        assert_definition(source, draft, path)
        readiness(api, prefix, before=True)
        stage = 'studio_eval_full_graph'
        run_id = run_preview(api, args, new_id, body)
        stage = 'publish_proof_and_drift_check'
        assert_definition(source, exact_version(api, args.skill_id, new_id), path)
        if digest(definition_view(exact_version(api, args.skill_id, args.source_version_id))) != source_hash or current_ids(api, args.skill_id) != original_current:
            raise Stop('source_or_current_publish_state_drift')
        readiness(api, prefix)
        if current_ids(api, args.skill_id) != original_current:
            raise Stop('current_publish_state_drift_after_proof')
        # The official publish transaction re-resolves all hashes/model routes
        # and queries the host proof again; no proof flags or run IDs are sent.
        stage = 'publish'
        api.call('POST', '/skills/' + args.skill_id + '/publish', {
            'version_id': new_id, 'release_note': 'Iteration concurrency %d -> %d; one-row full Studio evaluation.' % (old, args.concurrency),
        })
        stage = 'published_readback'
        published = exact_version(api, args.skill_id, new_id)
        assert_definition(source, published, path)
        if not published.get('is_published') or current_ids(api, args.skill_id) != [new_id]:
            raise Stop('published_state_readback_mismatch')
        if digest(definition_view(exact_version(api, args.skill_id, args.source_version_id))) != source_hash:
            raise Stop('source_definition_changed')
        hashes = api.call('GET', prefix + '/draft')
        emit('published_verified', skill_id=args.skill_id, source_version_id=args.source_version_id,
             version_id=new_id, run_id=run_id, diff_count=1, max_concurrency=args.concurrency,
             **{k: hashes[k] for k in ('execution_definition_hash', 'dependency_manifest_hash', 'input_schema_hash')})
    except Stop as exc:
        emit('stopped', stage=stage, reason=str(exc), skill_id=args.skill_id,
             source_version_id=args.source_version_id, version_id=new_id)
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--api-base', default='http://127.0.0.1:8000/api/v1')
    parser.add_argument('--skill-id', required=True, type=identifier)
    parser.add_argument('--source-version-id', required=True, type=identifier)
    parser.add_argument('--node-id', required=True)
    parser.add_argument('--concurrency', required=True, type=int, choices=range(1, 5))
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--run-id', type=identifier, help='Production run with saved workflow inputs; requires one row')
    inputs.add_argument('--file-id', type=identifier, help='Existing single-row generic table file')
    parser.add_argument('--sheet', help='Sheet for the existing file (default: first sheet)')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--dry-run', action='store_true')
    mode.add_argument('--execute', action='store_true')
    parser.add_argument('--run-timeout', type=int, default=1200)
    parser.add_argument('--poll-interval', type=float, default=2)
    parser.add_argument('--http-timeout', type=float, default=30)
    args = parser.parse_args(argv)
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,79}', args.node_id) or not (1 <= args.run_timeout <= 3600 and 0.2 <= args.poll_interval <= 30 and 1 <= args.http_timeout <= 120):
        emit('stopped', reason='invalid_node_id_or_timeout')
        return 2
    try:
        operate(args)
    except Stop:
        return 1
    except KeyboardInterrupt:
        emit('stopped', reason='operator_interrupted_check_studio_history')
        return 130
    except Exception:
        # Never emit a traceback containing server bodies or sensitive inputs.
        emit('stopped', reason='unexpected_response_check_ids_and_server_audit')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
