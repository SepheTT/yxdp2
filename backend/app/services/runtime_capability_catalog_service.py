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
                                    execution_protocol, tools, evidence_required, material_plan=None, template=None,
                                    skill_config=None, external_operations=None, logic_notes=None, bundle_files=(), bundle_root_path=None):
    from app.services.per_check_packet_contract import validate_packet_declaration
    packet_config = dict(skill_config or {})
    if 'packet_execution' in packet_config:
        from app.services.check_items_contract import TABLE_MARKER, MARKER
        packet_contract = output_schema.get('result_contract') or {}
        marker = 'table_review_contract' if packet_contract.get('kind') == 'table_review_report' else 'record_reading_contract'
        packet_config.setdefault(marker, TABLE_MARKER if marker == 'table_review_contract' else MARKER)
    validate_packet_declaration(dict(input_schema=input_schema, output_schema=output_schema,
        runtime_mode=runtime_mode, execution_protocol=execution_protocol, tool_runtime_tools=tools,
        evidence_required=evidence_required, skill_config=packet_config,
        external_operations=external_operations, logic_notes=logic_notes,
        bundle_files=bundle_files, bundle_root_path=bundle_root_path))
    from app.services.per_check_packet_contract import validate_object_scope
    validate_object_scope(dict(input_schema=input_schema, output_schema=output_schema, runtime_mode=runtime_mode,
        execution_protocol=execution_protocol, evidence_required=evidence_required, skill_config=packet_config,
        logic_notes=logic_notes, bundle_files=bundle_files, bundle_root_path=bundle_root_path))
    from app.services.check_runner.contract import declaration as runner_declaration
    runner_declaration(dict(input_schema=input_schema, output_schema=output_schema,
        runtime_mode=runtime_mode, execution_protocol=execution_protocol, evidence_required=evidence_required,
        skill_config=skill_config or {}))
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
    from app.services.skill_rule_basis_service import validate_rule_declaration
    validate_rule_declaration(dict(input_schema=input_schema, output_schema=output_schema,
        skill_config=skill_config or {}, logic_notes=logic_notes, bundle_files=bundle_files, bundle_root_path=bundle_root_path))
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


def binding_entry_ref(entry, binding):
    """A binding may narrow the shared entry to an independently reviewed variant."""
    from app.schemas.runtime_capability_catalog import EntryRef
    return EntryRef(id=entry['id'], version=entry.get('version', 'catalog_metadata_v1'),
        variant=binding.get('variant') or entry.get('variant'))


def public_capability_blocking(detail):
    """Exact safe gate codes only, never validator prose or user identifiers."""
    from app.services.material_blocks.registry import DEFINITIONS
    from app.services.runtime_capability_catalog_sources import PACKET_V2_CAPABILITIES
    allowed = {'material_block_unavailable:' + block.id for block in DEFINITIONS}
    allowed.update('packet_v2_capability_unavailable:' + c[1] for c in PACKET_V2_CAPABILITIES)
    parts = detail.split('; ') if isinstance(detail, str) else []
    return list(dict.fromkeys(p for p in parts if p in allowed))


def _local_approval_context():
    """Resolve only for scoped records; missing Git/runtime identity fails closed."""
    from pathlib import Path
    import ipaddress
    import os
    import subprocess
    from psycopg.conninfo import conninfo_to_dict
    root = Path(__file__).resolve().parents[3]
    try:
        branch = subprocess.check_output(['git', 'symbolic-ref', '--quiet', '--short', 'HEAD'],
            cwd=root, text=True, stderr=subprocess.DEVNULL, timeout=2).strip()
        settings = get_settings()
        pg = conninfo_to_dict(settings.pg_dsn)
        host = pg.get('host')
        if (not ipaddress.ip_address(host).is_loopback or pg.get('service')
                or pg.get('hostaddr', os.environ.get('PGHOSTADDR', host)) != host):
            return None
        return dict(environment='local_business' if branch == 'main' else 'local_isolated',
            git_branch=branch, worktree=str(root),
            pg_database=pg.get('dbname'), pg_host=host, pg_port=int(pg.get('port', os.environ.get('PGPORT', 5432))),
            storage_root=str(Path(settings.storage_root).resolve()))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _acceptance_for(ref, binding, implementation_hash, index, approval_context=None):
    from app.schemas.runtime_capability_catalog import AcceptanceRef
    records = []
    for record in index.records:
        if record.entry_ref != ref or record.binding_ref != binding['id']:
            continue
        if record.approval_scope and record.approval_scope.model_dump() != approval_context:
            record = record.model_copy(update={'status': 'pending',
                'limitations': [*record.limitations, '本地审批范围与当前分支、工作区、数据库或存储不匹配。']})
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
    approval_context = _local_approval_context() if any(r.approval_scope for r in acceptance.records) else None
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
        'runtime_capability_catalog_service.py', 'patient_record_snapshots.py', 'check_items_contract.py',
        'per_check_packet_contract.py', 'per_check_packet_service.py', 'per_check_packet_record_context.py',
        'packet_v2_contract.py', 'packet_v2_input.py', 'packet_v2_capacity.py', 'packet_tokenizer_assets.py', 'packet_v2_codec.py',
        'packet_v2_transport.py', 'packet_fact_preparation.py', 'packet_narrative_preparation.py',
        'packet_material_selection.py', 'packet_v2_required_sources.py', 'packet_v2_background.py',
        'packet_narrative_runtime.py', 'packet_layered_evidence.py', 'workflow_v2_iteration_store.py',
        'fixed_calculation.py', 'packet_fixed_calculation.py', 'packet_required_storage.py',
        'packet_capacity.py', 'runtime_limits.py',
        'packet_shared_storage.py', 'packet_source_storage.py', 'packet_source_fields.py', 'packet_storage.py',
        'authoring_runtime_bridge.py',
        '../schemas/runtime_capability_catalog.py', 'tool_runtime/bound_record_reader.py',
        'tool_runtime/bound_document_input.py', 'material_blocks/skill_input.py',
        'per_check_packet_input.py', 'patient_record_runtime_source.py', 'patient_record_bound_snapshot.py',
        'patient_record_access.py', 'patient_record_processing.py', 'patient_record_tools.py',
        'patient_record_search.py', 'patient_record_qa_evidence.py', 'patient_record_line_groups.py',
        'knowledge_source_projection_service.py',
        '../assets/record_source_description.json',
    ]
    import hashlib
    dependencies = {name: hashlib.sha256((Path(__file__).parent / name).read_bytes()).hexdigest() for name in dependency_paths}
    full_entries, static_definitions, approval_states = [], [], {}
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
        proof_approved, proof_current = [], []
        records = []
        for binding, static_binding in zip(bindings, static_bindings):
            binding_ref = binding_entry_ref(definition, binding)
            fingerprint = _catalog_hash(dict(entry=binding_ref.model_dump(), binding=static_binding, dependencies=dependencies))
            binding['implementation_hash'] = fingerprint
            refs = _acceptance_for(binding_ref, binding, fingerprint, acceptance, approval_context)
            consistency = [r for r in refs if r.kind == 'consistency']
            proofs = [r for r in refs if r.kind != 'consistency']
            binding['acceptance_refs'], binding['consistency_refs'] = proofs, consistency
            # Approval survives code drift. Keep exact identity and complete real-data
            # evidence required; pending/failed/incomplete records never grant access.
            approved = [r for r in proofs if r.kind == 'real_data' and r.code_revision and
                        r.implementation_hash and r.dependencies and r.dataset_ref and
                        r.protocol_ref and r.result_ref and r.result_hash and r.approved_by and
                        r.approved_at and (r.status == 'passed' and
                            r.implementation_hash == fingerprint and r.dependencies == dependencies or
                            r.status == 'stale' and r.implementation_hash != fingerprint)]
            proof_approved.append(bool(approved))
            proof_current.append(any(r.status == 'passed' for r in approved))
            approval_states[binding['id']] = (proof_approved[-1], proof_current[-1])
            records.extend(proofs)
        accepted = all(proof_approved)
        acceptance_stale = any(approved and not current for approved, current in zip(proof_approved, proof_current))
        trial_gate = (definition['kind'] in ('template', 'block') or
                      definition['id'] == 'input.list<encounter>' or key.source_id == 'packet_v2')
        independent = any(b.get('variant') and b['variant'] != ref.variant for b in bindings)
        restrictions = [trial_gate and not (approved if independent else accepted) for approved in proof_approved]
        restricted_trial = all(restrictions)
        for binding, restricted in zip(bindings, restrictions):
            if restricted and not privileged:
                binding['availability']['available'] = False
                binding['availability']['reasons'].append('trial_admin_dev_required')
        reasons = sorted({reason for b in bindings for reason in b['availability']['reasons']})
        prerequisites = sorted({p for b in bindings for p in b['availability']['prerequisites']})
        available = any(b['availability']['available'] for b in bindings)
        first = bindings[0]
        entry = CatalogEntry(**definition, inputs=first.get('inputs', {}), parameters=first.get('parameters', {}),
            outputs=first.get('outputs', {}), bindings=bindings,
            status='unavailable' if not any(b['availability']['available'] for b in bindings) else 'accepted' if accepted else 'trial',
            acceptance_stale=acceptance_stale,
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
            legacy_status, legacy_stale = entry.status, entry.acceptance_stale
            if entry.legacy_view == 'material_blocks':
                # This compatibility view declares material_plan_v1 only. A
                # packet approval cannot advertise the legacy block as usable.
                legacy = [b for b in entry.bindings if b.adapter == 'material_plan_v1']
                if not privileged and all('trial_admin_dev_required' in b.availability.reasons for b in legacy):
                    continue
                available = selectable = any(b.availability.available for b in legacy)
                reasons = sorted({r for b in legacy for r in b.availability.reasons})
                legacy_proven = all(approval_states[b.id][0] for b in legacy)
                legacy_status = 'unavailable' if not available else 'accepted' if legacy_proven else 'trial'
                legacy_stale = any(approved and not current for b in legacy for approved, current in [approval_states[b.id]])
            if entry.legacy_view == 'input_types':
                # A workflow binding cannot make the Skill form input usable.
                form_bindings = [b for b in entry.bindings if 'input_schema.fields' in b.selectable_as]
                available = any(b.availability.available for b in form_bindings)
                selectable = available
                reasons = sorted({r for b in form_bindings for r in b.availability.reasons})
            views[entry.legacy_view].append({**entry.legacy_payload, 'available': available,
                'catalog_entry_ref': entry.model_dump(include={'id', 'version', 'variant'}),
                'selectable': selectable, 'catalog_status': legacy_status,
                **({'acceptance_stale': True} if legacy_stale else {}),
                'unavailable_reason': reasons[0] if reasons else None,
                **({'status': legacy_status} if 'status' in entry.legacy_payload else {})})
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


def validate_catalog_selection(candidate: dict[str, Any], catalog: dict[str, Any], *, issue_details: list[dict[str, str]] | None = None) -> list[str]:
    """Only discovery eligibility. Shape, authority and live resolvers still run."""
    spec = candidate.get('skill_spec') or candidate
    errors = []
    spec_path = 'skill_spec.' if candidate.get('skill_spec') else ''

    def add_error(message, code, location):
        errors.append(message)
        if issue_details is not None:
            detail = dict(code=code, location=location, rule_label='目录选择约束', message=message)
            if detail not in issue_details:
                issue_details.append(detail)

    if not isinstance(spec, dict):
        add_error('catalog_declaration_invalid:skill_spec', 'catalog_declaration_invalid', 'skill_spec')
        return errors
    entries = catalog.get('entries', [])

    def available(identity, slot, *, version=None, variant=None, **binding_fields):
        return any(e['id'] == identity and e.get('selectable') and
            (version is None or e['version'] == version) and
            any((variant is None or (b.get('variant') or e.get('variant')) == variant) and
                b['availability']['available'] and slot in b['selectable_as'] and
                all(b.get(k) == v for k, v in binding_fields.items()) for b in e['bindings']) for e in entries)

    adapter = spec.get('runtime_adapter')
    # Clinical package declarations keep their existing acceptance semantics.
    # N-10 hides retired discovery entries; rejection of reimported clinical
    # packages is not an approved compatibility change. Original owners still validate.
    if adapter and adapter not in ('clinical_case', 'clinical_table_batch'):
        policy, _ = _load_catalog_metadata()
        if any(d.source_key.source_id == 'runtime_declarations' and d.source_key.item_id == 'adapter:' + str(adapter) and d.verdict == 'excluded' for d in policy.decisions):
            add_error('runtime_adapter_unavailable:' + str(adapter), 'runtime_adapter_unavailable', spec_path + 'runtime_adapter')
    tools = spec.get('tool_runtime_tools') or []
    tools_path = spec_path + 'tool_runtime_tools'
    if isinstance(tools, dict):
        tools_path += '.enabled_tools' if 'enabled_tools' in tools else '.tools'
        tools = tools.get('enabled_tools', tools.get('tools', []))
    if isinstance(tools, list):
        for tool_index, tool in enumerate(tools):
            if isinstance(tool, str) and not available('tool.' + tool.strip(), 'tool_runtime_tools',
                    runtime_mode=spec.get('runtime_mode', 'default'), protocol=spec.get('execution_protocol', 'code_block_v1')):
                add_error('runtime_tool_unavailable:' + tool, 'runtime_tool_unavailable', f'{tools_path}.{tool_index}')
    encounter = any(f.get('type') == 'encounter' for f in (spec.get('input_schema') or {}).get('fields', []) if isinstance(f, dict))
    if encounter and not available('input.encounter', 'input_schema.fields'):
        add_error('encounter_input_unavailable', 'encounter_input_unavailable', spec_path + 'input_schema.fields')
    config = spec.get('skill_config') or spec
    config_path = spec_path + ('skill_config.' if spec.get('skill_config') else '')
    packet_v2 = (config.get('packet_execution') or {}).get('mode') == 'per_check_packet/v2'
    for requirement in packet_v2_selection_requirements(config):
        identity, version, slot = requirement
        if not available(identity, slot, version=version, variant='per_check_packet_v2',
                         runtime_mode=spec.get('runtime_mode', 'deep_agent'),
                         protocol=spec.get('execution_protocol', 'tool_runtime_v1'), adapter='per_check_packet/v2'):
            add_error('packet_v2_capability_unavailable:' + identity, 'packet_v2_capability_unavailable',
                      spec_path + slot if slot.startswith('output_schema.') else config_path + slot)
    reference = config.get('template')
    if reference is not None:
        from app.services.material_blocks.templates import resolve_template
        try:
            resolved = resolve_template(reference).reference()
            if not available('template.' + resolved['id'], 'template', version=resolved['version'], variant=resolved['variant']):
                add_error('material_template_unavailable', 'material_template_unavailable', config_path + 'template')
        except ValueError as exc:
            add_error(str(exc), 'catalog_template_resolution_error', config_path + 'template')
    # This kind has a template. Other kinds keep their current creation path.
    elif encounter and not packet_v2 and 'encounter' in catalog.get('selection_policy', {}).get('template_required_for', []):
        add_error('material_template_required:check_one_record', 'material_template_required', config_path + 'template')
    plan = config.get('material_plan') or {}
    if not isinstance(plan, dict):
        add_error('catalog_declaration_invalid:material_plan', 'catalog_declaration_invalid', config_path + 'material_plan')
        return errors
    for block_index, declaration in enumerate(plan.get('blocks', [])):
        binding_fields = ({'variant': 'per_check_packet_v2', 'adapter': 'per_check_packet/v2'}
            if packet_v2 and isinstance(declaration, dict) and declaration.get('block') == 'record.original_pages'
            else {'adapter': 'material_plan_v1'})
        if isinstance(declaration, dict) and not available('material.' + str(declaration.get('block', '')), 'material_plan.blocks', version=declaration.get('version'), **binding_fields):
            add_error('material_block_unavailable:' + str(declaration.get('block', '')), 'material_block_unavailable', f'{config_path}material_plan.blocks.{block_index}')

    workflow = (candidate.get('workflow_spec') or {}).get('workflow_definition') or spec.get('workflow_definition')
    workflow_path = 'workflow_spec.workflow_definition' if (candidate.get('workflow_spec') or {}).get('workflow_definition') else spec_path + 'workflow_definition'
    if isinstance(workflow, dict):
        if workflow.get('format') != 'general_workflow_v2':
            add_error('workflow_format_unavailable:' + str(workflow.get('format')), 'workflow_format_unavailable', workflow_path + '.format')
        def nodes(graph, path):
            for node_index, node in enumerate(graph.get('nodes', [])):
                if isinstance(node, dict):
                    node_path = f'{path}.nodes.{node_index}'
                    yield node, node_path
                    body = (node.get('config') or {}).get('body')
                    if isinstance(body, dict):
                        yield from nodes(body, node_path + '.config.body')
        for node, node_path in nodes(workflow, workflow_path):
            kind = str(node.get('type') or '')
            if not available('workflow.' + kind, 'workflow_v2.nodes', version=node.get('node_version', 1)):
                add_error('workflow_node_unavailable:' + kind, 'workflow_node_unavailable', node_path + '.type')
            config_node = node.get('config') or {}
            if kind == 'start_input':
                for field_index, field in enumerate(config_node.get('fields') or []):
                    value = field.get('type') if isinstance(field, dict) else None
                    if value in ('encounter', 'list<encounter>') and not available(
                            'input.' + value, 'workflow_v2.start_input.fields',
                            runtime_mode='general_workflow_v2', protocol='general_workflow_v2'):
                        add_error('workflow_input_unavailable:' + value, 'workflow_input_unavailable', f'{node_path}.config.fields.{field_index}.type')
            elif kind == 'external_action':
                pair = (config_node.get('connection_id'), config_node.get('operation_id'))
                if not available(operation_identity(*pair), 'external_operations'):
                    add_error('external_operation_unavailable:' + str(pair[1]), 'external_operation_unavailable', node_path + '.config.operation_id')
            elif kind == 'skill':
                if not available('resource.skill.' + str(config_node.get('skill_id') or ''), 'workflow_v2.skill'):
                    add_error('workflow_skill_unavailable:' + str(config_node.get('skill_id')), 'workflow_skill_unavailable', node_path + '.config.skill_id')
            elif kind == 'knowledge_retrieval':
                for ref_index, ref in enumerate(config_node.get('scope_refs') or []):
                    if isinstance(ref, dict) and not available('resource.' + str(ref.get('kind')) + '.' + str(ref.get('id')), 'workflow_v2.knowledge'):
                        add_error('workflow_resource_unavailable:' + str(ref.get('id')), 'workflow_resource_unavailable', f'{node_path}.config.scope_refs.{ref_index}')
    for operation_index, operation in enumerate(config.get('external_operations') or []):
        if isinstance(operation, dict) and not available(operation_identity(operation.get('connection_id'), operation.get('operation_id')), 'external_operations'):
            add_error('external_operation_unavailable:' + str(operation.get('operation_id')), 'external_operation_unavailable', f'{config_path}external_operations.{operation_index}')
    return list(dict.fromkeys(errors))


def packet_v2_selection_requirements(config):
    """Exact used bindings; absent optional material is not claimed exercised."""
    if (config.get('packet_execution') or {}).get('mode') != 'per_check_packet/v2':
        return []
    from app.services.runtime_capability_catalog_sources import PACKET_V2_CAPABILITIES
    prep = (config.get('material_plan') or {}).get('fact_preparation') or {}
    return [(identity, version, slot) for item, identity, version, _, slot, *_ in PACKET_V2_CAPABILITIES
            if item != 'original_pages'
            if item not in ('fact_preparation/v1', 'background_source_rows', 'fixed_calculation/v1') or
            prep.get({'fact_preparation/v1':'columns', 'background_source_rows':'source_sets',
                      'fixed_calculation/v1':'calculation_plan'}[item])]


def assert_packet_v2_catalog_selection(config, *, privileged=False):
    """Shared narrow guard for material-plan save and studio trial owners.

    Return False for other runtimes so their existing template guard is kept.
    Shape, encounter/KB authority and model admission remain with their owners.
    """
    if not packet_v2_selection_requirements(config):
        return False
    catalog = build_runtime_capability_catalog(role='admin' if privileged else 'member', include_resources=False)
    errors = validate_catalog_selection({'skill_config': config}, catalog)
    if errors:
        raise ValueError('; '.join(errors))
    return True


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


def assert_new_catalog_declarations(conn, payload, *, user_id=None, privileged=False, parent_skill_id=None,
                                    workspace_version=None):
    """Write-side gate only. Never called when loading or running old versions."""
    dynamic = catalog_requires_resources(payload)
    catalog = build_runtime_capability_catalog(conn, user_id=user_id,
        role='admin' if privileged else 'member', include_resources=dynamic)
    errors = validate_catalog_selection(payload, catalog)
    if workspace_version is not None:
        from app.services.managed_workflow import validate_frozen

        _, steps = validate_frozen(conn, workspace_version, user_id=user_id, lock=True)
        exact_skills = {'workflow_skill_unavailable:' + step['skill_id'] for step in steps.values()}
        errors = [error for error in errors if error not in exact_skills]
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
