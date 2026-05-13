#!/usr/bin/env python3
from __future__ import annotations

from appeal_utils import WORK_DIR, extract_keywords, load_json, write_json


MEDICAL_HINTS = {
    "药": ["医嘱", "用法", "剂量", "疗程", "不良反应", "过敏", "禁忌"],
    "片": ["医嘱", "费用", "用药", "诊断", "术后"],
    "注射": ["医嘱", "输液", "给药", "剂量", "执行"],
    "检查": ["检查", "报告", "阳性", "异常", "指标"],
    "手术": ["手术", "操作", "麻醉", "术前", "术后"],
}


def candidate_keywords(item: dict) -> list[str]:
    base = extract_keywords(
        str(item.get("violation_point") or ""),
        str(item.get("target_item") or ""),
        str(item.get("alleged_reason") or ""),
        " ".join(str(x) for x in item.get("facts_to_prove") or []),
    )
    extra: list[str] = []
    target = str(item.get("target_item") or "")
    for marker, hints in MEDICAL_HINTS.items():
        if marker in target or marker in str(item.get("violation_point") or ""):
            extra.extend(hints)
    return list(dict.fromkeys(base + extra))


def main() -> int:
    points = load_json(WORK_DIR / "appeal_notice_points.json", {})
    index = load_json(WORK_DIR / "case_text_index.json", {})
    chunks = index.get("chunks") if isinstance(index.get("chunks"), list) else []
    result_items = []

    for item in points.get("appeal_items") or []:
        keywords = candidate_keywords(item)
        scored = []
        for chunk in chunks:
            text = str(chunk.get("text") or "")
            score = sum(3 for kw in keywords if kw and kw in text)
            if str(item.get("target_item") or "") and str(item.get("target_item")) in text:
                score += 8
            if score <= 0:
                continue
            scored.append(
                {
                    "score": score,
                    "source_file": index.get("case_path"),
                    "location": chunk.get("location"),
                    "excerpt": text[:500],
                    "matched_keywords": [kw for kw in keywords if kw and kw in text][:12],
                }
            )
        scored.sort(key=lambda row: row["score"], reverse=True)
        result_items.append(
            {
                "item_id": item.get("item_id"),
                "target_item": item.get("target_item"),
                "keywords": keywords,
                "candidates": scored[:20],
            }
        )

    write_json(WORK_DIR / "evidence_candidates.json", {"items": result_items})
    print(f"wrote {WORK_DIR / 'evidence_candidates.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
