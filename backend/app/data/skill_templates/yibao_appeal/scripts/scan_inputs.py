#!/usr/bin/env python3
from __future__ import annotations

from pathlib import Path

from appeal_utils import (
    INPUT_DIR,
    WORK_DIR,
    TEXT_EXTENSIONS,
    NOTICE_NAME_RE,
    POLICY_NAME_RE,
    display_path,
    ensure_dirs,
    list_input_files,
    read_text,
    write_json,
)


def score_notice(path: Path, text: str) -> int:
    name = path.name
    score = 0
    if path == WORK_DIR / "notice_from_user.txt":
        score += 100
    if NOTICE_NAME_RE.search(name):
        score += 30
    for token in ("违规", "医保", "扣款", "拒付", "不予支付", "限定支付", "申诉"):
        if token in text:
            score += 8
    return score


def score_case_text(path: Path, text: str) -> int:
    name = path.name.lower()
    score = 0
    if name.endswith(".parsed.txt"):
        score += 50
    if any(token in text for token in ("入院记录", "出院记录", "病程记录", "医嘱", "费用清单", "诊断")):
        score += 30
    if NOTICE_NAME_RE.search(path.name):
        score -= 25
    score += min(len(text) // 2000, 20)
    return score


def main() -> int:
    ensure_dirs()
    files = list_input_files()
    notice_candidates: list[dict] = []
    case_candidates: list[dict] = []
    policy_candidates: list[dict] = []

    for path in files:
        suffix = path.suffix.lower()
        if suffix not in TEXT_EXTENSIONS and suffix != ".pdf":
            continue
        text = "" if suffix == ".pdf" else read_text(path, max_chars=40000)
        runtime_path = display_path(path)
        if suffix != ".pdf":
            notice_score = score_notice(path, text)
            if notice_score > 0:
                notice_candidates.append({"path": runtime_path, "score": notice_score, "name": path.name})
            case_score = score_case_text(path, text)
            if case_score > 0:
                case_candidates.append({"path": runtime_path, "score": case_score, "name": path.name, "chars": len(text)})
            if POLICY_NAME_RE.search(path.name) or any(token in text for token in ("限定支付", "医保目录", "支付范围")):
                policy_candidates.append({"path": runtime_path, "name": path.name})
        elif path.is_relative_to(INPUT_DIR):
            case_candidates.append({"path": runtime_path, "score": 1, "name": path.name, "file_type": "pdf"})

    notice_candidates.sort(key=lambda item: item.get("score", 0), reverse=True)
    case_candidates.sort(key=lambda item: item.get("score", 0), reverse=True)

    selected_notice = notice_candidates[0]["path"] if notice_candidates else None
    selected_case = case_candidates[0]["path"] if case_candidates else None
    missing = []
    if not selected_notice:
        missing.append("violation_notice")
    if not selected_case:
        missing.append("case_text")

    write_json(
        WORK_DIR / "appeal_input_manifest.json",
        {
            "selected_notice_path": selected_notice,
            "selected_case_text_path": selected_case,
            "notice_candidates": notice_candidates,
            "case_text_candidates": case_candidates,
            "policy_candidates": policy_candidates,
            "missing": missing,
        },
    )
    print(f"wrote {WORK_DIR / 'appeal_input_manifest.json'}")
    return 0 if not missing else 2


if __name__ == "__main__":
    raise SystemExit(main())
