"""Source-preserving structural spans for standard bracketed label headings."""
from __future__ import annotations

import re
from typing import Any

POLICY = "label-heading-spans/v1"
STANDARD_HEADINGS = frozenset("药品名称 成份 成分 性状 适应症 适应证 规格 用法用量 不良反应 禁忌 注意事项 孕妇及哺乳期妇女用药 儿童用药 老年用药 药物相互作用 药物过量 临床试验 药理毒理 临床药理 药代动力学 贮藏 储藏 包装 有效期 执行标准 批准文号 上市许可持有人 生产企业 境内责任人 包装厂 受托生产企业 境内联系机构 分包装厂 核准日期 修改日期 警告".split())
MARKER = re.compile(r"【([^】\n]{1,40})】")


def _legacy_heading_matches(text: str) -> list[re.Match]:
    """A closed marker is a boundary unless its context proves a reference.

    No punctuation requirement: parser glue also follows doses, Latin names and
    package sizes. Parentheses/quotes and a reference verb govern *all* markers
    in a reference clause, including the second marker after 和/及.
    """
    matches = []
    for match in MARKER.finditer(text):
        if re.sub(r"\s+", "", match[1]) not in STANDARD_HEADINGS:
            continue
        prefix = text[:match.start()]
        # Ignore a marker inside an enclosing parenthesis or quoted mention.
        if any(prefix.count(a) > prefix.count(b) for a, b in (("（", "）"), ("(", ")"), ("“", "”"), ("「", "」"))):
            continue
        clause = re.split(r"[。！？!?；;\n]", prefix)[-1]
        if re.search(r"(?:参见|参阅|参照|详见|请见|见|参考|按照|根据|依据|或)\s*(?:【[^】]+】[、和及与以及\s]*)*$", clause):
            continue
        if re.search(r"(?:参见|参阅|参照|详见|请见|见)\s*【[^】]+】", clause):
            continue
        suffix = text[match.end():]
        if re.match(r"\s*(?:项下|章节|部分|一节|项(?:[。.，,]|$)|中[的所])", suffix):
            continue
        matches.append(match)
    return matches


def heading_matches(text: str) -> list[re.Match]:
    matches = []
    for match in MARKER.finditer(text):
        if re.sub(r"\s+", "", match[1]) not in STANDARD_HEADINGS:
            continue
        # An OCR-unclosed enclosure cannot govern another sentence.
        clause = re.split(r"[。！？!?；;\n]", text[:match.start()])[-1]
        if any(clause.count(a) > clause.count(b) for a, b in
               (("（", "）"), ("(", ")"), ("“", "”"), ("「", "」"))):
            continue
        # Bare 见 is an instruction only immediately before a marker and
        # outside words such as 常见/罕见/未见/少见/可见/出现.
        lead = r"(?:参见|参阅|参照|详见|另见|请见|(?<![常罕未少可预发出])见)"
        if re.search(lead + r"\s*(?:【[^】]+】[、和及与以及\s]*)*$", clause):
            continue
        if re.search(lead + r"\s*【[^】]+】", clause):
            continue
        suffix = text[match.end():]
        if re.match(r"\s*(?:项下|章节|部分|一节|项(?:[。.，,]|$)|中[的所])", suffix):
            continue
        matches.append(match)
    return matches


def structural_ir_blocks(document_ir: dict[str, Any], *, repair_reference_headings: bool,
                         strict_context: bool) -> list[dict[str, Any]]:
    boundaries = {}
    for unit in [*(document_ir.get('blocks') or []), *(document_ir.get('tables') or [])]:
        page, order = unit.get('page_no'), unit.get('page_order_index')
        if type(page) is int and type(order) is int:
            bounds = boundaries.setdefault(page, [order, order])
            bounds[0], bounds[1] = min(bounds[0], order), max(bounds[1], order)
    return [span for block in document_ir.get('blocks') or [] for span in structural_blocks(
        block, repair_reference_headings=repair_reference_headings, strict_context=strict_context,
        at_page_edge=block.get('page_order_index') in boundaries.get(block.get('page_no'), []))]


def structural_blocks(block: dict[str, Any], *, repair_reference_headings: bool = False, strict_context: bool = True, at_page_edge: bool = False) -> list[dict[str, Any]]:
    """Return virtual spans; the immutable block and its receipt stay untouched."""
    if page_number_noise(block, strict_context=strict_context, at_page_edge=at_page_edge):
        return [{**block, "role_hint": "page_number", "retrieval_exclusion_reason": "pure_page_number"}]
    if (str(block.get("block_kind") or "") not in {"paragraph", "text", "body", "text_segment", "section_heading", "heading", "title", "list_item", "list"}
            or block.get("role_hint") in {"header", "footer", "page_number"}
            or block.get("retrieval_exclusion_reason")):
        return [block]
    text = str(block.get("text") or "")
    markers = (heading_matches if strict_context else _legacy_heading_matches)(text)
    if not markers:
        if (repair_reference_headings and block.get("block_kind") in {"section_heading", "heading"}
                and any(re.sub(r"\s+", "", m[1]) in STANDARD_HEADINGS for m in MARKER.finditer(text))):
            return [{**block, "block_kind": "paragraph", "role_hint": "body",
                     "source_heading_label": None, "source_heading_label_kind": None}]
        return [block]
    # Preserve already detached titles exactly, including their unit identity.
    if len(markers) == 1 and text.strip() == markers[0][0]:
        return [{**block, "block_kind": "section_heading", "role_hint": "heading",
                 "source_heading_label": markers[0][0], "source_heading_label_kind": POLICY}]
    boundaries = sorted({0, len(text), *(p for m in markers for p in (m.start(), m.end()))})
    headings = {(m.start(), m.end()) for m in markers}
    result = []
    for start, end in zip(boundaries, boundaries[1:]):
        if not text[start:end].strip():
            continue
        heading = (start, end) in headings
        result.append({**block, "block_id": f"{block['block_id']}:label-span:{start}:{end}",
            "text": text[start:end], "block_kind": "section_heading" if heading else "paragraph",
            "role_hint": "heading" if heading else "body",
            "source_heading_label": text[start:end] if heading else None,
            "source_heading_label_kind": POLICY if heading else None,
            "label_heading_span": {"policy": POLICY, "block_id": block["block_id"], "char_start": start, "char_end": end}})
    return result


def page_number_noise(block: dict[str, Any], *, strict_context: bool = True, at_page_edge: bool = False) -> bool:
    """Require the printed number to agree with its page; dates/doses survive."""
    text = str(block.get("text") or "").strip()
    page = block.get("page_no")
    if type(page) is not int or page < 1:
        return False
    match = re.fullmatch(r"第\s*(\d+)\s*页|[-–—]\s*(\d+)\s*[-–—]|(\d+)\s*/\s*(\d+)", text)
    if match:
        if (strict_context and match.group(3) is not None and not at_page_edge
                and block.get('role_hint') not in {'footer', 'header', 'page_number'}):
            return False
        numbers = [int(n) for n in match.groups() if n is not None]
        return numbers[0] == page and (len(numbers) == 1 or page <= numbers[1] <= 1000)
    # A bare integer needs a parser footer/page-number role, never body text.
    return block.get("role_hint") in {"footer", "page_number"} and text == str(page)
