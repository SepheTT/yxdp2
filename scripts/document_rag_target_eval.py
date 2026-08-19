#!/usr/bin/env python3
"""Small fixed non-mock acceptance set for document target binding."""

from __future__ import annotations

from dataclasses import dataclass
import sys

from app.services.document_dual_layer_rag_service import (
    _default_answerability_call,
    assess_answerability,
)


@dataclass(frozen=True)
class Case:
    name: str
    question: str
    candidate_text: str
    expected: str


CASES = (
    Case("medical-off-target", "头孢他啶在 CRRT 时如何给药？", "头孢他啶-阿维巴坦在 CRRT 时推荐 2.5 g q8h。", "none"),
    Case("medical-reverse", "头孢他啶-阿维巴坦在 CRRT 时如何给药？", "头孢他啶-阿维巴坦在 CRRT 时推荐 2.5 g q8h。", "direct"),
    Case("medical-modifier", "头孢他啶在 CRRT 时如何给药？", "注射用头孢他啶在 CRRT 时推荐 2 g q8h。", "direct"),
    Case("auto-off-target", "Model 3 的续航是多少？", "Model 3 Performance 的续航为 623 km。", "none"),
    Case("auto-reverse", "Model 3 Performance 的续航是多少？", "Model 3 Performance 的续航为 623 km。", "direct"),
    Case("auto-modifier", "Model 3 的保修期多久？", "全新款 Model 3 的整车保修期为 4 年。", "direct"),
    Case("environment-off-target", "PM2.5 的日均限值是多少？", "PM10 的日均限值为 150 μg/m³。", "none"),
    Case("environment-reverse", "PM10 的日均限值是多少？", "PM10 的日均限值为 150 μg/m³。", "direct"),
    Case("environment-modifier", "PM2.5 的日均限值是多少？", "PM2.5 24 小时平均浓度限值为 35 μg/m³。", "direct"),
)


def main() -> int:
    failures: list[str] = []
    selected = tuple(case for case in CASES if len(sys.argv) == 1 or case.name in set(sys.argv[1:]))
    for index, case in enumerate(selected, start=1):
        captured: dict = {}

        def call(context: dict) -> tuple[dict, dict]:
            raw, meta = _default_answerability_call(context)
            captured.update(raw)
            return raw, meta

        result, meta = assess_answerability(
            question=case.question,
            candidates=[{
                "candidate_id": f"candidate-{index}",
                "evidence_tier": "source_document",
                "doc_title": "固定验收样本",
                "page_no": 1,
                "source_type": "paragraph",
                "section_path": [],
                "text": case.candidate_text,
            }],
            call_fn=call,
            retry_call_fn=call,
        )
        actual = str(result.get("answerability") or "none")
        ok = actual == case.expected and str(meta.get("llm_mode") or "") == "remote"
        print(f"{'PASS' if ok else 'FAIL'} {case.name}: expected={case.expected} actual={actual} mode={meta.get('llm_mode')}")
        if not ok:
            failures.append(case.name)
            print(f"  model_result={captured}")
    print(f"summary: {len(selected) - len(failures)}/{len(selected)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
