from __future__ import annotations

import re
from typing import Any, Callable, List, Optional, Type, TypeVar

from pydantic import BaseModel

from app.llm.prompt_loader import load_prompt

from .models import IntentTuple

ModelT = TypeVar("ModelT", bound=BaseModel)


def _call_structured(
    *,
    prompt_name: str,
    context: dict[str, Any],
    output_model: Type[ModelT],
    llm_invoke: Optional[Callable[..., Any]],
    fallback_factory: Callable[[dict[str, Any]], dict[str, Any]],
) -> ModelT:
    prompt = load_prompt("skill_normalizer", prompt_name)
    raw: Any
    if llm_invoke is None:
        raw = fallback_factory(context)
    else:
        raw = llm_invoke(prompt=prompt, context=context, output_model=output_model)
        if isinstance(raw, tuple):
            raw = raw[0]
    if isinstance(raw, output_model):
        return raw
    if isinstance(raw, BaseModel):
        raw = raw.model_dump()
    return output_model.model_validate(raw)


def _extract_population(text: str) -> Optional[str]:
    patterns = [
        r"(?:对|针对)([^，。；;\n]{2,50}?患者)",
        r"((?:住院|门诊|围手术期|老年|卒中|肺炎)[^，。；;\n]{0,24}?患者)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            return match.group(1).strip()
    return None


def _extract_output_requirement(text: str) -> Optional[str]:
    match = re.search(r"(?:输出|给出|形成)([^。；;\n]{4,120})", text)
    if match:
        return match.group(1).strip("：: ，,")
    return None


def _extract_evidence_basis(text: str) -> Optional[str]:
    match = re.search(r"(?:依据|基于)([^。；;\n]{2,120})", text)
    if match:
        return match.group(1).strip("：: ，,")
    if "经验" in text:
        return "基于临床经验"
    return None


def _extract_judgment_criteria(text: str) -> Optional[List[str]]:
    criteria: List[str] = []
    for fragment in re.split(r"[。；;\n]", text):
        item = fragment.strip(" ，,")
        if not item:
            continue
        if any(token in item for token in ("判断", "检查", "核对", "评估", "审查", "关注", "确认")):
            if item not in criteria:
                criteria.append(item)
    return criteria or None


def _extract_information_sources(text: str) -> Optional[List[str]]:
    sources: List[str] = []
    for section_name in (
        "医嘱单",
        "病程记录",
        "出院小结",
        "护理记录",
        "检验报告",
        "影像报告",
        "入院记录",
    ):
        if section_name in text and section_name not in sources:
            sources.append(section_name)
    return sources or None


def _fallback_parse(context: dict[str, Any]) -> dict[str, Any]:
    text = str(context.get("nl_description") or "").strip()
    if not text:
        return {}

    first_sentence = re.split(r"[。；;\n]", text, maxsplit=1)[0].strip(" ，,")
    return {
        "task_goal": first_sentence or text[:120],
        "applicable_population": _extract_population(text),
        "judgment_criteria": _extract_judgment_criteria(text),
        "information_sources": _extract_information_sources(text),
        "output_requirements": _extract_output_requirement(text),
        "evidence_basis": _extract_evidence_basis(text),
    }


def parse(
    nl_description: str,
    *,
    source_excerpt: Optional[str] = None,
    llm_invoke: Optional[Callable[..., Any]] = None,
) -> IntentTuple:
    context = {
        "nl_description": str(nl_description or "").strip(),
        "source_excerpt": str(source_excerpt or "").strip() or None,
    }
    return _call_structured(
        prompt_name="intent_parse",
        context=context,
        output_model=IntentTuple,
        llm_invoke=llm_invoke,
        fallback_factory=_fallback_parse,
    )


__all__ = ["parse"]
