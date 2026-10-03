"""Product-only projection of Python-owned runtime definitions; never a registry.

Availability means the host can build/dispatch/authorize the tool under the
listed prerequisites. It does not grant access to any record or KB document.
"""
from typing import Any, get_args

from app.core.config import get_settings
from app.core.database import fetch_one
from app.schemas.general_authoring import AuthoringField
from app.services.tool_runtime import patient_record_tool_catalog as patient_tools
from app.services.tool_runtime.search_skill_kb_tool import (
    SEARCH_SKILL_KB_SCHEMA, SEARCH_SKILL_KB_SPEC, build_search_skill_kb_runtime_tool,
)
from app.services.tool_runtime.tool_authority import normalize_tool_runtime_tools


def normalize_runtime_declarations(*, input_schema, output_schema, runtime_mode,
                                   execution_protocol, tools, evidence_required, material_plan=None, template=None):
    from app.services.patient_record_skill_input import validate_declaration
    validate_declaration(input_schema, output_schema)
    inputs = input_schema.get('fields', [])
    outputs = output_schema.get('fields', [])
    encounters = [f for f in inputs if isinstance(f, dict) and f.get('type') == 'encounter']
    if any(f.get('type') == 'encounter' for f in outputs if isinstance(f, dict)):
        raise ValueError('encounter is input only')
    if encounters:
        if len(encounters) != 1 or encounters[0].get('required') is not True:
            raise ValueError('one required encounter input is needed')
        if runtime_mode != 'deep_agent' or execution_protocol != 'tool_runtime_v1':
            raise ValueError('encounter requires deep_agent+tool_runtime_v1')
        if evidence_required is not True:
            raise ValueError('encounter requires evidence_required=true')
        from app.services.patient_record_result_contract import normalize_result_contract
        normalize_result_contract(input_schema, output_schema)
    elif (output_schema.get('result_contract') or {}).get('kind') == 'patient_record_report':
        raise ValueError('patient_record_report requires encounter input')
    from app.services.material_blocks.registry import BLOCKS
    from app.services.material_blocks.templates import normalize_material_config
    plan = normalize_material_config({'template':template, 'material_plan':material_plan}, input_schema,
        runtime_mode=runtime_mode, execution_protocol=execution_protocol).get('material_plan')
    normalized = normalize_tool_runtime_tools(tools, runtime_mode=runtime_mode,
        execution_protocol=execution_protocol, input_schema=input_schema)
    if plan:
        dependencies = {t for d in plan['blocks'] for t in BLOCKS[d['block']].dependencies}
        if any(d.get('params', {}).get('document_types') for d in plan['blocks']):
            dependencies.add('patient_record_overview')
        # Same authority normalizer, no alternate tool grant or executor.
        normalized = normalize_tool_runtime_tools(sorted(set((normalized or {}).get('enabled_tools', [])) | dependencies),
            runtime_mode=runtime_mode, execution_protocol=execution_protocol, input_schema=input_schema)
    return normalized


def build_runtime_capability_catalog(conn=None, *, user_id=None, role='member', access_profile='standard'):
    from app.services.patient_record_result_contract import authoring_format_statement
    from app.services.tool_runtime.registry import build_runtime_tool_set
    from app.services.tool_runtime.run_tool_context import RunToolContext
    from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext

    if conn is not None and user_id:
        actor = fetch_one(conn, 'SELECT role,access_profile,is_active FROM users WHERE user_id=%s', (user_id,))
        if actor:
            role = actor['role'] if actor['is_active'] is True else 'inactive'
            access_profile = actor.get('access_profile') or 'standard'
        else:
            role = 'inactive'
    settings = get_settings()
    enabled = settings.feature_general_engine
    reason = ('general_engine_disabled' if not enabled else
              'tool_runtime_disabled' if not settings.deep_agent_tool_runtime_enabled else
              'runtime_run_permission_required' if role not in ('admin', 'dev', 'member') or access_profile == 'chat_first' else None)
    # Symbolic prerequisites, never real patient identities. Exercise the same
    # schema/executor/authority assembly that the selected runtime consumes.
    run_ctx = RunToolContext('catalog', 'catalog', False, encounter_context={
        'general_run_id': 'catalog', 'user_id': 'catalog', 'encounter_id': 'required', 'version_id': 'required'})
    dispatch = SandboxDispatchContext(None, [], [], lambda **_: None, {},
        {'runtime_adapter': 'deep_agent', 'execution_protocol': 'tool_runtime_v1'}, host_conn=conn or object())
    definitions = patient_tools.tool_specs()
    builders = patient_tools.tool_catalog()
    kb = build_search_skill_kb_runtime_tool(conn, skill_id='catalog', user_id='catalog',
        is_admin=False, kb_scope=None, linearrag_trace=[], bound_doc_ids=['required-readable-reference'])
    definitions.append(SEARCH_SKILL_KB_SPEC)
    if kb:
        builders[SEARCH_SKILL_KB_SPEC.name] = kb
    items = []
    for spec in definitions:
        tool = patient_tools.CATALOG.get(spec.name)
        item_reason = reason
        if not item_reason:
            try:
                built = build_runtime_tool_set([spec], builders, run_ctx=run_ctx, dispatch_ctx=dispatch)
                if not callable(built.executors.get(spec.name)):
                    item_reason = 'runtime_handler_unavailable'
            except ValueError:
                item_reason = 'runtime_handler_or_authority_unavailable'
        items.append({
            'id': spec.name, 'label': tool.label if tool else '检索能力知识库',
            'description': tool.description if tool else SEARCH_SKILL_KB_SCHEMA['function']['description'],
            'required_context': list(spec.required_context) + ([] if tool else ['readable_bound_references']),
            'required_input_types': ['encounter'] if tool else [],
            'runtime_mode': 'deep_agent', 'execution_protocol': 'tool_runtime_v1',
            'effect': spec.access,
            'evidence_boundary': (tool.description if tool else
                '只引用实际返回的 content 与宿主来源回执；parent_context 不可引用，来源身份不证明临床正确。'),
            'available': item_reason is None, 'unavailable_reason': item_reason,
        })
    from app.services.material_blocks.registry import DEFINITIONS
    from app.services.material_blocks.templates import TEMPLATES
    privileged = role in ('admin', 'dev')
    return {
        'schema_version': 'runtime_capability_catalog_v1',
        'availability_scope': '可在满足上下文与实时资源权限时生成、执行；不授予任何资源权限',
        'input_types': [{'id': t, 'input_only': t == 'encounter',
            'description': ('一次就诊的固定有效病历版本，由宿主授权。' + authoring_format_statement()) if t == 'encounter' else t,
            'available': reason is None if t == 'encounter' else True,
            'unavailable_reason': reason if t == 'encounter' else None}
            for t in get_args(AuthoringField.model_fields['type'].annotation)],
        'tools': items,
        'material_blocks': [{**block.catalog(), 'available': reason is None and (privileged or block.catalog()['status'] == 'accepted')} for block in DEFINITIONS],
        'templates': [{**template.catalog(privileged=privileged),
                       'available': reason is None and template.catalog(privileged=privileged)['available']} for template in TEMPLATES
                      if privileged or template.catalog()['status'] == 'accepted'],
    }


def validate_catalog_selection(candidate: dict[str, Any], catalog: dict[str, Any]) -> list[str]:
    spec = candidate.get('skill_spec') or {}
    available = {t['id'] for t in catalog['tools'] if t['available']}
    errors = [f'runtime_tool_unavailable:{t}' for t in spec.get('tool_runtime_tools', []) if t not in available]
    if any(f.get('type') == 'encounter' for f in (spec.get('input_schema') or {}).get('fields', [])):
        if not any(t['id'] == 'encounter' and t['available'] for t in catalog['input_types']):
            errors.append('encounter_input_unavailable')
    reference = spec.get('template')
    if reference is not None:
        from app.services.material_blocks.templates import resolve_template
        try:
            resolved = resolve_template(reference).reference()
            if not any(all(t.get(k) == v for k,v in resolved.items()) and t.get('available') for t in catalog.get('templates', [])):
                errors.append('material_template_unavailable')
        except ValueError as exc:
            errors.append(str(exc))
    plan = spec.get('material_plan') or {}
    allowed_blocks = {b['id'] for b in catalog.get('material_blocks', []) if b.get('available')}
    errors.extend('material_block_unavailable:' + d['block'] for d in plan.get('blocks', []) if d['block'] not in allowed_blocks)
    return errors
