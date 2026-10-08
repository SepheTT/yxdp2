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
    contract = output_schema.get('result_contract') or {}
    if contract.get('export_formats') and (runtime_mode != 'deep_agent'
            or execution_protocol != 'tool_runtime_v1' or evidence_required is not True):
        raise ValueError('structured_table_export_requires_evidence_tool_runtime')
    if contract.get('kind') == 'table_review_report':
        from app.services.check_items_contract import validate_declaration as validate_items
        validate_items(contract)
        if runtime_mode != 'deep_agent' or execution_protocol != 'tool_runtime_v1' or evidence_required is not True:
            raise ValueError('table_items_requires_evidence_tool_runtime')
        if any(f.get('type')=='encounter' for f in input_schema.get('fields', [])):
            raise ValueError('check_items_domain_binding_mismatch')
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


def build_runtime_capability_catalog(conn=None, *, user_id=None, role='member', access_profile='standard', include_source_coverage=False, include_resources=True):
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
    resource_definitions = sources.read_resource_definitions(conn, user_id=user_id, role=role) if conn is not None and user_id and include_resources else []
    definitions.extend(resource_definitions)
    decisions = {d.source_key.key(): d for d in policy.decisions}
    privileged = role in ('admin', 'dev')
    # Fingerprint code and key dependencies, not only labels/IDs. No settings,
    # physical resource locations or actor identities are hashed into metadata.
    dependency_paths = [
        'runtime_capability_catalog_sources.py', 'tool_runtime/patient_record_tool_catalog.py',
        'tool_runtime/search_skill_kb_tool.py', 'tool_runtime/registry.py', 'tool_runtime/tool_authority.py',
        'tool_runtime/read_skill_kb_section_tool.py', 'structured_table_result_service.py',
        'patient_record_output_budget.py', 'patient_record_slim_tools.py', 'patient_record_medication_tool.py',
        'patient_record_result_contract.py', 'patient_record_qa_contract.py', 'patient_record_run_context.py',
        'material_blocks/registry.py', 'material_blocks/templates.py', 'material_blocks/assembly.py',
        'material_blocks/compute.py', 'material_blocks/run_budget.py', 'material_blocks/contracts.py',
        'general_workflow_v2_registry.py', 'general_workflow_v2_executors.py', 'general_workflow_v2_service.py',
        'general_workflow_v2_runtime.py', 'agent_controlled_excerpt_contract_service.py',
        'document_section_organize.py', 'user_table_review.py', 'table_prescription_material.py', 'table_review_result_contract.py', 'table_supply_days.py',
    ]
    import hashlib
    dependencies = {name: hashlib.sha256((Path(__file__).parent / name).read_bytes()).hexdigest() for name in dependency_paths}
    full_entries, static_definitions = [], []
    for definition in definitions:
        key = definition.pop('source_key')
        decision = decisions.get(key.key())
        dynamic = key.source_id == 'workflow_resources' and key.environment == 'actor_live'
        if decision is None and not dynamic:
            raise ValueError('uncovered catalog source key: ' + key.key())
        if decision and decision.verdict in ('excluded', 'pending'):
            continue
        if decision and decision.canonical_ref != definition['id']:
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
        restricted_trial = not accepted and (definition['kind'] in ('template', 'block') or
                                             definition['id'] == 'input.list<encounter>')
        if restricted_trial and not privileged:
            reasons.append('trial_admin_dev_required')
        available = any(b['availability']['available'] for b in bindings) and (not restricted_trial or privileged)
        for binding in bindings:
            if restricted_trial and not privileged:
                binding['availability']['available'] = False
                binding['availability']['reasons'].append('trial_admin_dev_required')
        first = bindings[0]
        entry = CatalogEntry(**definition, inputs=first.get('inputs', {}), parameters=first.get('parameters', {}),
            outputs=first.get('outputs', {}), bindings=bindings,
            status='unavailable' if not any(b['availability']['available'] for b in bindings) else 'accepted' if accepted else 'trial',
            audience=['admin', 'dev'] if restricted_trial else ['member', 'admin', 'dev'],
            visibility='admin_dev' if restricted_trial else 'public',
            selectable=available and any(b['availability']['available'] and b.get('selectable_as') for b in bindings),
            availability=dict(available=available, reasons=reasons, prerequisites=prerequisites),
            acceptance_refs=records)
        full_entries.append(entry)
    # Trial templates and blocks stay admin/dev-only even when disabled.
    entries = [e for e in full_entries if privileged or e.visibility == 'public']
    views = {view: [] for view in ('input_types', 'tools', 'material_blocks', 'templates', 'nodes', 'documents', 'collections', 'capabilities', 'operations')}
    for entry in entries:
        if entry.legacy_view:
            available = entry.availability.available
            selectable = entry.selectable
            reasons = entry.availability.reasons
            if entry.legacy_view == 'input_types':
                # A workflow binding cannot make the Skill form input usable.
                form_bindings = [b for b in entry.bindings if 'input_schema.fields' in b.selectable_as]
                available = any(b.availability.available for b in form_bindings)
                selectable = available
                reasons = sorted({r for b in form_bindings for r in b.availability.reasons})
            views[entry.legacy_view].append({**entry.legacy_payload, 'available': available,
                'catalog_entry_ref': entry.model_dump(include={'id', 'version', 'variant'}),
                'selectable': selectable, 'catalog_status': entry.status,
                'unavailable_reason': reasons[0] if reasons else None,
                **({'status': entry.status} if 'status' in entry.legacy_payload else {})})
    resource_views = {v: views.pop(v) for v in ('documents', 'collections', 'capabilities')}
    connections = {}
    for operation in views.pop('operations'):
        connection_id = operation.pop('connection_id')
        label = operation.pop('connection_display_name')
        connection = connections.setdefault(connection_id, dict(connection_id=connection_id, display_name=label, operations=[]))
        connection['operations'].append(operation)
    revision = _catalog_hash(dict(policy=policy.model_dump(), acceptance=acceptance.model_dump(),
        definitions=static_definitions, dependencies=dependencies, workflow_contract=workflow_contract))
    response = RuntimeCapabilityCatalog(schema_version='runtime_capability_catalog_v2', catalog_revision=revision,
        availability_scope='在列明前提与实时资源权限满足时可用；目录不授予资源访问或运行权限',
        selection_policy={'template_required_for': [] if privileged else ['encounter']},
        categories=['input', 'material', 'knowledge', 'computation', 'judgement', 'output', 'guarantee'],
        entries=[e.model_dump(exclude_none=True) for e in entries], **views, workflow_contract=workflow_contract,
        resources=dict(schema_version=1, catalog_revision=revision, status='projected' if resource_definitions or conn is not None and user_id and include_resources else 'not_projected', **resource_views),
        operations=dict(schema_version=1, catalog_revision=revision, connections=list(connections.values())),
        source_coverage=[d.model_dump() for d in policy.decisions] if privileged and include_source_coverage else None)
    return response.model_dump(exclude_none=True)


def validate_catalog_selection(candidate: dict[str, Any], catalog: dict[str, Any]) -> list[str]:
    """Only discovery eligibility. Shape, authority and live resolvers still run."""
    spec = candidate.get('skill_spec') or candidate
    if not isinstance(spec, dict):
        return ['catalog_declaration_invalid:skill_spec']
    entries = catalog.get('entries', [])
    errors = []

    def available(identity, slot, *, version=None, variant=None, **binding_fields):
        return any(e['id'] == identity and e.get('selectable') and
            (version is None or e['version'] == version) and
            (variant is None or e.get('variant') == variant) and
            any(b['availability']['available'] and slot in b['selectable_as'] and
                all(b.get(k) == v for k, v in binding_fields.items()) for b in e['bindings']) for e in entries)

    adapter = spec.get('runtime_adapter')
    # Clinical package declarations keep their existing acceptance semantics.
    # N-10 hides retired discovery entries; rejection of reimported clinical
    # packages is not an approved compatibility change. Original owners still validate.
    if adapter and adapter not in ('clinical_case', 'clinical_table_batch'):
        policy, _ = _load_catalog_metadata()
        if any(d.source_key.source_id == 'runtime_declarations' and d.source_key.item_id == 'adapter:' + str(adapter) and d.verdict == 'excluded' for d in policy.decisions):
            errors.append('runtime_adapter_unavailable:' + str(adapter))
    tools = spec.get('tool_runtime_tools') or []
    if isinstance(tools, dict):
        tools = tools.get('enabled_tools', tools.get('tools', []))
    if isinstance(tools, list):
        for tool in tools:
            if isinstance(tool, str) and not available('tool.' + tool.strip(), 'tool_runtime_tools',
                    runtime_mode=spec.get('runtime_mode', 'default'), protocol=spec.get('execution_protocol', 'code_block_v1')):
                errors.append('runtime_tool_unavailable:' + tool)
    encounter = any(f.get('type') == 'encounter' for f in (spec.get('input_schema') or {}).get('fields', []) if isinstance(f, dict))
    if encounter and not available('input.encounter', 'input_schema.fields'):
        errors.append('encounter_input_unavailable')
    config = spec.get('skill_config') or spec
    reference = config.get('template')
    if reference is not None:
        from app.services.material_blocks.templates import resolve_template
        try:
            resolved = resolve_template(reference).reference()
            if not available('template.' + resolved['id'], 'template', version=resolved['version'], variant=resolved['variant']):
                errors.append('material_template_unavailable')
        except ValueError as exc:
            errors.append(str(exc))
    # This kind has a template. Other kinds keep their current creation path.
    elif encounter and 'encounter' in catalog.get('selection_policy', {}).get('template_required_for', []):
        errors.append('material_template_required:check_one_record')
    plan = config.get('material_plan') or {}
    if not isinstance(plan, dict):
        return errors + ['catalog_declaration_invalid:material_plan']
    for declaration in plan.get('blocks', []):
        if isinstance(declaration, dict) and not available('material.' + str(declaration.get('block', '')), 'material_plan.blocks', version=declaration.get('version')):
            errors.append('material_block_unavailable:' + str(declaration.get('block', '')))

    workflow = (candidate.get('workflow_spec') or {}).get('workflow_definition') or spec.get('workflow_definition')
    if isinstance(workflow, dict):
        if workflow.get('format') != 'general_workflow_v2':
            errors.append('workflow_format_unavailable:' + str(workflow.get('format')))
        def nodes(graph):
            for node in graph.get('nodes', []):
                if isinstance(node, dict):
                    yield node
                    body = (node.get('config') or {}).get('body')
                    if isinstance(body, dict):
                        yield from nodes(body)
        for node in nodes(workflow):
            kind = str(node.get('type') or '')
            if not available('workflow.' + kind, 'workflow_v2.nodes', version=node.get('node_version', 1)):
                errors.append('workflow_node_unavailable:' + kind)
            config_node = node.get('config') or {}
            if kind == 'start_input':
                for field in config_node.get('fields') or []:
                    value = field.get('type') if isinstance(field, dict) else None
                    if value in ('encounter', 'list<encounter>') and not available(
                            'input.' + value, 'workflow_v2.start_input.fields',
                            runtime_mode='general_workflow_v2', protocol='general_workflow_v2'):
                        errors.append('workflow_input_unavailable:' + value)
            elif kind == 'external_action':
                pair = (config_node.get('connection_id'), config_node.get('operation_id'))
                if not available(operation_identity(*pair), 'external_operations'):
                    errors.append('external_operation_unavailable:' + str(pair[1]))
            elif kind == 'skill':
                if not available('resource.skill.' + str(config_node.get('skill_id') or ''), 'workflow_v2.skill'):
                    errors.append('workflow_skill_unavailable:' + str(config_node.get('skill_id')))
            elif kind == 'knowledge_retrieval':
                for ref in config_node.get('scope_refs') or []:
                    if isinstance(ref, dict) and not available('resource.' + str(ref.get('kind')) + '.' + str(ref.get('id')), 'workflow_v2.knowledge'):
                        errors.append('workflow_resource_unavailable:' + str(ref.get('id')))
    for operation in config.get('external_operations') or []:
        if isinstance(operation, dict) and not available(operation_identity(operation.get('connection_id'), operation.get('operation_id')), 'external_operations'):
            errors.append('external_operation_unavailable:' + str(operation.get('operation_id')))
    return list(dict.fromkeys(errors))


def operation_identity(connection_id, operation_id):
    # JSON preserves both opaque IDs without delimiter collisions.
    import json
    return 'resource.operation.' + json.dumps([connection_id, operation_id], separators=(',', ':'))


def catalog_requires_resources(candidate):
    spec = candidate.get('skill_spec') or candidate
    workflow = (candidate.get('workflow_spec') or {}).get('workflow_definition') or spec.get('workflow_definition') or {}
    config = spec.get('skill_config') or spec
    return bool(config.get('external_operations') or any(
        n.get('type') in ('skill', 'knowledge_retrieval', 'external_action', 'iteration')
        for n in workflow.get('nodes', []) if isinstance(n, dict)))


def assert_new_catalog_declarations(conn, payload, *, user_id=None, privileged=False, parent_skill_id=None):
    """Write-side gate only. Never called when loading or running old versions."""
    dynamic = catalog_requires_resources(payload)
    catalog = build_runtime_capability_catalog(conn, user_id=user_id,
        role='admin' if privileged else 'member', include_resources=dynamic)
    errors = validate_catalog_selection(payload, catalog)
    from app.services.document_section_organize import qualified_definition, linked_child
    graph=payload.get('workflow_definition') or {}
    if parent_skill_id and qualified_definition(graph):
        child=graph['nodes'][2]['config']['body']['nodes'][0]['config']
        if linked_child(conn,parent_skill_id=parent_skill_id,skill_id=child['skill_id'],version_id=child['skill_version_id'],user_id=user_id,is_admin=privileged):
            errors=[e for e in errors if e!='workflow_skill_unavailable:'+child['skill_id']]
    if errors:
        raise ValueError('; '.join(errors))
    return catalog


def catalog_operation_view(conn, *, user_id=None, role='member'):
    return build_runtime_capability_catalog(conn, user_id=user_id, role=role)['operations']


def catalog_for_authoring_session(catalog, session):
    """Narrow live discovery to resources the user chose for this session."""
    from copy import deepcopy
    projected = deepcopy(catalog)
    allowed = {('document', str(r['doc_id'])) for r in session.get('resources', []) if r.get('doc_id')}
    allowed.update(('collection', str(r['collection_id'])) for r in session.get('collections', []) if r.get('collection_id'))
    projected['entries'] = [e for e in projected['entries'] if all(
        not b.get('resource_ref') or b['resource_ref']['kind'] not in ('document', 'collection') or
        (b['resource_ref']['kind'], b['resource_ref']['id']) in allowed for b in e['bindings'])]
    for view, kind in (('documents', 'document'), ('collections', 'collection')):
        projected['resources'][view] = [r for r in projected['resources'][view] if (kind, r['id']) in allowed]
    return projected
