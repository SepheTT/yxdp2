"""Per-prescription host contract; evidence delivery and frozen policy constraints.

The S3 binding must build deliveries from the actual downstream prompt, after
truncation, using this run's HostReceiptRegistry. Model JSON is never a receipt.
"""
from __future__ import annotations
from app.services.ppi_review_content import content_at_least

from copy import deepcopy
from dataclasses import dataclass
import json
import re
from jsonschema import Draft202012Validator

from app.services.ppi_review_content import (load_content, prescription_partner_presence,
                                           host_not_applicable_checks, clopidogrel_medication_ids,
                                           clinical_policy_facts)

VERDICTS = frozenset({"合理", "不合理", "需人工"})
ASSESSABILITIES = frozenset({"checked", "missing", "not_applicable", "not_checked"})
CLINICAL_FIELDS = frozenset({"diagnoses", "age", "gender"})
DRUG_FIELDS = frozenset({"raw_name", "specification", "quantity", "packaging", "dose",
                         "frequency", "route", "duration", "diluent", "infusion_minutes",
                         "reconstitution_elapsed_hours"})
ALL_DRUG_CHECKS = frozenset({"duplicate", "ddi_clopidogrel", "ddi_other", "diluent_admin"})
ALWAYS_APPLICABLE = frozenset({"indication", "drug_choice", "dose", "frequency", "route", "duration"})
CHECK_FIELDS = frozenset({"check_key", "issue_type", "assessability", "verdict", "reason",
                          "recommendation", "medication_ids", "fact_refs", "basis", "gap_reason",
                          "conflict"})
REQUIRED_CHECK_FIELDS = CHECK_FIELDS - {"gap_reason", "conflict", "issue_type", "recommendation", "basis"}
# Keep the published workflow's shallow transport shape unchanged. The nested
# contract is delivered by the host at invocation, including for frozen assets.
RESULT_SCHEMA = {'type': 'object', 'properties': {
    'item_key': {'type': 'string'}, 'checks_json': {'type': 'string'}},
    'required': ['item_key', 'checks_json']}
TEXT_RUNAWAY_GUARD_CHARS = 2000
TEXT_TRUNCATION_MARKER = '（已截断）'


def _claim_schema(reference, *, compact=False):
    return {'type': 'object', 'additionalProperties': False,
            'required': [reference] if compact else [reference, 'quote'], 'properties': {
                reference: {'type': 'string'}, 'quote': {'type': 'string', 'minLength': 1}}}


def model_result_schema(*, legacy=False, content_version="v1"):
    """One syntax owner for the host prompt and validation; no clinical truth."""
    properties = {
        'check_key': {'type': 'string', 'enum': [c['check_key'] for c in load_content()['checks']]},
        'issue_type': {'type': 'string', 'description': '必须等于本项check_key'},
        'assessability': {'type': 'string', 'enum': sorted(ASSESSABILITIES)},
        'verdict': {'type': 'string', 'enum': sorted(VERDICTS)},
        'reason': {'type': 'string'},
        'recommendation': {'type': 'string'},
        'medication_ids': {'type': 'array', 'maxItems': 100, 'items': {'type': 'string'}},
        # Claim shapes are checked separately: bad evidence downgrades a check
        # rather than converting the entire prescription into protocol failure.
        'fact_refs': {'type': 'array', 'maxItems': 100, 'items': _claim_schema('ref_id', compact=True),
                      'description': 'quote是本处方单元格值的原文子串；引用无效则本检查降为需人工'},
        'basis': {'type': 'array', 'maxItems': 100, 'items': _claim_schema('source_ref'),
                  'description': 'quote来自本项实际交付原文；引用无效则本检查降为需人工'},
        'gap_reason': {'type': 'string'}, 'conflict': {'type': 'boolean'},
    }
    check = {'type': 'object', 'additionalProperties': False,
             'required': sorted(REQUIRED_CHECK_FIELDS - {'medication_ids'}), 'properties': properties}
    envelope = {'checks': {'type': 'array', 'maxItems': 20, 'items': check}}
    if legacy:
        # Read frozen responses unchanged; explicit legacy locators/quotes still
        # undergo identity and coverage checks. New generation never emits them.
        envelope['item_key'] = {'type': 'string'}
    else:
        for name in ('issue_type', 'medication_ids'):
            properties.pop(name)
        properties['fact_refs']['items']['properties'].pop('quote')
        properties['fact_refs']['description'] = '仅引用本处方[F编号]；宿主绑定原单元格，编号无效降为需人工'
    if content_at_least(content_version, 3):
        properties.pop('fact_refs', None)
        check['required'] = ['check_key', 'verdict']
        properties['basis']['description'] = '不合理须引用本处方交付的文档、页码及原文；宿主解析出处'
    if content_at_least(content_version, 4):
        envelope['checks'].pop('maxItems', None)
        for field in properties.values():
            field.pop('maxItems', None)
    return {'type': 'object', 'additionalProperties': False,
            'required': ['checks'], 'properties': envelope}


def table_review_result_prompt(content_version="v1"):
    """Generated at the host boundary, without changing frozen skill hashes."""
    if content_at_least(content_version, 3):
        return '\n[处方初评宿主契约]\n' + json.dumps(model_result_schema(content_version=content_version), ensure_ascii=False) + (
            '\n直接返回checks数组对象。逐维度作判断，维度为check_key，判定为verdict，说明为reason。'
            '宿主附诊断、全部药品行、年龄和供药天数，无需输出事实编号或选择事实。'
            '仅有两条硬规则：不合理必须有本次本处方交付指南原文支持（basis出处及quote）；'
            '宿主确定性事实与规则以宿主为准，模型冲突只记录。合理可基于处方事实。'
            '指南出处可用本项[G编号]或source_ref；文档、页码由宿主附上。'
            '真正必要数据不足或判断未完成时说明缺口并判需人工。'
            '不要推测院外用药，不要断言宿主未记录的药品或诊断已存在。'
            '宿主已标记不适用的维度可省略。reason和recommendation超长仅截断并标记。')
    return '\n[处方初评宿主契约]\n' + json.dumps(model_result_schema(), ensure_ascii=False) + (
        '\n直接返回checks数组对象，不用checks_json字符串、不嵌套JSON字符串、不写代码围栏。'
        '此宿主契约优先于旧模板的checks_json传输说明。check_key不得重复；不输出item_key、issue_type、medication_ids。'
        '仅使用结构中的字段，gap_reason可省略或写字符串，conflict可省略或写布尔值，不写null。'
        '质量与完整性优先；reason应清晰、不重复，说明使用的处方事实和已交付证据及其如何支持结论。'
        '不合理和需人工须提供足够细节供药师核实问题、推理、依据或缺口；不得为简短牺牲必要内容。'
        'recommendation按核实或处理需要填写，无建议时可省略或为空字符串。'
        'reason和recommendation通常无需超过2000字；这只是防止失控重复的软性指引，宿主超长时仅附（已截断）标记截断，不因长度拒绝本项。'
        '省略无内容的basis、gap_reason、conflict；'
        '空数组允许，必要事实绑定仍不可省略。'
        'fact_refs只选本维度必要单元格，不复制全部处方事实；避免重复引用同一指南。'
        'quote取足以支持判断的必要原文子串，不摘录无关整段；reason须保留问题、关键事实与指南依据的推理关系，不重复整份处方。'
        '必须覆盖宿主未标记不适用的全部维度，漏项由宿主标为未检查、需人工。'
        '药品覆盖由宿主确定：单PPI检查只需PPI行；重复、ddi_other、适用的溶媒须用fact_refs覆盖同处方全部药名单元格；'
        'ddi_clopidogrel只须绑定PPI和氯吡格雷药名，不要求无关药品。遵守本项宿主必需药名编号列表。'
        'fact_refs仅返回{ref_id:本处方[F编号]}，不要重复quote；宿主按ref_id绑定原单元格。'
        '宿主标记不适用的维度省略，由宿主按药品列表、PPI途径和年龄补齐，模型不得改为missing；不得推测院外或其他处方药物。'
        '每项须绑定本处方fact_refs；适应证checked须绑定诊断；剂量、频次、途径、药物选择checked须绑定对应药品字段；儿童检查checked须绑定年龄。'
        '疗程checked须绑定supply_days.input_refs全部输入；供药天数不等于实际服药或总疗程。'
        '只有不合理必须有本项已交付且原文匹配的basis；查不到写依据未核实并需人工。'
        '逐维度主动检查指南支持的不合理：事实与本项交付指南明确冲突时必须判不合理，并绑定事实及basis；'
        '不得为了简短省略不合理问题、推理或支撑依据，也不得改成合理或需人工来节省输出。'
        '合理可基于本处方事实，无指南时basis省略或为空，宿主标记未引用指南；不得编造依据。'
        '真正需人工限于必要数据缺失、诊断含糊、指南冲突、拟判不合理但依据未核实，须写明缺口；'
        '事实完整、已检查且未发现不合理时，不得仅因没有指南引用判需人工。'
        '指南按[G1]、[G2]编号；basis使用{"source_ref":"[G1]","quote":"该编号原文中足以支持本项判断的子串"}，'
        '宿主将本项编号映射到真实receipt；也可复制同段source_ref。编号只在本处方有效；'
        '不得引用其他编号、目录、模型记忆或未交付原文。不要返回used_source_refs外层包装。'
        '适应证、药物选择、剂量、频次、途径、疗程不得用not_applicable跳过。'
        '其他维度not_applicable须有非空reason及事实绑定，verdict为合理；missing/not_checked或指南冲突需人工。'
        '宿主校验只证明格式与引用，不代表临床判断已被药师批准。')


class TableReviewProtocolError(ValueError):
    """Unusable model envelope is technical failure, not a clinical verdict."""

    def __init__(self, code, *, path='/', diagnostics=None):
        super().__init__(code)
        self.diagnostics = diagnostics if diagnostics is not None else [{'code': code, 'path': path}]


def _syntax_diagnostics(value, schema, *, downgrade_claims=False):
    diagnostics = []
    for error in Draft202012Validator(schema).iter_errors(value):
        parts = list(error.absolute_path)
        if downgrade_claims and len(parts) > 3 and parts[0] == 'checks' and parts[2] in {'fact_refs', 'basis'}:
            continue
        # Schema-owned property names and numeric offsets only. Never emit
        # ValidationError.message, instance values or unrecognized object keys.
        path = ''.join('/' + str(p) for p in error.absolute_path
                                if isinstance(p, int) or p in CHECK_FIELDS | {'item_key', 'checks', 'checks_json'})
        if error.validator == 'required':
            for name in error.validator_value:
                if name not in error.instance:
                    diagnostics.append({'code': 'required', 'path': path + '/' + name})
        else:
            diagnostics.append({'code': error.validator, 'path': path or '/'})
        if len(diagnostics) >= 64:
            break
    return diagnostics[:64]


def decode_table_review_result(result, *, content_version="v1"):
    if content_at_least(content_version, 3):
        from app.services.ppi_io_control import repair_result_structure
        repaired = repair_result_structure(result)
        if isinstance(repaired, dict) and isinstance(repaired.get("checks"), list):
            return repaired
    if isinstance(result, dict) and 'checks' in result:
        schema = {'type': 'object', 'additionalProperties': False,
                  'required': ['checks'], 'properties': {
                      'item_key': {'type': 'string'}, 'checks': {'type': 'array', 'maxItems': 20}}}
        diagnostics = _syntax_diagnostics(result, schema)
        if diagnostics:
            raise TableReviewProtocolError('result_envelope_invalid', diagnostics=diagnostics)
        return result
    schema = deepcopy(RESULT_SCHEMA)
    schema['additionalProperties'] = False
    diagnostics = _syntax_diagnostics(result, schema)
    if diagnostics:
        raise TableReviewProtocolError('result_envelope_invalid', diagnostics=diagnostics)
    try:
        checks = json.loads(result['checks_json'])
    except (ValueError, RecursionError):
        raise TableReviewProtocolError('checks_json_invalid', path='/checks_json') from None
    return {'item_key': result['item_key'], 'checks': checks}


def _normalized(text: str) -> str:
    return " ".join(text.split())


@dataclass(frozen=True)
class GuidelineDelivery:
    run_id: str
    item_key: str
    registry_id: str
    source_ref: str
    text: str
    citation_id: str = ''


def bind_guideline_delivery(*, registry, run_id: str, item_key: str,
                            source_ref: str, delivered_text: str,
                            allowed_document_ids: frozenset[str], citation_id: str = '', generic: bool = False) -> GuidelineDelivery:
    """Host-only; catalogue entries/parent context cannot extend a receipt."""
    receipt = registry.get(source_ref)
    if (not run_id or not item_key or registry.run_id != run_id or receipt is None
            or receipt.registry_id != registry.registry_id
            or receipt.origin_run_id != run_id or receipt.runtime_owner != "workflow"
            or receipt.document_id not in allowed_document_ids
            or receipt.retrieval_tier != "canonical"
            or not receipt.parse_run_id or not receipt.projection_id
            or not receipt.page_no or not receipt.excerpt
            or (not generic and receipt.document_name in load_content()["excluded_sources"])):
        raise TableReviewProtocolError("guideline_receipt_identity_invalid")
    if (not isinstance(delivered_text, str) or not delivered_text.strip()
            or _normalized(delivered_text) not in _normalized(receipt.excerpt)):
        raise TableReviewProtocolError("guideline_delivery_outside_receipt")
    return GuidelineDelivery(run_id, item_key, registry.registry_id, source_ref, delivered_text, citation_id)


def render_guideline_passages(*, registry, run_id, item_key, hits, allowed_document_ids, max_chars, generic=False):
    """Label only returned, receipt-covered text; truncate between whole entries.

    The exact JSON objects rendered here are checked again in the final judge
    prompt. Receipt catalog tails and retrieved-but-discarded hits are excluded.
    """
    passages = []
    for hit in hits:
        ref, text = hit['source_ref'], hit['excerpt']
        try:
            bind_guideline_delivery(registry=registry, run_id=run_id, item_key=item_key,
                source_ref=ref, delivered_text=text, allowed_document_ids=allowed_document_ids, generic=generic)
        except TableReviewProtocolError:
            continue
        receipt = registry.get(ref)
        entry = {'citation_id': f'[G{len(passages) + 1}]', 'source_ref': ref,
                 'document_name': receipt.document_name, 'page_no': receipt.page_no, 'excerpt': text,
                 **({"delivery_notice": "（已截断）"} if hit.get('truncated') else {})}
        if len(json.dumps(passages + [entry], ensure_ascii=False)) > max_chars:
            break
        passages.append(entry)
    return tuple(passages), json.dumps(passages, ensure_ascii=False)


def build_judgement_material(prescription: dict) -> dict:
    """Only clinical facts; keep *all* same-prescription medications, no IDs/names of people."""
    refs = {key: deepcopy(ref) for key, ref in prescription["cell_refs"].items()
            if ref["field"] in CLINICAL_FIELDS}
    drugs = []
    for drug in prescription["medications"]:
        drug_refs = {key: deepcopy(ref) for key, ref in drug["cell_refs"].items() if key in DRUG_FIELDS}
        refs.update({ref["ref_id"]: ref for ref in drug_refs.values()})
        drugs.append({"medication_id": drug["medication_id"],
                      "fields": {k: v for k, v in drug["fields"].items() if k in DRUG_FIELDS},
                      "cell_refs": drug_refs, "drug_identity": deepcopy(drug["drug_identity"]),
                      "supply_days": deepcopy(drug["supply_days"])})
    # Coordinates/file identities are necessary for fact binding; all_cells are not delivered.
    return {"item_key": prescription["item_key"],
            "fields": {k: v for k, v in prescription["fields"].items() if k in CLINICAL_FIELDS},
            "medications": drugs, "cell_refs": refs,
            "ppi_medication_ids": list(prescription["ppi_medication_ids"])}


def compact_judgement_material(prescription):
    """Short per-item fact locators; host alone retains source coordinates/IDs."""
    material = build_judgement_material(prescription)
    aliases = {ref['ref_id']: f'[F{i}]' for i, ref in enumerate(material['cell_refs'].values(), 1)}
    material['cell_refs'] = {aliases[ref['ref_id']]: {'ref_id': aliases[ref['ref_id']],
        'field': ref['field'], 'value': ref['value']} for ref in material['cell_refs'].values()}
    for drug in material['medications']:
        drug['cell_refs'] = {field: {'ref_id': aliases[ref['ref_id']], 'field': ref['field'],
                                    'value': ref['value']} for field, ref in drug['cell_refs'].items()}
        drug['supply_days']['input_refs'] = [aliases[ref] for ref in drug['supply_days']['input_refs']]
    return material


def required_medication_ids(prescription, key):
    ppi_ids = set(prescription['ppi_medication_ids'])
    if key == 'ddi_clopidogrel':
        return ppi_ids | clopidogrel_medication_ids(prescription)
    if key in ALL_DRUG_CHECKS:
        return {d['medication_id'] for d in prescription['medications']}
    return ppi_ids


def validate_table_review_result(prescription: dict, model_result: dict, *, run_id: str,
                                 registry, deliveries: tuple[GuidelineDelivery, ...],
                                 allowed_document_ids: frozenset[str], content_version='v1') -> dict:
    from app.services.ppi_reason_cleanup import clean_result
    # All evidence, facts, clinical policies and verdict aggregation precede
    # presentation cleanup. An empty cleaned reason never downgrades a check.
    return clean_result(_validate_table_review_result(prescription, model_result,
        run_id=run_id, registry=registry, deliveries=deliveries,
        allowed_document_ids=allowed_document_ids, content_version=content_version))


def _validate_table_review_result(prescription: dict, model_result: dict, *, run_id: str,
                                 registry, deliveries: tuple[GuidelineDelivery, ...],
                                 allowed_document_ids: frozenset[str], content_version='v1') -> dict:
    """Invalid claims downgrade a check; malformed protocol raises item failure."""
    if prescription["status"] != "ready":
        raise TableReviewProtocolError("prescription_structure_blocked")
    output = {"schema_version": "table-review-result/v1", "run_id": run_id,
              "item_key": prescription["item_key"], "review_kind": "model_preliminary",
              "pharmacist_review_status": "pending", "verdict": None, "assessability": None,
              "checklist_version": load_content(content_version)["checklist_version"],
              "medications": deepcopy(prescription["medications"]), "checks": []}
    if not prescription["ppi_medication_ids"]:
        output["execution_status"] = "skipped_no_ppi"
        return output
    if content_at_least(content_version, 3):
        from app.services.ppi_io_control import validate_io_result
        return validate_io_result(prescription, model_result, output=output, run_id=run_id,
            registry=registry, deliveries=deliveries, allowed_document_ids=allowed_document_ids, content_version=content_version)
    legacy = isinstance(model_result, dict) and ('item_key' in model_result or (
        isinstance(model_result.get('checks'), list) and any(
            'medication_ids' in c or 'issue_type' in c for c in model_result['checks'] if isinstance(c, dict))))
    diagnostics = _syntax_diagnostics(model_result, model_result_schema(legacy=legacy),
                                      downgrade_claims=True)
    if diagnostics:
        raise TableReviewProtocolError("result_protocol_invalid", diagnostics=diagnostics)
    if model_result.get("item_key", prescription["item_key"]) != prescription["item_key"]:
        raise TableReviewProtocolError("item_key_mismatch", path="/item_key")
    content = load_content(content_version)
    policy_facts = clinical_policy_facts(prescription, content_version)
    if policy_facts:
        output['institution_policy_facts'] = policy_facts
    by_key = {}
    diagnostics = []
    for index, check in enumerate(model_result["checks"]):
        if check["check_key"] in by_key:
            diagnostics.append({"code": "duplicate_check_key", "path": f"/checks/{index}/check_key"})
        if check.get("issue_type", check["check_key"]) != check["check_key"]:
            diagnostics.append({"code": "issue_type_mismatch", "path": f"/checks/{index}/issue_type"})
        by_key[check["check_key"]] = {"issue_type": check["check_key"], "recommendation": "", "basis": [], **check}
    if diagnostics:
        raise TableReviewProtocolError("check_protocol_invalid", diagnostics=diagnostics)
    material = build_judgement_material(prescription)
    facts = material["cell_refs"]
    fact_aliases = {f"[F{i}]": ref for i, ref in enumerate(facts.values(), 1)}
    med_ids = {d["medication_id"] for d in prescription["medications"]}
    ppi_ids = set(prescription["ppi_medication_ids"])
    served = {}
    citation_refs = {}
    for delivery in deliveries:
        if not isinstance(delivery, GuidelineDelivery):
            raise TableReviewProtocolError("delivery_must_be_host_bound")
        # Recheck the current host registry rather than trusting a stored object.
        try:
            checked = bind_guideline_delivery(registry=registry, run_id=run_id,
                item_key=prescription["item_key"], source_ref=delivery.source_ref,
                delivered_text=delivery.text, allowed_document_ids=allowed_document_ids,
                citation_id=delivery.citation_id)
        except TableReviewProtocolError:
            continue
        if delivery == checked:
            served.setdefault(delivery.source_ref, []).append(delivery.text)
            if delivery.citation_id:
                citation_refs.setdefault(delivery.citation_id, set()).add(delivery.source_ref)
    partner_presence = prescription_partner_presence(prescription)
    host_na = host_not_applicable_checks(prescription)
    for specification in content["checks"]:
        key = specification["check_key"]
        candidate = by_key.get(key)
        if key in host_na:
            output['checks'].append({'check_key': key, 'issue_type': key,
                'assessability': 'not_applicable', 'verdict': '合理',
                'recommendation': '', 'medication_ids': sorted(med_ids),
                'basis': [], 'basis_status': '未引用指南', 'gap_reasons': [],
                **host_na[key]})
            continue
        if candidate is None:
            output["checks"].append({"check_key": key, "issue_type": key,
                "assessability": "not_checked", "verdict": "需人工", "reason": "必要维度未检查",
                "recommendation": "补充该维度判断", "medication_ids": [], "fact_refs": [],
                "basis": [], "basis_status": "未引用指南", "gap_reasons": ["required_check_missing"]})
            continue
        reasons = []
        if not candidate["reason"].strip():
            reasons.append("reason_missing")
        required_ids = required_medication_ids(prescription, key)
        candidate.setdefault('medication_ids', sorted(required_ids))
        ids = set(candidate['medication_ids'])
        if not ids <= med_ids or not ppi_ids <= ids:
            reasons.append("medication_membership_or_coverage_invalid")
        if key in ALL_DRUG_CHECKS and not required_ids <= ids:
            reasons.append("same_prescription_drugs_not_covered")
        fact_bindings = []
        for claim in candidate["fact_refs"]:
            if not Draft202012Validator(_claim_schema('ref_id', compact=True)).is_valid(claim):
                reasons.append("fact_claim_invalid")
                continue
            ref = (facts.get(claim["ref_id"]) or fact_aliases.get(claim["ref_id"])) if isinstance(claim["ref_id"], str) else None
            quote = claim.get("quote", ref["value"] if ref else "")
            if (ref is None or not isinstance(quote, str) or not quote.strip()
                    or quote not in ref["value"]):
                reasons.append("fact_not_in_prescription")
            else:
                fact_bindings.append(deepcopy(ref))
        if not fact_bindings:
            reasons.append("fact_binding_missing")
        bound_fields = {r["field"] for r in fact_bindings}
        required_drug_fields = {"dose": "dose", "frequency": "frequency", "route": "route",
                               "drug_choice": "raw_name"}
        if candidate["assessability"] == "checked":
            required_field = required_drug_fields.get(key)
            if required_field:
                for drug in prescription["medications"]:
                    if drug["medication_id"] in ppi_ids:
                        ref = drug["cell_refs"].get(required_field)
                        if not ref or ref["ref_id"] not in {r["ref_id"] for r in fact_bindings}:
                            reasons.append("dimension_fact_binding_missing")
            if key == "pediatric_special" and "age" not in bound_fields:
                reasons.append("age_fact_binding_missing")
        if key in ALL_DRUG_CHECKS:
            bound_ids = {r["ref_id"] for r in fact_bindings}
            if not all(d["cell_refs"]["raw_name"]["ref_id"] in bound_ids
                       for d in prescription["medications"] if d['medication_id'] in required_ids):
                reasons.append("same_prescription_drug_facts_not_bound")
        if key == "indication":
            if not prescription["fields"].get("diagnoses"):
                reasons.append("diagnosis_missing")
            if candidate["assessability"] == "not_applicable":
                reasons.append("indication_must_be_assessed")
            if candidate["assessability"] == "checked" and not any(r["field"] == "diagnoses" for r in fact_bindings):
                reasons.append("diagnosis_fact_binding_missing")
            if policy_facts and policy_facts['required_verdict']:
                # Do not promote a reasonable model answer using its unrelated
                # citations. Only a model's evidence-backed negative may pass.
                if candidate['verdict'] != '不合理':
                    reasons.append('institution_policy_requires_unreasonable_assessment')
                if 'pci_without_antiplatelet' in policy_facts['triggered_rules']:
                    if not all(d['cell_refs']['raw_name']['ref_id'] in {r['ref_id'] for r in fact_bindings}
                               for d in prescription['medications']):
                        reasons.append('policy_partner_drug_facts_not_bound')
        basis = []
        for claim in candidate["basis"]:
            if (not Draft202012Validator(_claim_schema('source_ref')).is_valid(claim)
                    or not claim["quote"].strip()):
                reasons.append("basis_claim_invalid")
                continue
            ref, quote = claim["source_ref"], claim["quote"]
            mapped = citation_refs.get(ref, set())
            if len(mapped) == 1:
                ref = next(iter(mapped))
            if not any(_normalized(quote) in _normalized(text) for text in served.get(ref, [])):
                reasons.append("basis_not_delivered_this_item")
                continue
            receipt = registry.get(ref)
            basis.append({"source_ref": ref, "quote": quote,
                          "document_id": receipt.document_id, "document_name": receipt.document_name,
                          "page_no": receipt.page_no, "chunk_id": receipt.chunk_id,
                          "parse_run_id": receipt.parse_run_id, "projection_id": receipt.projection_id,
                          "origin_run_id": receipt.origin_run_id})
        assessment = candidate["assessability"]
        if (key in ALWAYS_APPLICABLE or (key == 'duplicate' and partner_presence[key])) and assessment == "not_applicable":
            reasons.append("required_dimension_not_applicable_invalid")
        if candidate["verdict"] == "不合理" and not basis:
            reasons.append("依据未核实")
        if key == 'indication' and policy_facts and policy_facts['required_verdict'] and not basis:
            reasons.append('依据未核实')
        if key == 'indication' and policy_facts and policy_facts['required_verdict']:
            pattern = content['institution_policy']['indication_list_pattern']
            if not any(re.search(pattern, text, re.I) for texts in served.values() for text in texts):
                reasons.extend(['indication_list_not_delivered', '依据未核实'])
            elif candidate['verdict'] == '不合理' and not any(re.search(pattern, b['quote'], re.I) for b in basis):
                reasons.extend(['indication_list_not_cited', '依据未核实'])
        if assessment in {"missing", "not_checked"}:
            reasons.append(candidate.get("gap_reason") or "necessary_data_or_assessment_missing")
        if assessment == "not_applicable" and candidate["verdict"] != "合理":
            reasons.append("not_applicable_verdict_invalid")
        conflict = candidate.get('conflict', False)
        unsupported_policy_conflict = False
        if conflict and key == 'indication' and policy_facts and policy_facts['required_verdict']:
            # A positive recommendation alone is no contradiction to excluding
            # absent indications. The claim must quote an explicit permission.
            pattern = content['institution_policy']['explicit_allowance_pattern']
            negative = content['institution_policy']['explicit_allowance_negative_pattern']
            conflict = any(re.search(pattern, sentence, re.I) and not re.search(negative, sentence)
                for b in basis for sentence in re.split(r'[。；;]', b['quote'].replace('\n', '')))
            unsupported_policy_conflict = not conflict
        if conflict:
            reasons.append("guideline_conflict_requires_manual")
        if key == "duration" and assessment == "checked":
            for drug in prescription["medications"]:
                if drug["medication_id"] in ppi_ids:
                    supply = drug["supply_days"]
                    if supply["status"] != "computed":
                        reasons.append("supply_days_gap:" + supply["reason"])
                    elif not set(supply["input_refs"]) <= {r["ref_id"] for r in fact_bindings}:
                        reasons.append("supply_days_inputs_not_bound")
            if policy_facts:
                duration = policy_facts['duration_policy']
                if not any(r['field'] == 'diagnoses' for r in fact_bindings):
                    reasons.append('duration_diagnosis_fact_binding_missing')
                if duration['required_verdict']:
                    if candidate['verdict'] != '不合理':
                        reasons.append('institution_duration_requires_unreasonable_assessment')
                    if duration['effective_classification'] == 'acute':
                        valid_course = any(b['document_id'] == content['prescription_quantity_basis']['navigation']['document_id']
                            and re.search(r'(?:第十九条|处方一般不得超过)[\s\S]*(?:7|七)日[\s\S]*(?:3|三)日', b['quote']) for b in basis)
                    else:
                        valid_course = any(re.search(r'(?:溃疡|GERD|食管炎|反流)[\s\S]*(?:疗程|治疗)[\s\S]*周', b['quote'], re.I) for b in basis)
                    if not valid_course:
                        reasons.extend(['duration_limit_basis_not_verified', '依据未核实'])
        checked = {k: deepcopy(v) for k, v in candidate.items() if k not in {"fact_refs", "basis"}}
        if unsupported_policy_conflict:
            checked.update(conflict=False, unsupported_policy_conflict_ignored=True)
        basis_status = "已引用指南" if basis else "未引用指南"
        if '依据未核实' in reasons:
            basis_status = '依据未核实'
        if not basis and (candidate["verdict"] == "不合理" or '依据未核实' in reasons
                          or any(r.startswith("basis_") for r in reasons)):
            basis_status = "依据未核实"
        checked.update(fact_refs=fact_bindings, basis=basis, basis_status=basis_status,
                       gap_reasons=sorted(set(reasons)))
        if reasons:
            checked.update(verdict="需人工", assessability="missing")
            if any(r.startswith("basis_") or r == "依据未核实" for r in reasons):
                checked["reason"] = "依据未核实；" + checked["reason"]
            if 'indication_list_not_delivered' in reasons:
                checked['reason'] += '；缺本次交付的PPI治疗适应证/预防危险因素清单段落（2020指导原则第2、6、9页导航）'
            if 'duration_limit_basis_not_verified' in reasons:
                checked['reason'] += '；缺本次交付的第十九条用量限制或适用疾病疗程上限原文'
        # Presentation guard only, after all evidence/verdict decisions. Keep
        # the raw attempt untouched and never reject an item for text length.
        output["checks"].append(checked)
    verdict = aggregate_prescription_verdict(output["checks"])
    output.update(execution_status="succeeded",
                  verdict=verdict,
                  assessability="missing" if any(c["assessability"] in {"missing", "not_checked"}
                                                 for c in output["checks"]) else "checked")
    return output


def aggregate_prescription_verdict(checks):
    """Aggregate host-validated checks; inapplicable dimensions do not vote."""
    applicable = [c for c in checks if c['assessability'] != 'not_applicable']
    if any(c['verdict'] == '不合理' and c.get('basis') for c in applicable):
        return '不合理'
    if any(c['verdict'] != '合理' or c['assessability'] in {'missing', 'not_checked'}
           or c.get('gap_reasons') or c.get('conflict') for c in applicable):
        return '需人工'
    return '合理'
