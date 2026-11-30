"""Explicit v2 content, immutable route identity and host policy provenance."""
from copy import deepcopy
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import Field, model_validator

from app.services.per_check_packet_contract import ContentModel, RuleLocator, digest, object_value
from app.services.packet_tokenizer_assets import PlatformTokenizerReference
from app.services.packet_classification_sources import TARGET_LABEL_MATCHING_KEY

MODE = 'per_check_packet/v2'
POLICY = 'layered_evidence/v1'
ANSWER_SCOPE_POLICY = 'unique-label/v1'
INPUT_PROJECTION = 'packet-input/v2'
CITATION_ROLE_POLICY = 'host-evidence-role/v1'
OUTPUT_PARSE_POLICY = 'tolerant-output/v1'
ANSWER_REASON_POLICY = 'private-analysis/v1'
NOTICE = '此项按通用判断（未定院内口径）'

# One projection owner for bind -> qualification/follow-up -> saved coverage.
# Optional opt-ins stay absent on historical runs; never backfill live defaults.
BOUND_FIELDS = ('packet_spec', 'judgement_policy', 'answer_contract', 'fact_preparation',
                'route_identity', 'runtime_config', 'skill_version_id', 'content_hash',
                'output_contract', 'answer_scope_policy', 'background_encoding', 'background_selection',
                'input_projection', 'citation_role_policy', 'narrative_request_contract', 'output_parse_policy',
                'reason_before_label', 'answer_reason_policy', 'classification_policy', 'classification_projection',
                'classification_request_contract', 'source_field_projection', TARGET_LABEL_MATCHING_KEY)


def bound_content(frozen):
    return {key:deepcopy(frozen[key]) for key in BOUND_FIELDS
            if key not in ('output_contract', 'answer_scope_policy', 'background_encoding', 'background_selection',
                           'input_projection', 'citation_role_policy', 'narrative_request_contract', 'output_parse_policy',
                           'reason_before_label', 'answer_reason_policy', 'classification_policy', 'classification_projection',
                           'classification_request_contract', 'source_field_projection', TARGET_LABEL_MATCHING_KEY) or key in frozen}


class TokenizerReference(ContentModel):
    bundle_path: str = Field(min_length=1)
    sha256: str = Field(pattern=r'^[0-9a-f]{64}$')

    @model_validator(mode='after')
    def relative_path(self):
        p = PurePosixPath(self.bundle_path)
        if p.is_absolute() or '..' in p.parts or any(part.startswith('.') for part in p.parts) or '\\' in self.bundle_path:
            raise ValueError('packet_tokenizer_path_invalid')
        return self


class NarrativeConfig(ContentModel):
    thinking: Literal['enabled', 'disabled'] | None = None
    thinking_budget: int | None = Field(default=None, gt=0)
    max_tokens: int | None = Field(default=None, gt=0)
    output_reserve_tokens: int | None = Field(default=None, gt=0)
    material_serialized_char_cap: int = Field(default=20000, gt=0)


class SelectionConfig(ContentModel):
    thinking: Literal['enabled', 'disabled']
    thinking_budget: int | None = Field(default=None, gt=0)
    max_tokens: int = Field(gt=0)
    output_reserve_tokens: int = Field(gt=0)


class GenerationDefaults(ContentModel):
    """Explicit platform approval, stored with route metadata, never author input.

    Tokenizer null explicitly selects the conservative UTF-8 byte upper bound.
    Narrative parameters are required here so a missing approval cannot borrow
    RuntimeConfig's historical stage defaults.
    """
    temperature: float = Field(ge=0, le=2, allow_inf_nan=False)
    top_p: float = Field(gt=0, le=1, allow_inf_nan=False)
    thinking: Literal['enabled', 'disabled']
    thinking_budget: int | None = Field(default=None, gt=0)
    max_tokens: int = Field(gt=0)
    output_reserve_tokens: int | None = Field(default=None, gt=0)
    concurrency: int = Field(ge=1, le=4)
    total_token_limit: int = Field(gt=0)
    stage_token_limit: int | None = Field(default=None, gt=0)
    authorized_batch_token_limit: int | None = Field(default=None, gt=0)
    tokenizer: TokenizerReference | PlatformTokenizerReference | None = None
    narrative_preparation: NarrativeConfig = Field(default_factory=NarrativeConfig)
    background_selection: SelectionConfig | None = None


class RuntimeConfig(GenerationDefaults):
    model: str = Field(min_length=1)


def approved_generation_defaults(value):
    if not isinstance(value, dict) or set(GenerationDefaults.model_fields) - {'background_selection'} - set(value):
        raise ValueError('packet_authoring_defaults_incomplete')
    narrative = value.get('narrative_preparation')
    if not isinstance(narrative, dict) or set(NarrativeConfig.model_fields) - set(narrative):
        raise ValueError('packet_authoring_narrative_defaults_incomplete')
    GenerationDefaults.model_validate(value)
    return deepcopy(value)  # Preserve explicit null approvals through registry JSON.


def authoring_bridge_runtime(conn, *, user_id, is_admin):
    """Read the exact platform route and its approved generation defaults.

    This is read-only and returns no endpoint or credential. Approval uses the
    existing admin model-registry API; neither authors nor examples supply it.
    """
    from app.services.llm_registry_service import resolve_provider_for_exact_task_route, ProviderNotConfigured
    from app.services.patient_record_models import SKILL_RUN_TASK
    from app.services.packet_v2_capacity import freeze_capacity
    from app.services.authoring_runtime_bridge import fail
    from app.core.forbidden_models import ForbiddenModelError
    try:
        target = resolve_provider_for_exact_task_route(conn, task_name=SKILL_RUN_TASK, capability='chat')
        capacity = target.model_capacity or {}
        defaults = (capacity.get('packet_v2') or {}).get('authoring_defaults')
        if defaults is None:
            raise ValueError('packet_authoring_defaults_approval_required')
        # Optional runtime values must be explicit in an approval too, including
        # tokenizer=null. Missing metadata is not an implicit approval of defaults.
        runtime = RuntimeConfig.model_validate(dict(approved_generation_defaults(defaults), model=target.model_name)).model_dump()
        narrative = runtime['narrative_preparation']
        freeze_capacity(target, runtime)
        # Validate independent preparation overrides at generation time as well.
        stage = deepcopy(runtime)
        for key in ('thinking', 'thinking_budget', 'max_tokens', 'output_reserve_tokens'):
            if narrative.get(key) is not None:
                stage[key] = narrative[key]
        freeze_capacity(target, stage)
        # Platform references resolve outside the skill bundle. Historical
        # bundle references still require their original packaging path.
        reference = runtime.get('tokenizer')
        if reference is not None and reference.get('source') != 'platform_asset/v1':
            raise ValueError('packet_authoring_tokenizer_packaging_unavailable')
        freeze_tokenizer({}, runtime)
        return runtime
    except ForbiddenModelError:
        raise
    except (ValueError, TypeError, ProviderNotConfigured):
        fail('bridge_runtime_approval_required', '管理员尚未批准完整的运行配置，暂时不能生成或试跑。草稿和选择已保留。', 503)


def validate_bridge_approval(version, runtime, route, capacity):
    from app.core.database import loads_json
    meta = loads_json(version.get('authoring_meta_json') or version.get('authoring_meta'), {}) or {}
    if not (meta.get('form_source') or {}).get('runtime_bridge'):
        return
    defaults = approved_generation_defaults(capacity['approved_policy'].get('authoring_defaults'))
    if runtime != RuntimeConfig.model_validate(dict(defaults, model=route['model_name'])).model_dump():
        raise ValueError('packet_authoring_approval_changed_regenerate_required')


class PolicyCheck(ContentModel):
    local_policy_state: Literal['defined', 'partly_unspecified', 'unspecified']
    general_policy_topic_refs: list[str]
    rule_refs: list[str]
    reference_refs: list[str]

    @model_validator(mode='after')
    def topics(self):
        if (self.local_policy_state == 'defined') != (not self.general_policy_topic_refs):
            raise ValueError('packet_policy_topics_invalid')
        return self


class JudgementPolicy(ContentModel):
    schema_version: Literal['judgement_policy/v1']
    policy_id: str = Field(min_length=1)
    policy_version: str = Field(min_length=1)
    authoring_checkpoint_ref: dict
    platform_policy_ref: Literal['layered_evidence/v1']
    checks: dict[str, PolicyCheck]


class AnswerContract(ContentModel):
    # The dictionary is explicit frozen content, never inferred from the reason.
    label_aliases: dict[str, Literal['issue', 'no_concern', 'manual_required', 'not_applicable', 'out_of_scope']]
    allowed_combinations: dict[str, dict[str, list[Literal['issue', 'no_concern', 'manual_required', 'not_applicable', 'out_of_scope']]]]
    allowed_combinations_by_shape: dict[str, dict[str, dict[str, list[Literal['issue', 'no_concern', 'manual_required', 'not_applicable', 'out_of_scope']]]]] = Field(default_factory=dict)

    @model_validator(mode='after')
    def combinations(self):
        if (not self.label_aliases or any(not k.strip() for k in self.label_aliases)
                or any(not scopes or any(not name.strip() or not labels or len(set(labels)) != len(labels)
                    for name, labels in scopes.items()) for scopes in self.allowed_combinations.values())):
            raise ValueError('packet_answer_contract_invalid')
        if any(alias in ('issue', 'no_concern', 'manual_required', 'not_applicable', 'out_of_scope') and alias != code
                for alias, code in self.label_aliases.items()):
            raise ValueError('packet_label_alias_conflict')
        from app.services.packet_fact_preparation import SHAPES
        for shape, checks in self.allowed_combinations_by_shape.items():
            if shape not in SHAPES or not checks or not set(checks) <= set(self.allowed_combinations):
                raise ValueError('packet_shape_answer_contract_invalid')
            for cid, scopes in checks.items():
                if not scopes or any(not labels or not set(labels) <= set(self.allowed_combinations[cid].get(scope, [])) for scope, labels in scopes.items()):
                    raise ValueError('packet_shape_answer_contract_invalid')
        return self


def enabled(version):
    return (object_value(version, 'skill_config').get('packet_execution') or {}).get('mode') == MODE


def validate_locators(version, value):
    """Every declaration/parameter refers to frozen version text, never host paths."""
    if isinstance(value, dict):
        if 'source_locator' in value:
            loc = RuleLocator.model_validate(value['source_locator']).model_dump()
            if loc['path'] == 'logic_notes':
                original = version.get('logic_notes')
            else:
                path = PurePosixPath(loc['path'])
                if any(p.startswith('.') or p == 'secrets' for p in path.parts):
                    raise ValueError('packet_declaration_source_invalid')
                original = next((f['content'] for f in version.get('bundle_files', []) if f.get('path') == loc['path']), None)
                if original is None and version.get('bundle_root_path'):
                    root = Path(version['bundle_root_path']).resolve()
                    target = (root / loc['path']).resolve()
                    if not target.is_relative_to(root):
                        raise ValueError('packet_declaration_source_invalid')
                    original = target.read_text() if target.is_file() else None
            if (not isinstance(original, str) or loc['end'] > len(original)
                    or digest_text(original[loc['start']:loc['end']]) != loc['text_hash']):
                raise ValueError('packet_declaration_source_mismatch')
        for child in value.values():
            validate_locators(version, child)
    elif isinstance(value, list):
        for child in value:
            validate_locators(version, child)


def digest_text(text):
    import hashlib
    return hashlib.sha256(text.encode()).hexdigest()


def validate(version, contract, *, validate_lookup_declarations=True):
    from app.services.packet_fact_preparation import FactPreparation
    cfg = object_value(version, 'skill_config')
    if contract['object_collection'] != 'record_source_rows' or cfg.get('object_scope') is not None:
        raise ValueError('packet_v2_source_rows_required')
    if any(c['input_scope']['complete_object'] is not True or c.get('no_concern_requires_tools') for c in contract['checks']):
        raise ValueError('packet_v2_complete_source_rows_without_tools_required')
    if any(s.get('record_source') and s['record_source'].get('mode') not in ('all_hits','entire_input')
            for c in contract['checks'] for s in c['input_scope'].get('fields') or []):
        raise ValueError('packet_v2_context_all_hits_required')
    runtime = RuntimeConfig.model_validate(cfg.get('packet_runtime')).model_dump()
    from app.core.forbidden_models import assert_model_allowed
    assert_model_allowed(runtime['model'], where='packet_v2_declaration')
    policy = JudgementPolicy.model_validate(cfg.get('judgement_policy')).model_dump()
    answers = AnswerContract.model_validate(cfg.get('answer_contract')).model_dump()
    checks = {c['check_id'] for c in contract['checks']}
    if set(policy['checks']) != checks or set(answers['allowed_combinations']) != checks:
        raise ValueError('packet_v2_check_binding_invalid')
    plan = cfg.get('material_plan') or {}
    declaration = plan.get('fact_preparation')
    has_fixed = isinstance(declaration, dict) and 'calculation_plan' in declaration
    if has_fixed != (cfg['packet_execution'].get('object_unit') == 'calculation_segment'):
        raise ValueError('packet_fixed_calculation_object_unit_mismatch')
    prep = FactPreparation.model_validate(declaration).model_dump()
    if has_fixed:
        from app.services.packet_fixed_calculation import validate_declaration, validate_narrative_selectors
        if (cfg.get('background_selection') or not prep.get('calculation_plan')
                or sum(f.get('type') == 'encounter' for f in object_value(version, 'input_schema').get('fields', [])) != 1):
            raise ValueError('packet_fixed_calculation_mode_conflict')
        validate_narrative_selectors(contract['checks'])
        validate_declaration(prep['calculation_plan'], prep, contract['source_rows'], checks)
    if validate_lookup_declarations and prep.get('reference_lookups'):
        from app.services import reference_lookup
        labels = {c['check_id']: c['label'] for c in contract['checks']}
        for entry in prep['reference_lookups']:
            try:
                owner = reference_lookup.adapter(entry['adapter'])
                if entry['matching_policy'] == reference_lookup.UNBOUND_POLICY:
                    reference_lookup.validate_sections(reference_lookup.declaration_description(owner), entry['sections'])
                else:
                    reference_lookup.validate_declaration(owner, entry['field_bindings'],
                        entry['sections'], contract['source_rows']['selections'])
            except ValueError as exc:
                aspects = '、'.join(labels.get(cid, cid) for cid in entry['check_ids'])
                raise ValueError(f'“{aspects}”的数据包配置无效。{exc}。') from exc
    for entry in [*prep['calculations'], *prep['columns'], *(prep.get('reference_lookups') or [])]:
        if not set(entry['check_ids']) <= checks:
            raise ValueError('packet_preparation_check_invalid')
    scope = prep.get('scope_annotation')
    if scope and any(not set(ids) <= checks for ids in scope['excluded_check_ids_by_shape'].values()):
        raise ValueError('packet_scope_check_invalid')
    rules = {r['rule_id'] for r in cfg.get('local_rules', [])}
    references = {r['doc_id'] for c in contract['checks'] for r in c.get('references', [])}
    if prep.get('classifications') or prep.get('reference_lookups'):
        from app.services.tool_runtime.tool_authority import load_tool_runtime_tools, normalize_tool_runtime_tools
        raw_tools = version.get('tool_runtime_tools_json', version.get('tool_runtime_tools'))
        if isinstance(raw_tools, list):
            tools = normalize_tool_runtime_tools(raw_tools, runtime_mode=version.get('runtime_mode'),
                execution_protocol=version.get('execution_protocol'), input_schema=object_value(version,'input_schema')) or {}
        else:
            tools = load_tool_runtime_tools(raw_tools) or {}
    if prep.get('reference_lookups'):
        from app.services.reference_lookup import required_tools
        if not set(required_tools(prep['reference_lookups'])) <= set(tools.get('enabled_tools', [])):
            raise ValueError('reference_lookup_tool_dependency_required')
    if prep.get('classifications'):
        for declared in prep['classifications']:
            if (not set(declared['check_ids']) <= checks
                    or not {r['doc_id'] for r in declared['guideline_locators']} <= references):
                raise ValueError('classification_check_or_guideline_binding_invalid')
            if declared.get('definition_basis')=='drug_label' and references:
                raise ValueError('classification_definition_basis_invalid')
            if declared.get('purpose')=='target' and (
                    declared['target_binding']['source_rows_hash'] != digest(contract['source_rows'])
                    or declared['source_set_refs'] != ['target:'+sid for sid in declared['target_binding']['source_ids']]
                    or {t for ts in declared['target_binding']['source_data_types'].values() for t in ts}
                        != {t for s in contract['source_rows']['selections'] for t in s['data_types']}):
                raise ValueError('classification_target_source_binding_invalid')
            if declared['source_lookup']['tool_name'] not in tools.get('enabled_tools', []):
                raise ValueError('classification_source_tool_dependency_required')
    if any(not set(c['rule_refs']) <= rules or not set(c['reference_refs']) <= references for c in policy['checks'].values()):
        raise ValueError('packet_policy_basis_binding_invalid')
    result = dict(runtime_config=runtime, judgement_policy=policy, answer_contract=answers, fact_preparation=prep)
    if 'background_selection' in cfg:
        from app.services.packet_material_selection import BackgroundSelection
        selection = BackgroundSelection.model_validate(cfg['background_selection']).model_dump()
        if (set(selection['check_ids']) != checks or not set(selection['candidate_source_set_refs']) <= {s['id'] for s in prep['source_sets']}):
            raise ValueError('background_selection_binding_invalid')
        result['background_selection'] = selection
    validate_locators(version, [contract['source_rows'], prep, cfg.get('local_rules', []), result.get('background_selection')])
    return result


def route_identity(target):
    return {k:getattr(target, k) for k in ('model_id', 'model_name', 'provider_id', 'api_base_fingerprint', 'config_version')}


def resolve_runtime_route(conn, config, version=None):
    from app.services.llm_registry_service import resolve_provider_for_model_name, resolve_provider_for_exact_task_route
    from app.services.patient_record_models import SKILL_RUN_TASK
    from app.services.skill_reference_scope_service import meta
    bridge = bool((meta(version or {}).get('form_source') or {}).get('runtime_bridge'))
    target = (resolve_provider_for_exact_task_route(conn, task_name=SKILL_RUN_TASK, capability='chat') if bridge else
        resolve_provider_for_model_name(conn, model_name=config['model'], task_name=SKILL_RUN_TASK))
    if target.model_name != config['model']:
        raise ValueError('packet_model_exact_name_required')
    return target


def freeze_route(conn, config, *, version=None):
    target = resolve_runtime_route(conn, config, version)
    from app.services.packet_v2_capacity import freeze_capacity
    return dict(**route_identity(target), capacity_contract=freeze_capacity(target, config))


def extract_profile(frozen):
    """Same approved route and base sampling; an explicit independent stage snapshot."""
    from types import SimpleNamespace
    from app.services.packet_v2_capacity import freeze_capacity
    runtime = deepcopy(frozen['runtime_config'])
    overrides = runtime.get('narrative_preparation') or {}
    for field in ('thinking', 'thinking_budget', 'max_tokens', 'output_reserve_tokens'):
        if overrides.get(field) is not None:
            runtime[field] = overrides[field]
    cap = frozen['capacity_contract']
    target = SimpleNamespace(model_capacity=dict(accepted_input_tokens=cap['route_input_limit'],
        effective_input_tokens=cap['route_input_limit'], output_tokens=cap['output_capability_tokens'],
        source=cap['capacity_source'], packet_v2=deepcopy(cap['approved_policy'])))
    return dict(runtime_config=runtime, capacity_contract=freeze_capacity(target, runtime))


def extraction_snapshot(frozen):
    from app.services.per_check_packet_contract import digest
    stage = deepcopy(frozen)
    stage.update(deepcopy(frozen['extract_profile']))
    stage['stage'] = 'narrative_prepare/v1'
    stage['packet_spec_hash'] = digest({k:v for k,v in stage.items() if k not in ('run_id','packet_spec_hash','snapshot_hash')})
    stage['snapshot_hash'] = digest({k:v for k,v in stage.items() if k != 'snapshot_hash'})
    return stage


def classification_snapshot(frozen):
    from app.services.packet_classification_preparation import KIND, POLICY, request_contract
    if frozen.get('classification_policy') != POLICY:
        raise ValueError('classification_policy_required')
    request_contract(frozen)
    stage = extraction_snapshot(frozen)
    stage['stage'] = KIND
    stage['packet_spec_hash'] = digest({k:v for k,v in stage.items() if k not in ('run_id','packet_spec_hash','snapshot_hash')})
    stage['snapshot_hash'] = digest({k:v for k,v in stage.items() if k != 'snapshot_hash'})
    return stage


def selection_profile(frozen):
    """Only opt-in versions resolve this independently approved stage."""
    from types import SimpleNamespace
    from app.services.packet_v2_capacity import freeze_capacity
    overrides = frozen['runtime_config'].get('background_selection')
    approved = (frozen['capacity_contract']['approved_policy'].get('authoring_defaults') or {}).get('background_selection')
    if not overrides or not approved or SelectionConfig.model_validate(approved).model_dump() != overrides:
        raise ValueError('background_selection_approval_required')
    runtime = deepcopy(frozen['runtime_config'])
    for field in ('thinking', 'thinking_budget', 'max_tokens', 'output_reserve_tokens'):
        runtime.pop(field, None)
    runtime.update(overrides)
    cap = frozen['capacity_contract']
    target = SimpleNamespace(model_capacity=dict(accepted_input_tokens=cap['route_input_limit'],
        effective_input_tokens=cap['route_input_limit'], output_tokens=cap['output_capability_tokens'],
        source=cap['capacity_source'], packet_v2=deepcopy(cap['approved_policy'])))
    return dict(runtime_config=runtime,capacity_contract=freeze_capacity(target,runtime))


def selection_snapshot(frozen):
    stage = deepcopy(frozen)
    stage.update(deepcopy(frozen['selection_profile']))
    stage['stage'] = 'background_select/v1'
    stage['packet_spec_hash'] = digest({k:v for k,v in stage.items() if k not in ('run_id','packet_spec_hash','snapshot_hash')})
    stage['snapshot_hash'] = digest({k:v for k,v in stage.items() if k != 'snapshot_hash'})
    return stage


def freeze_tokenizer(version, runtime):
    reference = runtime.get('tokenizer')
    if not reference:
        return None  # Explicit conservative byte bound; never a silent chars/4 estimate.
    if reference.get('source') == 'platform_asset/v1':
        from app.services.packet_tokenizer_assets import resolve_tokenizer_asset
        return resolve_tokenizer_asset(reference)
    if not version.get('bundle_root_path'):
        raise ValueError('packet_tokenizer_bundle_required')
    root = Path(version['bundle_root_path']).resolve()
    path = (root / reference['bundle_path']).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError('packet_tokenizer_bundle_invalid')
    import hashlib
    if hashlib.sha256(path.read_bytes()).hexdigest() != reference['sha256']:
        raise ValueError('packet_tokenizer_hash_invalid')
    return dict(path=str(path), sha256=reference['sha256'])


def resolve_target(snapshot, *, run_id, source_context, settings):
    from app.core.database import get_conn
    from app.services.llm_registry_service import resolve_provider_for_model_name
    from app.services.patient_record_models import SKILL_RUN_TASK
    from app.services.patient_record_run_context import start_run_context
    from app.services.patient_record_processing import processing_policy
    from app.services.patient_record_identity import _authorize_transmission
    from app.llm.registry_runtime import ChatCompletionTarget
    with get_conn() as conn:
        start_run_context(conn, run_id)
        target = resolve_provider_for_model_name(conn, model_name=snapshot['route_identity']['model_id'], task_name=SKILL_RUN_TASK)
        policy = processing_policy(conn)
    if route_identity(target) != snapshot['route_identity']:
        raise ValueError('packet_frozen_route_changed')
    from app.services.packet_v2_capacity import freeze_capacity
    if freeze_capacity(target, snapshot['runtime_config']) != snapshot['capacity_contract']:
        raise ValueError('packet_frozen_capacity_changed')
    _authorize_transmission(policy, 'model', target.api_base)
    return ChatCompletionTarget(settings=settings, task_name=SKILL_RUN_TASK,
        source_context=dict(source_context or {}, general_run_id=run_id, run_id=run_id),
        model_name=target.model_name, api_base=target.api_base, api_key=target.api_key, registry_mode='true',
        resolved=target, exact_route=True, qwen36_thinking_mode=snapshot['capacity_contract']['generation_params']['thinking'],
        qwen36_thinking_source='packet_v2_frozen')


def provenance(snapshot, check_id, basis, *, origin='model', completed=True):
    policy = snapshot['judgement_policy']
    cfg = policy['checks'][check_id]
    rules = [b['rule_id'] for b in basis if b.get('role') == 'local_rule_original' and b.get('rule_id') in cfg['rule_refs']]
    refs = [b['source_ref'] for b in basis if b.get('role') == 'reference_original']
    general = bool(cfg['general_policy_topic_refs']) and origin != 'host_scope' and completed
    modes = int(bool(rules) or origin == 'host_scope') + int(bool(refs)) + int(general)
    mode = 'mixed' if modes > 1 else 'authored_rule' if rules or origin == 'host_scope' else 'bound_reference' if refs else 'model_general'
    return dict(judgement_policy_ref=dict(policy_id=policy['policy_id'], policy_version=policy['policy_version'],
        skill_version_id=snapshot['skill_version_id'], policy_hash=digest(policy)),
        local_policy_state=cfg['local_policy_state'], general_policy_topic_refs=deepcopy(cfg['general_policy_topic_refs']),
        basis_mode=mode if completed else None, rule_refs=sorted(set(rules)), reference_refs=sorted(set(refs)),
        policy_notice=NOTICE if general else '', policy_applied=bool(completed))


def combinations_for(answer_contract, check_id, shape):
    return deepcopy(answer_contract['allowed_combinations_by_shape'].get(shape, {}).get(check_id,
        answer_contract['allowed_combinations'][check_id]))


def normalize_label(answer_contract, value):
    """Accept only exact frozen codes or aliases; never interpret prose."""
    if not isinstance(value, str):
        return None
    codes = {code for scopes in answer_contract['allowed_combinations'].values()
        for labels in scopes.values() for code in labels}
    codes.update(answer_contract['label_aliases'].values())
    return value if value in codes else answer_contract['label_aliases'].get(value)
