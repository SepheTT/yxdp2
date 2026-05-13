#!/usr/bin/env python3
from __future__ import annotations

import re

from appeal_utils import WORK_DIR, extract_keywords, load_json, read_text, runtime_path_to_local, split_sentences, write_json


def infer_target(text: str) -> str:
    patterns = [
        r"([\u4e00-\u9fffA-Za-z0-9]+(?:片|胶囊|注射液|颗粒|耗材|检查|治疗|手术|项目))",
        r"涉及[：:]?([\u4e00-\u9fffA-Za-z0-9+（）()\-]{2,30})",
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            return match.group(1).strip()
    keywords = extract_keywords(text, limit=3)
    return keywords[0] if keywords else "通知未说明"


def infer_time_window(text: str) -> str:
    match = re.search(r"(20\d{2}[-年/.]\d{1,2}[-月/.]\d{1,2}日?)", text)
    if match:
        return match.group(1)
    match = re.search(r"(入院期间|住院期间|术前|术后|出院前|急诊期间)", text)
    return match.group(1) if match else "通知未说明"


def main() -> int:
    manifest = load_json(WORK_DIR / "appeal_input_manifest.json", {})
    notice_path = str(manifest.get("selected_notice_path") or "").strip()
    if not notice_path:
        write_json(WORK_DIR / "appeal_notice_points.json", {"appeal_items": [], "error": "violation_notice_missing"})
        return 2

    notice_text = read_text(runtime_path_to_local(notice_path))
    sentences = split_sentences(notice_text)
    candidates = [
        sentence for sentence in sentences
        if any(token in sentence for token in ("违规", "不予支付", "扣款", "拒付", "不合理", "限定支付", "超范围"))
    ] or sentences[:1]

    items = []
    for idx, sentence in enumerate(candidates[:12], start=1):
        target = infer_target(sentence)
        items.append(
            {
                "item_id": f"A{idx}",
                "violation_point": sentence,
                "target_item": target,
                "time_window": infer_time_window(sentence),
                "alleged_reason": sentence,
                "facts_to_prove": [
                    f"{target} 是否有诊断、症状、检查或病程记录支持",
                    f"{target} 的医嘱、执行或费用时间是否与病情阶段一致",
                    "医保通知适用的政策口径是否与病历事实一致",
                ],
                "keywords": extract_keywords(sentence, target),
            }
        )

    write_json(
        WORK_DIR / "appeal_notice_points.json",
        {
            "notice_path": notice_path,
            "notice_summary": notice_text[:500],
            "appeal_items": items,
        },
    )
    print(f"wrote {WORK_DIR / 'appeal_notice_points.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
