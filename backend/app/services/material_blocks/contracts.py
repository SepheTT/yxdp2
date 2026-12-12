"""Strict frozen-version declaration; parameters confer no resource authority."""
from copy import deepcopy
from jsonschema import Draft202012Validator, FormatChecker
from app.services.material_blocks.run_budget import LIMITS


def validate_plan(plan, input_schema, *, runtime_mode='deep_agent', execution_protocol='tool_runtime_v1'):
    from app.services.material_blocks.registry import BLOCKS, block_ceiling
    if plan is None:
        return None
    def fail(reason):
        raise ValueError('material_plan_invalid:' + reason)
    if not isinstance(plan, dict) or set(plan) - {'schema_version', 'blocks', 'limits', 'profiles', 'ledger_mode', 'medication_kb_lookup', 'fact_preparation', 'reading_scope'}:
        fail('shape')
    if 'reading_scope' in plan and plan['reading_scope'] != {'mode': 'full_bound_source'}:
        fail('reading_scope')
    if plan.get('schema_version') != 'material_plan_v1': fail('schema_version')
    if 'fact_preparation' in plan:
        from app.services.packet_fact_preparation import FactPreparation
        FactPreparation.model_validate(plan['fact_preparation'])
    fields = {f['key']: f for f in input_schema.get('fields', []) if isinstance(f, dict) and 'key' in f}
    if len([f for f in fields.values() if f.get('type') == 'encounter' and f.get('required') is True]) != 1:
        fail('one_required_encounter')
    if runtime_mode != 'deep_agent' or execution_protocol != 'tool_runtime_v1': fail('runtime_mismatch')
    declarations = plan.get('blocks')
    if (not isinstance(declarations, list) or len(declarations) > len(BLOCKS)
            or not declarations and plan.get('reading_scope') != {'mode': 'full_bound_source'}):
        fail('blocks')
    profiles = plan.get('profiles', {})
    if not isinstance(profiles, dict) or any(not isinstance(k, str) or not isinstance(v, list)
        or not v or len(v) > 30 or any(not isinstance(t, str) or not t or len(t) > 100 for t in v) for k,v in profiles.items()):
        fail('profiles_require_explicit_terms')
    seen = {}
    def refs(value, expected=None):
        if isinstance(value, dict) and set(value) == {'input_ref'}:
            if not isinstance(value['input_ref'], str): fail('input_ref_type')
            field = fields.get(value['input_ref'])
            if not field or field.get('type') not in ('string', 'text', 'textarea', 'enum') or expected not in ('string', None):
                fail('input_ref_type')
            return ''
        if isinstance(value, dict) and set(value) == {'material_ref'}:
            if not isinstance(value['material_ref'], str): fail('material_ref_type')
            path = value['material_ref'].split('.')
            if len(path) != 2 or path[0] not in seen or path[1] != 'drug_names' or seen[path[0]] != 'record.medications':
                fail('material_ref_path_or_order')
            if expected not in ('array', None): fail('material_ref_type')
            return []
        if isinstance(value, dict):
            return {k: refs(v, 'array' if k == 'drug_names_ref' else 'string' if k in ('focus', 'focus_ref') else None) for k,v in value.items()}
        if isinstance(value, list): return [refs(v) for v in value]
        return value
    for decl in declarations:
        if not isinstance(decl, dict) or set(decl) - {'key', 'block', 'version', 'params', 'max_chars'}: fail('block_shape')
        key = decl.get('key')
        if not isinstance(key, str) or not key.isidentifier() or key in seen: fail('key')
        if not isinstance(decl.get('block'),str) or type(decl.get('version')) is not int: fail('block_id_version_type')
        block = BLOCKS.get(decl.get('block'))
        if block is None or decl.get('version') != block.version or not callable(block.executor): fail('unknown_block_or_version')
        if any(required not in seen.values() for required in block.requires): fail('block_order:' + block.id)
        params = decl.get('params', {})
        if not isinstance(params, dict): fail('params')
        expanded = refs(params)
        errors = list(Draft202012Validator(block.parameters, format_checker=FormatChecker()).iter_errors(expanded))
        if errors: fail('params:' + errors[0].message)
        if 'profile' in params and (not isinstance(params['profile'],str) or params['profile'] not in profiles): fail('profile_not_declared')
        ceiling = block_ceiling(block, params)
        chars = decl.get('max_chars', ceiling)
        if type(chars) is not int or not 1000 <= chars <= ceiling: fail('block_budget')
        seen[key] = block.id
    limits = plan.get('limits', {})
    if not isinstance(limits, dict) or set(limits) - set(LIMITS): fail('limits')
    for k,v in limits.items():
        ceiling = {'max_prompt_tokens': 2000000, 'max_total_prompt_tokens': 12000000, 'max_run_seconds': 432600, 'stop_supplement_seconds': 432480}.get(k, LIMITS[k])
        if type(v) is not int or not 0 <= v <= ceiling: fail('over_budget:' + k)
    mode = 'medication_entries' if 'record.medications' in seen.values() else 'not_applicable'
    if 'medication_kb_lookup' in plan and (type(plan['medication_kb_lookup']) is not bool or mode != 'medication_entries'):
        fail('medication_kb_lookup')
    if plan.get('ledger_mode', mode) != mode: fail('ledger_mode_mismatch')
    return {**deepcopy(plan), 'ledger_mode': mode, 'limits': {**LIMITS, **limits}}


def resolve_params(params, inputs, materials):
    if isinstance(params, dict):
        if set(params) == {'input_ref'}: return inputs.get(params['input_ref'], '')
        if set(params) == {'material_ref'}:
            key, path = params['material_ref'].split('.')
            return materials[key].get(path, [])
        return {k: resolve_params(v, inputs, materials) for k,v in params.items()}
    if isinstance(params, list): return [resolve_params(v, inputs, materials) for v in params]
    return params
