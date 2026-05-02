from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional, Union

import yaml
from pydantic import BaseModel

from app.blueprint.parser import parse_blueprint
from app.llm.prompt_loader import load_prompt

from .models import (
    ALLOWED_FACT_NAMES,
    ALLOWED_FACT_PATHS,
    ALLOWED_OPS,
    ALLOWED_REVIEW_TYPES,
    ALLOWED_SECTION_NAMES,
    BlueprintDraft,
    BoundSource,
    IntentTuple,
    SourceSpec,
)
from .registry import get_registry_entry, is_canonical_method_type, nl_authoring_supported_review_types

_MEDICATION_ANALYSIS_TYPE = "medication_analysis_case_review"
_CHART_QC_TYPE = "chart_qc_case_review"

_DOMAIN_VARIANT_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("stroke_medication_review", ("脑卒中", "卒中")),
    ("pneumonia_medication_review", ("肺炎", "社区获得性肺炎", "CAP")),
    ("ppi_medication_review", ("PPI", "ppi", "质子泵")),
    ("antibiotic_medication_review", ("抗菌药", "抗生素")),
)

_PHASE2_METHOD_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("followup_plan", ("随访计划", "随访方案", "出院随访", "复诊计划")),
    ("personalized_medication_plan", ("个体化用药方案", "个体化用药方案制定", "个体化用药")),
    ("insurance_audit", ("医保审核", "医保审查", "医保控费", "医保合规")),
    ("insurance_appeal", ("医保申诉", "申诉材料", "拒付申诉")),
    ("clinical_pathway_review", ("临床路径审查", "临床路径", "路径审查")),
    ("custom_clinical_method", ("自定义临床方法", "自定义方法")),
)

_MEDICATION_ANALYSIS_KEYWORDS = (
    "用药点评",
    "药学点评",
    "用药审查",
    "用药合理性",
    "合理用药",
    "合理性审查",
    "用药分析",
    "全量用药",
    "综合评估",
)

_CHART_QC_STRONG_KEYWORDS = (
    "病历质控",
    "病历质量",
    "病历规范",
    "病历完整性",
    "病历格式",
)

_CHART_QC_FALLBACK_KEYWORDS = (
    "质量",
    "规范",
    "完整性",
    "格式",
)


def _call_generator(
    *,
    context: dict[str, Any],
    llm_invoke: Optional[Callable[..., Any]],
) -> BlueprintDraft:
    prompt = load_prompt("skill_normalizer", "ir_generate")
    raw: Any
    if llm_invoke is None:
        raw = _fallback_generate(context)
    else:
        raw = llm_invoke(prompt=prompt, context=context, output_model=BlueprintDraft)
        if isinstance(raw, tuple):
            raw = raw[0]
    if isinstance(raw, BlueprintDraft):
        return raw
    if isinstance(raw, BaseModel):
        raw = raw.model_dump()
    return BlueprintDraft.model_validate(raw)


def _collect_intent_text(intent: IntentTuple) -> str:
    parts: list[str] = []
    for item in (
        intent.task_goal,
        intent.applicable_population,
        intent.output_requirements,
        intent.evidence_basis,
    ):
        if item:
            parts.append(item)
    for items in (intent.judgment_criteria or [], intent.information_sources or []):
        parts.extend(items)
    return " ".join(parts)


def _match_keywords(text: str, keywords: tuple[str, ...]) -> bool:
    normalized = str(text or "").lower()
    return any(keyword.lower() in normalized for keyword in keywords)


def _infer_domain_variant(text: str) -> Optional[str]:
    for variant, keywords in _DOMAIN_VARIANT_KEYWORDS:
        if _match_keywords(text, keywords):
            return variant
    return None


def _infer_phase2_method_type(text: str) -> Optional[str]:
    for method_type, keywords in _PHASE2_METHOD_KEYWORDS:
        if _match_keywords(text, keywords):
            return method_type
    return None


def _method_payload(
    *,
    method_type: Optional[str],
    review_type_source: str,
    domain_variant: Optional[str] = None,
    legacy_review_type: Optional[str] = None,
    candidate_review_types: Optional[list[str]] = None,
    needs_review_type_confirmation: bool = False,
) -> Dict[str, Any]:
    applicable_review_type = method_type if is_canonical_method_type(method_type) else None
    if domain_variant and domain_variant in set(nl_authoring_supported_review_types()):
        applicable_review_type = domain_variant
    return {
        "method_type": method_type,
        "domain_variant": domain_variant,
        "legacy_review_type": legacy_review_type,
        "applicable_review_type": applicable_review_type,
        "review_type_source": review_type_source,
        "candidate_review_types": list(candidate_review_types or []),
        "needs_review_type_confirmation": needs_review_type_confirmation,
    }


def infer_review_type(
    intent: IntentTuple,
    *,
    applicable_review_type_hint: Optional[str] = None,
) -> Dict[str, Any]:
    if applicable_review_type_hint is not None:
        hint = str(applicable_review_type_hint).strip()
        if hint not in ALLOWED_REVIEW_TYPES:
            raise ValueError("applicable_review_type_not_allowed")
        hint_entry = get_registry_entry(hint)
        if hint_entry and hint_entry.review_type == _CHART_QC_TYPE:
            return _method_payload(
                method_type=_CHART_QC_TYPE,
                review_type_source="author_hint",
                legacy_review_type=_CHART_QC_TYPE,
            )
        if hint_entry and hint_entry.review_type == _MEDICATION_ANALYSIS_TYPE:
            return _method_payload(
                method_type=_MEDICATION_ANALYSIS_TYPE,
                review_type_source="author_hint",
            )
        return _method_payload(
            method_type=hint_entry.method_type if hint_entry else _MEDICATION_ANALYSIS_TYPE,
            domain_variant=hint_entry.domain_variant if hint_entry else hint,
            legacy_review_type=hint_entry.review_type if hint_entry else hint,
            review_type_source="author_hint",
        )

    text = _collect_intent_text(intent)
    if _match_keywords(text, _CHART_QC_STRONG_KEYWORDS):
        return _method_payload(
            method_type=_CHART_QC_TYPE,
            review_type_source="auto_inferred",
            legacy_review_type=_CHART_QC_TYPE,
        )

    phase2_method_type = _infer_phase2_method_type(text)
    if phase2_method_type:
        phase2_entry = get_registry_entry(phase2_method_type)
        return _method_payload(
            method_type=phase2_entry.method_type if phase2_entry else phase2_method_type,
            review_type_source="auto_inferred",
            legacy_review_type=phase2_entry.review_type if phase2_entry else phase2_method_type,
        )

    domain_variant = _infer_domain_variant(text)
    if _match_keywords(text, _MEDICATION_ANALYSIS_KEYWORDS):
        return _method_payload(
            method_type=_MEDICATION_ANALYSIS_TYPE,
            domain_variant=domain_variant,
            legacy_review_type=domain_variant,
            review_type_source="auto_inferred",
        )

    if _match_keywords(text, _CHART_QC_FALLBACK_KEYWORDS):
        return _method_payload(
            method_type=_CHART_QC_TYPE,
            review_type_source="auto_inferred",
            legacy_review_type=_CHART_QC_TYPE,
        )

    candidates: List[str] = []
    if domain_variant:
        candidates.append(domain_variant)

    if candidates:
        return _method_payload(
            method_type=None,
            review_type_source="candidate_pending_confirmation",
            candidate_review_types=candidates,
            needs_review_type_confirmation=True,
        )
    return _method_payload(method_type=None, review_type_source="undetermined")


def _detect_sections(intent: IntentTuple) -> List[str]:
    detected: List[str] = []
    corpus = " ".join(intent.information_sources or [])
    for name in ALLOWED_SECTION_NAMES:
        if name in corpus and name not in detected:
            detected.append(name)
    return detected


def _detect_facts(intent: IntentTuple) -> List[str]:
    detected: List[str] = []
    corpus = _collect_intent_text(intent)
    rule_map = {
        "用药清单": ("用药", "抗菌药", "抗生素", "调脂", "PPI"),
        "检验结果": ("检验", "肾功能", "eGFR", "肌酐"),
        "诊断列表": ("诊断",),
        "卒中分型": ("卒中",),
        "房颤状态": ("房颤",),
        "消化道出血事件": ("消化道出血", "出血"),
    }
    for fact_name, keywords in rule_map.items():
        if fact_name in ALLOWED_FACT_NAMES and _match_keywords(corpus, keywords):
            detected.append(fact_name)
    return detected


def _fallback_generate(context: dict[str, Any]) -> dict[str, Any]:
    intent = IntentTuple.model_validate(context["intent"])
    source = context["source"]
    task_goal = intent.task_goal or "临床方法草稿"
    judge_candidates = intent.judgment_criteria or []
    judge = judge_candidates[0] if judge_candidates else task_goal
    review_meta = infer_review_type(
        intent,
        applicable_review_type_hint=context.get("applicable_review_type_hint"),
    )

    payload = {
        "blueprint_version": "1.0",
        "review_goal": task_goal,
        "applies_to_include": intent.applicable_population or "住院病例",
        "applies_to_exclude": "",
        "clinical_lines": [
            {
                "name": re.sub(r"\s+", " ", task_goal)[:60] or "临床审查主线",
                "judge": judge,
                "applies_when": [],
                "pass_when": [],
                "needs_plan_when": [],
                "issue_when": [],
                "ignore": [],
                "sections_required": _detect_sections(intent),
                "sections_optional": [],
                "facts_required": _detect_facts(intent),
                "facts_optional": [],
                "source_anchor": None if source.get("type") == "clinical_experience" else "source_doc",
            }
        ],
    }
    payload.update(review_meta)
    return payload


def generate(
    intent: IntentTuple,
    source: Union[SourceSpec, BoundSource],
    *,
    llm_invoke: Optional[Callable[..., Any]] = None,
    applicable_review_type_hint: Optional[str] = None,
) -> BlueprintDraft:
    context = {
        "intent": intent.model_dump(),
        "source": source.model_dump(),
        "allowed_section_names": list(ALLOWED_SECTION_NAMES),
        "allowed_fact_names": list(ALLOWED_FACT_NAMES),
        "allowed_fact_paths": list(ALLOWED_FACT_PATHS),
        "allowed_ops": list(ALLOWED_OPS),
        "applicable_review_type_hint": applicable_review_type_hint,
    }
    draft = _call_generator(context=context, llm_invoke=llm_invoke)
    merged = draft.model_dump()
    merged.update(
        infer_review_type(
            intent,
            applicable_review_type_hint=applicable_review_type_hint,
        )
    )
    return BlueprintDraft.model_validate(merged)


def to_blueprint_yaml(draft: BlueprintDraft) -> str:
    payload = {
        "blueprint_version": draft.blueprint_version,
        "review_goal": draft.review_goal,
        "applies_to": {
            "病种": draft.applies_to_include,
            "排除": draft.applies_to_exclude,
        },
        "clinical_lines": [],
    }
    for line in draft.clinical_lines:
        line_payload: dict[str, Any] = {
            "name": line.name,
            "judge": line.judge,
            "pass_when": list(line.pass_when),
            "needs_plan_when": list(line.needs_plan_when),
            "issue_when": list(line.issue_when),
            "ignore": list(line.ignore),
            "需要看的病历部分": {
                "必看": list(line.sections_required),
                "参考": list(line.sections_optional),
            },
            "需要看的结构化事实": {
                "必看": list(line.facts_required),
                "参考": list(line.facts_optional),
            },
        }
        if line.applies_when:
            line_payload["applies_when"] = [
                item if isinstance(item, str) else item.model_dump(exclude_none=True)
                for item in line.applies_when
            ]
        payload["clinical_lines"].append(line_payload)
    return yaml.safe_dump(payload, allow_unicode=True, sort_keys=False)


def to_blueprint_ir(draft: BlueprintDraft):
    return parse_blueprint(to_blueprint_yaml(draft))


__all__ = ["generate", "infer_review_type", "to_blueprint_ir", "to_blueprint_yaml"]
