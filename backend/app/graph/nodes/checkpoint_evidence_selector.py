"""Checkpoint-level evidence snippet selection for chart-QC prompts.

This module is intentionally read-only. It narrows prompt input for opted-in
reasoning schemas, but it does not create patient facts, mutate sections, or
decide pass/fail outcomes.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any


DEFAULT_MAX_SNIPPETS_PER_CHECKPOINT = 3
DEFAULT_SNIPPET_WINDOW_CHARS = 520
DEFAULT_MAX_SELECTED_CHARS_PER_BATCH = 4200
DEFAULT_TRACE_MAX_CHARS = 4000
DEFAULT_FULL_SECTION_MAX_CHARS = 6000
DEFAULT_FULL_SECTION_MAX_SECTIONS = 4

_STOP_TERMS = frozenset({
    "准确",
    "病案",
    "病历",
    "代码",
    "符合",
    "及时",
    "记录",
    "进行",
    "情况",
    "全面",
    "确",
    "是否",
    "完整",
    "相关",
    "要求",
    "诊疗",
    "质量",
    "制度",
    "重点",
})
_CORE_TERMS = (
    "入院",
    "出院",
    "诊断",
    "操作",
    "手术",
    "治疗",
    "用药",
    "护理",
    "检验",
    "检查",
    "会诊",
    "输血",
    "查房",
    "交接班",
    "值班",
    "危急值",
    "知情告知",
    "抢救",
    "死亡",
    "疑难病例",
    "病程",
    "首页",
    "病历书写",
    "病历资料",
    "授权",
    "分级",
    "抗菌药物",
    "麻醉",
    "术前",
    "术后",
    "告知",
    "同意书",
    "医嘱",
    "护理记录",
    "体温单",
)


def select_checkpoint_evidence_snippets(
    *,
    unit: dict[str, Any],
    checkpoints: list[dict[str, Any]],
    section_files: list[dict[str, Any]],
    role_map: dict[str, list[str]],
    policy: dict[str, Any] | None,
    fallback_section_texts: str,
) -> dict[str, Any]:
    """Return selected prompt snippets for a checkpoint batch.

    Safety semantics:
    - Disabled or invalid policy returns ``enabled=False`` and leaves callers on
      the existing full-section prompt path.
    - If any checkpoint in a batch misses, the whole batch falls back to the
      existing unit section text. This avoids silently starving one checkpoint
      of context.
    - The function never mutates ``section_files`` or ``unit``.
    """
    normalized_policy = _normalize_policy(policy)
    if not normalized_policy.get("enabled"):
        return {
            "enabled": False,
            "use_selected_evidence": False,
            "prompt_text": "",
            "trace": {"enabled": False},
        }

    target_lanes = normalized_policy.get("applies_to_qc_lanes") or []
    semantic_checkpoints = [
        cp
        for cp in checkpoints
        if _checkpoint_applies(cp, target_lanes)
    ]
    if not semantic_checkpoints:
        return {
            "enabled": True,
            "use_selected_evidence": False,
            "prompt_text": "",
            "trace": {
                "enabled": True,
                "mode": normalized_policy["mode"],
                "fallback_used": False,
                "reason": "no_applicable_checkpoints",
            },
        }

    section_pool = _matching_sections(unit, section_files, role_map)
    by_checkpoint: list[dict[str, Any]] = []
    prompt_blocks: list[str] = []
    total_selected_chars = 0

    for cp in semantic_checkpoints:
        checkpoint_id = str(cp.get("id") or cp.get("rule_code") or "").strip()
        full_section_selector = _checkpoint_full_section_selector(cp)
        evidence_mode = "full_relevant_sections" if full_section_selector else "keyword_window"
        remaining_chars = (
            int(normalized_policy["max_selected_chars_per_batch"])
            - total_selected_chars
        )
        if full_section_selector:
            snippets = _full_section_snippets_for_checkpoint(
                checkpoint=cp,
                section_pool=section_pool,
                role_map=role_map,
                max_sections=_selector_positive_int(
                    full_section_selector.get("max_sections"),
                    DEFAULT_FULL_SECTION_MAX_SECTIONS,
                ),
                max_section_chars=_selector_positive_int(
                    full_section_selector.get("max_section_chars"),
                    DEFAULT_FULL_SECTION_MAX_CHARS,
                ),
                max_selected_chars=remaining_chars,
            )
        else:
            snippets = _snippets_for_checkpoint(
                unit=unit,
                checkpoint=cp,
                section_pool=section_pool,
                role_map=role_map,
                max_snippets=int(normalized_policy["max_snippets_per_checkpoint"]),
                window_chars=int(normalized_policy["snippet_window_chars"]),
                max_selected_chars=remaining_chars,
            )
        total_selected_chars += sum(len(s["text"]) for s in snippets)
        by_checkpoint.append({
            "checkpoint_id": checkpoint_id,
            "evidence_mode": evidence_mode,
            "hit": bool(snippets),
            "snippet_count": len(snippets),
            "section_ids": [s["section_id"] for s in snippets],
            "keywords": [s["keyword"] for s in snippets],
            "selected_chars": sum(len(s["text"]) for s in snippets),
        })
        if snippets:
            prompt_blocks.append(_format_checkpoint_snippets(checkpoint_id, snippets))

    missed = [
        item["checkpoint_id"]
        for item in by_checkpoint
        if not item.get("hit")
    ]
    fallback_used = bool(missed) or not prompt_blocks
    use_selected_evidence = not fallback_used
    trace = {
        "enabled": True,
        "mode": normalized_policy["mode"],
        "fallback_policy": normalized_policy["fallback_policy"],
        "fallback_used": fallback_used,
        "missed_checkpoint_ids": missed,
        "checkpoint_count": len(semantic_checkpoints),
        "hit_count": len(semantic_checkpoints) - len(missed),
        "selected_snippet_count": sum(int(item["snippet_count"]) for item in by_checkpoint),
        "selected_context_chars": total_selected_chars,
        "fallback_context_chars": len(str(fallback_section_texts or "")),
        "by_checkpoint": by_checkpoint,
    }
    trace, trace_truncated = _bound_trace(trace, int(normalized_policy["trace_max_chars"]))
    if trace_truncated:
        trace["truncated"] = True

    return {
        "enabled": True,
        "use_selected_evidence": use_selected_evidence,
        "prompt_text": "\n\n".join(prompt_blocks) if use_selected_evidence else "",
        "trace": trace,
    }


def _normalize_policy(policy: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(policy, dict) or not bool(policy.get("enabled")):
        return {"enabled": False}
    target_lanes = policy.get("applies_to_qc_lanes")
    if not isinstance(target_lanes, list) or not target_lanes:
        target_lanes = ["content_qc", "core_system_qc"]
    return {
        "enabled": True,
        "mode": str(policy.get("mode") or "checkpoint_snippets_v1"),
        "applies_to_qc_lanes": [str(lane) for lane in target_lanes],
        "max_snippets_per_checkpoint": _positive_int(
            policy.get("max_snippets_per_checkpoint"),
            DEFAULT_MAX_SNIPPETS_PER_CHECKPOINT,
        ),
        "snippet_window_chars": _positive_int(
            policy.get("snippet_window_chars"),
            DEFAULT_SNIPPET_WINDOW_CHARS,
        ),
        "max_selected_chars_per_batch": _positive_int(
            policy.get("max_selected_chars_per_batch"),
            DEFAULT_MAX_SELECTED_CHARS_PER_BATCH,
        ),
        "fallback_policy": str(
            policy.get("fallback_policy")
            or "batch_section_text_when_any_checkpoint_misses"
        ),
        "trace_max_chars": _positive_int(
            policy.get("trace_max_chars"),
            DEFAULT_TRACE_MAX_CHARS,
        ),
    }


def _positive_int(raw: Any, default: int) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _checkpoint_applies(checkpoint: dict[str, Any], target_lanes: list[str]) -> bool:
    lane = str(checkpoint.get("qc_lane") or "").strip()
    return bool(lane and lane in set(target_lanes))


def _matching_sections(
    unit: dict[str, Any],
    section_files: list[dict[str, Any]],
    role_map: dict[str, list[str]],
) -> list[dict[str, Any]]:
    wanted_types: set[str] = set()
    wanted_roles: set[str] = set()
    for selector in unit.get("section_selectors") or []:
        if not isinstance(selector, dict):
            continue
        values = [str(v) for v in (selector.get("values") or [])]
        if selector.get("by") == "section_type":
            wanted_types.update(values)
        elif selector.get("by") == "semantic_role":
            wanted_roles.update(values)
    if wanted_roles:
        for section_type, roles in role_map.items():
            if wanted_roles & set(str(role) for role in roles):
                wanted_types.add(str(section_type))

    matched: list[dict[str, Any]] = []
    for index, section in enumerate(section_files):
        if not isinstance(section, dict):
            continue
        section_type = str(section.get("section_type") or "")
        text = str(section.get("text") or "")
        if not text.strip():
            continue
        if wanted_types and section_type not in wanted_types:
            continue
        matched.append({**section, "_selector_index": index})
    if matched or wanted_types:
        return matched
    return [
        {**section, "_selector_index": index}
        for index, section in enumerate(section_files)
        if isinstance(section, dict) and str(section.get("text") or "").strip()
    ]


def _snippets_for_checkpoint(
    *,
    unit: dict[str, Any],
    checkpoint: dict[str, Any],
    section_pool: list[dict[str, Any]],
    role_map: dict[str, list[str]],
    max_snippets: int,
    window_chars: int,
    max_selected_chars: int,
) -> list[dict[str, Any]]:
    if max_selected_chars <= 0:
        return []
    terms = _selector_terms(unit, checkpoint)
    if not terms:
        return []
    snippets: list[dict[str, Any]] = []
    for section in _filter_checkpoint_sections(checkpoint, section_pool, role_map):
        text = str(section.get("text") or "")
        normalized_text = _normalize_for_match(text)
        for term in terms:
            pos = normalized_text.find(_normalize_for_match(term))
            if pos < 0:
                continue
            snippet_text = _window(text, pos, window_chars)
            if not snippet_text.strip():
                continue
            if len(snippet_text) > max_selected_chars:
                snippet_text = snippet_text[:max_selected_chars]
            section_type = str(section.get("section_type") or "")
            section_id = f"{section_type}#{section.get('_selector_index', 0)}"
            snippets.append({
                "checkpoint_id": str(checkpoint.get("id") or checkpoint.get("rule_code") or ""),
                "section_id": section_id,
                "section_type": section_type,
                "keyword": term,
                "text": snippet_text.strip(),
            })
            max_selected_chars -= len(snippet_text)
            break
        if len(snippets) >= max_snippets or max_selected_chars <= 0:
            break
    return snippets


def _checkpoint_full_section_selector(checkpoint: dict[str, Any]) -> dict[str, Any] | None:
    for selector in checkpoint.get("evidence_selectors") or []:
        if not isinstance(selector, dict):
            continue
        selector_type = str(selector.get("type") or "").strip()
        if selector_type == "full_relevant_sections":
            return selector
    return None


def _selector_positive_int(value: Any, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default


def _full_section_snippets_for_checkpoint(
    *,
    checkpoint: dict[str, Any],
    section_pool: list[dict[str, Any]],
    role_map: dict[str, list[str]],
    max_sections: int,
    max_section_chars: int,
    max_selected_chars: int,
) -> list[dict[str, Any]]:
    if max_selected_chars <= 0:
        return []
    snippets: list[dict[str, Any]] = []
    for section in _filter_checkpoint_sections(checkpoint, section_pool, role_map):
        text = str(section.get("text") or "").strip()
        if not text:
            continue
        selected_text = text[: min(max_section_chars, max_selected_chars)]
        if len(text) > len(selected_text):
            selected_text = selected_text.rstrip() + "\n……（文书过长，已按 full_relevant_sections 截断）"
        if not selected_text.strip():
            continue
        section_type = str(section.get("section_type") or "")
        section_id = f"{section_type}#{section.get('_selector_index', 0)}"
        snippets.append({
            "checkpoint_id": str(checkpoint.get("id") or checkpoint.get("rule_code") or ""),
            "section_id": section_id,
            "section_type": section_type,
            "keyword": "full_section",
            "text": selected_text.strip(),
        })
        max_selected_chars -= len(selected_text)
        if len(snippets) >= max_sections or max_selected_chars <= 0:
            break
    return snippets


def _filter_checkpoint_sections(
    checkpoint: dict[str, Any],
    section_pool: list[dict[str, Any]],
    role_map: dict[str, list[str]],
) -> list[dict[str, Any]]:
    selector_types: set[str] = set()
    selector_roles: set[str] = set()
    for selector in checkpoint.get("evidence_selectors") or []:
        if not isinstance(selector, dict):
            continue
        selector_types.update(str(v) for v in (selector.get("section_types") or []))
        selector_roles.update(str(v) for v in (selector.get("section_roles") or []))
    if selector_roles:
        for section_type, roles in role_map.items():
            if selector_roles & set(str(role) for role in roles):
                selector_types.add(str(section_type))
    if not selector_types:
        return section_pool
    return [
        section
        for section in section_pool
        if str(section.get("section_type") or "") in selector_types
    ]


def _selector_terms(unit: dict[str, Any], checkpoint: dict[str, Any]) -> list[str]:
    terms: list[str] = []
    for selector in checkpoint.get("evidence_selectors") or []:
        if not isinstance(selector, dict):
            continue
        terms.extend(str(v) for v in (selector.get("keywords") or []))
    if not terms:
        for key in ("rule_group_name", "rule_name", "trigger_condition", "check"):
            terms.extend(_terms_from_text(checkpoint.get(key) or unit.get(key) or ""))

    cleaned: list[str] = []
    seen: set[str] = set()
    for term in terms:
        normalized = _normalize_for_match(term)
        if len(normalized) < 2 or normalized in _STOP_TERMS or normalized in seen:
            continue
        seen.add(normalized)
        cleaned.append(str(term).strip())
    return cleaned[:24]


def _terms_from_text(value: Any) -> list[str]:
    text = _normalize_for_match(value)
    terms: list[str] = []
    for term in _CORE_TERMS:
        if _normalize_for_match(term) in text:
            terms.append(term)
    for token in re.split(r"[，。、；;：:（）()\[\]【】\s/]+", text):
        token = token.strip()
        if 2 <= len(token) <= 8 and token not in _STOP_TERMS and not re.fullmatch(r"[0-9.]+", token):
            terms.append(token)
    for match in re.finditer(
        r"([\u4e00-\u9fff]{2,8})(记录|报告|医嘱|同意书|制度|管理|查房|会诊|护理|检验|检查|手术|操作)",
        text,
    ):
        terms.append(match.group(0))
        terms.append(match.group(1))
    return terms


def _normalize_for_match(value: Any) -> str:
    return unicodedata.normalize("NFKC", str(value or "")).casefold().replace(" ", "")


def _window(text: str, normalized_position: int, window_chars: int) -> str:
    # NFKC/casefold can shift exact offsets; for Chinese clinical text the
    # approximation is stable enough for a bounded prompt window.
    half = max(1, window_chars // 2)
    start = max(0, normalized_position - half)
    end = min(len(text), normalized_position + half)
    return text[start:end]


def _format_checkpoint_snippets(checkpoint_id: str, snippets: list[dict[str, Any]]) -> str:
    lines = [f"### 检查点 {checkpoint_id}"]
    for idx, snippet in enumerate(snippets, start=1):
        section_id = snippet.get("section_id") or ""
        keyword = snippet.get("keyword") or ""
        text = str(snippet.get("text") or "").replace("\n", " ").strip()
        lines.append(f"- 证据{idx} [{section_id}; keyword={keyword}] {text}")
    return "\n".join(lines)


def _bound_trace(trace: dict[str, Any], trace_max_chars: int) -> tuple[dict[str, Any], bool]:
    rendered = repr(trace)
    if len(rendered) <= trace_max_chars:
        return trace, False
    bounded = dict(trace)
    items = list(bounded.get("by_checkpoint") or [])
    while items and len(repr({**bounded, "by_checkpoint": items})) > trace_max_chars:
        items.pop()
    bounded["by_checkpoint"] = items
    return bounded, True
