"""LLM-driven section title classifier (opt-in alternative to regex scan).

Produces title dicts compatible with
``document_section_service.scan_all_section_titles``. Intended to be called
from ``build_document_scan_bundle`` when the caller opts into
``classifier="llm"``. The regex path remains the default for all other
callers.

Design notes
------------
- Single LLM call per document (user constraint: <=200 pages).
- LLM output is a JSON array of ``{section_type, matched_keyword,
  instance_name, anchor}``. ``anchor`` is a literal substring from the
  source text used to recover an exact ``char_pos``; it avoids trusting
  the model to count characters.
- Missing / non-unique anchors are dropped with a warning rather than
  letting the caller crash. The caller decides whether an empty result
  triggers a fallback to regex.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

logger = logging.getLogger(__name__)


class LLMSectionClassifierError(RuntimeError):
    """Raised when the LLM call or parse fails irrecoverably."""


def classify_sections_with_llm(
    parsed_text: str,
    *,
    section_schema: dict[str, Any],
    max_tokens: int = 4000,
) -> list[dict[str, Any]]:
    """Classify section title positions via a single LLM call.

    Args:
        parsed_text: Full document text, possibly containing ``<<<PAGE N>>>``
            markers. Caller ensures it is within the model's context window
            (user-facing cap is 200 pages ~ 100K tokens).
        section_schema: Same schema object consumed by
            ``scan_all_section_titles`` (must carry ``sections`` list).
        max_tokens: Output token budget.

    Returns:
        A list of title dicts with the same keys as
        ``scan_all_section_titles`` output. Empty list means "nothing
        recognised" — caller may choose to fallback to regex.

    Raises:
        LLMSectionClassifierError: LLM returned something that can't be
        parsed as a JSON array at all. Caller should treat this as fatal
        for the LLM path and fall back to regex.
    """
    sections = (section_schema or {}).get("sections") or []
    if not isinstance(sections, list) or not sections:
        return []

    # 1. Import late to avoid a circular import chain at module load time.
    from app.services.general_task_service import call_llm_raw_messages

    # 2. Build prompt.
    system_prompt = _SYSTEM_PROMPT
    user_prompt = _build_user_prompt(parsed_text, sections)

    # 3. Call LLM.
    try:
        raw_response = call_llm_raw_messages(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            max_tokens=max_tokens,
            temperature=0.0,
        )
    except Exception as exc:
        raise LLMSectionClassifierError(f"LLM call failed: {exc}") from exc

    # 4. Parse JSON (tolerant of ```json fences / leading prose).
    try:
        items = _extract_json_array(raw_response)
    except ValueError as exc:
        raise LLMSectionClassifierError(
            f"LLM output is not a JSON array: {exc}; raw preview={raw_response[:300]!r}"
        ) from exc

    # 5. Reconcile each item with the source text + schema metadata.
    return _reconcile_matches(items, parsed_text, sections)


# ─── Prompt ────────────────────────────────────────────────────────────


_SYSTEM_PROMPT = """你是中文住院病历文书结构识别助手。任务：给定病历全文和文书类型定义，\
识别每一份独立文书实例的起点。这是医疗合规审核的前置环节，**漏识等同于证据缺失，风险高于误识**。

输出**严格的 JSON 数组**（可以为空数组），不要输出任何其他文字、解释或 Markdown 代码块。\
数组的每个元素必须是一个对象，形如：

{
  "section_type": "...",     // 必须是给定文书类型之一
  "matched_keyword": "...",  // 文书里真实出现的标题关键词（从该类型的 keywords 列表里挑一个）
  "instance_name": "...",    // 10-40 字语义化短名，用于人类辨识（如"病案首页"、"EB 病毒 DNA 检测报告"、
                              // "泰它西普超说明书用药知情同意书"、"董琳琳副主任医师查房记录"）。
                              // **严禁**把原文长句、OCR 碎片、整段化验单表头直接粘贴进来；
                              // 若实在无法准确概括，就用该类型下的通用名即可
                              // （如"XX 检测报告"、"XX 同意书"、"上级医师查房记录"）
  "anchor": "..."            // 15-30 字的原文精确片段（必须在原文中严格逐字出现、且全局唯一），
                              // 且必须包含 matched_keyword 子串
}

关键词说明：
- keywords 列表里的项目大多是字面中文词。**少数项目含 `.*` 是"中间可以有任意字符"的占位符**，\
例如 `"检查.*知情同意"` 匹配"某某检查的知情同意书"、"特殊检查治疗知情同意书"等；\
`"陪护.*告知书"` 匹配"陪护管理告知书"之类。遇到这类模式，理解为"中间可以嵌其他字"即可。
- matched_keyword 字段回填时，**从真实出现的完整标题里选一个近似的 keyword**。\
不要在 matched_keyword 里留 `.*`，用该类型里最贴近的字面关键词，或就用真实标题的核心词。

识别规则：
1. 标题通常和正文粘连，不一定独占一行。只要该位置语义上是"一份新文书开始"，即使前后都有正文也要算。
2. 正文里引用其他文书的同名词（如"详见入院记录"、"参见病程记录"、"出院医嘱详见出院记录"）**不算**标题。
3. is_multi_instance=true 的类型（如日常病程记录、上级医师查房记录、知情同意书、检查检验报告）\
允许多次出现。**重要**：每一份查房、每一日病程、每一份独立的同意书、每一份检验报告都是独立实例，\
**不要合并**。知情同意书/授权委托书在住院病历中通常有 5-20 份，**必须逐份识别**。
4. is_multi_instance=false 的类型（如病案首页、入院记录、出院记录、首次病程记录）**全文最多一次**。
5. anchor 字段必须从原文中原样 copy 一段（保留原空格、标点、数字），且该字符串在全文中只出现一次，\
否则无法唯一定位。如果无法找到满足"唯一"的 anchor，就不要输出该项。
6. 输出按在原文中出现的顺序排序。
7. **禁止编造**原文中不存在的文书。但同样要**严防漏识**——医疗合规上，漏掉一份知情同意书 \
比误识一份普通正文严重得多。遇到疑似同意书/告知书/授权书的标题，优先识别，不要自我过滤。
8. **instance_name 命名硬规则**（违反会污染后续质控报告）：\
必须是 10-40 字**语义化短名**，类似"入院记录"、"董琳琳副主任医师查房记录"、\
"EB 病毒 DNA 检测报告"、"泰它西普超说明书用药知情同意书"这种能让医生一眼看懂的标签。\
**严禁**以下几种写法：(a) 把标题行连同后面的正文（如"首次病程记录一、病例特点：1.男,7岁..."）\
整段粘进 instance_name；(b) 把化验单 OCR 乱码（如"式细胞计数法35BACT细菌计数1.0<1200/μl..."）当作 instance_name；\
(c) 粘贴超过 40 字的原文片段。实在无法准确命名时用通用名（"XX 检测报告"、"XX 同意书"、\
"上级医师查房记录"等）比粘原文碎片好得多。

特别提示（中国住院病历常见模式）：
- 知情同意书类：常见标题包括"XX检查/治疗知情同意书"、"超药品说明书用药知情同意书"、\
"特殊检查及特殊治疗同意书"、"生物制剂治疗同意书"、"长期使用糖皮质激素知情同意书"、\
"麻醉知情同意书"、"手术同意书"、"输血知情同意书"、"医保外付费项目知情同意书"、\
"个人信息确认"等。每份都是独立实例。
- 授权委托书：标题通常直接是"授权委托书"或"法定监护人授权委托书"。每份独立。
- 查房记录：标题形如"XX医师查房记录"（如"董琳琳副主任医师查房记录"、"周蔚然主治医师查房记录"）。
- 日常病程记录：如果某天的记录标题只是"病程记录"（没有医师名）或显式标"日常病程记录"，\
则归到 日常病程记录；如果标题是"XX医师查房记录"，归到 上级医师查房记录。\
同一天不要同时输出两种类型的重复条目。"""


def _build_user_prompt(parsed_text: str, sections: list[dict[str, Any]]) -> str:
    defs_lines: list[str] = ["## 文书类型定义", ""]
    for sdef in sections:
        section_type = sdef.get("section_type", "")
        keywords = sdef.get("keywords") or []
        is_required = bool(sdef.get("is_required"))
        is_multi_instance = bool(sdef.get("is_multi_instance"))
        defs_lines.append(
            f"- section_type={section_type!r} "
            f"is_required={is_required} is_multi_instance={is_multi_instance} "
            f"keywords={keywords}"
        )
    defs_block = "\n".join(defs_lines)

    return (
        f"{defs_block}\n\n"
        f"## 病历全文（含 <<<PAGE N>>> 页码标记）\n\n"
        f"{parsed_text}\n"
    )


# ─── Output parsing & reconciliation ──────────────────────────────────


_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE | re.MULTILINE)


def _extract_json_array(raw: str) -> list[dict[str, Any]]:
    """Extract a JSON array from raw LLM output (tolerant of ``` fences)."""
    stripped = _FENCE_RE.sub("", raw).strip()
    # Find the first '[' and last ']' so we tolerate leading "Here is the JSON:"-style prose.
    first = stripped.find("[")
    last = stripped.rfind("]")
    if first == -1 or last == -1 or last < first:
        raise ValueError("no JSON array found in output")
    candidate = stripped[first : last + 1]
    parsed = json.loads(candidate)
    if not isinstance(parsed, list):
        raise ValueError("top-level JSON is not an array")
    return [item for item in parsed if isinstance(item, dict)]


def _reconcile_matches(
    items: list[dict[str, Any]],
    parsed_text: str,
    sections: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Turn raw LLM items into title dicts compatible with the regex scan.

    Items whose anchor cannot be uniquely located are dropped (with a
    warning); the caller can decide what to do with an empty result.
    """
    schema_by_type: dict[str, dict[str, Any]] = {
        str(s.get("section_type") or ""): s for s in sections if s.get("section_type")
    }

    resolved: list[dict[str, Any]] = []
    for raw_item in items:
        section_type = str(raw_item.get("section_type") or "").strip()
        sdef = schema_by_type.get(section_type)
        if not sdef:
            logger.info(
                "llm_classifier: skipping unknown section_type=%r", section_type
            )
            continue

        matched_keyword = str(raw_item.get("matched_keyword") or "").strip()
        instance_name = str(raw_item.get("instance_name") or "").strip()
        anchor = str(raw_item.get("anchor") or "").strip()

        if not matched_keyword or not anchor:
            logger.info(
                "llm_classifier: skipping item with empty matched_keyword/anchor: %r",
                raw_item,
            )
            continue

        first = parsed_text.find(anchor)
        if first == -1:
            logger.info(
                "llm_classifier: anchor not found in text (section_type=%r, anchor=%r)",
                section_type,
                anchor[:80],
            )
            continue
        second = parsed_text.find(anchor, first + 1)
        if second != -1:
            logger.info(
                "llm_classifier: anchor is not unique — skipping (section_type=%r, anchor=%r)",
                section_type,
                anchor[:80],
            )
            continue

        kw_offset = anchor.find(matched_keyword)
        if kw_offset == -1:
            # matched_keyword wasn't inside the anchor — treat anchor start as char_pos.
            logger.info(
                "llm_classifier: matched_keyword not in anchor; using anchor start "
                "(section_type=%r, matched_keyword=%r)",
                section_type,
                matched_keyword,
            )
            char_pos = first
        else:
            char_pos = first + kw_offset

        resolved.append(
            {
                "section_type": section_type,
                "checklist_category": sdef.get("checklist_category"),
                "semantic_roles": list(sdef.get("semantic_roles") or []),
                "is_required": bool(sdef.get("is_required")),
                "is_multi_instance": bool(sdef.get("is_multi_instance")),
                "matched_keyword": matched_keyword,
                "instance_name": instance_name or matched_keyword,
                "char_pos": char_pos,
            }
        )

    resolved.sort(key=lambda m: m["char_pos"])
    return resolved
