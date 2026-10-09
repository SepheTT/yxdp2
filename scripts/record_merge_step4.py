#!/usr/bin/env python3
"""Read-only step-4 preparation. No app imports, models, HTTP or DB writes.

Generate a draft request for the existing versions API, never a publish request.
Frozen-run checks compare identities, not mutable progress/report contents.
"""
import argparse
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
from pathlib import Path

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row


def parsed(value):
    return json.loads(value) if isinstance(value, str) else value


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    separators=(',', ':'), default=str).encode()).hexdigest()


@contextmanager
def readonly(dsn):
    parts = conninfo_to_dict(dsn)
    if parts.get('host') not in ('127.0.0.1', 'localhost', '::1'):
        raise ValueError('loopback_database_required')
    with psycopg.connect(dsn, options='-c default_transaction_read_only=on', row_factory=dict_row,
                         connect_timeout=5, autocommit=True) as conn:
        conn.execute('SET default_transaction_read_only=on')
        if conn.execute('SHOW default_transaction_read_only').fetchone()['default_transaction_read_only'] != 'on':
            raise ValueError('readonly_required')
        # One consistent snapshot; libpq read-only is active from connection startup.
        conn.execute('BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        yield conn
        conn.rollback()


def skill_nodes(definition):
    """V2 top-level and iteration-body nodes, using their globally unique IDs."""
    for node in definition.get('nodes', []):
        if node.get('type') == 'skill':
            yield node
        if node.get('type') == 'iteration':
            yield from skill_nodes(node.get('config', {}).get('body', {}))


def prepare_draft(wrapper, child, *, from_child, node_id, label):
    """Preserve executable declarations; discard host-owned publish/freeze proof."""
    if wrapper.get('runtime_mode') != 'workflow' or int(wrapper.get('is_published') or 0) != 1:
        raise ValueError('published_wrapper_required')
    definition = deepcopy(parsed(wrapper.get('compiled_dsl_json')))
    if not isinstance(definition, dict) or definition.get('format') != 'general_workflow_v2':
        raise ValueError('workflow_v2_required')
    nodes = list(skill_nodes(definition))
    matches = [n for n in nodes if n.get('id') == node_id]
    if len(matches) != 1:
        raise ValueError('exact_unique_node_required')
    target = matches[0]['config']
    if target.get('skill_version_id') != from_child or target.get('skill_id') != child.get('skill_id'):
        raise ValueError('old_child_pin_changed')
    frozen = (definition.get('frozen_dependencies') or {}).get('skills', {}).get(node_id)
    if (not isinstance(frozen, dict) or frozen.get('skill_id') != target['skill_id']
            or frozen.get('skill_version_id') != from_child or not frozen.get('content_hash')
            or frozen.get('published_at_freeze') is not True):
        raise ValueError('old_child_manifest_changed')
    if int(child.get('is_published') or 0) != 1 or child.get('runtime_status') != 'ready':
        raise ValueError('published_ready_child_required')
    if (child.get('runtime_mode') != 'deep_agent' or child.get('execution_protocol') != 'tool_runtime_v1'
            or parsed(child.get('skill_config_json') or '{}').get('record_reading_contract')
            not in ('bound_document_items_v1', 'bound_document_items_per_object_v1')
            or parsed(child.get('output_schema_json') or '{}').get('result_contract', {}).get('schema_version') != 'check_items/v1'):
        raise ValueError('new_record_items_child_required')
    version_id = child.get('skill_version_id')
    if not version_id or version_id == from_child or not label.strip():
        raise ValueError('new_version_and_label_required')
    schema = parsed(child.get('input_schema_json') or '{}')
    fields = schema.get('fields', [])
    encounters = [f for f in fields if f.get('type') == 'encounter']
    mapping = target.get('input_mapping') or {}
    if len(encounters) != 1 or encounters[0].get('key') not in mapping:
        raise ValueError('encounter_mapping_changed')
    required = {f['key'] for f in fields if f.get('required') is True}
    if not required.issubset(mapping):
        raise ValueError('required_input_mapping_missing')
    target['skill_version_id'] = version_id
    # The API/runtime/publish gate recomputes the full dependency manifest.
    definition.pop('frozen_dependencies', None)
    payload = {}
    scalars = ('clinical_intent', 'logic_notes', 'contraindication_notes', 'runtime_mode',
               'execution_protocol', 'package_id', 'runtime_adapter', 'entry_shell_policy')
    objects = ('input_schema', 'output_schema', 'skill_config', 'section_schema', 'facts_contract',
               'report_template', 'rule_templates', 'risk_mapping_rules', 'agent_policy',
               'runtime_bundle', 'authoring_bundle', 'launch_contract', 'output_object_types', 'tool_runtime_tools')
    for key in scalars:
        if wrapper.get(key) is not None:
            payload[key] = deepcopy(wrapper[key])
    for key in objects:
        value = wrapper.get(key + '_json')
        if value is not None:
            payload[key] = deepcopy(parsed(value))
    # Never carry trial approval through a copied authoring bundle.
    if isinstance(payload.get('authoring_bundle'), dict):
        payload['authoring_bundle'].pop('authoring_meta', None)
    payload['authoring_meta'] = {}
    payload['version_label'] = label
    payload['workflow_definition'] = definition
    return {'source_wrapper_version_id': wrapper['skill_version_id'],
            'source_definition_hash': digest(parsed(wrapper['compiled_dsl_json'])),
            'old_child': deepcopy(frozen), 'new_child_version_id': version_id,
            'endpoint': f"/api/v1/skills/{wrapper['skill_id']}/versions", 'payload': payload}


def frozen_runs(conn, wrapper_skill):
    rows = conn.execute('''SELECT run_id,skill_id,skill_version_id,parent_run_id,
        skill_version_snapshot_json,inputs_json FROM general_runs
        WHERE skill_id=%s OR parent_run_id IN (SELECT run_id FROM general_runs WHERE skill_id=%s)
        ORDER BY run_id''', (wrapper_skill, wrapper_skill)).fetchall()
    result = {}
    for row in rows:
        # Patient input and executable content are hashed, never exported.
        result[row['run_id']] = {k: row[k] for k in ('skill_id', 'skill_version_id', 'parent_run_id')}
        result[row['run_id']]['freeze_hash'] = digest({k: parsed(row[k]) for k in
                                                     ('skill_version_snapshot_json', 'inputs_json')})
    return result


def verify_frozen(before, after):
    changed = sorted(run for run, identity in before.items() if after.get(run) != identity)
    if changed:
        raise ValueError('frozen_run_changed:' + ','.join(changed))
    return {'checked_runs': len(before), 'new_runs': len(set(after) - set(before)), 'changed_runs': 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dsn', required=True)
    sub = parser.add_subparsers(dest='command', required=True)
    draft = sub.add_parser('draft')
    for key in ('wrapper-skill', 'expected-wrapper', 'from-child', 'to-child', 'label'):
        draft.add_argument('--' + key, required=True)
    draft.add_argument('--node-id', default='check_record')
    frozen = sub.add_parser('frozen')
    frozen.add_argument('--wrapper-skill', required=True)
    frozen.add_argument('--before', type=Path)
    args = parser.parse_args()
    with readonly(args.dsn) as conn:
        if args.command == 'draft':
            wrapper = conn.execute('SELECT * FROM skill_versions WHERE skill_id=%s AND is_published=1',
                                   (args.wrapper_skill,)).fetchall()
            if len(wrapper) != 1 or wrapper[0]['skill_version_id'] != args.expected_wrapper:
                raise ValueError('published_wrapper_changed')
            child = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',
                                 (args.to_child,)).fetchone()
            if not child:
                raise ValueError('child_not_found')
            result = prepare_draft(wrapper[0], child, from_child=args.from_child, node_id=args.node_id, label=args.label)
        else:
            current = frozen_runs(conn, args.wrapper_skill)
            result = verify_frozen(json.loads(args.before.read_text()), current) if args.before else current
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == '__main__':
    main()
