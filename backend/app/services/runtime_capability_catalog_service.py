"""Product-only projection of Python-owned runtime definitions; never a registry.

Availability means the host can build/dispatch/authorize the tool under the
listed prerequisites. It does not grant access to any record or KB document.
"""
from typing import Any

from app.core.config import get_settings
from app.core.database import fetch_one
from app.services.tool_runtime import patient_record_tool_catalog as patient_tools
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


def _load_catalog_metadata():
    from pathlib import Path
    from app.schemas.runtime_capability_catalog import CatalogPolicy, AcceptanceIndex
    root = Path(__file__).parent
    return (CatalogPolicy.model_validate_json((root / 'runtime_capability_catalog_policy.json').read_text()),
            AcceptanceIndex.model_validate_json((root / 'runtime_capability_acceptance.json').read_text()))


def _catalog_hash(value):
    import hashlib
    import json
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _acceptance_for(ref, binding, implementation_hash, index):
    from app.schemas.runtime_capability_catalog import AcceptanceRef
    records = []
    for record in index.records:
        if record.entry_ref != ref or record.binding_ref != binding['id']:
            continue
        if record.status == 'passed' and record.implementation_hash != implementation_hash:
            record = record.model_copy(update={'status': 'stale'})
        records.append(record)
    if not records:
        records.append(AcceptanceRef(record_id='pending:' + binding['id'], kind='real_data',
            entry_ref=ref, binding_ref=binding['id'], status='pending',
            limitations=['没有此精确版本、变体及绑定的验收记录。']))
    return records


def build_runtime_capability_catalog(conn=None, *, user_id=None, role='member', access_profile='standard', include_source_coverage=False):
    from pathlib import Path
    from app.schemas.runtime_capability_catalog import CatalogEntry, EntryRef, RuntimeCapabilityCatalog, SourceKey
    from app.services import runtime_capability_catalog_sources as sources

    if conn is not None and user_id:
        actor = fetch_one(conn, 'SELECT role,access_profile,is_active FROM users WHERE user_id=%s', (user_id,))
        if actor:
            role = actor['role'] if actor['is_active'] is True else 'inactive'
            access_profile = actor.get('access_profile') or 'standard'
        else:
            role = 'inactive'
    policy, acceptance = _load_catalog_metadata()
    sources.assert_source_coverage(sources.registered_source_keys(), policy)
    definitions, workflow_contract = sources.read_definitions(settings=get_settings(), role=role,
        access_profile=access_profile, conn=conn)
    decisions = {d.source_key.key(): d for d in policy.decisions}
    privileged = role in ('admin', 'dev')
    # Fingerprint code and key dependencies, not only labels/IDs. No settings,
    # physical resource locations or actor identities are hashed into metadata.
    dependency_paths = [
        'runtime_capability_catalog_sources.py', 'tool_runtime/patient_record_tool_catalog.py',
        'tool_runtime/search_skill_kb_tool.py', 'tool_runtime/registry.py', 'tool_runtime/tool_authority.py',
        'patient_record_output_budget.py', 'patient_record_slim_tools.py', 'patient_record_medication_tool.py',
        'patient_record_result_contract.py', 'patient_record_qa_contract.py', 'patient_record_run_context.py',
        'material_blocks/registry.py', 'material_blocks/templates.py', 'material_blocks/assembly.py',
        'material_blocks/compute.py', 'material_blocks/run_budget.py', 'material_blocks/contracts.py',
        'general_workflow_v2_registry.py', 'general_workflow_v2_executors.py', 'general_workflow_v2_service.py',
        'general_workflow_v2_runtime.py', 'agent_controlled_excerpt_contract_service.py',
    ]
    import hashlib
    dependencies = {name: hashlib.sha256((Path(__file__).parent / name).read_bytes()).hexdigest() for name in dependency_paths}
    full_entries, static_definitions = [], []
    for definition in definitions:
        key = definition.pop('source_key')
        decision = decisions.get(key.key())
        if decision is None:
            raise ValueError('uncovered catalog source key: ' + key.key())
        if decision.verdict in ('excluded', 'pending'):
            continue
        if decision.canonical_ref != definition['id']:
            raise ValueError('catalog identity mismatch: ' + key.key())
        bindings = definition.pop('bindings', None) or [definition.pop('binding')]
        if key.source_id == 'source_contract_profiles':
            included = []
            for binding in bindings:
                profile_key = SourceKey(source_id=key.source_id, item_id=binding['profile'])
                profile_decision = decisions[profile_key.key()]
                if profile_decision.verdict in ('excluded', 'pending'):
                    continue
                if profile_decision.canonical_ref != definition['id']:
                    raise ValueError('catalog profile identity mismatch: ' + profile_key.key())
                included.append(binding)
            bindings = included
        if not bindings:
            continue
        static_bindings = [{k: v for k, v in b.items() if k != 'availability'} for b in bindings]
        static_definitions.append(dict(definition=definition, bindings=static_bindings))
        ref = EntryRef(id=definition['id'], version=definition.get('version', 'catalog_metadata_v1'), variant=definition.get('variant'))
        proof_passed = []
        records = []
        for binding, static_binding in zip(bindings, static_bindings):
            fingerprint = _catalog_hash(dict(entry=ref.model_dump(), binding=static_binding, dependencies=dependencies))
            binding['implementation_hash'] = fingerprint
            refs = _acceptance_for(ref, binding, fingerprint, acceptance)
            consistency = [r for r in refs if r.kind == 'consistency']
            proofs = [r for r in refs if r.kind != 'consistency']
            binding['acceptance_refs'], binding['consistency_refs'] = proofs, consistency
            passed = any(r.status == 'passed' and r.kind == 'real_data' and r.code_revision and
                         r.implementation_hash == fingerprint and r.dependencies == dependencies and
                         r.dataset_ref and r.protocol_ref and r.result_ref and r.result_hash and
                         r.approved_by and r.approved_at for r in proofs)
            proof_passed.append(passed)
            records.extend(proofs)
        accepted = all(proof_passed)
        reasons = sorted({reason for b in bindings for reason in b['availability']['reasons']})
        prerequisites = sorted({p for b in bindings for p in b['availability']['prerequisites']})
        if not accepted and not privileged:
            reasons.append('trial_admin_dev_required')
        available = any(b['availability']['available'] for b in bindings) and (accepted or privileged)
        for binding in bindings:
            if not accepted and not privileged:
                binding['availability']['available'] = False
                binding['availability']['reasons'].append('trial_admin_dev_required')
        first = bindings[0]
        entry = CatalogEntry(**definition, inputs=first.get('inputs', {}), parameters=first.get('parameters', {}),
            outputs=first.get('outputs', {}), bindings=bindings,
            status='unavailable' if not any(b['availability']['available'] for b in bindings) and privileged else 'accepted' if accepted else 'trial',
            audience=['member', 'admin', 'dev'] if accepted else ['admin', 'dev'],
            visibility='public' if accepted else 'admin_dev',
            selectable=available and any(b['availability']['available'] and b.get('selectable_as') for b in bindings),
            availability=dict(available=available, reasons=reasons, prerequisites=prerequisites),
            acceptance_refs=records)
        full_entries.append(entry)
    # A trial stays admin/dev-only even when a feature is currently disabled.
    entries = [e for e in full_entries if privileged or e.visibility == 'public']
    views = {view: [] for view in ('input_types', 'tools', 'material_blocks', 'templates', 'nodes')}
    for entry in entries:
        if entry.legacy_view:
            available = entry.availability.available
            views[entry.legacy_view].append({**entry.legacy_payload, 'available': available,
                'unavailable_reason': entry.availability.reasons[0] if entry.availability.reasons else None,
                **({'status': entry.status} if 'status' in entry.legacy_payload else {})})
    revision = _catalog_hash(dict(policy=policy.model_dump(), acceptance=acceptance.model_dump(),
        definitions=static_definitions, dependencies=dependencies, workflow_contract=workflow_contract))
    response = RuntimeCapabilityCatalog(schema_version='runtime_capability_catalog_v2', catalog_revision=revision,
        availability_scope='在列明前提与实时资源权限满足时可用；目录不授予资源访问或运行权限',
        categories=['input', 'material', 'knowledge', 'computation', 'judgement', 'output', 'guarantee'],
        entries=[e.model_dump() for e in entries], **views, workflow_contract=workflow_contract,
        resources={'status': 'not_projected', 'reason': 'no_live_resource_inventory_in_slices_AB'},
        source_coverage=[d.model_dump() for d in policy.decisions] if privileged and include_source_coverage else None)
    return response.model_dump(exclude_none=True)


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
