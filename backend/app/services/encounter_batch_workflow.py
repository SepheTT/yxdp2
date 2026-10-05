"""Controlled encounter composition, compiled/published by the existing V2 seam.

This constructs a definition, not a second batch executor or an installed Skill.
Publishing still requires the existing host-written successful-run proof.
"""
from app.services.patient_record_skill_input import schema_fields


def fixed_batch_definition(child):
    encounters = [f for f in schema_fields(child) if f.get('type') == 'encounter']
    if len(encounters) != 1:
        raise ValueError('workflow_encounter_child_ineligible')
    if not child.get('skill_id') or not child.get('skill_version_id'):
        raise ValueError('workflow_skill_pin_required')

    def node(identity, kind, config):
        return {'id': identity, 'type': kind, 'node_version': 1,
                'config': config, 'error_policy': {'mode': 'stop', 'max_attempts': 1}}

    def ref(identity, key):
        return {'scope': 'node', 'node_id': identity, 'output_key': key, 'path': []}

    def edge(identity, source, target):
        return {'id': identity, 'source': source, 'source_port': 'default',
                'target': target, 'target_port': 'control'}

    mapping = {encounters[0]['key']: {'scope': 'iteration', 'output_key': 'item', 'path': []}}
    if any(f.get('key') == 'focus_scope' and f.get('type') in ('text', 'textarea') for f in schema_fields(child)):
        mapping['focus_scope'] = ref('start', 'focus')
    elif any(f.get('key') == 'focus' and f.get('type') in ('text', 'textarea') for f in schema_fields(child)):
        mapping['focus'] = ref('start', 'focus')
    return {
        'format': 'general_workflow_v2', 'schema_version': 1,
        'nodes': [
            node('start', 'start_input', {'fields': [
                {'key': 'encounters', 'label': '就诊清单', 'type': 'list<encounter>', 'required': True},
                {'key': 'focus', 'label': '关注范围', 'type': 'text', 'required': False},
            ]}),
            node('check_records', 'iteration', {'items_ref': ref('start', 'encounters'),
                'max_concurrency': 1, 'body': {'nodes': [node('check_record', 'skill', {
                    'skill_id': child['skill_id'], 'skill_version_id': child['skill_version_id'],
                    'input_mapping': mapping,
                })], 'edges': [], 'output_ref': ref('check_record', 'object')}}),
            node('output', 'output', {'fields': [
                {'key': 'reports', 'label': '逐份报告索引', 'value_ref': ref('check_records', 'items'),
                 'primary': True, 'nullable': False},
            ]}),
        ],
        'edges': [edge('start_checks', 'start', 'check_records'), edge('checks_output', 'check_records', 'output')],
    }


def compile_fixed_batch(conn, *, parent_skill, child_skill_id, child_version_id, user_id):
    from app.services.encounter_skill_run_launch import eligible_child
    from app.services.patient_record_run_context import load_user
    from app.services.general_workflow_v2_service import compile_workflow_v2_for_version
    child = eligible_child(conn, skill_id=child_skill_id, version_id=child_version_id, user_id=user_id)
    actor = load_user(conn, user_id)
    return compile_workflow_v2_for_version(conn, parent_skill=parent_skill,
        workflow_definition=fixed_batch_definition(child), user_id=actor.user_id,
        is_admin=actor.role == 'admin', freeze_dependencies=True)
