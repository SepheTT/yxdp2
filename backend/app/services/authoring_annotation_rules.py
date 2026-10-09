"""Fixed rule projection, never a natural-language classifier or new validator.

Callers supply actual, current owner checks. This helper cannot establish ACL,
readiness, operation semantics or a compiler result. Unknown checks stay visible
as unprojected and remain subject to their original owner's generation gate.
"""
from __future__ import annotations

from app.schemas.authoring_annotations import (
    AnalysisSnapshot, CannotDoItem, Location, RuleCheck, RuleParam, content_hash,
)

# Only current codes with a known branch, plus approved form-adapter contracts.
# No matching localized error strings, keywords, model confidence or effect names.
TEMPLATES = {
    'AR_REQUIRED_FIELD': ('请填写「{field_label}」。', '填写后重新核对。'),
    'AR_INPUT_CONTRACT': ('当前选择需要「{required_input}」，请调整输入选择或说明。', '调整选择或说明后重新核对。'),
    'AR_RESOURCE_NOT_READY': ('所选「{resource_label}」当前不可用，请重新选择或待准备完成后核对。', '重新选择或待准备完成后核对。'),
    'AR_CANDIDATE_INVALID': ('「{field_label}」不满足当前{rule_label}，请按提示修改。', '修改后重新核对。'),
    'CD_EMAIL_UNBOUND': ('当前没有可用的所需邮件发送操作。请修改要求，或由管理员接入后重新核对。', '可选择人工发送或由管理员接入所需操作；请自行决定。'),
    'CD_UNCONNECTED_SYSTEM': ('当前没有可用的所需院内取数操作。请提供所需材料，或接入后重新核对。', '可提供所需材料或接入对应操作；请自行决定。'),
}
FORM_CODES = frozenset({
    'form_email_unavailable', 'form_his_unavailable', 'form_binary_directory_dependency',
    'form_table_checks_required', 'form_required_field', 'form_contract_unavailable',
})
TEMPLATES['FORM_OWNER_ISSUE'] = ('{message}', '修改后重新核对。')
CATALOG_CODES = frozenset({
    'catalog_declaration_invalid', 'runtime_adapter_unavailable', 'runtime_tool_unavailable',
    'encounter_input_unavailable', 'material_template_unavailable', 'material_template_required',
    'material_block_unavailable', 'workflow_format_unavailable', 'workflow_node_unavailable',
    'workflow_input_unavailable', 'external_operation_unavailable', 'workflow_skill_unavailable',
    'workflow_resource_unavailable',
})
BRIEF_CODES = {
    'brief_route_changed': ('处理选择', '处理路径合同'),
    'brief_input_not_connected': ('输入', '输入合同'),
    'brief_result_not_connected': ('输出', '结果合同'),
    'brief_source_not_connected': ('输入来源', '来源绑定合同'),
    'brief_check_items_changed': ('检查项', '已确认逐项清单合同'),
}


def location_of(field) -> Location:
    return Location(**field.model_dump(include={'section', 'step_id', 'field_key'}))


def _template(check: RuleCheck):
    if check.code in FORM_CODES and check.owner_ref in {
        'authoring_form_compile_service.operation_requirements', 'authoring_form_compile_service.read_assets',
        'skill_brief.table_check_declaration', 'authoring_form_compile_service.prepare_form', 'skill_brief.make_brief',
    }:
        return 'FORM_OWNER_ISSUE'
    if check.code in TEMPLATES:
        return check.code
    if check.code in CATALOG_CODES and check.owner_ref == 'runtime_capability_catalog_service.validate_catalog_selection':
        return 'AR_CANDIDATE_INVALID'
    if check.code == 'authoring_candidate_shape_invalid' and check.owner_ref == 'general_authoring_session_service.validate_skill_candidate':
        return 'AR_CANDIDATE_INVALID'
    if check.code in BRIEF_CODES and check.owner_ref == 'skill_brief.choice_errors':
        return 'AR_CANDIDATE_INVALID'
    return None


def build_cannot_do_catalog(snapshot: AnalysisSnapshot):
    """Return (proven triggered rules, unknown checks, unavailable checks).

    The inventory is regenerated from this snapshot, never from model ids. An
    unavailable inventory is not proof that a declared capability is absent.
    """
    items, unknown, unavailable = [], [], []
    originals = {location_of(f): f.text for t in snapshot.targets for f in (*t.fields, *t.context)}
    for check in snapshot.platform_snapshot.checks:
        if snapshot.platform_snapshot.status != 'verified' or check.status != 'verified':
            unavailable.append(check)
            continue
        if not check.triggered:
            continue
        key = _template(check)
        if key is None:
            unknown.append(check)
            continue
        # Operations require an explicit confirmed requirement or a validator's
        # exact source span. A catalog's operation effect/label alone is not proof.
        if check.code.startswith('CD_') and not (
                check.requirement_ref and (check.proof == 'confirmed_requirement' or check.span)):
            unknown.append(check)
            continue
        params = {p.name: p.value for p in check.params}
        if check.code == 'AR_REQUIRED_FIELD':
            labels = {'purpose': '用途', 'input': '输入', 'output': '输出'}
            if check.location.section not in labels or originals[check.location].strip() or check.span:
                unknown.append(check)
                continue
            params = {'field_label': labels[check.location.section]}
        if check.code == 'AR_RESOURCE_NOT_READY' and check.resource_access == 'denied':
            params = {'resource_label': '资源'}
        if check.code in BRIEF_CODES:
            field_label, rule_label = BRIEF_CODES[check.code]
            params = dict(field_label=field_label, rule_label=rule_label)
        try:
            for template in TEMPLATES[key]:
                template.format(**params)
        except KeyError:
            # An incomplete owner projection cannot be fixed with a model reason.
            unknown.append(check)
            continue
        # Same rule code can report distinct declarations at a shared form
        # location. Give each owner fact its own rule identity so dedup cannot
        # swallow separate candidate/tool/operation errors.
        identity = check.code if key != 'AR_CANDIDATE_INVALID' else check.code + ':' + content_hash(check)[:12]
        items.append(CannotDoItem(id=identity, scope=check.location,
            predicate_ref=check.owner_ref, fact_hash=content_hash(check), template_key=key,
            params=tuple(RuleParam(name=k, value=v) for k, v in sorted(params.items())), check=check))
    return tuple(items), tuple(unknown), tuple(unavailable)


def render_rule(item: CannotDoItem) -> tuple[str, str]:
    params = {p.name: p.value for p in item.params}
    return tuple(t.format(**params) for t in TEMPLATES[item.template_key])


def checks_from_validator_details(details, *, owner_ref: str, location: Location) -> tuple[RuleCheck, ...]:
    """Adapt structured owner diagnostics. No parsing of legacy messages.

    The caller provides a confirmed form/card location mapping; PR1 has no
    field/card compiler. No quote association is granted by this adapter.
    """
    return tuple(RuleCheck(code=d['code'], owner_ref=owner_ref, location=location,
        triggered=True, params=(RuleParam(name='field_label', value=d['location']),
                                RuleParam(name='rule_label', value=d['rule_label'])))
        for d in details)
