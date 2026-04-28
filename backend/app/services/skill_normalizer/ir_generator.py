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
    return any(keyword in text for keyword in keywords)


def infer_review_type(
    intent: IntentTuple,
    *,
    applicable_review_type_hint: Optional[str] = None,
) -> Dict[str, Any]:
    if applicable_review_type_hint is not None:
        hint = str(applicable_review_type_hint).strip()
        if hint not in ALLOWED_REVIEW_TYPES:
            raise ValueError("applicable_review_type_not_allowed")
        return {
            "applicable_review_type": hint,
            "review_type_source": "author_hint",
            "candidate_review_types": [],
            "needs_review_type_confirmation": False,
        }

    text = _collect_intent_text(intent)
    if _match_keywords(text, ("病历质控", "质量", "规范", "完整性", "格式")):
        return {
            "applicable_review_type": "chart_qc_case_review",
            "review_type_source": "auto_inferred",
            "candidate_review_types": [],
            "needs_review_type_confirmation": False,
        }
    if _match_keywords(text, ("用药分析", "合理性", "综合评估", "全量用药")):
        return {
            "applicable_review_type": "medication_analysis_case_review",
            "review_type_source": "auto_inferred",
            "candidate_review_types": [],
            "needs_review_type_confirmation": False,
        }

    candidates: List[str] = []
    if _match_keywords(text, ("脑卒中", "卒中")):
        candidates.append("stroke_medication_review")
    if _match_keywords(text, ("肺炎",)):
        candidates.append("pneumonia_medication_review")
    if _match_keywords(text, ("PPI", "质子泵")):
        candidates.append("ppi_medication_review")
    if _match_keywords(text, ("抗菌药", "抗生素")):
        candidates.append("antibiotic_medication_review")

    if candidates:
        return {
            "applicable_review_type": None,
            "review_type_source": "candidate_pending_confirmation",
            "candidate_review_types": candidates,
            "needs_review_type_confirmation": True,
        }
    return {
        "applicable_review_type": None,
        "review_type_source": "undetermined",
        "candidate_review_types": [],
        "needs_review_type_confirmation": False,
    }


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
